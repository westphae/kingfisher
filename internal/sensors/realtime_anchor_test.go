package sensors

import (
	"testing"
	"time"
)

func TestRealtimeAnchorLeavesHonestTimestamps(t *testing.T) {
	var a realtimeAnchor
	now := time.Date(2026, 12, 5, 20, 33, 0, 0, time.UTC).UnixNano()
	period := int64(5 * time.Millisecond)
	for i := 0; i < 20; i++ {
		kernel := now - int64(2*time.Millisecond)
		got, corr := a.apply(kernel, now)
		if got != kernel {
			t.Fatalf("sample %d: got %d want kernel %d", i, got, kernel)
		}
		if corr != 0 {
			t.Fatalf("sample %d: corr %d", i, corr)
		}
		now += period
	}
}

func TestRealtimeAnchorRemovesConstantLead(t *testing.T) {
	var a realtimeAnchor
	now := time.Date(2026, 12, 5, 20, 33, 37, 0, time.UTC).UnixNano()
	const lead = int64(20 * time.Minute)
	period := int64(5 * time.Millisecond)
	var prev int64
	for i := 0; i < 100; i++ {
		kernel := now + lead
		got, corr := a.apply(kernel, now)
		if got > now+realtimeSlackNs {
			t.Fatalf("sample %d still ahead by %s", i, time.Duration(got-now))
		}
		if i == 0 && corr < lead-realtimeSlackNs {
			t.Fatalf("first correction %s, lead %s", time.Duration(corr), time.Duration(lead))
		}
		if i > 0 {
			step := got - prev
			if step != period {
				t.Fatalf("sample %d step %s, want %s", i, time.Duration(step), time.Duration(period))
			}
		}
		prev = got
		now += period
	}
}

func TestRealtimeAnchorStallGapStaysTheStall(t *testing.T) {
	const stall = int64(4200 * time.Millisecond)
	const lead = int64(20 * time.Minute)
	period := int64(5 * time.Millisecond)
	start := time.Date(2026, 12, 5, 20, 33, 30, 0, time.UTC).UnixNano()

	// Kernel anchor kept the lead and also moved across the outage (the
	// 4.2 s hole measured on the Dec 5 flight).
	t.Run("anchor tracked the stall", func(t *testing.T) {
		var a realtimeAnchor
		now := start
		a.apply(now+lead, now)
		now += period
		prev, _ := a.apply(now+lead, now)
		now += stall
		got, _ := a.apply(now+lead, now)
		gap := time.Duration(got - prev)
		if gap < time.Duration(stall-realtimeSlackNs) || gap > time.Duration(stall+realtimeSlackNs) {
			t.Fatalf("gap %s, want about %s", gap, time.Duration(stall))
		}
	})

	// Kernel anchor frozen because nothing was popped during the stall.
	// The frame after the drain is new, so the stored time still jumps by
	// the outage instead of sitting 4.2 s in the past.
	t.Run("anchor frozen across the stall", func(t *testing.T) {
		var a realtimeAnchor
		now := start
		a.apply(now+lead, now)
		now += period
		prevKernel := now + lead
		prev, _ := a.apply(prevKernel, now)
		now += stall
		got, _ := a.apply(prevKernel+period, now)
		gap := time.Duration(got - prev)
		if gap < time.Duration(stall-realtimeSlackNs) || gap > time.Duration(stall+realtimeSlackNs) {
			t.Fatalf("gap %s, want about %s", gap, time.Duration(stall))
		}
		if got > now+realtimeSlackNs {
			t.Fatal("post-stall sample still ahead of the wall clock")
		}
	})
}

func TestRealtimeAnchorLeadCanGrowWithoutGoingBackwards(t *testing.T) {
	var a realtimeAnchor
	now := time.Date(2026, 12, 5, 20, 40, 0, 0, time.UTC).UnixNano()
	lead := int64(2 * time.Second)
	period := int64(5 * time.Millisecond)
	prev, _ := a.apply(now+lead, now)
	for i := 0; i < 10; i++ {
		now += period
		got, _ := a.apply(now+lead, now)
		if got < prev {
			t.Fatal("went backwards")
		}
		prev = got
	}
	// One full 8 KiB FIFO of 16-byte packets, watermark 1, 200 Hz:
	// (512-1)*5 ms ≈ 2.56 s of extra lead in a single IRQ.
	lead += int64(2555 * time.Millisecond)
	now += period
	got, corr := a.apply(now+lead, now)
	if got < prev {
		t.Fatal("growth went backwards")
	}
	if got > now+realtimeSlackNs {
		t.Fatalf("after growth still ahead by %s", time.Duration(got-now))
	}
	if corr < int64(4*time.Second) {
		t.Fatalf("corr %s, want the stacked lead", time.Duration(corr))
	}
}

func TestRealtimeAnchorRecoveryDropsTheCorrection(t *testing.T) {
	var a realtimeAnchor
	now := time.Date(2026, 12, 5, 21, 0, 0, 0, time.UTC).UnixNano()
	const lead = int64(20 * time.Minute)
	period := int64(40 * time.Millisecond) // stored 25 Hz
	for i := 0; i < 5; i++ {
		a.apply(now+lead, now)
		now += period
	}
	// Driver anchor restored (power cycle, or a kernel time that is honest).
	kernel := now - int64(2*time.Millisecond)
	got, corr := a.apply(kernel, now)
	if corr != 0 {
		t.Fatalf("corr %d after recovery", corr)
	}
	if got > now+realtimeSlackNs {
		t.Fatalf("recovered sample %d ahead of now", got)
	}
	// The next honest sample is stored as the kernel time, not kernel-20min.
	now += period
	kernel = now - int64(2*time.Millisecond)
	got, corr = a.apply(kernel, now)
	if got != kernel || corr != 0 {
		t.Fatalf("follow-up got %d kernel %d corr %d", got, kernel, corr)
	}
}

func TestRealtimeAnchorFastDrainDoesNotRunAhead(t *testing.T) {
	var a realtimeAnchor
	now := time.Date(2026, 12, 5, 20, 33, 37, 0, time.UTC).UnixNano()
	const lead = int64(20 * time.Minute)
	period := int64(5 * time.Millisecond)
	start := now
	var prev int64
	// 128-frame IIO buffer drained in one read burst; wall clock barely moves.
	for i := 0; i < 128; i++ {
		kernel := start + lead + int64(i)*period
		got, _ := a.apply(kernel, now)
		if got > now+realtimeSlackNs {
			t.Fatalf("drained sample %d is %s ahead of the read", i, time.Duration(got-now))
		}
		if i > 0 && got < prev {
			t.Fatalf("sample %d went backwards", i)
		}
		prev = got
	}
}

func TestRealtimeAnchorMonotonicClockUntouched(t *testing.T) {
	var a realtimeAnchor
	now := time.Date(2026, 12, 5, 20, 0, 0, 0, time.UTC).UnixNano()
	// A boot-time counter, not Unix time. It must pass through.
	kernel := int64(3 * time.Hour)
	got, corr := a.apply(kernel, now)
	if got != kernel || corr != 0 {
		t.Fatalf("got %d corr %d", got, corr)
	}
}
