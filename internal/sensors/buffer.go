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
	r.mu.Lock()
	defer r.mu.Unlock()
	return r.d.Buffer(iio.BufferOptions{
		Channels:  chans,
		Length:    blen,
		Watermark: 1,
		Trigger:   trigger,
	})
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
	// captured now: restartCapture / cooldownAndRetryBuffered reassign
	// iobuf to a freshly opened buffer, and a bare `defer iobuf.Close()`
	// would close the original (already-closed) one and leak the live
	// reopened buffer — leaving buffer/enable=1 and the trigger bound in
	// sysfs on shutdown. The nil guard covers a failed-reopen exit.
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
	}

	reload := holder.Subscribe()
	colMap := buildColumnMap(filterDataChannels(chans), dev.Channels)
	prevAttrs := SnapshotAttrs(r)
	// One frame per Read syscall — the kernel may block until the full
	// request size is available; large batches stall on slow sensors (BMP280).
	readBatch := 1
	recs := make([]iio.Record, readBatch)

	var (
		consecutiveStalls  int
		stallRestartCycles int
		fallbackToPolled   bool
		boxSum             map[string]float64
		boxCount           int
		boxStartNs         int64
	)
	const maxStallRestartCycles = 8

	resetBoxcar := func() {
		boxSum = nil
		boxCount = 0
		boxStartNs = 0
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
			log.Printf("sensors: %s: reopen buffer @ %d Hz: %v", name, hz, err)
			return false
		}
		clock = iobuf.TimestampClock()
		readBatch = 1
		recs = make([]iio.Record, readBatch)
		consecutiveStalls = 0
		log.Printf("sensors: %s: IIO buffer restarted %d frames @ %d Hz", name, blen, hz)
		return true
	}

	// handleStall advances the consecutive-stall counter on a buffer read error
	// and reports whether the read loop should stop (fall back to polled or the
	// context ended). A successful mid-stall restart returns false so the loop
	// keeps reading.
	handleStall := func(err error) (stop bool) {
		if ctx.Err() != nil {
			return true
		}
		consecutiveStalls++
		if consecutiveStalls >= 3 {
			log.Printf("sensors: %s: buffer stalled (%v) — restarting capture", name, err)
			consecutiveStalls = 0
			if restartCapture(dev) {
				stallRestartCycles++
				if stallRestartCycles >= maxStallRestartCycles {
					log.Printf("sensors: %s: buffer restarts exhausted — using polled reads", name)
					fallbackToPolled = true
					return true
				}
				return false
			}
			log.Printf("sensors: %s: buffer restart failed — using polled reads", name)
			fallbackToPolled = true
			return true
		}
		if consecutiveStalls == 1 {
			log.Printf("sensors: %s: buffer read: %v", name, err)
		}
		return false
	}

	// applyReload reacts to a config change: pause (close the buffer) when the
	// device is disabled, otherwise (re)start capture and refresh attrs. It is
	// shared by the paused and running states so both react identically.
	applyReload := func() {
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
			return
		}
		// restartCapture already refreshed `clock` on its successful reopen.
		prevAttrs = logAttrDiff(r, st, reg, name, prevAttrs)
		dev = newDev
		colMap = buildColumnMap(filterDataChannels(chans), dev.Channels)
	}

	for {
		if !dev.Enabled || iobuf == nil {
			select {
			case <-ctx.Done():
				return
			case <-reload:
				applyReload()
			}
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
				stop := handleStall(context.DeadlineExceeded)
				if stop {
					if fallbackToPolled {
						if !cooldownAndRetryBuffered(ctx, r, name, holder, hub, buf, st, reg, &iobuf, restartCapture, dev) {
							return
						}
						stallRestartCycles = 0
						fallbackToPolled = false
						continue
					}
					return
				}
				// retry vs non-retry both fall back to re-reading the buffer.
				continue
			}
		}

		readCtx, cancel := context.WithTimeout(ctx, readTimeout)
		n, err := iobuf.Read(readCtx, recs)
		cancel()
		if err != nil {
			stop := handleStall(err)
			if stop {
				if fallbackToPolled {
					if !cooldownAndRetryBuffered(ctx, r, name, holder, hub, buf, st, reg, &iobuf, restartCapture, dev) {
						return
					}
					stallRestartCycles = 0
					fallbackToPolled = false
					continue
				}
				return
			}
			// retry vs non-retry both fall back to re-reading the buffer.
			continue
		}
		consecutiveStalls = 0
		stallRestartCycles = 0
		for i := 0; i < n; i++ {
			values := recordToValues(recs[i], colMap, r.Name())
			if len(values) == 0 {
				continue
			}
			ts := sampleTimeNs(recs[i], clock)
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

// cooldownAndRetryBuffered handles the post-exhaustion recovery loop. We
// close the current buffer, run polled mode for a bounded burst, then try
// to reopen the buffer; on success the caller resumes buffered capture,
// on failure the cooldown doubles up to maxCooldown. Returns true
// when buffered capture is back, false on ctx cancellation.
func cooldownAndRetryBuffered(
	ctx context.Context,
	r *iioReader, name string,
	holder *config.Holder, hub *live.Hub, buf *store.Buffer, st *store.Store, reg *Registry,
	iobuf **iio.Buffer,
	restartCapture func(config.Device) bool,
	dev config.Device,
) bool {
	if *iobuf != nil {
		_ = (*iobuf).Close()
		*iobuf = nil
	}
	cooldown := 30 * time.Second
	const maxCooldown = 5 * time.Minute
	for ctx.Err() == nil {
		log.Printf("sensors: %s: falling back to polled reads for %s before retrying buffered", name, cooldown)
		pctx, pcancel := context.WithTimeout(ctx, cooldown)
		runOne(pctx, r, name, holder, hub, buf, st, reg)
		pcancel()
		if ctx.Err() != nil {
			return false
		}
		// Live config may have changed during the polled burst — pick up
		// the current device snapshot so the reopen uses fresh attrs.
		curDev := holder.Get().DeviceOrDefault(r.Name(), 10)
		if !curDev.Enabled {
			return false
		}
		log.Printf("sensors: %s: retrying buffered capture", name)
		if restartCapture(curDev) {
			log.Printf("sensors: %s: buffered capture restored", name)
			return true
		}
		cooldown *= 2
		if cooldown > maxCooldown {
			cooldown = maxCooldown
		}
	}
	return false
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

// sampleTimeNs preserves kernel capture time when the driver timestamps the
// buffer on CLOCK_REALTIME. That is the preferred path once the Pi wall clock
// is GNSS-disciplined. If the driver exposes only a raw timestamp counter, or
// no timestamp at all, we fall back to that value or finally to time.Now().
func sampleTimeNs(rec iio.Record, clock string) int64 {
	if clock == "realtime" && !rec.Time.IsZero() {
		return rec.Time.UnixNano()
	}
	if v, ok := rec.Values["timestamp_ns"]; ok {
		return int64(v)
	}
	return time.Now().UnixNano()
}
