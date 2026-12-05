package sensors

import (
	"context"
	"errors"
	"testing"
	"time"

	"github.com/westphae/go-iio"
)

func TestParseBufferEnabled(t *testing.T) {
	on := []string{"1", " 1\n", "Y", "y", "yes", "YES", "on", "ON"}
	for _, s := range on {
		if !parseBufferEnabled(s) {
			t.Errorf("parseBufferEnabled(%q) = false, want true", s)
		}
	}
	off := []string{"", "0", " 0 ", "N", "off", "disabled", "2"}
	for _, s := range off {
		if parseBufferEnabled(s) {
			t.Errorf("parseBufferEnabled(%q) = true, want false", s)
		}
	}
}

func TestVerifyBufferEnabled(t *testing.T) {
	if err := verifyBufferEnabled("1", nil); err != nil {
		t.Fatalf("enable=1: %v", err)
	}
	if err := verifyBufferEnabled("0", nil); err == nil {
		t.Fatal("enable=0 should fail")
	}
	if err := verifyBufferEnabled("1", errors.New("enoent")); err == nil {
		t.Fatal("read error should fail")
	}
}

func TestBufferRestartBackoff(t *testing.T) {
	if got := bufferRestartBackoff(1); got != minBufferRestartBackoff {
		t.Fatalf("fail 1: %s want %s", got, minBufferRestartBackoff)
	}
	if got := bufferRestartBackoff(2); got != 2*minBufferRestartBackoff {
		t.Fatalf("fail 2: %s", got)
	}
	if got := bufferRestartBackoff(0); got != minBufferRestartBackoff {
		t.Fatalf("fail 0: %s", got)
	}
	prev := time.Duration(0)
	for i := 1; i <= 20; i++ {
		d := bufferRestartBackoff(i)
		if d < prev {
			t.Fatalf("backoff shrank at %d: %s < %s", i, d, prev)
		}
		if d > maxBufferRestartBackoff {
			t.Fatalf("backoff exceeded cap at %d: %s", i, d)
		}
		prev = d
	}
	if got := bufferRestartBackoff(20); got != maxBufferRestartBackoff {
		t.Fatalf("capped backoff %s want %s", got, maxBufferRestartBackoff)
	}
}

func TestShouldLogRecovery(t *testing.T) {
	now := time.Unix(1000, 0)
	if !shouldLogRecovery(time.Time{}, now, false, time.Minute) {
		t.Fatal("first log should print")
	}
	if !shouldLogRecovery(now, now, true, time.Minute) {
		t.Fatal("state change should print")
	}
	if shouldLogRecovery(now, now.Add(30*time.Second), false, time.Minute) {
		t.Fatal("should be quiet inside the interval")
	}
	if !shouldLogRecovery(now, now.Add(time.Minute), false, time.Minute) {
		t.Fatal("should print after the interval")
	}
}

func TestBufferRecoveryRetriesUntilAFrameArrives(t *testing.T) {
	var s bufferRecovery

	if s.noteStall() || s.noteStall() {
		t.Fatal("first two stalls should not restart")
	}
	if !s.noteStall() {
		t.Fatal("third stall should restart")
	}

	s.noteRestartOK()
	if !s.awaitRead {
		t.Fatal("re-enable should wait for a frame")
	}
	if s.failures != 0 || s.recovering {
		t.Fatal("first successful re-enable is not a recovery yet")
	}

	// Re-enable "succeeded" but no frames arrived — next restart backs off.
	s.stalls = 0
	for !s.noteStall() {
	}
	if !s.awaitRead {
		t.Fatal("awaitRead should still be set before noteRestartFail")
	}
	d := s.noteRestartFail()
	if d != minBufferRestartBackoff {
		t.Fatalf("first failed recovery backoff %s", d)
	}
	if !s.recovering || s.failures != 1 {
		t.Fatalf("recovering=%v failures=%d", s.recovering, s.failures)
	}

	s.noteRestartOK()
	if s.failures != 1 {
		t.Fatalf("failures should stick at %d until a frame arrives", s.failures)
	}
	d = s.noteRestartFail()
	if d != 2*minBufferRestartBackoff {
		t.Fatalf("backoff should grow, got %s", d)
	}

	if !s.noteReadOK() {
		t.Fatal("first frame after recovery should report wasRecovering")
	}
	if s.recovering || s.failures != 0 || s.awaitRead || s.stalls != 0 {
		t.Fatalf("state not reset after a frame: %+v", s)
	}
	if s.noteReadOK() {
		t.Fatal("steady-state frames should not look like a recovery")
	}
}

func TestBufferRecoveryFailedOpenKeepsRetrying(t *testing.T) {
	var s bufferRecovery
	var last time.Duration
	for i := 1; i <= 12; i++ {
		d := s.noteRestartFail()
		if d < last {
			t.Fatalf("backoff shrank at fail %d", i)
		}
		if d > maxBufferRestartBackoff {
			t.Fatal("exceeded cap")
		}
		last = d
	}
	if last != maxBufferRestartBackoff {
		t.Fatalf("capped at %s", last)
	}
	if !s.recovering {
		t.Fatal("should stay in recovery until a frame")
	}
}

type scriptedFrames struct {
	n     []int
	err   []error
	i     int
	calls int
}

func (s *scriptedFrames) Read(ctx context.Context, dst []iio.Record) (int, error) {
	s.calls++
	if err := ctx.Err(); err != nil && s.i >= len(s.n) {
		return 0, err
	}
	if s.i >= len(s.n) {
		return 0, context.DeadlineExceeded
	}
	n, err := s.n[s.i], s.err[s.i]
	s.i++
	if n > 0 && len(dst) > 0 {
		dst[0] = iio.Record{}
	}
	return n, err
}

func TestDrainIIOBuffer(t *testing.T) {
	ctx := context.Background()
	if drainIIOBuffer(ctx, nil, 10) != 0 {
		t.Fatal("nil reader")
	}
	if drainIIOBuffer(ctx, &scriptedFrames{}, 0) != 0 {
		t.Fatal("max 0")
	}

	r := &scriptedFrames{
		n:   []int{1, 1, 1},
		err: []error{nil, nil, nil},
	}
	if got := drainIIOBuffer(ctx, r, 2); got != 2 {
		t.Fatalf("capped drain %d want 2 (calls=%d)", got, r.calls)
	}

	r = &scriptedFrames{
		n:   []int{1, 1, 0},
		err: []error{nil, nil, context.DeadlineExceeded},
	}
	if got := drainIIOBuffer(ctx, r, 16); got != 2 {
		t.Fatalf("stop on timeout %d want 2", got)
	}

	canceled, cancel := context.WithCancel(ctx)
	cancel()
	r = &scriptedFrames{n: []int{1}, err: []error{nil}}
	if got := drainIIOBuffer(canceled, r, 16); got != 0 {
		t.Fatalf("honour canceled ctx: %d", got)
	}
}

func TestUsesHWFIFOBufferSharesRecoveryPath(t *testing.T) {
	// Gyro and accel (and any future icm45686 stream) must keep using the
	// same hwfifo buffered path that now owns restart/retry.
	for _, name := range []string{"icm45686-gyro", "icm45686-accel"} {
		if !usesHWFIFOBuffer(name) {
			t.Errorf("%s should use the shared hwfifo path", name)
		}
	}
}
