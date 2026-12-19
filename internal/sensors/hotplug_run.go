package sensors

import (
	"context"
	"fmt"
	"log"
	"os/exec"
	"path/filepath"
	"strings"
	"sync"
	"time"

	"github.com/westphae/go-iio"
)

// Seams for tests.
var (
	hotplugWhitelistPath = BindWhitelistPath
	systemctlPath        = "/usr/bin/systemctl"
)

// hpGen is one attached generation of a sensor: the readers started for it
// and the context that stops them together. A sensor with several IIO devices
// (the ICM-45686's gyro and accel) shares one generation, because they live
// and die with the chip's driver binding.
type hpGen struct {
	ctx    context.Context
	cancel context.CancelFunc
	wg     sync.WaitGroup
	names  []string // published stream names
	lost   chan<- struct{}
	once   sync.Once
}

// signalLost tells the watcher a reader of this generation ended because its
// IIO device vanished. Non-blocking and idempotent.
func (g *hpGen) signalLost() {
	g.once.Do(func() {
		select {
		case g.lost <- struct{}{}:
		default:
		}
	})
}

// hpWatcher keeps one whitelisted sensor attached. While the sensor's IIO
// devices are open it blocks on a channel, costing nothing. When they vanish,
// or never appeared, it runs hpMachine on a 10 s ticker.
type hpWatcher struct {
	sensor hpSensor
	rn     *runner
	m      *hpMachine
	lostCh chan struct{}
	gen    *hpGen // nil while missing
	// interval is the missing-sensor poll period (hotplugInterval; tests shorten it).
	interval time.Duration
}

func newHPWatcher(rn *runner, s hpSensor) *hpWatcher {
	w := &hpWatcher{sensor: s, rn: rn, lostCh: make(chan struct{}, 1), interval: hotplugInterval}
	label := fmt.Sprintf("i2c %s (%s)", s.Dev, s.Chip)
	w.m = newHPMachine(label, hpOps{
		Observe: func() hpObservation { return observeClient(i2cDevicesRoot, s.Dev) },
		Probe:   func() (bool, error) { return probeChip(s) },
		Bind:    func() error { return bindViaHelper(s) },
		Open:    w.open,
		Logf:    log.Printf,
	})
	return w
}

// newGen starts a generation under ctx. Readers launched with it call
// gen.signalLost if they end while ctx is still live.
func (w *hpWatcher) newGen(ctx context.Context) *hpGen {
	gctx, cancel := context.WithCancel(ctx)
	g := &hpGen{ctx: gctx, cancel: cancel, lost: w.lostCh}
	w.gen = g
	return g
}

// open waits briefly for the IIO device(s) to settle, then starts readers for
// every IIO device under the client through the normal shared sensor path.
func (w *hpWatcher) open() error {
	var lastErr error
	for i := 0; i < 15; i++ {
		if i > 0 {
			time.Sleep(200 * time.Millisecond)
		}
		infos, err := w.clientIIO()
		if err != nil {
			lastErr = err
			continue
		}
		if len(infos) == 0 {
			lastErr = fmt.Errorf("no IIO device under %s", w.sensor.Dev)
			continue
		}
		if err := w.start(infos); err != nil {
			lastErr = err
			continue
		}
		return nil
	}
	return lastErr
}

// clientIIO lists the IIO devices that belong to the sensor's I2C client.
func (w *hpWatcher) clientIIO() ([]iio.DeviceInfo, error) {
	want := map[string]bool{}
	m, _ := filepath.Glob(filepath.Join(i2cDevicesRoot, w.sensor.Dev, "iio:device*"))
	for _, p := range m {
		want[filepath.Base(p)] = true
	}
	if len(want) == 0 {
		return nil, nil
	}
	all, err := iio.Discover()
	if err != nil {
		return nil, fmt.Errorf("iio.Discover: %w", err)
	}
	var out []iio.DeviceInfo
	for _, info := range all {
		if want[filepath.Base(info.Path)] {
			out = append(out, info)
		}
	}
	return out, nil
}

// start opens infos and launches a reader goroutine for each.
func (w *hpWatcher) start(infos []iio.DeviceInfo) error {
	var readers []*iioReader
	for _, info := range infos {
		r, err := openIIOReader(info)
		if err != nil {
			for _, o := range readers {
				_ = o.Close()
			}
			return fmt.Errorf("open %s (%s): %w", info.Name, info.Path, err)
		}
		readers = append(readers, r)
	}
	g := w.newGen(w.rn.parent)
	cfg := w.rn.holder.Get()
	for _, r := range readers {
		name := w.rn.streamName(cfg, r.Name(), false)
		g.names = append(g.names, name)
		w.rn.launch(g.ctx, cfg, r, name, &g.wg, g.signalLost)
	}
	w.rn.addNames(g.names)
	log.Printf("sensors: %s attached: %s", w.m.label, strings.Join(g.names, ", "))
	return nil
}

// teardown stops the current generation's readers and withdraws their names.
func (w *hpWatcher) teardown() {
	g := w.gen
	if g == nil {
		return
	}
	w.gen = nil
	g.cancel()
	g.wg.Wait()
	w.rn.removeNames(g.names)
	select {
	case <-w.lostCh:
	default:
	}
}

// run is the watcher's goroutine. Cancel ctx to stop it and its readers.
func (w *hpWatcher) run(ctx context.Context) {
	if w.gen == nil {
		w.m.MarkMissing("not present")
	}
	for {
		if w.gen != nil {
			select {
			case <-ctx.Done():
				return
			case <-w.lostCh:
			}
			w.teardown()
			w.m.MarkMissing("IIO device went away")
		}
		t := time.NewTicker(w.interval)
		for w.gen == nil {
			select {
			case <-ctx.Done():
				t.Stop()
				return
			case now := <-t.C:
				w.m.Tick(now)
			}
		}
		t.Stop()
	}
}

// bindViaHelper starts the root bind helper unit for the sensor. The polkit
// rule lets this user start only kingfisher-i2c-bind@<client>.service, and the
// helper itself re-checks the client against the root-owned whitelist.
func bindViaHelper(s hpSensor) error {
	if !validI2CClientID(s.Dev) {
		return fmt.Errorf("bad client id %q", s.Dev)
	}
	ctx, cancel := context.WithTimeout(context.Background(), 20*time.Second)
	defer cancel()
	out, err := exec.CommandContext(ctx, systemctlPath, "start", "--no-ask-password", "--",
		fmt.Sprintf(bindUnitFmt, s.Dev)).CombinedOutput()
	if err != nil {
		msg := strings.TrimSpace(string(out))
		if i := strings.IndexByte(msg, '\n'); i >= 0 {
			msg = msg[:i]
		}
		if msg == "" {
			msg = err.Error()
		}
		return fmt.Errorf("systemctl start %s: %s", fmt.Sprintf(bindUnitFmt, s.Dev), msg)
	}
	return nil
}

// startHotplug launches one watcher per whitelisted sensor. gens holds the
// generation already created for sensors that opened at startup.
func (rn *runner) startHotplug(ctx context.Context, watchers []*hpWatcher) {
	for _, w := range watchers {
		rn.wg.Add(1)
		go func(w *hpWatcher) {
			defer rn.wg.Done()
			defer func() {
				// On shutdown, stop this sensor's readers and wait for them.
				if g := w.gen; g != nil {
					g.cancel()
					g.wg.Wait()
				}
			}()
			w.run(ctx)
		}(w)
	}
}
