package sensors

import (
	"testing"
	"time"

	"github.com/westphae/go-iio"
)

func TestMapMonoNsToWallFollowsClockStep(t *testing.T) {
	const (
		monoSample = int64(24 * time.Second)
		monoNow    = int64(24*time.Second + 2*time.Millisecond)
		wallBefore = int64(1_000_000_000_000) // arbitrary epoch
	)
	got := mapMonoNsToWall(monoSample, wallBefore+monoNow, monoNow)
	want := wallBefore + monoSample
	if got != want {
		t.Fatalf("pre-step map %d want %d", got, want)
	}

	// Chrony steps CLOCK_REALTIME forward by +21287.158 s. Monotonic
	// sample time is unchanged; the mapped wall time must jump with it.
	step := int64(21287.158 * float64(time.Second))
	got = mapMonoNsToWall(monoSample+int64(40*time.Millisecond), wallBefore+monoNow+step+int64(40*time.Millisecond), monoNow+int64(40*time.Millisecond))
	want = wallBefore + step + monoSample + int64(40*time.Millisecond)
	if got != want {
		t.Fatalf("forward step map %d want %d", got, want)
	}

	back := int64(-90 * time.Second)
	got = mapMonoNsToWall(monoSample, wallBefore+monoNow+back, monoNow)
	want = wallBefore + back + monoSample
	if got != want {
		t.Fatalf("backward step map %d want %d", got, want)
	}
}

func TestClockStepAlignPassesHealthyRealtime(t *testing.T) {
	var a clockStepAlign
	wall := time.Date(2026, 12, 20, 14, 48, 44, 0, time.UTC).UnixNano()
	period := int64(40 * time.Millisecond)
	for i := 0; i < 10; i++ {
		kernel := wall - int64(3*time.Millisecond)
		got := a.apply(kernel, wall)
		if got != kernel {
			t.Fatalf("sample %d: got %d want kernel %d", i, got, kernel)
		}
		wall += period
	}
}

func TestClockStepAlignForwardStepKeepsSpacing(t *testing.T) {
	var a clockStepAlign
	wall := time.Date(2026, 12, 20, 14, 48, 44, 0, time.UTC).UnixNano()
	period := int64(40 * time.Millisecond)
	fifo := int64(3 * time.Millisecond)
	kernel := wall - fifo
	if got := a.apply(kernel, wall); got != kernel {
		t.Fatalf("first %d want %d", got, kernel)
	}

	step := int64(21287.158 * float64(time.Second))
	wall += period + step
	kernel += period
	got := a.apply(kernel, wall)
	want := kernel + step
	if got != want {
		t.Fatalf("after forward step got %d want %d (kernel+step)", got, want)
	}
	// Spacing after the correction stays one publish period, not the step.
	prev := got
	wall += period
	kernel += period
	got = a.apply(kernel, wall)
	if got-prev != period {
		t.Fatalf("spacing %d want %d", got-prev, period)
	}
	if got != kernel+step {
		t.Fatalf("still shifted: got %d want %d", got, kernel+step)
	}
}

func TestClockStepAlignBackwardStep(t *testing.T) {
	var a clockStepAlign
	wall := time.Date(2026, 12, 20, 20, 43, 30, 0, time.UTC).UnixNano()
	period := int64(40 * time.Millisecond)
	kernel := wall - int64(2*time.Millisecond)
	_ = a.apply(kernel, wall)

	step := int64(-120 * time.Second)
	wall += period + step
	kernel += period
	got := a.apply(kernel, wall)
	if got != kernel+step {
		t.Fatalf("backward step got %d want %d", got, kernel+step)
	}
}

func TestClockStepAlignReconnectAfterStep(t *testing.T) {
	// Buffer reopen / hot-plug: aligner is reset. Driver timestamps still
	// sit on the pre-step epoch (reset does not clear the inv anchor).
	var a clockStepAlign
	wall := time.Date(2026, 12, 20, 20, 43, 54, 0, time.UTC).UnixNano()
	kernel := wall - int64(21287*time.Second)
	got := a.apply(kernel, wall)
	if abs64(got-wall) > int64(time.Millisecond) {
		t.Fatalf("reconnect map %d want near wall %d", got, wall)
	}
	period := int64(40 * time.Millisecond)
	got2 := a.apply(kernel+period, wall+period)
	if got2-got != period {
		t.Fatalf("reconnect spacing %d want %d", got2-got, period)
	}
}

func TestClockStepAlignIgnoresSubSecondJitter(t *testing.T) {
	var a clockStepAlign
	wall := time.Date(2026, 12, 20, 14, 48, 44, 0, time.UTC).UnixNano()
	kernel := wall - int64(5*time.Millisecond)
	_ = a.apply(kernel, wall)
	// 200 ms read stall: both clocks advance together.
	wall += int64(200 * time.Millisecond)
	kernel += int64(200 * time.Millisecond)
	got := a.apply(kernel, wall)
	if got != kernel {
		t.Fatalf("stall should not shift: got %d kernel %d", got, kernel)
	}
}

func TestClockStepAlignDoesNotClampLeadUnderOneSecond(t *testing.T) {
	var a clockStepAlign
	wall := time.Date(2026, 12, 20, 14, 48, 44, 0, time.UTC).UnixNano()
	kernel := wall + int64(50*time.Millisecond) // modest lead, not a clock step
	got := a.apply(kernel, wall)
	if got != kernel {
		t.Fatalf("lead clamped: got %d want kernel %d", got, kernel)
	}
}

func TestSampleTimeNsRealtimeAndMonotonic(t *testing.T) {
	realtime := iio.Record{Time: time.Unix(0, 123456789)}
	if got := sampleTimeNs(realtime, "realtime"); got != 123456789 {
		t.Fatalf("realtime %d", got)
	}
	mono := iio.Record{
		Time:   time.Now(),
		Values: map[string]float64{"timestamp_ns": 42_000_000_000},
	}
	if got := sampleTimeNs(mono, "monotonic"); got != 42_000_000_000 {
		t.Fatalf("monotonic raw %d", got)
	}
}

func TestIsMonotonicClock(t *testing.T) {
	if !isMonotonicClock("monotonic") || !isMonotonicClock("boottime") {
		t.Fatal("expected monotonic clocks")
	}
	if isMonotonicClock("realtime") || isMonotonicClock("") {
		t.Fatal("realtime is not monotonic")
	}
}

func TestPublishedTimestampNsMapsMonotonicForAnyBufferedDevice(t *testing.T) {
	monoTs := int64(42 * time.Second)
	rec := iio.Record{
		Time:   time.Now(),
		Values: map[string]float64{"timestamp_ns": float64(monoTs)},
	}
	got := publishedTimestampNs(rec, "monotonic", nil)
	wall, mono := clockPair()
	want := mapMonoNsToWall(monoTs, wall, mono)
	if abs64(got-want) > int64(5*time.Millisecond) {
		t.Fatalf("mapped %d want ~%d", got, want)
	}
	// BMP581 and ICM share this path: a realtime fallback still uses the
	// driver timestamp when no step aligner is supplied.
	realtime := iio.Record{Time: time.Unix(0, 99)}
	if got := publishedTimestampNs(realtime, "realtime", nil); got != 99 {
		t.Fatalf("realtime passthrough %d", got)
	}
}

func TestPublishedTimestampNsRealtimeFallbackAlignsStep(t *testing.T) {
	var a clockStepAlign
	wall := time.Date(2026, 12, 20, 14, 48, 44, 0, time.UTC).UnixNano()
	kernel := wall - int64(3*time.Millisecond)
	rec := iio.Record{Time: time.Unix(0, kernel)}
	if got := a.apply(sampleTimeNs(rec, "realtime"), wall); got != kernel {
		t.Fatalf("healthy %d", got)
	}
	step := int64(21287 * time.Second)
	wall += int64(40*time.Millisecond) + step
	kernel += int64(40 * time.Millisecond)
	got := a.apply(kernel, wall)
	if got != kernel+step {
		t.Fatalf("fallback step got %d want %d", got, kernel+step)
	}
}
