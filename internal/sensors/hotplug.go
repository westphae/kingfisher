package sensors

import (
	"fmt"
	"os"
	"path/filepath"
	"regexp"
	"sort"
	"strconv"
	"strings"
	"syscall"
	"time"
)

// I2C hot-plug auto-attach.
//
// The kernel binds sensor drivers once, at boot, from the dtoverlay lines in
// config.txt. A board that is absent then fails its probe (-121) and is never
// retried, so a sensor plugged in later stays dark until someone writes the
// device id to the driver's sysfs bind file as root. This file holds the pure
// part of the fix: which sensors may be rebound, how the chip is recognised,
// and the state machine and backoff that decide when to try. hotplug_run.go
// wires it to sysfs, the bus and the sensor goroutines.
//
// Cost model: while every whitelisted sensor has an IIO device there are no
// timers and no bus traffic. A sensor whose IIO device is missing gets one
// 10 s ticker; each tick is one chip-ID register read, and only while no
// driver is bound at that address.

const (
	// hotplugInterval is the poll period for a missing sensor.
	hotplugInterval = 10 * time.Second
	// hotplugMaxBackoff caps the retry period after a chip answered but the
	// bind or open failed, so a half-dead board cannot hammer the bus or log.
	hotplugMaxBackoff = 10 * time.Minute

	// BindWhitelistPath is the root-owned list of I2C clients that the root
	// helper may bind, and therefore the only ones kingfisher will try.
	BindWhitelistPath = "/etc/kingfisher/i2c-bind.conf"
	// bindUnitFmt is the templated systemd oneshot that runs the root helper.
	bindUnitFmt = "kingfisher-i2c-bind@%s.service"
)

var (
	// i2cClientIDRe matches an I2C client id such as 1-0047: bus, then a
	// 7-bit address as four lowercase hex digits (the kernel's form).
	i2cClientIDRe = regexp.MustCompile(`^([0-9]{1,3})-(00[0-9a-f]{2})$`)
	i2cDriverRe   = regexp.MustCompile(`^[A-Za-z0-9][A-Za-z0-9_.-]{0,63}$`)
)

// validI2CClientID reports whether s is a well-formed I2C client id.
func validI2CClientID(s string) bool { return i2cClientIDRe.MatchString(s) }

// parseI2CClientID splits "1-0047" into bus 1, address 0x47.
func parseI2CClientID(s string) (bus int, addr uint16, ok bool) {
	m := i2cClientIDRe.FindStringSubmatch(s)
	if m == nil {
		return 0, 0, false
	}
	b, err := strconv.Atoi(m[1])
	if err != nil {
		return 0, 0, false
	}
	a, err := strconv.ParseUint(m[2], 16, 16)
	if err != nil || a > 0x7f {
		return 0, 0, false
	}
	return b, uint16(a), true
}

// ParseBindWhitelist parses "CLIENT DRIVER" lines ('#' starts a comment) into
// client→driver. Malformed lines are dropped, not trusted. It matches the
// root helper's parser (deploy/i2c-bind/kingfisher-i2c-bind).
func ParseBindWhitelist(text string) map[string]string {
	out := map[string]string{}
	for _, line := range strings.Split(text, "\n") {
		if i := strings.IndexByte(line, '#'); i >= 0 {
			line = line[:i]
		}
		f := strings.Fields(line)
		if len(f) != 2 {
			continue
		}
		if validI2CClientID(f[0]) && i2cDriverRe.MatchString(f[1]) {
			out[f[0]] = f[1]
		}
	}
	return out
}

// loadBindWhitelist reads the whitelist at path. Like the helper, it ignores
// a file that is not root-owned or is group/world-writable: kingfisher must
// not probe, and the helper must not bind, on the word of a user-writable file.
func loadBindWhitelist(path string) map[string]string {
	fi, err := os.Stat(path)
	if err != nil {
		return nil
	}
	if !trustedWhitelistFile(fi) {
		return nil
	}
	b, err := os.ReadFile(path)
	if err != nil {
		return nil
	}
	return ParseBindWhitelist(string(b))
}

// trustedWhitelistFile mirrors the helper's check: root-owned and not
// writable by group or others.
func trustedWhitelistFile(fi os.FileInfo) bool {
	st, ok := fi.Sys().(*syscall.Stat_t)
	if !ok {
		return false
	}
	return st.Uid == 0 && fi.Mode().Perm()&0o022 == 0
}

// chipSpec says how to recognise one supported chip with a single register
// read, keyed by the kernel's I2C client name (the sysfs `name` file).
type chipSpec struct {
	IDReg byte // chip-ID register
	IDVal byte // value that register holds on this chip
}

// hotplugChips lists the chips kingfisher knows how to re-attach.
var hotplugChips = map[string]chipSpec{
	"bmp580":   {IDReg: 0x01, IDVal: 0x50}, // Bosch BMP580/BMP581 CHIP_ID
	"bmp581":   {IDReg: 0x01, IDVal: 0x50},
	"icm45686": {IDReg: 0x72, IDVal: 0xE9}, // TDK ICM-45686 WHO_AM_I
}

// hpSensor is one whitelisted sensor kingfisher keeps attached.
type hpSensor struct {
	Dev    string // I2C client id, "1-0047"
	Bus    int
	Addr   uint16
	Driver string // from the whitelist
	Chip   string // kernel client name, "bmp580"
	Spec   chipSpec
}

// discoverHotplugSensors returns the whitelisted sensors whose I2C client
// exists (the device-tree overlay creates it even when the probe fails) and
// whose chip kingfisher can recognise. root is the sysfs i2c devices dir.
func discoverHotplugSensors(root string, whitelist map[string]string) []hpSensor {
	var out []hpSensor
	for dev, drv := range whitelist {
		bus, addr, ok := parseI2CClientID(dev)
		if !ok {
			continue
		}
		b, err := os.ReadFile(filepath.Join(root, dev, "name"))
		if err != nil {
			continue
		}
		chip := strings.ToLower(strings.TrimSpace(string(b)))
		spec, ok := hotplugChips[chip]
		if !ok {
			continue
		}
		out = append(out, hpSensor{Dev: dev, Bus: bus, Addr: addr, Driver: drv, Chip: chip, Spec: spec})
	}
	sort.Slice(out, func(i, j int) bool { return out[i].Dev < out[j].Dev })
	return out
}

// hpObservation is what sysfs says about a sensor's client right now.
type hpObservation struct {
	Bound  bool // a driver is bound to the I2C client
	HasIIO bool // the client has at least one IIO child device
}

// observeClient reads the kernel's own view of client dev under root.
func observeClient(root, dev string) hpObservation {
	dir := filepath.Join(root, dev)
	var o hpObservation
	if _, err := os.Lstat(filepath.Join(dir, "driver")); err == nil {
		o.Bound = true
	}
	if m, _ := filepath.Glob(filepath.Join(dir, "iio:device*")); len(m) > 0 {
		o.HasIIO = true
	}
	return o
}

// hotplugBackoff is the wait after `failures` consecutive failed attach
// attempts (chip answered, bind or open failed): 10 s, then doubling to a
// 10 min cap. Zero or negative failures give the normal poll period.
func hotplugBackoff(failures int) time.Duration {
	d := hotplugInterval
	for i := 1; i < failures; i++ {
		d *= 2
		if d >= hotplugMaxBackoff {
			return hotplugMaxBackoff
		}
	}
	return d
}

// hpOps is everything the state machine does to the outside world; tests
// replace it.
type hpOps struct {
	// Observe reads the client's sysfs state.
	Observe func() hpObservation
	// Probe reads the chip-ID register. (false, nil) means nothing answered
	// or the ID is wrong for a plain "not there"; err reports an unusual
	// failure (cannot open the bus, wrong chip ID) worth one log line.
	Probe func() (answered bool, err error)
	// Bind asks the root helper to bind the whitelisted driver.
	Bind func() error
	// Open waits for the IIO device(s) and starts their readers.
	Open func() error
	Logf func(format string, args ...any)
}

type hpTickResult int

const (
	hpIdle      hpTickResult = iota // nothing to do (backing off, driver busy, or no answer)
	hpAttached                      // sensor is open and publishing
	hpAttachErr                     // chip answered but bind/open failed; backing off
)

// hpMachine is the per-sensor attach state machine. It has two states,
// present (no timer, no probes) and missing (ticking). It is driven from one
// goroutine and holds no locks.
type hpMachine struct {
	label string // for logs, e.g. "i2c 1-0047 (bmp580)"
	ops   hpOps

	missing  bool
	failures int       // consecutive attach failures since the chip last answered
	next     time.Time // earliest next attempt (backoff)

	// last logged reasons, so only state changes reach the log
	lastErr    string
	lastProbe  string
	lastRetry  time.Duration
	answeredOK bool // chip has answered since it went missing
}

func newHPMachine(label string, ops hpOps) *hpMachine {
	return &hpMachine{label: label, ops: ops}
}

// Missing reports whether the machine is in the ticking state.
func (m *hpMachine) Missing() bool { return m.missing }

// MarkMissing enters the missing state. why is logged once.
func (m *hpMachine) MarkMissing(why string) {
	if m.missing {
		return
	}
	m.missing = true
	m.failures = 0
	m.next = time.Time{}
	m.lastErr, m.lastProbe, m.lastRetry = "", "", 0
	m.answeredOK = false
	m.ops.Logf("sensors: %s %s — checking every %s for it", m.label, why, hotplugInterval)
}

// Tick runs one 10 s check. It does nothing unless the machine is missing.
func (m *hpMachine) Tick(now time.Time) hpTickResult {
	if !m.missing || now.Before(m.next) {
		return hpIdle
	}
	obs := m.ops.Observe()
	switch {
	case obs.Bound && obs.HasIIO:
		// Someone else (or an earlier attempt) attached it: just open it.
		return m.tryOpen(now)
	case obs.Bound:
		// A driver owns the address but exposes no IIO device. Not ours to
		// probe or bind; look again next tick.
		return hpIdle
	}
	answered, err := m.ops.Probe()
	if err != nil {
		if s := err.Error(); s != m.lastProbe {
			m.lastProbe = s
			m.ops.Logf("sensors: %s: probe: %v", m.label, err)
		}
	} else {
		m.lastProbe = ""
	}
	if !answered {
		if m.answeredOK {
			m.answeredOK = false
			m.failures = 0
			m.lastErr, m.lastRetry = "", 0
			m.ops.Logf("sensors: %s stopped answering — still checking every %s", m.label, hotplugInterval)
		}
		return hpIdle
	}
	if !m.answeredOK {
		m.answeredOK = true
		m.ops.Logf("sensors: %s answered — attaching its driver", m.label)
	}
	if err := m.ops.Bind(); err != nil {
		return m.fail(now, fmt.Errorf("bind: %w", err))
	}
	return m.tryOpen(now)
}

func (m *hpMachine) tryOpen(now time.Time) hpTickResult {
	if err := m.ops.Open(); err != nil {
		return m.fail(now, fmt.Errorf("open: %w", err))
	}
	m.missing = false
	m.failures = 0
	m.lastErr, m.lastProbe, m.lastRetry = "", "", 0
	m.answeredOK = false
	return hpAttached
}

// fail records a failed attach and schedules the backed-off retry. It logs
// only when the reason or the retry period changed.
func (m *hpMachine) fail(now time.Time, err error) hpTickResult {
	m.failures++
	d := hotplugBackoff(m.failures)
	m.next = now.Add(d)
	if s := err.Error(); s != m.lastErr || d != m.lastRetry {
		m.lastErr, m.lastRetry = s, d
		m.ops.Logf("sensors: %s: attach failed (%v) — retrying in %s", m.label, err, d)
	}
	return hpAttachErr
}
