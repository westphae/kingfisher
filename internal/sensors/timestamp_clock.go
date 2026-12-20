package sensors

import (
	"log"
	"strings"
	"time"

	"github.com/westphae/go-iio"
	"golang.org/x/sys/unix"
)

// clockStepAlignMin is how far the wall clock may jump relative to a
// driver's sample timeline before the jump is treated as a CLOCK_REALTIME
// step rather than FIFO delay or scheduling jitter.
const clockStepAlignMin = int64(time.Second)

// clockPair samples CLOCK_REALTIME and CLOCK_MONOTONIC back to back.
func clockPair() (wallNs, monoNs int64) {
	var tw, tm unix.Timespec
	_ = unix.ClockGettime(unix.CLOCK_REALTIME, &tw)
	_ = unix.ClockGettime(unix.CLOCK_MONOTONIC, &tm)
	return tw.Nano(), tm.Nano()
}

func monotonicNs() int64 {
	var tm unix.Timespec
	_ = unix.ClockGettime(unix.CLOCK_MONOTONIC, &tm)
	return tm.Nano()
}

// mapMonoNsToWall places a CLOCK_MONOTONIC (or boottime) IIO timestamp onto
// the current CLOCK_REALTIME axis. Spacing stays the driver's monotonic
// spacing; a wall-clock step changes only the offset.
func mapMonoNsToWall(monoTs, wallNow, monoNow int64) int64 {
	return monoTs + (wallNow - monoNow)
}

func isMonotonicClock(clock string) bool {
	switch clock {
	case "monotonic", "monotonic_raw", "boottime",
		"monotonic_coarse":
		return true
	default:
		return false
	}
}

// preferMonotonicTimestampClock asks a buffered IIO device to stamp
// buffers on CLOCK_MONOTONIC. CLOCK_MONOTONIC never steps, so a chrony
// CLOCK_REALTIME step cannot desynchronize cabin sensors. ICM-45686
// hwfifo is the known failure (inv_sensors_timestamp refuses to jump);
// BMP581 and other hrtimer devices expose the same attribute, and one
// clock keeps every buffered stream on the same mapping. The attribute
// is writable only while the buffer is disabled.
func (r *iioReader) preferMonotonicTimestampClock() {
	r.mu.Lock()
	defer r.mu.Unlock()
	_ = r.d.SetAttr("buffer/enable", "0")
	cur, err := r.d.Attr("current_timestamp_clock")
	cur = strings.TrimSpace(cur)
	if err == nil && cur == "monotonic" {
		return
	}
	if err := r.d.SetAttr("current_timestamp_clock", "monotonic"); err != nil {
		log.Printf("sensors: %s: current_timestamp_clock=monotonic: %v — keeping %q",
			r.Name(), err, cur)
	}
}

// clockStepAlign shifts realtime driver timestamps that stayed on a
// pre-step CLOCK_REALTIME epoch. inv_sensors_timestamp_pop only adds the
// sample period, and a buffer restart does not move the anchor backward,
// so a chrony step leaves ICM timestamps hours off the wall clock while
// samples keep arriving. The correction is the observed step; sample
// spacing is unchanged, and a timestamp is never replaced with time.Now().
type clockStepAlign struct {
	corrNs     int64
	lastKernel int64
	lastWall   int64
	have       bool
}

func (a *clockStepAlign) reset() {
	*a = clockStepAlign{}
}

func (a *clockStepAlign) apply(kernelNs, wallNs int64) int64 {
	if kernelNs == 0 {
		return kernelNs
	}
	if a.have {
		dKernel := kernelNs - a.lastKernel
		dWall := wallNs - a.lastWall
		if abs64(dWall-dKernel) >= clockStepAlignMin {
			a.corrNs += dWall - dKernel
		}
	} else if lag := wallNs - kernelNs; abs64(lag) >= clockStepAlignMin {
		// Capture started (or resumed) with the driver already on a
		// different epoch than the wall clock.
		a.corrNs = lag
	}
	a.lastKernel = kernelNs
	a.lastWall = wallNs
	a.have = true
	return kernelNs + a.corrNs
}

func abs64(v int64) int64 {
	if v < 0 {
		return -v
	}
	return v
}

// publishedTimestampNs is the ts_ns stored for one IIO buffer frame.
// Monotonic driver timestamps are mapped onto the current wall clock.
// If current_timestamp_clock could not be set to monotonic, a realtime
// timeline that failed to follow a CLOCK_REALTIME step is shifted by
// the observed step. The stored value is never replaced with time.Now().
func publishedTimestampNs(rec iio.Record, clock string, align *clockStepAlign) int64 {
	clock = strings.TrimSpace(clock)
	ts := sampleTimeNs(rec, clock)
	if isMonotonicClock(clock) {
		wall, mono := clockPair()
		return mapMonoNsToWall(ts, wall, mono)
	}
	if clock == "realtime" && align != nil {
		wall, _ := clockPair()
		return align.apply(ts, wall)
	}
	return ts
}
