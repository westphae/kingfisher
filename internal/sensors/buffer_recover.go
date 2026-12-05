package sensors

import (
	"context"
	"fmt"
	"strings"
	"time"

	"github.com/westphae/go-iio"
)

const (
	stallRestartThreshold   = 3
	minBufferRestartBackoff = 200 * time.Millisecond
	maxBufferRestartBackoff = 30 * time.Second
	recoveryLogInterval     = time.Minute
	drainFrameTimeout       = 20 * time.Millisecond
	drainMaxFrames          = maxBufferLength * 2
)

// parseBufferEnabled reports whether a buffer/enable sysfs value is on.
func parseBufferEnabled(s string) bool {
	switch strings.TrimSpace(s) {
	case "1", "Y", "y", "yes", "YES", "on", "ON":
		return true
	default:
		return false
	}
}

func verifyBufferEnabled(val string, err error) error {
	if err != nil {
		return fmt.Errorf("read buffer/enable: %w", err)
	}
	if !parseBufferEnabled(val) {
		return fmt.Errorf("buffer/enable=%q, want 1", strings.TrimSpace(val))
	}
	return nil
}

// bufferRestartBackoff is the wait after failCount consecutive failed (or
// immediately re-stalled) buffer re-enables. It starts at 200 ms and doubles
// up to 30 s so a long outage does not hammer I2C or the log.
func bufferRestartBackoff(failCount int) time.Duration {
	if failCount < 1 {
		return minBufferRestartBackoff
	}
	d := minBufferRestartBackoff
	for i := 1; i < failCount; i++ {
		if d > maxBufferRestartBackoff/2 {
			return maxBufferRestartBackoff
		}
		d *= 2
	}
	return d
}

// shouldLogRecovery is true for a state change (or the first log) and then at
// most once per interval during a long outage.
func shouldLogRecovery(last, now time.Time, stateChange bool, interval time.Duration) bool {
	if stateChange || last.IsZero() {
		return true
	}
	return now.Sub(last) >= interval
}

// frameReader is the *iio.Buffer.Read surface used to drain stale frames.
type frameReader interface {
	Read(ctx context.Context, dst []iio.Record) (int, error)
}

// drainIIOBuffer discards already-queued frames after a reopen so a full
// hardware FIFO or a stale watermark does not stall the first real read.
func drainIIOBuffer(ctx context.Context, r frameReader, maxFrames int) int {
	if r == nil || maxFrames < 1 {
		return 0
	}
	recs := make([]iio.Record, 1)
	n := 0
	for n < maxFrames {
		if ctx.Err() != nil {
			return n
		}
		dctx, cancel := context.WithTimeout(ctx, drainFrameTimeout)
		got, err := r.Read(dctx, recs)
		cancel()
		if err != nil || got == 0 {
			return n
		}
		n += got
	}
	return n
}

// bufferRecovery tracks stall/restart state for one buffered capture loop.
// All devices that use runBuffered share this code path.
type bufferRecovery struct {
	stalls     int
	failures   int
	recovering bool
	awaitRead  bool
	lastLog    time.Time
}

func (s *bufferRecovery) noteStall() (restart bool) {
	s.stalls++
	return s.stalls >= stallRestartThreshold
}

func (s *bufferRecovery) noteReadOK() (wasRecovering bool) {
	was := s.recovering
	s.stalls = 0
	s.failures = 0
	s.recovering = false
	s.awaitRead = false
	return was
}

func (s *bufferRecovery) noteRestartOK() {
	s.stalls = 0
	s.awaitRead = true
	// failures/recovering stay set until a frame arrives so a reopen that
	// still produces no data backs off instead of spinning.
}

func (s *bufferRecovery) noteRestartFail() time.Duration {
	s.stalls = 0
	s.failures++
	s.recovering = true
	s.awaitRead = false
	return bufferRestartBackoff(s.failures)
}

func (s *bufferRecovery) backoff() time.Duration {
	if s.failures < 1 {
		return minBufferRestartBackoff
	}
	return bufferRestartBackoff(s.failures)
}
