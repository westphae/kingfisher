// kingfisher records IIO + GPS streams to a per-flight SQLite file and
// serves a mobile cockpit status UI. See plan in
// /home/eric/.claude/plans/this-is-a-project-glowing-steele.md.
package main

import (
	"context"
	"flag"
	"fmt"
	"log"
	"os"
	"os/signal"
	"runtime/debug"
	"strconv"
	"sync"
	"sync/atomic"
	"syscall"
	"time"

	"github.com/westphae/kingfisher/internal/clock"
	"github.com/westphae/kingfisher/internal/config"
	"github.com/westphae/kingfisher/internal/derive"
	"github.com/westphae/kingfisher/internal/gdl90"
	"github.com/westphae/kingfisher/internal/gps"
	"github.com/westphae/kingfisher/internal/live"
	"github.com/westphae/kingfisher/internal/oled"
	"github.com/westphae/kingfisher/internal/pod"
	"github.com/westphae/kingfisher/internal/sensors"
	"github.com/westphae/kingfisher/internal/store"
	"github.com/westphae/kingfisher/internal/system"
	"github.com/westphae/kingfisher/internal/ups"
	"github.com/westphae/kingfisher/internal/web"
)

// safeGo runs fn in a new goroutine that recovers from panics. A single
// bad worker (nil-map access in a derive loop, sensor read crash, etc.)
// should not take down the flight recorder mid-flight — the other
// workers keep recording. The panicking worker still exits; we don't try
// to restart it because its state may be unsafe to reuse.
//
// critical workers are the exception: hub and store_buffer have no
// redundancy and their silent death turns the recorder into a zombie that
// looks alive (green UI) while recording nothing or freezing the live feed.
// For those, after logging+recording the panic we os.Exit(1) so the
// supervisor (systemd) restarts the process onto a fresh flight DB — a
// clean crash is strictly better than a silent zombie for a data recorder.
func safeGo(wg *sync.WaitGroup, name string, critical bool, st *store.Store, fn func()) {
	wg.Add(1)
	go func() {
		defer wg.Done()
		defer func() {
			if r := recover(); r != nil {
				log.Printf("PANIC in %s: %v\n%s", name, r, debug.Stack())
				if st != nil {
					_ = st.SetMeta("panic_"+name, fmt.Sprintf("%v", r))
				}
				if critical {
					log.Printf("FATAL: critical worker %s died; exiting for supervisor restart", name)
					os.Exit(1)
				}
			}
		}()
		fn()
	}()
}

const version = "0.1.0"

func main() {
	cfgPath := flag.String("config", config.DefaultPath(), "path to JSON config")
	webDev := flag.Bool("web-dev", false, "serve cockpit UI from internal/web on disk (CSS/JS edits apply on browser refresh without rebuild)")
	webDevDir := flag.String("web-dev-dir", "", "path to internal/web for -web-dev (default: auto-detect from cwd)")
	flag.Parse()

	cfg, err := config.Load(*cfgPath)
	if err != nil {
		log.Fatalf("config: %v", err)
	}
	holder := config.NewHolder(*cfgPath, cfg)

	startupClock := gps.ProbeStartupClock(context.Background(), cfg.GPSDAddr)
	if startupClock.Fallback {
		log.Printf("clock: startup fell back to local wall time: %s", startupClock.Summary())
	} else {
		log.Printf("clock: startup assessment: %s", startupClock.Summary())
	}

	// The wall clock is trusted when the RTC held time across boot or chrony
	// has already synced. Otherwise (dead/unseated RTC battery, no sync yet)
	// the year check inside Open can be fooled by systemd's clock-epoch floor,
	// so force the NOTIME fallback name explicitly.
	clockTrusted := clock.QueryRTC().HeldTimeAtBoot != "no" ||
		clock.QueryDiscipline(context.Background()).Synced
	if !clockTrusted {
		log.Printf("clock: RTC lost time at boot and chrony not yet synced — flight DB gets a NOTIME fallback name")
	}
	st, err := store.OpenWithClockTrust(cfg.DBDir, cfg.Aircraft, clockTrusted)
	if err != nil {
		log.Fatalf("store: %v", err)
	}
	// Shutdown ordering: buf.Run is one of the workers in wg, so wg.Wait()
	// below blocks until its final Flush() returns. Only after that does
	// this deferred st.Close() run, which means flushed rows reach disk
	// (via the WAL checkpoint in Close) before the DB handle is released.
	// Do not reorder these.
	defer st.Close()
	// Finalize any WAL/SHM sidecars left by an earlier ungraceful stop, skipping
	// the DB we just opened. Non-fatal: a stray sidecar must never block startup.
	if err := store.SweepSidecars(cfg.DBDir, st.Path()); err != nil {
		log.Printf("store: sweep sidecars: %v", err)
	}
	log.Printf("kingfisher v%s flight DB: %s", version, st.Path())
	if err := st.SetMeta("clock_startup_state", startupClock.State); err != nil {
		log.Printf("store: clock_startup_state: %v", err)
	}
	if err := st.SetMeta("clock_startup_fallback", strconv.FormatBool(startupClock.Fallback)); err != nil {
		log.Printf("store: clock_startup_fallback: %v", err)
	}
	if startupClock.Reason != "" {
		if err := st.SetMeta("clock_startup_reason", startupClock.Reason); err != nil {
			log.Printf("store: clock_startup_reason: %v", err)
		}
	}
	if startupClock.HasFix {
		offsetMs := fmt.Sprintf("%.1f", float64(startupClock.Offset)/float64(time.Millisecond))
		if err := st.SetMeta("clock_startup_offset_ms", offsetMs); err != nil {
			log.Printf("store: clock_startup_offset_ms: %v", err)
		}
	}
	for k, v := range clock.StartupMeta(clock.QueryDiscipline(context.Background())) {
		if err := st.SetMeta(k, v); err != nil {
			log.Printf("store: %s: %v", k, err)
		}
	}
	for k, v := range clock.RTCStartupMeta(clock.QueryRTC()) {
		if err := st.SetMeta(k, v); err != nil {
			log.Printf("store: %s: %v", k, err)
		}
	}
	if err := st.WriteSession(cfg.Aircraft, cfg.AircraftName, cfg.Notes, version); err != nil {
		log.Printf("store: write session: %v", err)
	}

	flushInterval := time.Duration(cfg.FlushSeconds) * time.Second
	if flushInterval <= 0 {
		flushInterval = 5 * time.Second
	}
	buf := store.NewBuffer(st, flushInterval)

	hub := live.NewHub()

	log.Printf("sensors: opening IIO devices…")
	readers, err := sensors.Open()
	if err != nil {
		log.Printf("sensors: %v", err)
	}
	log.Printf("sensors: %d device(s) discovered", len(readers))

	registry := sensors.NewRegistry()

	gpsClient := gps.New(cfg.GPSDAddr, hub, buf, func() float64 { return holder.Get().GPS.RateHz }, startupClock)
	gpsClient.SetHolder(holder)
	buf.SetAccept(func(device string) bool { return !holder.Get().StreamRemoved(device) })

	autoNudger := clock.NewAutoNudger(
		func() config.Clock { return holder.Get().Clock },
		func() string { return holder.Get().Clock.ResyncHelper },
		func() gps.ClockStatus { return gpsClient.ClockStatus() },
		st,
	)

	var podClient *pod.Client
	podAddr := cfg.PodListenAddr()
	if podAddr != "" {
		t, err := pod.ListenUDP(podAddr)
		if err != nil {
			log.Printf("pod: %v (continuing without pod)", err)
		} else {
			podClient = pod.New(podAddr, t, hub, buf, st, registry, holder)
			log.Printf("pod: listening on %s", podAddr)
		}
	}

	ctx, cancel := context.WithCancel(context.Background())
	stop := make(chan struct{})
	var powerOffAfterExit atomic.Bool
	var shutdownOnce sync.Once
	requestShutdown := func(powerOff bool) {
		if powerOff {
			powerOffAfterExit.Store(true)
		}
		shutdownOnce.Do(func() {
			log.Printf("shutdown requested")
			cancel()
			close(stop)
		})
	}
	go func() {
		c := make(chan os.Signal, 1)
		signal.Notify(c, os.Interrupt, syscall.SIGTERM)
		<-c
		requestShutdown(false)
	}()

	// Compass stays wired even when disabled so a later config enable
	// resumes without a restart. The derive loop pauses while removed.
	compassEngine := derive.CompassFromHub(ctx, holder, hub, gpsClient, buf)

	devRoot := ""
	if *webDev {
		devRoot = *webDevDir
		if devRoot == "" {
			devRoot = web.FindDevWebRoot(".")
		}
		if devRoot == "" {
			log.Fatal("web-dev: could not find internal/web (set -web-dev-dir explicitly)")
		}
	}

	gdl90BC := gdl90.Run(ctx, stop, holder, hub, gpsClient)

	// UPS monitor always runs so ups.enabled can pause and resume live.
	// The X1200 path stays behind that flag.
	upsMon := ups.New(holder, hub, buf, st)

	srv, err := web.New(holder, hub, st, buf, gpsClient, podClient, registry, compassEngine, autoNudger, upsMon, requestShutdown, devRoot, gdl90BC)
	if err != nil {
		log.Fatalf("web: %v", err)
	}

	var wg sync.WaitGroup
	// hub and store_buffer are critical: their silent death zombifies the
	// recorder, so a panic there is fatal (systemd restarts). All others
	// are isolated — losing one source/derived stream still records the rest.
	safeGo(&wg, "hub", true, st, func() { hub.Run(stop) })
	safeGo(&wg, "store_buffer", true, st, func() { buf.Run(stop) })
	safeGo(&wg, "gps", false, st, func() { gpsClient.Run(stop) })
	safeGo(&wg, "clock_auto_nudge", false, st, func() { autoNudger.Run(ctx, stop) })
	safeGo(&wg, "clock_watcher", false, st, func() { clock.NewWatcher(st).Run(ctx, stop) })
	if podClient != nil {
		safeGo(&wg, "pod", false, st, func() { podClient.Run(stop) })
	}
	safeGo(&wg, "derive_altitude", false, st, func() { derive.AltitudeFromHub(ctx, holder, hub, buf, st) })
	safeGo(&wg, "derive_airspeed", false, st, func() { derive.AirspeedFromHub(ctx, holder, hub, buf) })
	safeGo(&wg, "derive_declination", false, st, func() { derive.DeclinationFromGPS(ctx, holder, gpsClient, hub, buf) })
	safeGo(&wg, "derive_ahrs", false, st, func() { derive.AHRSFromHub(ctx, holder, cfg.AHRS.RateHz, hub, gpsClient, buf) })
	safeGo(&wg, "forget_removed", false, st, func() { forgetRemovedStreams(ctx, stop, holder, hub) })
	safeGo(&wg, "sensors", false, st, func() { sensors.Run(ctx, holder, readers, hub, buf, st, registry) })
	safeGo(&wg, "system", false, st, func() { system.Run(ctx, holder, hub, buf, st, stop) })
	safeGo(&wg, "ups", false, st, func() { upsMon.Run(ctx, stop) })
	safeGo(&wg, "oled", false, st, func() {
		oled.Run(ctx, oled.Sources{
			Holder: holder,
			Hub:    hub,
			Buf:    buf,
			Store:  st,
			GPS:    gpsClient,
			Pod:    podClient,
			UPS:    upsMon,
		}, stop)
	})
	safeGo(&wg, "web", false, st, func() {
		if err := srv.Run(cfg.HTTPAddr, stop); err != nil {
			log.Printf("web: %v", err)
		}
	})

	wg.Wait()
	log.Printf("kingfisher: shutdown complete")
	if powerOffAfterExit.Load() {
		helper := holder.Get().Clock.PoweroffHelper
		log.Printf("power off: running %s", helper)
		if err := clock.PowerOff(context.Background(), helper); err != nil {
			log.Printf("power off: %v", err)
		}
	}
}

// forgetRemovedStreams drops hub samples for streams config has turned off
// so derived inputs, health, and the live UI do not keep a stale reading.
func forgetRemovedStreams(ctx context.Context, stop <-chan struct{}, holder *config.Holder, hub *live.Hub) {
	reload := holder.Subscribe()
	forget := func() {
		cfg := holder.Get()
		for name := range hub.SnapshotNow().Devices {
			if cfg.StreamRemoved(name) {
				hub.Forget(name)
			}
		}
		for kernel, d := range cfg.Devices {
			stream := d.StreamName(kernel)
			if cfg.StreamRemoved(stream) {
				hub.Forget(stream)
			}
			if cfg.StreamRemoved(kernel) {
				hub.Forget(kernel)
			}
		}
	}
	for {
		select {
		case <-ctx.Done():
			return
		case <-stop:
			return
		case <-reload:
			forget()
		}
	}
}
