package sensors

import (
	"context"
	"errors"
	"os"
	"path/filepath"
	"reflect"
	"sync"
	"sync/atomic"
	"testing"
	"time"

	"github.com/westphae/kingfisher/internal/config"
	"github.com/westphae/kingfisher/internal/live"
)

// goneReader is a fakeReader whose device can be "unbound": reads then fail
// and gone() reports true.
type goneReader struct {
	fakeReader
	unbound atomic.Bool
}

func (g *goneReader) ReadFloat(ch string) (float64, error) {
	if g.unbound.Load() {
		return 0, errors.New("ENODEV")
	}
	return g.fakeReader.ReadFloat(ch)
}
func (g *goneReader) gone() bool { return g.unbound.Load() }

func newTestRunner(ctx context.Context, wg *sync.WaitGroup) (*runner, *live.Hub) {
	hub := live.NewHub()
	cfg := &config.Config{Devices: map[string]config.Device{
		"bmp580":         {Enabled: true, SampleHz: 100},
		"icm45686-accel": {Enabled: true, SampleHz: 100},
	}}
	return &runner{
		parent: ctx, holder: config.NewHolder("", cfg), hub: hub, wg: wg,
		alloc: newNameAllocator(), streams: map[string]string{},
	}, hub
}

func TestIIOReaderGone(t *testing.T) {
	dir := filepath.Join(t.TempDir(), "iio:device2")
	if err := os.Mkdir(dir, 0o755); err != nil {
		t.Fatal(err)
	}
	fi, _ := os.Stat(dir)
	r := &iioReader{path: dir, ident: fi}
	if r.gone() {
		t.Fatal("present device reported gone")
	}
	if err := os.Remove(dir); err != nil {
		t.Fatal(err)
	}
	if !r.gone() {
		t.Fatal("removed device not reported gone")
	}
	if (&iioReader{}).gone() {
		t.Fatal("reader with no path is never gone")
	}
	if deviceGone(&fakeReader{}) {
		t.Fatal("fake reader without gone() reported gone")
	}
}

func TestPolledReaderEndsWhenDeviceGone(t *testing.T) {
	ctx, cancel := context.WithCancel(context.Background())
	defer cancel()
	var wg sync.WaitGroup
	rn, _ := newTestRunner(ctx, &wg)
	r := &goneReader{fakeReader: fakeReader{name: "bmp580", chs: []string{"pressure"}}}
	exited := make(chan struct{})
	rn.launch(ctx, rn.holder.Get(), r, "bmp581@hub", &wg, func() { close(exited) })

	if !waitFor(time.Second, func() bool { return r.callCount() >= 3 }) {
		t.Fatal("reader never ran")
	}
	select {
	case <-exited:
		t.Fatal("reader exited while its device was present")
	default:
	}
	r.unbound.Store(true)
	select {
	case <-exited:
	case <-time.After(2 * time.Second):
		t.Fatal("reader did not end after its device vanished")
	}
	wg.Wait()
	if !r.closed.Load() {
		t.Fatal("reader not closed")
	}
}

func TestFailingButPresentDeviceKeepsRunning(t *testing.T) {
	// Reads failing while the device node still exists is a broken chip, not
	// an unbound one: the reader must keep going and not signal "lost".
	ctx, cancel := context.WithCancel(context.Background())
	var wg sync.WaitGroup
	rn, _ := newTestRunner(ctx, &wg)
	r := &failingReader{fakeReader: fakeReader{name: "bmp580", chs: []string{"pressure"}}}
	var lost atomic.Bool
	rn.launch(ctx, rn.holder.Get(), r, "bmp581@hub", &wg, func() { lost.Store(true) })
	time.Sleep(150 * time.Millisecond)
	if lost.Load() {
		t.Fatal("a failing-but-present device was reported lost")
	}
	cancel()
	wg.Wait()
	if lost.Load() {
		t.Fatal("clean shutdown reported lost")
	}
}

type failingReader struct{ fakeReader }

func (f *failingReader) ReadFloat(ch string) (float64, error) { return 0, errors.New("EIO") }

func TestStreamNamesStableAcrossReattach(t *testing.T) {
	ctx := context.Background()
	var wg sync.WaitGroup
	rn, _ := newTestRunner(ctx, &wg)
	cfg := rn.holder.Get()
	if got := rn.streamName(cfg, "bmp580", true); got != "bmp581@hub" {
		t.Fatalf("first name %q", got)
	}
	// Re-attach reuses the published name rather than taking bmp581@hub_2.
	for i := 0; i < 3; i++ {
		if got := rn.streamName(cfg, "bmp580", false); got != "bmp581@hub" {
			t.Fatalf("re-attach %d name %q", i, got)
		}
	}
	// A device never seen at startup gets its own fresh name once.
	if a, b := rn.streamName(cfg, "icm45686-gyro", false), rn.streamName(cfg, "icm45686-gyro", false); a != "icm45686-gyro" || a != b {
		t.Fatalf("new device names %q %q", a, b)
	}
	// Startup still disambiguates two chips with the same kernel name.
	rn2, _ := newTestRunner(ctx, &wg)
	n1 := rn2.streamName(cfg, "icm20948", true)
	n2 := rn2.streamName(cfg, "icm20948", true)
	if n1 != "icm20948" || n2 != "icm20948_2" {
		t.Fatalf("startup names %q %q", n1, n2)
	}
}

func TestPublishedNamesAddRemove(t *testing.T) {
	var wg sync.WaitGroup
	rn, _ := newTestRunner(context.Background(), &wg)
	rn.setNames([]string{"icm45686-gyro", "icm45686-accel", "bmp581@hub"})
	rn.removeNames([]string{"bmp581@hub"})
	if got := rn.holder.IIODeviceNames(); !reflect.DeepEqual(got, []string{"icm45686-gyro", "icm45686-accel"}) {
		t.Fatalf("after remove: %v", got)
	}
	rn.addNames([]string{"bmp581@hub"})
	if got := rn.holder.IIODeviceNames(); !reflect.DeepEqual(got, []string{"icm45686-gyro", "icm45686-accel", "bmp581@hub"}) {
		t.Fatalf("after add: %v", got)
	}
}

// TestWatcherLostThenReattach drives the full cycle with fakes: a running
// sensor's device vanishes, its reader ends, the watcher withdraws it and
// starts ticking, the "chip" answers, and a new reader takes over under the
// same stream name, while an unrelated sensor never stops.
func TestWatcherLostThenReattach(t *testing.T) {
	ctx, cancel := context.WithCancel(context.Background())
	var wg sync.WaitGroup
	rn, hub := newTestRunner(ctx, &wg)
	rn.holder.SetIIODeviceNames(nil)
	cfg := rn.holder.Get()

	// Bystander sensor that must keep publishing throughout.
	other := &fakeReader{name: "icm45686-accel", chs: []string{"accel_x"}}
	rn.launch(ctx, cfg, other, "icm45686-accel", &wg, nil)

	var (
		answered atomic.Bool
		binds    atomic.Int32
		opens    atomic.Int32
		current  atomic.Pointer[goneReader]
		started  atomic.Bool
	)
	w := &hpWatcher{sensor: hpSensor{Dev: "1-0047", Chip: "bmp580"}, rn: rn, lostCh: make(chan struct{}, 1), interval: 20 * time.Millisecond}
	startReader := func() {
		g := w.newGen(ctx)
		r := &goneReader{fakeReader: fakeReader{name: "bmp580", chs: []string{"pressure"}}}
		current.Store(r)
		name := rn.streamName(cfg, "bmp580", !started.Swap(true))
		g.names = append(g.names, name)
		rn.launch(g.ctx, cfg, r, name, &g.wg, g.signalLost)
		rn.addNames(g.names)
	}
	w.m = newHPMachine("i2c 1-0047 (bmp580)", hpOps{
		Observe: func() hpObservation { return hpObservation{} }, // unbound, no IIO child
		Probe:   func() (bool, error) { return answered.Load(), nil },
		Bind:    func() error { binds.Add(1); return nil },
		Open:    func() error { opens.Add(1); startReader(); return nil },
		Logf:    t.Logf,
	})
	startReader() // initial generation, as Run would do

	wd := make(chan struct{})
	go func() { defer close(wd); w.run(ctx) }()

	first := current.Load()
	if !waitFor(time.Second, func() bool { return first.callCount() >= 3 }) {
		t.Fatal("initial reader never ran")
	}

	// Unbind: reads fail, device gone. Nothing answers yet.
	first.unbound.Store(true)
	if !waitFor(2*time.Second, func() bool { return first.closed.Load() }) {
		t.Fatal("lost reader was not released")
	}
	time.Sleep(100 * time.Millisecond)
	if binds.Load() != 0 || opens.Load() != 0 {
		t.Fatalf("attached before the chip answered: binds=%d opens=%d", binds.Load(), opens.Load())
	}
	for _, n := range rn.holder.IIODeviceNames() {
		if n == "bmp581@hub" {
			t.Fatal("lost sensor still listed as published")
		}
	}

	// Chip answers: bind, open, publish again under the same name.
	answered.Store(true)
	if !waitFor(2*time.Second, func() bool { return opens.Load() == 1 }) {
		t.Fatalf("never re-attached: binds=%d opens=%d", binds.Load(), opens.Load())
	}
	second := current.Load()
	if second == first {
		t.Fatal("no new reader")
	}
	if !waitFor(time.Second, func() bool { return second.callCount() >= 3 }) {
		t.Fatal("re-attached reader never ran")
	}
	if got := hub.SnapshotNow().Devices["bmp581@hub"]; got.Device != "bmp581@hub" {
		t.Fatalf("no bmp581@hub samples after re-attach: %+v", got)
	}
	if other.closed.Load() {
		t.Fatal("bystander sensor was disturbed")
	}
	if b := other.callCount(); b < 3 {
		t.Fatalf("bystander stalled: %d reads", b)
	}
	// Disarmed again: no further probing or attaching.
	time.Sleep(100 * time.Millisecond)
	if binds.Load() != 1 || opens.Load() != 1 {
		t.Fatalf("extra attach work: binds=%d opens=%d", binds.Load(), opens.Load())
	}

	cancel()
	<-wd
	wg.Wait()
	// (startHotplug's goroutine waits on the generation; here w.run is driven
	// directly, so give the reader a moment to see the cancelled context.)
	if !waitFor(time.Second, func() bool { return second.closed.Load() }) {
		t.Fatal("shutdown left the re-attached reader open")
	}
}
