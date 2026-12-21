package sensors

import (
	"context"
	"log"
	"math"
	"strconv"
	"strings"
	"time"

	"github.com/westphae/go-iio"
	"github.com/westphae/kingfisher/internal/config"
	"github.com/westphae/kingfisher/internal/live"
	"github.com/westphae/kingfisher/internal/location"
	"github.com/westphae/kingfisher/internal/store"
	"github.com/westphae/kingfisher/internal/units"
)

const (
	defaultBufferLength = 32
	maxBufferLength     = 128
	minBufferLength     = 8
)

func (r *iioReader) bufferChannels() []string {
	r.mu.Lock()
	defer r.mu.Unlock()
	var data []string
	var haveTS bool
	for _, c := range r.d.Channels() {
		name := c.Name()
		if name == "timestamp" {
			if _, ok := c.Scan(); ok {
				haveTS = true
			}
			continue
		}
		if _, ok := c.Scan(); ok {
			data = append(data, name)
		}
	}
	if haveTS {
		data = append(data, "timestamp")
	}
	return data
}

func bufferLengthForHz(hz float64) int {
	if hz <= 0 {
		hz = 10
	}
	// Ring depth ~2× one second of samples at the trigger rate.
	n := int(math.Ceil(hz * 2))
	return min(max(n, minBufferLength), maxBufferLength)
}

func triggerName(uiName string) string {
	s := strings.Map(func(r rune) rune {
		switch {
		case r >= 'a' && r <= 'z', r >= 'A' && r <= 'Z', r >= '0' && r <= '9':
			return r
		default:
			return '-'
		}
	}, uiName)
	if s == "" {
		s = "device"
	}
	return "kingfisher-" + s
}

func (r *iioReader) openIIOBuffer(chans []string, blen int, trigger string) (*iio.Buffer, error) {
	r.preferMonotonicTimestampClock()
	r.mu.Lock()
	defer r.mu.Unlock()
	buf, err := r.d.Buffer(iio.BufferOptions{
		Channels:  chans,
		Length:    blen,
		Watermark: 1,
		Trigger:   trigger,
	})
	if err != nil {
		return nil, err
	}
	en, rerr := r.d.Attr("buffer/enable")
	if err := verifyBufferEnabled(en, rerr); err != nil {
		_ = buf.Close()
		return nil, err
	}
	// Best-effort FIFO flush; not all drivers expose these attrs.
	_ = r.d.SetAttr("buffer/hwfifo_flush", "1")
	_ = r.d.SetAttr("hwfifo_flush", "1")
	return buf, nil
}

func (r *iioReader) bufferBytesAvailable() (int, error) {
	return r.bufferFramesAvailable()
}

// bufferFramesAvailable returns IIO buffer/data_available. That sysfs
// attribute is a count of complete sample frames, not a byte count.
func (r *iioReader) bufferFramesAvailable() (int, error) {
	r.mu.Lock()
	defer r.mu.Unlock()
	s, err := r.d.Attr("buffer/data_available")
	if err != nil {
		return 0, err
	}
	n, err := strconv.Atoi(strings.TrimSpace(s))
	if err != nil {
		return 0, err
	}
	return n, nil
}

// bufferHasFrames reports whether data_available has at least need complete
// frames ready to read. need is a frame count, never FrameBytes.
func bufferHasFrames(avail int, err error, need int) bool {
	if need < 1 {
		need = 1
	}
	return err == nil && avail >= need
}

// bufferReadTimeout is how long we wait for the kernel to produce at least one
// frame before treating the capture path as stalled.
func bufferReadTimeout(hz int) time.Duration {
	if hz <= 0 {
		hz = 10
	}
	d := time.Duration(float64(time.Second) * 3 / float64(hz))
	if d < 750*time.Millisecond {
		return 750 * time.Millisecond
	}
	if d > 5*time.Second {
		return 5 * time.Second
	}
	return d
}

func recordToValues(rec iio.Record, colMap map[string]string, kernelName string) map[string]float64 {
	values := make(map[string]float64, len(rec.Values))
	for ch, v := range rec.Values {
		if ch == "timestamp_ns" {
			continue
		}
		v = units.NormalizeIIO(ch, v)
		col := colMap[ch]
		if col == "" {
			col = store.Sanitize(ch)
		}
		col = publishedColumn(kernelName, ch, col)
		values[col] = v
	}
	return values
}

// runBuffered captures via IIO buffer + hrtimer at dev.SampleHz. Falls back to
// polled runOne if setup fails (missing configfs, permissions, etc.).
func runBuffered(ctx context.Context, r *iioReader, name string, holder *config.Holder, hub *live.Hub, buf *store.Buffer, st *store.Store, reg *Registry) {
	chans := r.bufferChannels()
	if len(chans) == 0 {
		log.Printf("sensors: %s: no scan_elements — using polled reads", name)
		runOne(ctx, r, name, holder, hub, buf, st, reg)
		return
	}

	dev := holder.Get().DeviceOrDefault(r.Name(), 10)
	if !useBufferedCapture(r, dev, len(chans)) {
		runOne(ctx, r, name, holder, hub, buf, st, reg)
		return
	}

	paused := !dev.Enabled

	publishHz := clampBufferedHz(r, dev.SampleHz)
	if publishHz != dev.SampleHz {
		log.Printf("sensors: %s: sample_hz %.0f exceeds max %.1f for oversampling — using %.1f Hz",
			name, dev.SampleHz, publishHz, publishHz)
	}
	chipHz := configuredChipHz(dev, publishHz)
	avgN := boxcarRatio(chipHz, publishHz)
	hz := int(math.Round(chipHz))
	if hz <= 0 {
		hz = 10
	}
	tname := triggerName(name)
	hasTriggerSysfs := r.hasPath("trigger/current_trigger")
	hwFIFO := !hasTriggerSysfs && usesHWFIFOBuffer(r.Name())
	var (
		trig        *iio.HRTrigger
		triggerName string
		err         error
	)
	if !paused {
		if hasTriggerSysfs {
			if chipTrig := discoverIIOTrigger(r.Name()); chipTrig != "" {
				triggerName = chipTrig
				log.Printf("sensors: %s: binding chip trigger %q", name, chipTrig)
			} else {
				trig, err = iio.EnsureHRTimer(tname, int(math.Round(publishHz)))
				if err != nil {
					log.Printf("sensors: %s: buffer trigger: %v — using polled reads", name, err)
					runOne(ctx, r, name, holder, hub, buf, st, reg)
					return
				}
				triggerName = trig.Name()
				defer releaseHRTimer(trig)
			}
		} else if hwFIFO {
			if err := syncDeviceSamplingHz(r, chipHz); err != nil {
				log.Printf("sensors: %s: sampling_frequency: %v", name, err)
			}
			if avgN > 1 {
				log.Printf("sensors: %s: hwfifo buffer (INT1); chip %.0f Hz → publish %.0f Hz (boxcar %d)",
					name, chipHz, publishHz, avgN)
			} else {
				log.Printf("sensors: %s: hwfifo buffer (INT1); no trigger/current_trigger", name)
			}
		} else {
			log.Printf("sensors: %s: no trigger/current_trigger; trying device-native buffer", name)
		}
	} else {
		log.Printf("sensors: %s: disabled — paused until enabled in config", name)
	}

	blen := bufferLengthForHz(chipHz)
	prevAttrs := SnapshotAttrs(r)
	var iobuf *iio.Buffer
	if !paused {
		iobuf, err = r.openIIOBuffer(chans, blen, triggerName)
		if err != nil {
			log.Printf("sensors: %s: open buffer: %v — using polled reads", name, err)
			runOne(ctx, r, name, holder, hub, buf, st, reg)
			return
		}
	}
	// Close whatever buffer iobuf points to AT RETURN TIME, not the one
	// captured now: restartCapture reassigns iobuf to a freshly opened
	// buffer, and a bare `defer iobuf.Close()` would close the original
	// (already-closed) one and leak the live reopened buffer — leaving
	// buffer/enable=1 and the trigger bound in sysfs on shutdown. The nil
	// guard covers a failed-reopen exit.
	defer func() {
		if iobuf != nil {
			_ = iobuf.Close()
		}
	}()

	var clock string
	triggerLabel := triggerName
	if iobuf != nil {
		clock = iobuf.TimestampClock()
		switch {
		case triggerLabel != "":
		case hwFIFO:
			triggerLabel = "hwfifo-int1"
		default:
			triggerLabel = "device-native"
		}
		log.Printf("sensors: %s: IIO buffer %d frames @ %d Hz (trigger %s, clock %q, channels %v)",
			name, blen, hz, triggerLabel, clock, chans)
		if n := drainIIOBuffer(ctx, iobuf, drainMaxFrames); n > 0 {
			log.Printf("sensors: %s: drained %d stale buffer frames", name, n)
		}
	}

	reload := holder.Subscribe()
	colMap := buildColumnMap(filterDataChannels(chans), dev.Channels)
	// openIIOBuffer may have switched current_timestamp_clock to monotonic
	// after launch snapshotted attrs. Record that so sensor_attrs matches
	// the clock the buffer is actually using.
	prevAttrs = logAttrDiff(r, st, reg, name, prevAttrs)
	// One frame per Read syscall — the kernel may block until the full
	// request size is available; large batches stall on slow sensors (BMP280).
	readBatch := 1
	recs := make([]iio.Record, readBatch)

	var (
		recov      bufferRecovery
		boxSum     map[string]float64
		boxCount   int
		boxStartNs int64
		stepAlign  clockStepAlign
	)

	resetBoxcar := func() {
		boxSum = nil
		boxCount = 0
		boxStartNs = 0
	}

	logRecovery := func(stateChange bool, format string, args ...any) {
		now := time.Now()
		if !shouldLogRecovery(recov.lastLog, now, stateChange, recoveryLogInterval) {
			return
		}
		recov.lastLog = now
		log.Printf(format, args...)
	}

	restartCapture := func(newDev config.Device) bool {
		if !newDev.Enabled {
			return false
		}
		if iobuf != nil {
			_ = iobuf.Close()
			iobuf = nil
		}
		if err := applyConfiguredAttrs(name, r, newDev); err != nil {
			log.Printf("sensors: %s reapply attrs: %v", name, err)
		}
		publishHz = clampBufferedHz(r, newDev.SampleHz)
		chipHz = configuredChipHz(newDev, publishHz)
		avgN = boxcarRatio(chipHz, publishHz)
		resetBoxcar()
		if hwFIFO {
			if err := syncDeviceSamplingHz(r, chipHz); err != nil {
				log.Printf("sensors: %s: sampling_frequency: %v", name, err)
			}
		}
		if publishHz != newDev.SampleHz {
			log.Printf("sensors: %s: sample_hz %.0f exceeds max %.1f for oversampling — using %.1f Hz",
				name, newDev.SampleHz, publishHz, publishHz)
		}
		newHz := int(math.Round(chipHz))
		if newHz <= 0 {
			newHz = 10
		}
		if trig != nil {
			trigHz := int(math.Round(publishHz))
			if trigHz <= 0 {
				trigHz = 10
			}
			if err := trig.SetFrequency(trigHz); err != nil {
				log.Printf("sensors: %s: set trigger %d Hz: %v", name, trigHz, err)
			}
		}
		hz = newHz
		blen = bufferLengthForHz(chipHz)
		var err error
		iobuf, err = r.openIIOBuffer(chans, blen, triggerName)
		if err != nil {
			logRecovery(false, "sensors: %s: reopen buffer @ %d Hz: %v", name, hz, err)
			return false
		}
		clock = iobuf.TimestampClock()
		stepAlign.reset()
		readBatch = 1
		recs = make([]iio.Record, readBatch)
		if n := drainIIOBuffer(ctx, iobuf, drainMaxFrames); n > 0 {
			logRecovery(false, "sensors: %s: drained %d stale buffer frames", name, n)
		}
		logRecovery(recov.failures == 0, "sensors: %s: IIO buffer restarted %d frames @ %d Hz", name, blen, hz)
		return true
	}

	var applyReload func()

	// handleStall advances the stall counter on a buffer read error and
	// restarts capture after a short run of failures. A failed re-enable
	// leaves iobuf nil so the loop retries with backoff; it never abandons
	// the buffered path or blocks other sensors. Returns true when the
	// parent context is done or the IIO device has been removed.
	handleStall := func(err error) (stop bool) {
		if ctx.Err() != nil {
			return true
		}
		if r.gone() {
			// Unbound, not stalled: nothing to re-enable. End the reader so
			// the hot-plug watcher can open the device again when it returns.
			log.Printf("sensors: %s: device removed (%v) — releasing it", name, err)
			return true
		}
		if !recov.noteStall() {
			if recov.stalls == 1 {
				log.Printf("sensors: %s: buffer read: %v", name, err)
			}
			return false
		}
		alreadyBackedOff := recov.awaitRead
		if recov.awaitRead {
			backoff := recov.noteRestartFail()
			logRecovery(true, "sensors: %s: buffer still stalled after re-enable — retrying in %s", name, backoff)
			select {
			case <-ctx.Done():
				return true
			case <-reload:
				applyReload()
				return false
			case <-time.After(backoff):
			}
		} else {
			logRecovery(!recov.recovering, "sensors: %s: buffer stalled (%v) — restarting capture", name, err)
		}
		if restartCapture(dev) {
			recov.noteRestartOK()
			return false
		}
		if alreadyBackedOff {
			return false
		}
		backoff := recov.noteRestartFail()
		logRecovery(true, "sensors: %s: buffer restart failed — retrying in %s", name, backoff)
		return false
	}

	// applyReload reacts to a config change: pause (close the buffer) when the
	// device is disabled, otherwise (re)start capture and refresh attrs. It is
	// shared by the paused and running states so both react identically.
	applyReload = func() {
		cfg := holder.Get()
		newDev := cfg.DeviceOrDefault(r.Name(), 10)
		if !newDev.Enabled {
			if dev.Enabled {
				log.Printf("sensors: %s disabled by config reload — pausing", name)
			}
			if iobuf != nil {
				_ = iobuf.Close()
				iobuf = nil
			}
			dev = newDev
			return
		}
		if deviceCaptureEqual(dev, newDev) {
			// Display-only / unrelated config saves still notify Subscribers.
			return
		}
		if !dev.Enabled {
			log.Printf("sensors: %s enabled by config reload — resuming buffered capture", name)
		}
		if !useBufferedCapture(r, newDev, len(chans)) {
			log.Printf("sensors: %s: use_buffer off — restart kingfisher to switch to polled mode", name)
		}
		if !restartCapture(newDev) {
			// Keep the new config so we don't stay "paused" if this was a
			// disable→enable transition, and retry enable in the main loop.
			dev = newDev
			colMap = buildColumnMap(filterDataChannels(chans), dev.Channels)
			_ = recov.noteRestartFail()
			return
		}
		recov.noteRestartOK()
		// restartCapture already refreshed `clock` on its successful reopen.
		prevAttrs = logAttrDiff(r, st, reg, name, prevAttrs)
		dev = newDev
		colMap = buildColumnMap(filterDataChannels(chans), dev.Channels)
	}

	for {
		if !dev.Enabled {
			select {
			case <-ctx.Done():
				return
			case <-reload:
				applyReload()
			}
			continue
		}
		if iobuf == nil {
			select {
			case <-ctx.Done():
				return
			case <-reload:
				applyReload()
				continue
			case <-time.After(recov.backoff()):
			}
			if !dev.Enabled || ctx.Err() != nil {
				continue
			}
			if r.gone() {
				log.Printf("sensors: %s: device removed — releasing it", name)
				return
			}
			logRecovery(false, "sensors: %s: retrying buffer enable", name)
			if restartCapture(dev) {
				recov.noteRestartOK()
				continue
			}
			backoff := recov.noteRestartFail()
			logRecovery(recov.failures == 1, "sensors: %s: buffer restart failed — retrying in %s", name, backoff)
			continue
		}
		select {
		case <-ctx.Done():
			return
		case <-reload:
			applyReload()
			if iobuf == nil {
				continue
			}
		default:
		}

		readTimeout := bufferReadTimeout(hz)
		// hwfifo drivers (inv_icm45600) push frames on read(); data_available
		// may stay zero until then — do not treat that as a stall.
		needFrames := readBatch
		if needFrames < 1 {
			needFrames = 1
		}
		if !hwFIFO {
			waitDeadline := time.Now().Add(readTimeout)
			for time.Now().Before(waitDeadline) {
				if ctx.Err() != nil {
					return
				}
				avail, aerr := r.bufferFramesAvailable()
				if bufferHasFrames(avail, aerr, needFrames) {
					break
				}
				time.Sleep(5 * time.Millisecond)
			}
			if avail, aerr := r.bufferFramesAvailable(); !bufferHasFrames(avail, aerr, needFrames) {
				if handleStall(context.DeadlineExceeded) {
					return
				}
				continue
			}
		}

		readCtx, cancel := context.WithTimeout(ctx, readTimeout)
		n, err := iobuf.Read(readCtx, recs)
		cancel()
		if err != nil {
			if handleStall(err) {
				return
			}
			continue
		}
		if recov.noteReadOK() {
			log.Printf("sensors: %s: buffered capture restored", name)
		}
		for i := 0; i < n; i++ {
			values := recordToValues(recs[i], colMap, r.Name())
			if len(values) == 0 {
				continue
			}
			ts := publishedTimestampNs(recs[i], clock, &stepAlign)
			if avgN <= 1 {
				sm := live.Sample{Device: name, Location: location.Hub, TsNs: ts, Values: values}
				hub.Publish(sm)
				if buf != nil {
					buf.Append(sm)
				}
				continue
			}
			if boxSum == nil {
				boxSum = make(map[string]float64, len(values))
				boxStartNs = ts
			}
			for k, v := range values {
				boxSum[k] += v
			}
			boxCount++
			if boxCount < avgN {
				continue
			}
			avg := make(map[string]float64, len(boxSum))
			inv := 1.0 / float64(boxCount)
			for k, v := range boxSum {
				avg[k] = v * inv
			}
			// The average represents the middle of the window, not the
			// last frame. Stamping the end biases fusion by half the
			// boxcar (about 18 ms at 200 Hz chip / 25 Hz stored).
			sm := live.Sample{Device: name, Location: location.Hub, TsNs: boxcarMidNs(boxStartNs, ts), Values: avg}
			hub.Publish(sm)
			if buf != nil {
				buf.Append(sm)
			}
			resetBoxcar()
		}
	}
}

func filterDataChannels(chans []string) []string {
	out := make([]string, 0, len(chans))
	for _, ch := range chans {
		if ch != "timestamp" {
			out = append(out, ch)
		}
	}
	return out
}

// boxcarMidNs is the midpoint of the first and last kernel timestamps in
// one averaged window. A backwards pair (clock step) is ordered first so
// the result stays inside the window.
func boxcarMidNs(start, end int64) int64 {
	if end < start {
		start, end = end, start
	}
	return start + (end-start)/2
}

// sampleTimeNs returns the kernel buffer timestamp. Realtime clocks use
// Record.Time. Monotonic and boottime clocks expose the raw counter as
// timestamp_ns; publishedTimestampNs maps those onto CLOCK_REALTIME. If
// the driver exposes only a raw timestamp counter, or no timestamp at
// all, we fall back to that value or finally to time.Now().
func sampleTimeNs(rec iio.Record, clock string) int64 {
	if clock == "realtime" && !rec.Time.IsZero() {
		return rec.Time.UnixNano()
	}
	if v, ok := rec.Values["timestamp_ns"]; ok {
		return int64(v)
	}
	return time.Now().UnixNano()
}
