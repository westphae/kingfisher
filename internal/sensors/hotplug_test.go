package sensors

import (
	"errors"
	"fmt"
	"os"
	"path/filepath"
	"reflect"
	"strings"
	"testing"
	"time"
)

func TestValidI2CClientID(t *testing.T) {
	for _, ok := range []string{"1-0047", "1-0068", "0-0050", "13-007f", "1-00ab"} {
		if !validI2CClientID(ok) {
			t.Errorf("%q should be valid", ok)
		}
	}
	for _, bad := range []string{"", "1-47", "1-0147", "1-00AB", "1-0047 ", "1-0047\n", "../1-0047",
		"1-0047/../x", "a-0047", "1-00g0", "1-0047;id", "-0047", "1-0047.service", "1234-0047"} {
		if validI2CClientID(bad) {
			t.Errorf("%q should be invalid", bad)
		}
	}
	bus, addr, ok := parseI2CClientID("1-0047")
	if !ok || bus != 1 || addr != 0x47 {
		t.Errorf("parse 1-0047 = %d, %#x, %v", bus, addr, ok)
	}
	if _, _, ok := parseI2CClientID("1-0080"); ok {
		t.Error("0x80 is not a 7-bit address")
	}
}

func TestParseBindWhitelist(t *testing.T) {
	text := "# comment\n1-0047 bmp280 # trailing\n\n1-0068\tinv-icm45600-i2c\n" +
		"bad line here\n../x drv\n1-0050 ../evil\n1-0051\n1-0052 drv extra\n"
	want := map[string]string{"1-0047": "bmp280", "1-0068": "inv-icm45600-i2c"}
	if got := ParseBindWhitelist(text); !reflect.DeepEqual(got, want) {
		t.Fatalf("got %v want %v", got, want)
	}
	if got := ParseBindWhitelist(""); len(got) != 0 {
		t.Fatalf("empty: %v", got)
	}
}

func TestLoadBindWhitelistRejectsUntrustedFile(t *testing.T) {
	dir := t.TempDir()
	p := filepath.Join(dir, "wl")
	if err := os.WriteFile(p, []byte("1-0047 bmp280\n"), 0o644); err != nil {
		t.Fatal(err)
	}
	// Owned by the test user: only trusted if that user is root.
	got := loadBindWhitelist(p)
	if os.Geteuid() != 0 && got != nil {
		t.Errorf("non-root-owned whitelist trusted: %v", got)
	}
	if err := os.Chmod(p, 0o666); err != nil {
		t.Fatal(err)
	}
	if got := loadBindWhitelist(p); got != nil {
		t.Errorf("world-writable whitelist trusted: %v", got)
	}
	if got := loadBindWhitelist(filepath.Join(dir, "missing")); got != nil {
		t.Errorf("missing whitelist: %v", got)
	}
}

func fakeSysfs(t *testing.T, clients map[string]string) string {
	t.Helper()
	root := t.TempDir()
	for dev, name := range clients {
		d := filepath.Join(root, dev)
		if err := os.MkdirAll(d, 0o755); err != nil {
			t.Fatal(err)
		}
		if err := os.WriteFile(filepath.Join(d, "name"), []byte(name+"\n"), 0o644); err != nil {
			t.Fatal(err)
		}
	}
	return root
}

func TestDiscoverHotplugSensors(t *testing.T) {
	root := fakeSysfs(t, map[string]string{
		"1-0047": "bmp580",
		"1-0068": "icm45686",
		"1-0036": "mystery", // client exists, chip not recognised
	})
	wl := map[string]string{
		"1-0047": "bmp280",
		"1-0068": "inv-icm45600-i2c",
		"1-0036": "x",
		"1-0055": "y", // whitelisted but no client in sysfs
	}
	got := discoverHotplugSensors(root, wl)
	if len(got) != 2 {
		t.Fatalf("got %d sensors: %+v", len(got), got)
	}
	if got[0].Dev != "1-0047" || got[0].Addr != 0x47 || got[0].Bus != 1 || got[0].Driver != "bmp280" ||
		got[0].Spec != (chipSpec{IDReg: 0x01, IDVal: 0x50}) {
		t.Errorf("bmp: %+v", got[0])
	}
	if got[1].Dev != "1-0068" || got[1].Spec != (chipSpec{IDReg: 0x72, IDVal: 0xE9}) {
		t.Errorf("icm: %+v", got[1])
	}
	if got := discoverHotplugSensors(root, nil); len(got) != 0 {
		t.Errorf("no whitelist should find nothing: %+v", got)
	}
}

func TestObserveClient(t *testing.T) {
	root := fakeSysfs(t, map[string]string{"1-0047": "bmp580"})
	if o := observeClient(root, "1-0047"); o.Bound || o.HasIIO {
		t.Fatalf("fresh client: %+v", o)
	}
	if err := os.Symlink("../drivers/bmp280", filepath.Join(root, "1-0047", "driver")); err != nil {
		t.Fatal(err)
	}
	if o := observeClient(root, "1-0047"); !o.Bound || o.HasIIO {
		t.Fatalf("bound, no iio: %+v", o)
	}
	if err := os.Mkdir(filepath.Join(root, "1-0047", "iio:device2"), 0o755); err != nil {
		t.Fatal(err)
	}
	if o := observeClient(root, "1-0047"); !o.Bound || !o.HasIIO {
		t.Fatalf("bound with iio: %+v", o)
	}
	if o := observeClient(root, "1-0099"); o.Bound || o.HasIIO {
		t.Fatalf("absent client: %+v", o)
	}
}

func TestHotplugBackoff(t *testing.T) {
	want := map[int]time.Duration{
		-1: 10 * time.Second, 0: 10 * time.Second, 1: 10 * time.Second, 2: 20 * time.Second,
		3: 40 * time.Second, 4: 80 * time.Second, 5: 160 * time.Second, 6: 320 * time.Second,
		7: 10 * time.Minute, 8: 10 * time.Minute, 100: 10 * time.Minute,
	}
	for n, d := range want {
		if got := hotplugBackoff(n); got != d {
			t.Errorf("backoff(%d) = %s, want %s", n, got, d)
		}
	}
	prev := time.Duration(0)
	for n := 0; n < 200; n++ {
		d := hotplugBackoff(n)
		if d < prev || d > hotplugMaxBackoff {
			t.Fatalf("backoff(%d) = %s (prev %s)", n, d, prev)
		}
		prev = d
	}
}

// fakeEnv scripts hpOps and counts what the machine does.
type fakeEnv struct {
	obs      hpObservation
	answered bool
	probeErr error
	bindErr  error
	openErr  error
	probes   int
	binds    int
	opens    int
	observes int
	logs     []string
}

func newFakeMachine() (*hpMachine, *fakeEnv) {
	f := &fakeEnv{}
	ops := hpOps{
		Observe: func() hpObservation { f.observes++; return f.obs },
		Probe:   func() (bool, error) { f.probes++; return f.answered, f.probeErr },
		Bind: func() error {
			f.binds++
			if f.bindErr == nil {
				f.obs = hpObservation{Bound: true, HasIIO: true}
			}
			return f.bindErr
		},
		Open: func() error { f.opens++; return f.openErr },
		Logf: func(format string, args ...any) { f.logs = append(f.logs, fmt.Sprintf(format, args...)) },
	}
	return newHPMachine("i2c 1-0047 (bmp580)", ops), f
}

var t0 = time.Date(2026, 12, 5, 16, 0, 0, 0, time.UTC)

func TestMachineZeroCostWhenPresent(t *testing.T) {
	m, f := newFakeMachine()
	for i := 0; i < 5; i++ {
		if r := m.Tick(t0.Add(time.Duration(i) * 10 * time.Second)); r != hpIdle {
			t.Fatalf("tick on a present sensor = %v", r)
		}
	}
	if f.observes+f.probes+f.binds+f.opens+len(f.logs) != 0 {
		t.Fatalf("present sensor did work: %+v", f)
	}
}

func TestMachineSilentWhileNothingAnswers(t *testing.T) {
	m, f := newFakeMachine()
	m.MarkMissing("not present")
	m.MarkMissing("not present") // idempotent
	if len(f.logs) != 1 {
		t.Fatalf("MarkMissing logs: %v", f.logs)
	}
	for i := 0; i < 20; i++ {
		if r := m.Tick(t0.Add(time.Duration(i) * 10 * time.Second)); r != hpIdle {
			t.Fatalf("tick %d = %v", i, r)
		}
	}
	if f.probes != 20 || f.binds != 0 || f.opens != 0 {
		t.Fatalf("probes=%d binds=%d opens=%d", f.probes, f.binds, f.opens)
	}
	if len(f.logs) != 1 {
		t.Fatalf("no-answer ticks must be silent, logs: %v", f.logs)
	}
	if !m.Missing() {
		t.Fatal("should still be missing")
	}
}

func TestMachineDoesNotProbeBoundAddress(t *testing.T) {
	m, f := newFakeMachine()
	m.MarkMissing("x")
	f.obs = hpObservation{Bound: true} // a driver owns it, no IIO child
	f.answered = true
	for i := 0; i < 3; i++ {
		m.Tick(t0.Add(time.Duration(i) * 10 * time.Second))
	}
	if f.probes != 0 || f.binds != 0 || f.opens != 0 {
		t.Fatalf("touched a driver-owned address: probes=%d binds=%d opens=%d", f.probes, f.binds, f.opens)
	}
}

func TestMachineOpensWithoutBindWhenAlreadyAttached(t *testing.T) {
	m, f := newFakeMachine()
	m.MarkMissing("x")
	f.obs = hpObservation{Bound: true, HasIIO: true}
	if r := m.Tick(t0); r != hpAttached {
		t.Fatalf("result %v", r)
	}
	if f.probes != 0 || f.binds != 0 || f.opens != 1 {
		t.Fatalf("probes=%d binds=%d opens=%d", f.probes, f.binds, f.opens)
	}
	if m.Missing() {
		t.Fatal("still missing after attach")
	}
}

func TestMachineAttachesWhenChipAnswers(t *testing.T) {
	m, f := newFakeMachine()
	m.MarkMissing("x")
	for i := 0; i < 3; i++ {
		m.Tick(t0.Add(time.Duration(i) * 10 * time.Second))
	}
	f.answered = true
	if r := m.Tick(t0.Add(30 * time.Second)); r != hpAttached {
		t.Fatalf("result %v", r)
	}
	if f.binds != 1 || f.opens != 1 {
		t.Fatalf("binds=%d opens=%d", f.binds, f.opens)
	}
	if m.Missing() {
		t.Fatal("still missing")
	}
	// Disarmed: further ticks do nothing.
	before := f.probes + f.observes
	m.Tick(t0.Add(40 * time.Second))
	if f.probes+f.observes != before {
		t.Fatal("disarmed machine kept polling")
	}
	// And it can be lost and found again.
	f.obs = hpObservation{}
	f.answered = false
	m.MarkMissing("IIO device went away")
	f.answered = true
	if r := m.Tick(t0.Add(50 * time.Second)); r != hpAttached {
		t.Fatalf("re-attach result %v", r)
	}
	if f.binds != 2 {
		t.Fatalf("binds=%d", f.binds)
	}
}

func TestMachineBindFailureBacksOffAndLogsOnChange(t *testing.T) {
	m, f := newFakeMachine()
	m.MarkMissing("x")
	f.answered = true
	f.bindErr = errors.New("exit status 1")
	now := t0
	var waits []time.Duration
	for len(waits) < 10 {
		if r := m.Tick(now); r != hpAttachErr {
			t.Fatalf("tick at %s = %v", now, r)
		}
		waits = append(waits, m.next.Sub(now))
		// A tick before the backoff elapses must not touch the bus.
		probes := f.probes
		if r := m.Tick(m.next.Add(-time.Second)); r != hpIdle || f.probes != probes {
			t.Fatalf("tick inside backoff did work (probes %d -> %d)", probes, f.probes)
		}
		now = m.next
	}
	wantWaits := []time.Duration{10, 20, 40, 80, 160, 320, 600, 600, 600, 600}
	for i, w := range wantWaits {
		if waits[i] != w*time.Second {
			t.Fatalf("waits = %v", waits)
		}
	}
	// Logged: missing + "answered" + one line per distinct retry period (7), not per attempt.
	failLogs := 0
	for _, l := range f.logs {
		if strings.Contains(l, "attach failed") {
			failLogs++
		}
	}
	if failLogs != 7 {
		t.Fatalf("attach-failed log lines = %d, want 7 (one per backoff step): %v", failLogs, f.logs)
	}
	// A later success clears the failure state.
	f.bindErr = nil
	if r := m.Tick(now); r != hpAttached {
		t.Fatalf("recovery result %v", r)
	}
	if m.failures != 0 {
		t.Fatalf("failures = %d", m.failures)
	}
}

func TestMachineOpenFailureBacksOff(t *testing.T) {
	m, f := newFakeMachine()
	m.MarkMissing("x")
	f.answered = true
	f.openErr = errors.New("no IIO device")
	if r := m.Tick(t0); r != hpAttachErr {
		t.Fatalf("result %v", r)
	}
	if f.binds != 1 {
		t.Fatalf("binds=%d", f.binds)
	}
	if got := m.next.Sub(t0); got != hotplugInterval {
		t.Fatalf("first backoff %s", got)
	}
	// Second try: the client is now bound with IIO, so only Open is retried.
	if r := m.Tick(m.next); r != hpAttachErr {
		t.Fatalf("second result %v", r)
	}
	if f.binds != 1 || f.opens != 2 {
		t.Fatalf("binds=%d opens=%d", f.binds, f.opens)
	}
}

func TestMachineChipStopsAnswering(t *testing.T) {
	m, f := newFakeMachine()
	m.MarkMissing("x")
	f.answered = true
	f.bindErr = errors.New("probe failed")
	m.Tick(t0)
	m.Tick(m.next)
	if m.failures != 2 {
		t.Fatalf("failures = %d", m.failures)
	}
	f.answered = false
	logsBefore := len(f.logs)
	m.Tick(m.next)
	if m.failures != 0 {
		t.Fatalf("failures not reset: %d", m.failures)
	}
	if len(f.logs) != logsBefore+1 || !strings.Contains(f.logs[len(f.logs)-1], "stopped answering") {
		t.Fatalf("logs: %v", f.logs[logsBefore:])
	}
	// Silent from here on.
	m.Tick(t0.Add(time.Hour))
	m.Tick(t0.Add(2 * time.Hour))
	if len(f.logs) != logsBefore+1 {
		t.Fatalf("extra logs: %v", f.logs[logsBefore:])
	}
	// When it answers again the backoff starts over from 10 s.
	f.answered = true
	m.Tick(t0.Add(3 * time.Hour))
	if got := m.next.Sub(t0.Add(3 * time.Hour)); got != hotplugInterval {
		t.Fatalf("backoff after recovery: %s", got)
	}
}

func TestMachineProbeErrorLoggedOnce(t *testing.T) {
	m, f := newFakeMachine()
	m.MarkMissing("x")
	f.probeErr = errors.New("0x47 answered with id 0x00, want 0x50")
	for i := 0; i < 10; i++ {
		m.Tick(t0.Add(time.Duration(i) * 10 * time.Second))
	}
	n := 0
	for _, l := range f.logs {
		if strings.Contains(l, "probe:") {
			n++
		}
	}
	if n != 1 {
		t.Fatalf("probe error logged %d times: %v", n, f.logs)
	}
	if f.binds != 0 {
		t.Fatal("bound after a failed probe")
	}
}
