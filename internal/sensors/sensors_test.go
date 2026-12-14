package sensors

import (
	"bytes"
	"context"
	"errors"
	"log"
	"os"
	"strings"
	"sync"
	"sync/atomic"
	"testing"
	"time"

	"github.com/westphae/kingfisher/internal/config"
	"github.com/westphae/kingfisher/internal/live"
)

// fakeReader implements Reader with a counter that ticks one value per
// channel per Read.
type fakeReader struct {
	name   string
	chs    []string
	closed atomic.Bool
	mu     sync.Mutex
	calls  int
}

func (f *fakeReader) Name() string       { return f.name }
func (f *fakeReader) Channels() []string { return f.chs }
func (f *fakeReader) ReadFloat(ch string) (float64, error) {
	f.mu.Lock()
	defer f.mu.Unlock()
	f.calls++
	return float64(f.calls), nil
}
func (f *fakeReader) ChannelAttr(ch, attr string) (string, error) { return "", os.ErrNotExist }
func (f *fakeReader) Attr(name string) (string, error)            { return "", os.ErrNotExist }
func (f *fakeReader) SetChannelAttr(ch, attr, v string) error     { return nil }
func (f *fakeReader) ReloadScale() error                          { return nil }
func (f *fakeReader) WritableAttr(ch, attr string) bool           { return false }
func (f *fakeReader) Close() error                                { f.closed.Store(true); return nil }

func (f *fakeReader) callCount() int {
	f.mu.Lock()
	defer f.mu.Unlock()
	return f.calls
}

// waitFor polls cond until it returns true or d elapses, returning the final result.
func waitFor(d time.Duration, cond func() bool) bool {
	deadline := time.Now().Add(d)
	for time.Now().Before(deadline) {
		if cond() {
			return true
		}
		time.Sleep(5 * time.Millisecond)
	}
	return cond()
}

func TestReaderEmitsAtConfiguredRateAndAppliesColumnRename(t *testing.T) {
	hub := live.NewHub()
	f := &fakeReader{name: "icm20948", chs: []string{"accel_x", "accel_y"}}
	cfg := &config.Config{
		Devices: map[string]config.Device{
			"icm20948": {
				Enabled:  true,
				SampleHz: 100,
				Channels: map[string]config.Channel{
					"accel_x": {Column: "ax"},
				},
			},
		},
	}
	ctx, cancel := context.WithCancel(context.Background())
	defer cancel()
	done := make(chan struct{})
	go func() {
		Run(ctx, config.NewHolder("", cfg), []Reader{f}, hub, nil, nil, nil)
		close(done)
	}()

	// Poll until the reader has emitted a few samples. A fixed time window is
	// flaky on a loaded Pi, where Run's startup filesystem work can eat most of
	// it; at 100Hz × 2 channels the count climbs fast once ticking begins.
	if !waitFor(2*time.Second, func() bool { return f.callCount() >= 5 }) {
		t.Errorf("too few reads at 100Hz: %d", f.callCount())
	}

	snap := hub.SnapshotNow()
	sm, ok := snap.Devices["icm20948"]
	if !ok {
		t.Fatalf("no icm20948 in snapshot: %+v", snap)
	}
	if _, ok := sm.Values["ax"]; !ok {
		t.Errorf("column override not applied; values=%v", sm.Values)
	}
	if _, ok := sm.Values["accel_y"]; !ok {
		t.Errorf("default column missing; values=%v", sm.Values)
	}

	cancel()
	<-done
	if !f.closed.Load() {
		t.Errorf("reader not closed after Run returned")
	}
}

func TestReaderRespectsEnabledFalse(t *testing.T) {
	hub := live.NewHub()
	f := &fakeReader{name: "bmp280", chs: []string{"pressure"}}
	cfg := &config.Config{
		Devices: map[string]config.Device{"bmp280": {Enabled: false}},
	}
	ctx, cancel := context.WithTimeout(context.Background(), 50*time.Millisecond)
	defer cancel()
	Run(ctx, config.NewHolder("", cfg), []Reader{f}, hub, nil, nil, nil)

	if f.calls != 0 {
		t.Errorf("disabled reader should not have been called; calls=%d", f.calls)
	}
	// Reader stays open while paused; Run closes it when the context ends.
	if !f.closed.Load() {
		t.Errorf("reader should be closed after Run returned")
	}
}

// TestReaderPauseResumeOnReload exercises the polled-path (runOne) lifecycle
// when a device is toggled off and back on via a live config reload: reads must
// stop while disabled and resume afterwards, without the goroutine exiting.
func TestReaderPauseResumeOnReload(t *testing.T) {
	hub := live.NewHub()
	f := &fakeReader{name: "bmp280", chs: []string{"pressure"}}
	enabled := &config.Config{
		Devices: map[string]config.Device{"bmp280": {Enabled: true, SampleHz: 50}},
	}
	disabled := &config.Config{
		Devices: map[string]config.Device{"bmp280": {Enabled: false, SampleHz: 50}},
	}
	holder := config.NewHolder("", enabled)

	ctx, cancel := context.WithCancel(context.Background())
	defer cancel()
	done := make(chan struct{})
	go func() {
		Run(ctx, holder, []Reader{f}, hub, nil, nil, nil)
		close(done)
	}()

	// Enabled: reads should accumulate. Poll rather than sleep a fixed budget —
	// Run does real filesystem work (hrtimer cleanup, attr snapshots) before the
	// reader goroutine ticks, which can outlast a short fixed sleep on a loaded Pi.
	if !waitFor(2*time.Second, func() bool { return f.callCount() > 0 }) {
		t.Fatalf("enabled reader never read")
	}

	// Disable: reads must stop. Wait for the reload to take effect (the read
	// count goes quiet), then confirm it stays quiet.
	holder.Set(disabled)
	var before int
	if !waitFor(2*time.Second, func() bool {
		n := f.callCount()
		time.Sleep(40 * time.Millisecond)
		if f.callCount() == n {
			before = n
			return true
		}
		return false
	}) {
		t.Fatalf("paused reader never stopped reading")
	}
	time.Sleep(120 * time.Millisecond)
	if after := f.callCount(); after != before {
		t.Errorf("paused reader kept reading: before=%d after=%d", before, after)
	}

	// Re-enable: reads must resume.
	holder.Set(enabled)
	if !waitFor(2*time.Second, func() bool { return f.callCount() > before }) {
		t.Errorf("resumed reader did not read again (was %d)", before)
	}

	cancel()
	<-done
	if !f.closed.Load() {
		t.Errorf("reader not closed after Run returned")
	}
}

// TestReaderResumeUsesNewRate guards against the stale-interval regression: if a
// device is disabled AND its sample_hz changed in the same reload, then later
// re-enabled at that new (higher) rate, the resumed reader must tick at the new
// rate — not the pre-disable rate. Counts are compared relatively (high window
// vs low window) so the assertion tolerates a loaded host.
func TestReaderResumeUsesNewRate(t *testing.T) {
	hub := live.NewHub()
	f := &fakeReader{name: "bmp280", chs: []string{"pressure"}}
	low := &config.Config{Devices: map[string]config.Device{"bmp280": {Enabled: true, SampleHz: 20}}}
	disabledFast := &config.Config{Devices: map[string]config.Device{"bmp280": {Enabled: false, SampleHz: 200}}}
	enabledFast := &config.Config{Devices: map[string]config.Device{"bmp280": {Enabled: true, SampleHz: 200}}}
	holder := config.NewHolder("", low)

	ctx, cancel := context.WithCancel(context.Background())
	defer cancel()
	done := make(chan struct{})
	go func() {
		Run(ctx, holder, []Reader{f}, hub, nil, nil, nil)
		close(done)
	}()

	// Measure the read count over a fixed window at the low (20 Hz) rate.
	if !waitFor(2*time.Second, func() bool { return f.callCount() > 0 }) {
		t.Fatalf("low-rate reader never read")
	}
	lowStart := f.callCount()
	time.Sleep(250 * time.Millisecond)
	lowWindow := f.callCount() - lowStart

	// Disable while changing the rate, then re-enable at the new rate.
	holder.Set(disabledFast)
	if !waitFor(2*time.Second, func() bool {
		n := f.callCount()
		time.Sleep(40 * time.Millisecond)
		return f.callCount() == n
	}) {
		t.Fatalf("reader never paused")
	}
	holder.Set(enabledFast)
	if !waitFor(2*time.Second, func() bool { return f.callCount() > lowStart+lowWindow }) {
		t.Fatalf("reader never resumed")
	}

	// Measure over the same window at the resumed (200 Hz) rate.
	highStart := f.callCount()
	time.Sleep(250 * time.Millisecond)
	highWindow := f.callCount() - highStart

	cancel()
	<-done

	// 200 Hz should yield ~10x the reads of 20 Hz; the stale-interval bug would
	// resume at 20 Hz and make the two windows comparable. 3x is a safe floor.
	if highWindow <= 3*lowWindow {
		t.Errorf("resumed rate not applied: low-window reads=%d high-window reads=%d (want high > 3x low)", lowWindow, highWindow)
	}
}

// seqReader plays a per-tick script through Reader. A false entry fails
// every channel of that tick; a true entry succeeds. Ticks past the end
// of the script succeed. runOne reads every channel on each tick, so the
// script advances once the full channel set has been read.
type seqReader struct {
	fakeReader
	script   []bool
	markCall int

	mu     sync.Mutex
	calls  int
	perCh  map[string]int
	tick   int
	inTick int
	marked time.Time
}

func (s *seqReader) ReadFloat(ch string) (float64, error) {
	s.mu.Lock()
	defer s.mu.Unlock()
	s.calls++
	if s.perCh == nil {
		s.perCh = map[string]int{}
	}
	s.perCh[ch]++
	if s.markCall > 0 && s.calls == s.markCall {
		s.marked = time.Now()
	}
	fail := false
	if s.tick < len(s.script) {
		fail = !s.script[s.tick]
	}
	s.inTick++
	if s.inTick >= len(s.chs) {
		s.inTick = 0
		s.tick++
	}
	if fail {
		return 0, errors.New("remote I/O error")
	}
	switch ch {
	case "pressure":
		return 100, nil // kPa; NormalizeIIO publishes pascals
	case "temp":
		return 25, nil
	default:
		return 1.5, nil
	}
}

func (s *seqReader) callCount() int {
	s.mu.Lock()
	defer s.mu.Unlock()
	return s.calls
}

func (s *seqReader) channelCount(ch string) int {
	s.mu.Lock()
	defer s.mu.Unlock()
	return s.perCh[ch]
}

func (s *seqReader) markedAt() time.Time {
	s.mu.Lock()
	defer s.mu.Unlock()
	return s.marked
}

// logBuf is a concurrent sink for log.SetOutput. The log package and the
// test both touch it.
type logBuf struct {
	mu sync.Mutex
	b  bytes.Buffer
}

func (l *logBuf) Write(p []byte) (int, error) {
	l.mu.Lock()
	defer l.mu.Unlock()
	return l.b.Write(p)
}

func (l *logBuf) String() string {
	l.mu.Lock()
	defer l.mu.Unlock()
	return l.b.String()
}

func captureLog(t *testing.T) *logBuf {
	t.Helper()
	var buf logBuf
	prev := log.Writer()
	log.SetOutput(&buf)
	t.Cleanup(func() { log.SetOutput(prev) })
	return &buf
}

func scriptTicks(n int, ok bool) []bool {
	out := make([]bool, n)
	for i := range out {
		out[i] = ok
	}
	return out
}

// TestRunOneBacksOffAfterConsecutiveFailuresThenRecovers is the dead-bus
// path: every channel fails for pollFailBackoffTicks, the reader slows to
// one read per 5s and says so once, then the first good read restores
// sample_hz. BMP581 (two channels, each a forced conversion) and icm45686
// share runOne; the log names the part.
func TestRunOneBacksOffAfterConsecutiveFailuresThenRecovers(t *testing.T) {
	if pollFailBackoffTicks != 20 {
		t.Fatalf("fail threshold %d, want 20", pollFailBackoffTicks)
	}
	if pollBackoffInterval != 5*time.Second {
		t.Fatalf("backoff interval %s, want 5s", pollBackoffInterval)
	}
	cases := []struct {
		kernel, stream, part string
		chs                  []string
		want                 map[string]float64
	}{
		{
			kernel: "bmp580", stream: "bmp581@hub", part: "bmp581",
			chs:  []string{"pressure", "temp"},
			want: map[string]float64{"static_pressure_pa": 100000, "static_temp_c": 25},
		},
		{
			kernel: "icm45686-gyro", stream: "icm45686-gyro", part: "icm45686",
			chs:  []string{"anglvel_x", "anglvel_y"},
			want: map[string]float64{"anglvel_x": 1.5, "anglvel_y": 1.5},
		},
	}
	for _, tc := range cases {
		t.Run(tc.part, func(t *testing.T) {
			logs := captureLog(t)
			hub := live.NewHub()
			f := &seqReader{
				fakeReader: fakeReader{name: tc.kernel, chs: tc.chs},
				script:     scriptTicks(pollFailBackoffTicks, false),
				markCall:   pollFailBackoffTicks * len(tc.chs),
			}
			cfg := &config.Config{
				Devices: map[string]config.Device{
					tc.kernel: {Enabled: true, SampleHz: 100},
				},
			}
			ctx, cancel := context.WithCancel(context.Background())
			defer cancel()
			done := make(chan struct{})
			go func() {
				runOne(ctx, f, tc.stream, config.NewHolder("", cfg), hub, nil, nil, nil)
				close(done)
			}()

			need := pollFailBackoffTicks * len(tc.chs)
			if !waitFor(2*time.Second, func() bool { return f.callCount() >= need && !f.markedAt().IsZero() }) {
				t.Fatalf("dead bus never reached %d reads: calls=%d", need, f.callCount())
			}
			if got := f.callCount(); got != need {
				t.Fatalf("call count at backoff = %d, want %d (extra immediate poll?)", got, need)
			}
			for _, ch := range tc.chs {
				if n := f.channelCount(ch); n != pollFailBackoffTicks {
					t.Fatalf("channel %s read %d times during the outage, want %d", ch, n, pollFailBackoffTicks)
				}
			}
			if _, ok := hub.SnapshotNow().Devices[tc.stream]; ok {
				t.Fatal("published a sample while every channel was failing")
			}

			quiet := f.callCount()
			time.Sleep(time.Second)
			if extra := f.callCount() - quiet; extra != 0 {
				t.Fatalf("polled %d more times in the first second of backoff", extra)
			}

			if !waitFor(7*time.Second, func() bool { return f.callCount() > need }) {
				t.Fatal("backed-off reader never retried")
			}
			gap := time.Since(f.markedAt())
			if gap < 4500*time.Millisecond || gap > 7*time.Second {
				t.Fatalf("backoff gap %s, want about 5s", gap)
			}
			if !waitFor(2*time.Second, func() bool {
				_, ok := hub.SnapshotNow().Devices[tc.stream]
				return ok
			}) {
				t.Fatal("recovery read did not publish")
			}
			sm := hub.SnapshotNow().Devices[tc.stream]
			for k, want := range tc.want {
				if sm.Values[k] != want {
					t.Errorf("values[%s]=%v, want %v (all %v)", k, sm.Values[k], want, sm.Values)
				}
			}

			fast := f.callCount()
			time.Sleep(200 * time.Millisecond)
			if got := f.callCount() - fast; got < 8 {
				t.Fatalf("sample_hz not restored: +%d reads in 200ms", got)
			}

			text := logs.String()
			backoff := "sensors: " + tc.part + ": no response for 20 reads — backing off to 1 read / 5 s"
			resume := "sensors: " + tc.part + ": response resumed — returning to 100 Hz"
			if !strings.Contains(text, backoff) {
				t.Fatalf("backoff log missing:\n%s", text)
			}
			if strings.Count(text, "backing off") != 1 {
				t.Fatalf("backoff logged %d times:\n%s", strings.Count(text, "backing off"), text)
			}
			if !strings.Contains(text, resume) {
				t.Fatalf("recovery log missing:\n%s", text)
			}
			if strings.Count(text, "response resumed") != 1 {
				t.Fatalf("recovery logged %d times:\n%s", strings.Count(text, "response resumed"), text)
			}

			cancel()
			<-done
		})
	}
}

// TestRunOneKeepsRateWhenAChannelStillAnswers guards the "every channel
// failed" rule. A single live channel keeps sample_hz, and the dead
// channel is still read on each tick.
func TestRunOneKeepsRateWhenAChannelStillAnswers(t *testing.T) {
	logs := captureLog(t)
	hub := live.NewHub()
	// pressure fails forever; temp succeeds. One live channel must keep sample_hz.
	p := &partialReader{name: "bmp580", chs: []string{"pressure", "temp"}, failCh: "pressure"}
	cfg := &config.Config{
		Devices: map[string]config.Device{
			"bmp580": {Enabled: true, SampleHz: 100},
		},
	}
	ctx, cancel := context.WithCancel(context.Background())
	defer cancel()
	done := make(chan struct{})
	go func() {
		runOne(ctx, p, "bmp581@hub", config.NewHolder("", cfg), hub, nil, nil, nil)
		close(done)
	}()

	// Past the backoff threshold. A reader that treated any error as a
	// dead bus would have slowed to 5s and could not reach this count.
	need := (pollFailBackoffTicks + 5) * len(p.chs)
	if !waitFor(2*time.Second, func() bool { return p.callCount() >= need }) {
		t.Fatalf("slowed or stalled while temp still answered: calls=%d", p.callCount())
	}
	if p.channelCount("pressure") < pollFailBackoffTicks || p.channelCount("temp") < pollFailBackoffTicks {
		t.Fatalf("stopped reading a channel: pressure=%d temp=%d", p.channelCount("pressure"), p.channelCount("temp"))
	}
	sm, ok := hub.SnapshotNow().Devices["bmp581@hub"]
	if !ok {
		t.Fatal("no sample published")
	}
	if _, ok := sm.Values["static_temp_c"]; !ok {
		t.Fatalf("live channel missing: %v", sm.Values)
	}
	if _, ok := sm.Values["static_pressure_pa"]; ok {
		t.Fatalf("failed channel was published: %v", sm.Values)
	}
	if strings.Contains(logs.String(), "backing off") {
		t.Fatalf("backed off while a channel still answered:\n%s", logs.String())
	}

	cancel()
	<-done
}

// partialReader fails one channel and succeeds the rest, forever.
type partialReader struct {
	name   string
	chs    []string
	failCh string
	closed atomic.Bool
	mu     sync.Mutex
	calls  int
	perCh  map[string]int
}

func (p *partialReader) Name() string       { return p.name }
func (p *partialReader) Channels() []string { return p.chs }
func (p *partialReader) ReadFloat(ch string) (float64, error) {
	p.mu.Lock()
	defer p.mu.Unlock()
	p.calls++
	if p.perCh == nil {
		p.perCh = map[string]int{}
	}
	p.perCh[ch]++
	if ch == p.failCh {
		return 0, errors.New("remote I/O error")
	}
	if ch == "temp" {
		return 25, nil
	}
	return 1, nil
}
func (p *partialReader) ChannelAttr(string, string) (string, error)  { return "", os.ErrNotExist }
func (p *partialReader) Attr(string) (string, error)                 { return "", os.ErrNotExist }
func (p *partialReader) SetChannelAttr(string, string, string) error { return nil }
func (p *partialReader) ReloadScale() error                          { return nil }
func (p *partialReader) WritableAttr(string, string) bool            { return false }
func (p *partialReader) Close() error                                { p.closed.Store(true); return nil }
func (p *partialReader) callCount() int {
	p.mu.Lock()
	defer p.mu.Unlock()
	return p.calls
}
func (p *partialReader) channelCount(ch string) int {
	p.mu.Lock()
	defer p.mu.Unlock()
	return p.perCh[ch]
}

// TestRunOneFailureStreakIsConsecutive checks that a good tick clears the
// failure count. 19 dead ticks, one good tick, 19 dead ticks must not back off.
func TestRunOneFailureStreakIsConsecutive(t *testing.T) {
	logs := captureLog(t)
	hub := live.NewHub()
	script := append(append(scriptTicks(19, false), true), scriptTicks(19, false)...)
	f := &seqReader{
		fakeReader: fakeReader{name: "icm45686-accel", chs: []string{"accel_x", "accel_y"}},
		script:     script,
	}
	cfg := &config.Config{
		Devices: map[string]config.Device{
			"icm45686-accel": {Enabled: true, SampleHz: 100},
		},
	}
	ctx, cancel := context.WithCancel(context.Background())
	defer cancel()
	done := make(chan struct{})
	go func() {
		runOne(ctx, f, "icm45686-accel", config.NewHolder("", cfg), hub, nil, nil, nil)
		close(done)
	}()

	// 19+1+19 ticks of script, plus a few successful ticks after it.
	need := (len(script) + 8) * len(f.chs)
	if !waitFor(2*time.Second, func() bool { return f.callCount() >= need }) {
		t.Fatalf("streak handling slowed the reader: calls=%d want >= %d", f.callCount(), need)
	}
	if strings.Contains(logs.String(), "backing off") {
		t.Fatalf("backed off without %d consecutive failures:\n%s", pollFailBackoffTicks, logs.String())
	}
	if _, ok := hub.SnapshotNow().Devices["icm45686-accel"]; !ok {
		t.Fatal("good tick was not published")
	}

	cancel()
	<-done
}

func TestSensorPartName(t *testing.T) {
	cases := []struct{ kernel, stream, want string }{
		{"bmp580", "bmp581@hub", "bmp581"},
		{"bmp581", "bmp581", "bmp581"},
		{"BMP581", "bmp581@hub", "bmp581"},
		{"icm45686-accel", "icm45686-accel", "icm45686"},
		{"icm45686-gyro", "icm45686-gyro", "icm45686"},
		{"ICM45686-gyro", "icm45686-gyro", "icm45686"},
		{"bmp280", "bmp280", "bmp280"},
		{"icm20948", "icm20948", "icm20948"},
	}
	for _, tc := range cases {
		if got := sensorPartName(tc.kernel, tc.stream); got != tc.want {
			t.Errorf("sensorPartName(%q, %q)=%q, want %q", tc.kernel, tc.stream, got, tc.want)
		}
	}
}

func TestPublishedColumnBMP58xUsesPodNames(t *testing.T) {
	if publishedColumn("bmp580", "pressure", "pressure") != "static_pressure_pa" {
		t.Fatalf("pressure: %q", publishedColumn("bmp580", "pressure", "pressure"))
	}
	if publishedColumn("bmp580", "temp", "temp") != "static_temp_c" {
		t.Fatalf("temp: %q", publishedColumn("bmp580", "temp", "temp"))
	}
	if publishedColumn("icm45686-accel", "accel_x", "accel_x") != "accel_x" {
		t.Fatalf("imu passthrough")
	}
}
