// Package sensors discovers IIO devices and runs one reader goroutine per
// device. Buffered capture (kernel FIFO + hrtimer) is the default when
// scan_elements exist; otherwise each channel is polled on a ticker at
// sample_hz. A device that stops answering backs off to a slow poll until
// a read succeeds. Samples go to the live hub and store buffer.
package sensors

import (
	"context"
	"errors"
	"fmt"
	"io/fs"
	"log"
	"os"
	"path/filepath"
	"strings"
	"sync"
	"syscall"
	"time"

	"github.com/westphae/go-iio"
	"github.com/westphae/kingfisher/internal/config"
	"github.com/westphae/kingfisher/internal/live"
	"github.com/westphae/kingfisher/internal/location"
	"github.com/westphae/kingfisher/internal/store"
	"github.com/westphae/kingfisher/internal/units"
)

// Reader abstracts the bits of *iio.Device the readers use so tests can
// drop in a fake. Implementations must be safe for concurrent use by the
// reader goroutine and the web layer (registry attr writes).
type Reader interface {
	Name() string
	Channels() []string
	ReadFloat(ch string) (float64, error)
	ChannelAttr(ch, attr string) (string, error)
	Attr(name string) (string, error)
	SetChannelAttr(ch, attr, value string) error
	ReloadScale() error
	// WritableAttr reports whether the sysfs file backing this attribute is
	// writable. Channel-level attrs live at in_<channel>_<attr>; device-level
	// attrs (channel=="") live at <attr>. Returns false if the file does not
	// exist.
	WritableAttr(ch, attr string) bool
	Close() error
}

// iioReader is the production wrapper around *iio.Device. All entry points
// take the per-reader mutex because *iio.Device is not safe for concurrent
// use, and the registry's WriteAttr can race with the reader goroutine's
// ReadFloat.
type iioReader struct {
	mu   sync.Mutex
	d    *iio.Device
	name string // captured from DeviceInfo at Open time
	path string // sysfs path, used for writability probes

	// clientDev is the I2C client id ("1-0047") that owns this IIO device,
	// or "" when it is not an I2C device. ident is the sysfs node as it was
	// at open time, so gone() can tell a removed device from one that was
	// removed and re-created under the same iio:deviceN number.
	clientDev string
	ident     os.FileInfo
}

func (r *iioReader) Name() string { return r.name }
func (r *iioReader) Channels() []string {
	r.mu.Lock()
	defer r.mu.Unlock()
	chs := r.d.Channels()
	out := make([]string, 0, len(chs))
	for _, c := range chs {
		out = append(out, c.Name())
	}
	return out
}
func (r *iioReader) ReadFloat(ch string) (float64, error) {
	r.mu.Lock()
	defer r.mu.Unlock()
	return r.d.ReadFloat(ch)
}
func (r *iioReader) ChannelAttr(ch, attr string) (string, error) {
	r.mu.Lock()
	defer r.mu.Unlock()
	return r.d.ChannelAttr(ch, attr)
}
func (r *iioReader) Attr(name string) (string, error) {
	r.mu.Lock()
	defer r.mu.Unlock()
	return r.d.Attr(name)
}
func (r *iioReader) SetChannelAttr(ch, attr, v string) error {
	r.mu.Lock()
	defer r.mu.Unlock()
	return r.d.SetChannelAttr(ch, attr, v)
}
func (r *iioReader) ReloadScale() error {
	r.mu.Lock()
	defer r.mu.Unlock()
	return r.d.ReloadScale()
}
func (r *iioReader) Close() error {
	r.mu.Lock()
	defer r.mu.Unlock()
	return r.d.Close()
}
func (r *iioReader) WritableAttr(ch, attr string) bool {
	if r.path == "" {
		return false
	}
	var fname string
	if ch == "" {
		fname = filepath.Join(r.path, attr)
	} else {
		fname = filepath.Join(r.path, "in_"+ch+"_"+attr)
	}
	info, err := os.Stat(fname)
	if err != nil {
		return false
	}
	// Owner OR group write bit. IIO sysfs files are usually root:plugdev
	// with 0664; treat group-write as sufficient since kingfisher runs as a
	// user in the plugdev group.
	return info.Mode().Perm()&0o220 != 0
}

func (r *iioReader) hasPath(rel string) bool {
	if r.path == "" {
		return false
	}
	_, err := os.Stat(filepath.Join(r.path, rel))
	return err == nil
}

// Open discovers everything iio.Discover sees and returns one Reader per
// device. Errors opening individual devices are logged and skipped.
// iio.OpenPath does not populate the device name on the handle (only Addr),
// so we capture the name from the DeviceInfo here.
func Open() ([]Reader, error) {
	infos, err := iio.Discover()
	if err != nil {
		return nil, fmt.Errorf("iio.Discover: %w", err)
	}
	out := make([]Reader, 0, len(infos))
	for _, info := range infos {
		log.Printf("sensors: opening %s (%s)", info.Name, info.Path)
		r, err := openIIOReader(info)
		if err != nil {
			log.Printf("sensors: open %s (%s): %v", info.Name, info.Path, err)
			continue
		}
		out = append(out, r)
	}
	return out, nil
}

// openIIOReader opens one discovered IIO device. It is the single place that
// builds an iioReader, shared by startup discovery and hot-plug attach.
func openIIOReader(info iio.DeviceInfo) (*iioReader, error) {
	d, err := iio.OpenPath(info.Path)
	if err != nil {
		return nil, err
	}
	r := &iioReader{d: d, name: info.Name, path: info.Path}
	r.ident, _ = os.Stat(info.Path)
	r.clientDev = i2cClientOf(info.Path)
	return r, nil
}

// i2cClientOf returns the I2C client id that owns the IIO device at path
// (".../i2c-1/1-0047/iio:device2" gives "1-0047"), or "" if there is none.
func i2cClientOf(path string) string {
	real, err := filepath.EvalSymlinks(path)
	if err != nil {
		return ""
	}
	if c := filepath.Base(filepath.Dir(real)); validI2CClientID(c) {
		return c
	}
	return ""
}

// gone reports whether the IIO device this reader opened has been removed
// from sysfs (its driver unbound or the client deleted). A device that is
// merely failing reads is not gone. It costs one stat.
func (r *iioReader) gone() bool {
	if r.path == "" {
		return false
	}
	fi, err := os.Stat(r.path)
	if err != nil {
		return errors.Is(err, fs.ErrNotExist) || errors.Is(err, syscall.ENODEV)
	}
	return r.ident != nil && !os.SameFile(r.ident, fi)
}

// deviceGone reports whether r's backing device was removed. Readers that
// cannot tell (the pod, test fakes) are never gone.
func deviceGone(r Reader) bool {
	g, ok := r.(interface{ gone() bool })
	return ok && g.gone()
}

// uniqueName allocates a stable per-process name when multiple kernel
// devices report the same Name(): "icm20948", "icm20948_2", "icm20948_3"…
type nameAllocator struct {
	seen map[string]int
}

func newNameAllocator() *nameAllocator { return &nameAllocator{seen: map[string]int{}} }
func (a *nameAllocator) Next(base string) string {
	if base == "" {
		base = "device"
	}
	n := a.seen[base]
	a.seen[base] = n + 1
	if n == 0 {
		return base
	}
	return fmt.Sprintf("%s_%d", base, n+1)
}

// runner holds what every reader goroutine needs, so that readers found at
// startup and sensors hot-plugged later go through the same code.
type runner struct {
	parent context.Context
	holder *config.Holder
	hub    *live.Hub
	buf    *store.Buffer
	st     *store.Store
	reg    *Registry
	wg     *sync.WaitGroup

	mu      sync.Mutex
	alloc   *nameAllocator
	streams map[string]string // kernel IIO name -> stream name, stable across re-attach
	names   []string          // stream names currently published
}

// streamName returns the published stream id for a kernel IIO device. At
// startup (first=true) every device gets a fresh name, so two chips that
// report the same kernel name become x and x_2. On a hot re-attach a device
// reuses the name it published before, so bmp581@hub stays bmp581@hub.
func (rn *runner) streamName(cfg *config.Config, kernel string, first bool) string {
	rn.mu.Lock()
	defer rn.mu.Unlock()
	if !first {
		if n, ok := rn.streams[kernel]; ok {
			return n
		}
	}
	dev := cfg.DeviceOrDefault(kernel, 10)
	name := rn.alloc.Next(dev.StreamName(kernel))
	if _, ok := rn.streams[kernel]; !ok {
		rn.streams[kernel] = name
	}
	return name
}

// setNames replaces the published-name list and registers it with the config
// holder so health, /api/devices and the OLED can enumerate the streams.
func (rn *runner) setNames(names []string) {
	rn.mu.Lock()
	rn.names = append([]string(nil), names...)
	rn.mu.Unlock()
	rn.holder.SetIIODeviceNames(names)
}

func (rn *runner) addNames(add []string) {
	rn.mu.Lock()
	rn.names = append(rn.names, add...)
	cur := append([]string(nil), rn.names...)
	rn.mu.Unlock()
	rn.holder.SetIIODeviceNames(cur)
}

func (rn *runner) removeNames(drop []string) {
	rn.mu.Lock()
	keep := rn.names[:0:0]
	for _, n := range rn.names {
		if !slicesContains(drop, n) {
			keep = append(keep, n)
		}
	}
	rn.names = keep
	cur := append([]string(nil), keep...)
	rn.mu.Unlock()
	rn.holder.SetIIODeviceNames(cur)
}

func slicesContains(s []string, v string) bool {
	for _, x := range s {
		if x == v {
			return true
		}
	}
	return false
}

// launch registers r, applies its configured attributes, snapshots them, and
// starts its reader goroutine under ctx, counted in wg. onExit, if non-nil,
// runs when the reader ends while ctx is still live (the device vanished).
func (rn *runner) launch(ctx context.Context, cfg *config.Config, r Reader, name string, wg *sync.WaitGroup, onExit func()) {
	if rn.reg != nil {
		rn.reg.Register(r, name, location.Hub)
	}
	if err := applyConfiguredAttrs(r.Name(), r, cfg.DeviceOrDefault(r.Name(), 10)); err != nil {
		log.Printf("sensors: %s attrs: %v", name, err)
	}
	// Switch buffered devices to CLOCK_MONOTONIC before the startup
	// snapshot so sensor_attrs records the clock the buffer will use.
	if ir, ok := r.(*iioReader); ok {
		dev := cfg.DeviceOrDefault(r.Name(), 10)
		if useBufferedCapture(ir, dev, len(ir.bufferChannels())) {
			ir.preferMonotonicTimestampClock()
		}
	}
	// Snapshot once before any data ticks so the DB has the "as flown"
	// configuration even if the user never touches the UI.
	recs := SnapshotAttrs(r)
	if rn.st != nil && cfg.DeviceOrDefault(r.Name(), 10).Enabled {
		devName, loc := attrDevice(name)
		if err := rn.st.LogAttrs(devName, loc, recs); err != nil {
			log.Printf("sensors: %s log attrs: %v", name, err)
		}
	}
	if rn.reg != nil {
		rn.reg.Update(r.Name(), recs)
	}
	wg.Add(1)
	go func() {
		defer wg.Done()
		defer r.Close()
		dev := cfg.DeviceOrDefault(r.Name(), 10)
		ir, isIIO := r.(*iioReader)
		if isIIO && useBufferedCapture(ir, dev, len(ir.bufferChannels())) {
			// A swapped BMP58x buffer looks like plausible altitude
			// data, so do not publish it. Sysfs stays correct either way.
			if config.IsBMP58x(ir.Name()) && !bmp58xBufferTrusted(ir, name, dev.SampleHz) {
				runOne(ctx, r, name, rn.holder, rn.hub, rn.buf, rn.st, rn.reg)
			} else {
				runBuffered(ctx, ir, name, rn.holder, rn.hub, rn.buf, rn.st, rn.reg)
			}
		} else {
			runOne(ctx, r, name, rn.holder, rn.hub, rn.buf, rn.st, rn.reg)
		}
		if onExit != nil && ctx.Err() == nil {
			onExit()
		}
	}()
}

// Run starts a reader goroutine per Reader. Each respects its device's
// SampleHz from the holder's config and applies any configured channel
// attribute writes. Cancel ctx to stop all readers; Run blocks until every
// goroutine exits. The store, if non-nil, receives sensor-attribute
// snapshots at startup and on config reload. The registry, if non-nil,
// receives the same snapshots so the web layer can read+write attrs.
//
// Whitelisted I2C sensors (BindWhitelistPath) are also kept attached: one
// that was absent at boot, or disappears later, is re-attached when it comes
// back. See hotplug.go.
func Run(ctx context.Context, holder *config.Holder, readers []Reader, hub *live.Hub, buf *store.Buffer, st *store.Store, reg *Registry) {
	cleanupKingfisherHRTimers()
	var wg sync.WaitGroup
	rn := &runner{
		parent: ctx, holder: holder, hub: hub, buf: buf, st: st, reg: reg, wg: &wg,
		alloc: newNameAllocator(), streams: map[string]string{},
	}
	cfg := holder.Get()
	// One name per discovered reader, decided up front so the names stay
	// stable across config edits.
	type runCtx struct {
		r    Reader
		name string
	}
	var active []runCtx
	for _, r := range readers {
		name := rn.streamName(cfg, r.Name(), true)
		if !cfg.DeviceOrDefault(r.Name(), 10).Enabled {
			log.Printf("sensors: %s disabled by config (paused until enabled)", name)
		}
		if name != r.Name() {
			log.Printf("sensors: %s publishing as %s", r.Name(), name)
		}
		active = append(active, runCtx{r: r, name: name})
	}
	names := make([]string, 0, len(active))
	for _, a := range active {
		names = append(names, a.name)
	}
	rn.setNames(names)

	// One watcher per whitelisted I2C sensor. A watcher costs a blocked
	// goroutine while its sensor is present and a 10 s ticker while missing.
	watchers := map[string]*hpWatcher{}
	var order []*hpWatcher
	for _, s := range discoverHotplugSensors(i2cDevicesRoot, loadBindWhitelist(hotplugWhitelistPath)) {
		w := newHPWatcher(rn, s)
		watchers[s.Dev] = w
		order = append(order, w)
	}

	for _, a := range active {
		if ir, ok := a.r.(*iioReader); ok {
			if w := watchers[ir.clientDev]; w != nil {
				g := w.gen
				if g == nil {
					g = w.newGen(ctx)
				}
				g.names = append(g.names, a.name)
				rn.launch(g.ctx, cfg, a.r, a.name, &g.wg, g.signalLost)
				continue
			}
		}
		rn.launch(ctx, cfg, a.r, a.name, &wg, nil)
	}
	rn.startHotplug(ctx, order)
	wg.Wait()
}

// applyConfiguredAttrs programs device attrs. Calibbias is applied last so
// ODR/scale writes (which can soft-reset OFFUSER on some chips) do not leave
// a zero trim; the ICM-45686 driver also shadows/restores OFFUSER itself.
func applyConfiguredAttrs(device string, r Reader, dev config.Device) error {
	if len(dev.Attrs) == 0 && len(dev.Channels) == 0 {
		return nil
	}
	firstErr := applyNonCalibbiasAttrs(r, dev.Attrs)
	if err := programCalibbiasAttrs(r, device, extractCalibbias(dev.Attrs)); err != nil && firstErr == nil {
		firstErr = err
	}
	if err := r.ReloadScale(); err != nil && firstErr == nil {
		firstErr = fmt.Errorf("reload scale: %w", err)
	}
	return firstErr
}

// deviceCaptureEqual reports whether a and b describe the same buffered/polled
// capture setup. Unrelated config edits (display smoothing, GPS, …) must not
// restart IIO capture.
func deviceCaptureEqual(a, b config.Device) bool {
	if a.Enabled != b.Enabled || a.SampleHz != b.SampleHz {
		return false
	}
	if !boolPtrEqual(a.UseBuffer, b.UseBuffer) {
		return false
	}
	if !stringMapEqual(a.Attrs, b.Attrs) {
		return false
	}
	if len(a.Channels) != len(b.Channels) {
		return false
	}
	for k, va := range a.Channels {
		vb, ok := b.Channels[k]
		if !ok || va.Column != vb.Column {
			return false
		}
	}
	return true
}

func boolPtrEqual(a, b *bool) bool {
	if a == nil && b == nil {
		return true
	}
	if a == nil || b == nil {
		return false
	}
	return *a == *b
}

func stringMapEqual(a, b map[string]string) bool {
	if len(a) != len(b) {
		return false
	}
	for k, va := range a {
		if vb, ok := b[k]; !ok || va != vb {
			return false
		}
	}
	return true
}

// iioAttrSuffixes are known IIO channel attr suffixes, longest-first, so
// "in_anglvel_x_calibbias" splits as channel=anglvel_x (not anglvel / x_calibbias).
var iioAttrSuffixes = []string{
	"filter_low_pass_3db_frequency",
	"oversampling_ratio",
	"sampling_frequency",
	"integration_time",
	"calibbias",
	"calibscale",
	"scale",
	"offset",
	"raw",
	"input",
}

// SplitIIOAttr turns "in_anglvel_filter_low_pass_3db_frequency" into
// (channel="anglvel", attr="filter_low_pass_3db_frequency") and
// "in_anglvel_x_calibbias" into (channel="anglvel_x", attr="calibbias").
// Keys that don't start with "in_" are treated as device-level attrs (channel="").
func SplitIIOAttr(full string) (channel, attr string) {
	if !strings.HasPrefix(full, "in_") {
		return "", full
	}
	s := strings.TrimPrefix(full, "in_")
	for _, suf := range iioAttrSuffixes {
		if strings.HasSuffix(s, "_"+suf) {
			return strings.TrimSuffix(s, "_"+suf), suf
		}
	}
	i := strings.IndexByte(s, '_')
	if i <= 0 {
		return s, ""
	}
	return s[:i], s[i+1:]
}

// JoinIIOAttr is the inverse: ("accel", "scale") -> "in_accel_scale";
// ("", "sampling_frequency") -> "sampling_frequency". Used when persisting
// a UI-driven attribute write back to the config file.
func JoinIIOAttr(channel, attr string) string {
	if channel == "" {
		return attr
	}
	return "in_" + channel + "_" + attr
}

// logAttrDiff snapshots r's current attrs, records any change versus prev to
// the store, and refreshes the registry. It returns the fresh snapshot to
// become the caller's new prev. Shared by the polled and buffered reload paths.
func logAttrDiff(r Reader, st *store.Store, reg *Registry, name string, prev []store.AttrRecord) []store.AttrRecord {
	curr := SnapshotAttrs(r)
	diff := DiffAttrs(prev, curr)
	if len(diff) > 0 && st != nil {
		devName, loc := attrDevice(name)
		if err := st.LogAttrs(devName, loc, diff); err != nil {
			log.Printf("sensors: %s log attr diff: %v", name, err)
		}
	}
	if reg != nil {
		reg.Update(r.Name(), curr)
	}
	return curr
}

// pollFailBackoffTicks is how many consecutive ticks with every channel
// failing put a polled device onto the slow period. At the cabin BMP581's
// 10 Hz that is about two seconds — long enough to ignore a blip, short
// enough to stop a dead bus from forcing a conversion on every channel.
const pollFailBackoffTicks = 20

// pollBackoffInterval is the read period after a device stops answering.
// One read per five seconds is enough to notice the chip coming back
// without rewriting the kernel log on every sample.
const pollBackoffInterval = 5 * time.Second

func runOne(ctx context.Context, r Reader, name string, holder *config.Holder, hub *live.Hub, buf *store.Buffer, st *store.Store, reg *Registry) {
	reload := holder.Subscribe()
	cfg := holder.Get()
	dev := cfg.DeviceOrDefault(r.Name(), 10)
	channels := r.Channels()
	colMap := buildColumnMap(channels, dev.Channels)

	nominal := tickInterval(dev.SampleHz)
	t := time.NewTicker(nominal)
	defer t.Stop()
	if !dev.Enabled {
		t.Stop() // start idle when disabled; reload resumes via t.Reset
	}
	prevAttrs := SnapshotAttrs(r)
	// part is the chip, not the stream id: bmp580 publishes as bmp581@hub,
	// and icm45686-accel / icm45686-gyro are one part. Same backoff for both.
	part := sensorPartName(r.Name(), name)
	var (
		failTicks int
		backedOff bool
	)

	for {
		select {
		case <-ctx.Done():
			return
		case <-reload:
			cfg = holder.Get()
			newDev := cfg.DeviceOrDefault(r.Name(), 10)
			if !newDev.Enabled {
				log.Printf("sensors: %s disabled by config reload — pausing", name)
				t.Stop() // go idle; the <-t.C guard swallows any stale tick
				dev = newDev
				continue
			}
			if deviceCaptureEqual(dev, newDev) {
				continue
			}
			if !dev.Enabled {
				log.Printf("sensors: %s enabled by config reload — resuming", name)
				// The pause branch advanced dev.SampleHz without touching
				// nominal, so recompute from the live rate — otherwise a
				// disable-with-rate-change followed by re-enable resumes at the
				// stale rate (the guard below sees newDev.SampleHz == dev.SampleHz
				// and skips). Drain any tick buffered before the pause Stop so the
				// first post-resume sample isn't emitted early. A pause is an
				// explicit resume at sample_hz; a still-dead bus backs off again.
				nominal = tickInterval(newDev.SampleHz)
				failTicks = 0
				backedOff = false
				select {
				case <-t.C:
				default:
				}
				t.Reset(nominal)
			}
			if newDev.SampleHz != dev.SampleHz && newDev.SampleHz > 0 {
				nominal = tickInterval(newDev.SampleHz)
				// Stay on the slow period across a rate edit. Recovery
				// picks up the new sample_hz; don't hammer the bus now.
				if !backedOff {
					t.Reset(nominal)
				}
				log.Printf("sensors: %s rate -> %g Hz", name, newDev.SampleHz)
			}
			if err := applyConfiguredAttrs(name, r, newDev); err != nil {
				log.Printf("sensors: %s reapply attrs: %v", name, err)
			}
			prevAttrs = logAttrDiff(r, st, reg, name, prevAttrs)
			dev = newDev
			colMap = buildColumnMap(channels, dev.Channels)
		case <-t.C:
			if !dev.Enabled {
				continue
			}
			values := make(map[string]float64, len(channels))
			failed := 0
			for _, ch := range channels {
				v, err := r.ReadFloat(ch)
				if err != nil {
					failed++
					continue
				}
				v = units.NormalizeIIO(ch, v)
				col := publishedColumn(r.Name(), ch, colMap[ch])
				values[col] = v
			}
			// Every channel is still read. Back off only when the whole
			// tick failed, so one live channel keeps the device at sample_hz.
			if len(channels) > 0 && failed == len(channels) {
				if !backedOff {
					failTicks++
					if failTicks >= pollFailBackoffTicks {
						backedOff = true
						log.Printf("sensors: %s: no response for %d reads — backing off to 1 read / 5 s", part, failTicks)
						resetTicker(t, pollBackoffInterval)
					}
				}
				// All reads failing for a few ticks: check whether the device
				// was unbound (one stat) so the hot-plug watcher can re-attach.
				// A present device that is merely failing stays on the backoff
				// path above.
				if (backedOff || failTicks >= goneCheckTicks) && deviceGone(r) {
					log.Printf("sensors: %s: device removed — releasing it", name)
					return
				}
				continue
			}
			if len(values) == 0 {
				continue
			}
			if backedOff {
				log.Printf("sensors: %s: response resumed — returning to %g Hz", part, sampleHzOrDefault(dev.SampleHz))
				resetTicker(t, nominal)
			}
			backedOff = false
			failTicks = 0
			sm := live.Sample{Device: name, Location: location.Hub, TsNs: time.Now().UnixNano(), Values: values}
			hub.Publish(sm)
			if buf != nil {
				buf.Append(sm)
			}
		}
	}
}

// goneCheckTicks is how many consecutive all-failed polled reads precede the
// device-removed check.
const goneCheckTicks = 3

func tickInterval(hz float64) time.Duration {
	return time.Duration(float64(time.Second) / sampleHzOrDefault(hz))
}

func sampleHzOrDefault(hz float64) float64 {
	if hz <= 0 {
		return 10
	}
	return hz
}

// resetTicker drops a tick already queued from the previous period so the
// next read waits a full interval. Entering backoff must not take one more
// immediate poll of a dead bus.
func resetTicker(t *time.Ticker, d time.Duration) {
	select {
	case <-t.C:
	default:
	}
	t.Reset(d)
}

// sensorPartName is the chip label for dead-bus logs. A cabin BMP58x is
// kernel "bmp580" and stream "bmp581@hub"; the part is bmp581. The
// icm45686 accel and gyro IIO devices are one part.
func sensorPartName(kernelName, streamName string) string {
	if config.IsBMP58x(kernelName) || config.IsBMP58x(streamName) {
		return "bmp581"
	}
	n := strings.TrimSpace(kernelName)
	if n == "" {
		n = streamName
	}
	if base, _ := location.Split(n); base != "" {
		n = base
	}
	if strings.HasPrefix(strings.ToLower(n), "icm45686") {
		return "icm45686"
	}
	if n == "" {
		return "device"
	}
	return n
}

// attrDevice maps a published stream id to the sensor_attrs device name
// and location. "bmp581@hub" is stored as device bmp581, location hub.
func attrDevice(stream string) (string, string) {
	name, loc := location.Split(stream)
	if name == "" {
		name = stream
	}
	if loc == "" {
		loc = location.Hub
	}
	return name, loc
}

// publishedColumn maps an IIO channel to the flight-DB / hub column.
// A cabin BMP58x uses the same static_pressure_pa / static_temp_c columns
// as the pod BMP581.
func publishedColumn(kernelName, ch, col string) string {
	if canon := units.ColumnForIIO(ch); canon != "" {
		col = canon
	}
	if config.IsBMP58x(kernelName) {
		switch col {
		case "pressure_pa":
			return "static_pressure_pa"
		case "temp_c":
			return "static_temp_c"
		}
	}
	if col == "" {
		return store.Sanitize(ch)
	}
	return col
}

// buildColumnMap maps each IIO channel name to its output column name,
// honouring user overrides from cfg and falling back to the sanitised IIO
// name.
func buildColumnMap(channels []string, overrides map[string]config.Channel) map[string]string {
	out := make(map[string]string, len(channels))
	for _, ch := range channels {
		col := store.Sanitize(ch)
		if o, ok := overrides[ch]; ok && o.Column != "" {
			col = store.Sanitize(o.Column)
		}
		out[ch] = col
	}
	return out
}
