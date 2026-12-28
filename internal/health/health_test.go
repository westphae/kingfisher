package health

import (
	"strings"
	"testing"
	"time"

	"github.com/westphae/kingfisher/internal/clock"
	"github.com/westphae/kingfisher/internal/config"
	"github.com/westphae/kingfisher/internal/gps"
	"github.com/westphae/kingfisher/internal/live"
	"github.com/westphae/kingfisher/internal/pod"
	"github.com/westphae/kingfisher/internal/store"
	"github.com/westphae/kingfisher/internal/ups"
)

func check(r Report, id string) Check {
	for _, c := range r.Checks {
		if c.ID == id {
			return c
		}
	}
	return Check{}
}

func TestPPS_steeringOK(t *testing.T) {
	r := Evaluate(GatherIn{
		Clock: clock.DisciplineStatus{
			Available: true, Synced: true, Source: clock.SourcePPS, PPSPresent: true, PPSSteering: true,
		},
		GPSFix:   gps.Fix{HasFix: true, Mode: 3},
		GPSClock: gps.ClockStatus{HasFix: true, Fresh: true},
	})
	if c := check(r, "pps"); c.Level != LevelOK {
		t.Fatalf("pps=%+v", c)
	}
}

func TestPPS_gpsOnlyWarn(t *testing.T) {
	r := Evaluate(GatherIn{
		Clock: clock.DisciplineStatus{
			Available: true, Synced: true, Source: clock.SourceGPS, PPSPresent: true, PPSSteering: false,
		},
		GPSFix:   gps.Fix{HasFix: true, Mode: 3},
		GPSClock: gps.ClockStatus{HasFix: true, Fresh: true},
	})
	if c := check(r, "pps"); c.Level != LevelWarn || c.Detail != "GPS only" {
		t.Fatalf("pps=%+v", c)
	}
}

func TestPPS_unsyncedFail(t *testing.T) {
	r := Evaluate(GatherIn{
		Clock: clock.DisciplineStatus{
			Available: true, Synced: false, PPSPresent: true, PPSState: clock.SourceStateError,
		},
	})
	if c := check(r, "pps"); c.Level != LevelFail {
		t.Fatalf("pps=%+v", c)
	}
}

func TestGPS_noFixFail_2DWarn(t *testing.T) {
	r := Evaluate(GatherIn{})
	if c := check(r, "gps"); c.Level != LevelFail {
		t.Fatalf("no fix: %+v", c)
	}
	r = Evaluate(GatherIn{
		GPSFix:   gps.Fix{HasFix: true, Mode: 2},
		GPSClock: gps.ClockStatus{HasFix: true, Fresh: true},
		Clock:    clock.DisciplineStatus{Available: true, Synced: true, PPSSteering: true},
	})
	if c := check(r, "gps"); c.Level != LevelWarn || c.Detail != "2D" {
		t.Fatalf("2D: %+v", c)
	}
}

func TestPOD_burstQuietOK_lostFail(t *testing.T) {
	r := Evaluate(GatherIn{
		Pod:    pod.LinkStats{Enabled: true, PowerMode: "burst", BurstQuiet: true},
		Clock:  clock.DisciplineStatus{Available: true, Synced: true, PPSSteering: true},
		GPSFix: gps.Fix{HasFix: true, Mode: 3}, GPSClock: gps.ClockStatus{HasFix: true, Fresh: true},
	})
	if c := check(r, "pod"); c.Level != LevelOK {
		t.Fatalf("burst quiet: %+v", c)
	}
	r = Evaluate(GatherIn{
		Pod:    pod.LinkStats{Enabled: true, BurstLost: true, PowerMode: "burst"},
		Clock:  clock.DisciplineStatus{Available: true, Synced: true, PPSSteering: true},
		GPSFix: gps.Fix{HasFix: true, Mode: 3}, GPSClock: gps.ClockStatus{HasFix: true, Fresh: true},
	})
	if c := check(r, "pod"); c.Level != LevelFail || c.Detail != "lost" {
		t.Fatalf("burst lost: %+v", c)
	}
}

func TestSYS_undervoltNowFail_stickyWarn(t *testing.T) {
	now := time.Now()
	r := Evaluate(GatherIn{
		Now: now,
		Hub: live.Snapshot{ServerTsNs: now.UnixNano(), Devices: map[string]live.Sample{
			"system": {Device: "system", TsNs: now.UnixNano(), Values: map[string]float64{"undervolt_now": 1}},
		}},
		Clock:  clock.DisciplineStatus{Available: true, Synced: true, PPSSteering: true},
		GPSFix: gps.Fix{HasFix: true, Mode: 3}, GPSClock: gps.ClockStatus{HasFix: true, Fresh: true},
	})
	if c := check(r, "sys"); c.Level != LevelFail {
		t.Fatalf("undervolt now: %+v", c)
	}
	r = Evaluate(GatherIn{
		Now: now,
		Hub: live.Snapshot{ServerTsNs: now.UnixNano(), Devices: map[string]live.Sample{
			"system": {Device: "system", TsNs: now.UnixNano(), Values: map[string]float64{"undervolt_since_boot": 1}},
		}},
		Clock:  clock.DisciplineStatus{Available: true, Synced: true, PPSSteering: true},
		GPSFix: gps.Fix{HasFix: true, Mode: 3}, GPSClock: gps.ClockStatus{HasFix: true, Fresh: true},
	})
	if c := check(r, "sys"); c.Level != LevelWarn {
		t.Fatalf("sticky: %+v", c)
	}
}

func upsOn() *config.Config {
	cfg := config.Defaults()
	cfg.UPS.Enabled = true
	return cfg
}

func TestUPS_acOK_lowFail(t *testing.T) {
	r := Evaluate(GatherIn{
		Cfg:      upsOn(),
		UPS:      ups.Snapshot{Enabled: true, Present: true, PLDOk: true, ACOk: true},
		UPSWarnS: 1800,
		Clock:    clock.DisciplineStatus{Available: true, Synced: true, PPSSteering: true},
		GPSFix:   gps.Fix{HasFix: true, Mode: 3}, GPSClock: gps.ClockStatus{HasFix: true, Fresh: true},
	})
	if c := check(r, "ups"); c.Level != LevelOK {
		t.Fatalf("AC: %+v", c)
	}
	r = Evaluate(GatherIn{
		Cfg:      upsOn(),
		UPS:      ups.Snapshot{Enabled: true, Present: true, PLDOk: true, ACOk: false, TimeRemainingS: 600},
		UPSWarnS: 1800,
		Clock:    clock.DisciplineStatus{Available: true, Synced: true, PPSSteering: true},
		GPSFix:   gps.Fix{HasFix: true, Mode: 3}, GPSClock: gps.ClockStatus{HasFix: true, Fresh: true},
	})
	if c := check(r, "ups"); c.Level != LevelFail {
		t.Fatalf("low: %+v", c)
	}
	if r.Energy.UPS != "10m" {
		t.Fatalf("energy UPS=%q", r.Energy.UPS)
	}
}

func TestREC_pausedWarn_diskFail(t *testing.T) {
	r := Evaluate(GatherIn{
		Recording: store.RecordingState{Paused: true},
		Clock:     clock.DisciplineStatus{Available: true, Synced: true, PPSSteering: true},
		GPSFix:    gps.Fix{HasFix: true, Mode: 3}, GPSClock: gps.ClockStatus{HasFix: true, Fresh: true},
	})
	if c := check(r, "rec"); c.Level != LevelWarn {
		t.Fatalf("paused: %+v", c)
	}
	low := int64(100)
	r = Evaluate(GatherIn{
		DiskFree: &low,
		Clock:    clock.DisciplineStatus{Available: true, Synced: true, PPSSteering: true},
		GPSFix:   gps.Fix{HasFix: true, Mode: 3}, GPSClock: gps.ClockStatus{HasFix: true, Fresh: true},
	})
	if c := check(r, "rec"); c.Level != LevelFail {
		t.Fatalf("disk: %+v", c)
	}
}

func TestMissing_enabledIIO_andDerivedOnlyIfInputsFresh(t *testing.T) {
	now := time.Now()
	cfg := config.Defaults()
	cfg.AHRS.Enabled = true
	cfg.Compass.Enabled = true
	cfg.Devices = map[string]config.Device{
		"icm45686-accel": {Enabled: true, SampleHz: 100},
	}
	r := Evaluate(GatherIn{
		Now: now, Cfg: cfg, IIONames: []string{"icm45686-accel"}, ExpectGPS: true,
		Clock:  clock.DisciplineStatus{Available: true, Synced: true, PPSSteering: true},
		GPSFix: gps.Fix{HasFix: true, Mode: 3}, GPSClock: gps.ClockStatus{HasFix: true, Fresh: true},
		Hub: live.Snapshot{ServerTsNs: now.UnixNano(), Devices: map[string]live.Sample{
			"gps":    {Device: "gps", TsNs: now.UnixNano(), Values: map[string]float64{"fix": 1}},
			"system": {Device: "system", TsNs: now.UnixNano(), Values: map[string]float64{"supply_v": 5}},
		}},
	})
	joined := strings.Join(r.Missing, ",")
	if !strings.Contains(joined, "icm45686-accel") {
		t.Fatalf("want missing accel, got %v", r.Missing)
	}
	if strings.Contains(joined, "ahrs") {
		t.Fatalf("ahrs should not be required without IMU: %v", r.Missing)
	}
	if strings.Contains(joined, "airspeed") {
		t.Fatalf("airspeed should not be required without ms4525: %v", r.Missing)
	}

	r = Evaluate(GatherIn{
		Now: now, Cfg: cfg, IIONames: []string{"icm45686-accel"},
		Clock:  clock.DisciplineStatus{Available: true, Synced: true, PPSSteering: true},
		GPSFix: gps.Fix{HasFix: true, Mode: 3}, GPSClock: gps.ClockStatus{HasFix: true, Fresh: true},
		Hub: live.Snapshot{ServerTsNs: now.UnixNano(), Devices: map[string]live.Sample{
			"icm45686-accel": {Device: "icm45686-accel", TsNs: now.UnixNano(), Values: map[string]float64{"accel_x": 0}},
			"system":         {Device: "system", TsNs: now.UnixNano(), Values: map[string]float64{"supply_v": 5}},
		}},
	})
	joined = strings.Join(r.Missing, ",")
	if !strings.Contains(joined, "ahrs") {
		t.Fatalf("ahrs required when IMU fresh: %v", r.Missing)
	}
}

func TestAlertLine_scrollsEachMissing(t *testing.T) {
	r := Report{Missing: []string{"bmp581", "ms4525"}}
	a, failA := AlertLine(r, 0)
	b, failB := AlertLine(r, 1)
	if !failA || !failB {
		t.Fatalf("fail flags a=%v b=%v", failA, failB)
	}
	// 12×16 glyphs fit 10 characters; "NO " leaves 7 for the name so
	// MMC5983 / BMP581 / MS4525 fit without the old MISS clip.
	if a != "NO BMP581" || b != "NO MS4525" {
		t.Fatalf("banner a=%q b=%q", a, b)
	}
	if AlertCount(r) != 2 {
		t.Fatalf("count %d", AlertCount(r))
	}
	if len(a) > 10 || len(b) > 10 {
		t.Fatalf("banner wider than the panel: %q %q", a, b)
	}
}

func TestAlertLine_podFailCollapsesToNoPod(t *testing.T) {
	r := Report{
		Checks: []Check{
			{ID: "pod", Label: "POD", Level: LevelFail, Detail: "protect"},
			{ID: "gps", Label: "GPS", Level: LevelOK, Detail: "3D"},
		},
		Missing: []string{"bmp581", "mmc5983", "ms4525", "bq27441", "icm45686-accel"},
	}
	if AlertCount(r) != 2 {
		t.Fatalf("want NO POD + cabin miss, got %d: %#v", AlertCount(r), alertList(r))
	}
	a, failA := AlertLine(r, 0)
	b, failB := AlertLine(r, 1)
	if !failA || !failB {
		t.Fatalf("fail flags a=%v b=%v", failA, failB)
	}
	if a != "NO POD" {
		t.Fatalf("pod banner=%q", a)
	}
	if b != "NO ICM4568" { // 10-char panel truncates "NO ICM45686-…"
		t.Fatalf("cabin miss banner=%q", b)
	}
}

func TestMissing_wingChipsOnlyWhilePodReachable(t *testing.T) {
	now := time.Now()
	cfg := config.Defaults()
	cfg.Devices = map[string]config.Device{
		"bmp581":  {Enabled: true, SampleHz: 20},
		"mmc5983": {Enabled: true, SampleHz: 20},
		"bmp580":  {Enabled: true, SampleHz: 20},
	}
	podDevs := []string{"bmp581", "mmc5983", "ms4525", "bq27441"}

	// Protect / powered down: config still lists wing chips, but they must
	// not appear as individual misses — the POD check covers the tree.
	r := Evaluate(GatherIn{
		Now: now, Cfg: cfg, PodDevices: podDevs,
		Pod:    pod.LinkStats{Enabled: true, ProtectSleep: true, PowerMode: "protect"},
		Clock:  clock.DisciplineStatus{Available: true, Synced: true, PPSSteering: true},
		GPSFix: gps.Fix{HasFix: true, Mode: 3}, GPSClock: gps.ClockStatus{HasFix: true, Fresh: true},
		Hub: live.Snapshot{ServerTsNs: now.UnixNano(), Devices: map[string]live.Sample{
			"system": {Device: "system", TsNs: now.UnixNano(), Values: map[string]float64{"supply_v": 5}},
		}},
		IIONames: []string{"bmp580"},
	})
	hasMiss := func(name string) bool {
		for _, m := range r.Missing {
			if m == name {
				return true
			}
		}
		return false
	}
	for _, wing := range podDevs {
		if hasMiss(wing) {
			t.Fatalf("wing %s should not be missing while pod is down: %v", wing, r.Missing)
		}
	}
	// Cabin baro is expected via IIO bmp580 → bmp581@hub and is absent here.
	if !hasMiss("bmp581@hub") {
		t.Fatalf("want cabin baro missing, got %v", r.Missing)
	}
	text, _ := AlertLine(r, 0)
	if text != "NO POD" {
		t.Fatalf("banner=%q want NO POD first (missing=%v)", text, r.Missing)
	}

	// Link up but sensors silent: each wing chip is its own NO line.
	r = Evaluate(GatherIn{
		Now: now, Cfg: cfg, PodDevices: podDevs,
		Pod:    pod.LinkStats{Enabled: true, Connected: true},
		Clock:  clock.DisciplineStatus{Available: true, Synced: true, PPSSteering: true},
		GPSFix: gps.Fix{HasFix: true, Mode: 3}, GPSClock: gps.ClockStatus{HasFix: true, Fresh: true},
		Hub: live.Snapshot{ServerTsNs: now.UnixNano(), Devices: map[string]live.Sample{
			"system":     {Device: "system", TsNs: now.UnixNano(), Values: map[string]float64{"supply_v": 5}},
			"bmp581@hub": {Device: "bmp581@hub", TsNs: now.UnixNano(), Values: map[string]float64{"static_pressure_pa": 1}},
		}},
		IIONames: []string{"bmp580"},
	})
	for _, wing := range []string{"bmp581", "mmc5983", "ms4525", "bq27441"} {
		if !hasMiss(wing) {
			t.Fatalf("want missing %s while pod up, got %v", wing, r.Missing)
		}
	}
	if hasMiss("bmp581@hub") {
		t.Fatalf("hub baro should be fresh: %v", r.Missing)
	}
}

func TestAlertLine_allOK_andMiss(t *testing.T) {
	now := time.Now()
	r := Evaluate(GatherIn{
		Now:    now,
		Clock:  clock.DisciplineStatus{Available: true, Synced: true, PPSSteering: true},
		GPSFix: gps.Fix{HasFix: true, Mode: 3}, GPSClock: gps.ClockStatus{HasFix: true, Fresh: true},
		Hub: live.Snapshot{ServerTsNs: now.UnixNano(), Devices: map[string]live.Sample{
			"system": {Device: "system", TsNs: now.UnixNano(), Values: map[string]float64{"supply_v": 5}},
		}},
	})
	text, fail := AlertLine(r, 0)
	if fail || text != "ALL OK" {
		t.Fatalf("got %q fail=%v worst=%+v", text, fail, r.Worst)
	}
}

func TestMissing_clockStepDoesNotDropLiveSensor(t *testing.T) {
	wall := time.Date(2026, 12, 20, 14, 48, 44, 0, time.UTC)
	cfg := config.Defaults()
	cfg.Devices = map[string]config.Device{
		"icm45686-accel": {Enabled: true, SampleHz: 25},
		"bmp580":         {Enabled: true, SampleHz: 10},
	}
	mono := int64(24 * time.Second)
	step := 21287*time.Second + 158*time.Millisecond
	liveHub := live.Snapshot{
		ServerTsNs:   wall.Add(step).UnixNano(),
		ServerMonoNs: mono,
		Devices: map[string]live.Sample{
			// ICM timestamps stuck on the pre-step epoch, but samples
			// are still arriving (RecvMonoNs is current). CLOCK_MONOTONIC
			// does not follow the wall-clock step.
			"icm45686-accel": {
				Device: "icm45686-accel", TsNs: wall.UnixNano(), RecvMonoNs: mono,
				Values: map[string]float64{"accel_x": 0},
			},
			"bmp581@hub": {
				Device: "bmp581@hub", TsNs: wall.Add(step).UnixNano(), RecvMonoNs: mono,
				Values: map[string]float64{"static_pressure_pa": 1},
			},
			"system": {
				Device: "system", TsNs: wall.Add(step).UnixNano(), RecvMonoNs: mono,
				Values: map[string]float64{"supply_v": 5},
			},
		},
	}
	r := Evaluate(GatherIn{
		Now: wall.Add(step), NowMonoNs: mono,
		Cfg: cfg, IIONames: []string{"icm45686-accel", "bmp580"},
		Clock:  clock.DisciplineStatus{Available: true, Synced: true, PPSSteering: true},
		GPSFix: gps.Fix{HasFix: true, Mode: 3}, GPSClock: gps.ClockStatus{HasFix: true, Fresh: true},
		Hub: liveHub,
	})
	for _, name := range r.Missing {
		if name == "icm45686-accel" || name == "bmp581@hub" {
			t.Fatalf("live sensor marked missing after clock step: %v", r.Missing)
		}
	}

	// Backward step: wall jumps behind the last sample timestamp.
	back := -90 * time.Second
	liveHub.ServerTsNs = wall.Add(back).UnixNano()
	liveHub.ServerMonoNs = mono
	liveHub.Devices["icm45686-accel"] = live.Sample{
		Device: "icm45686-accel", TsNs: wall.UnixNano(), RecvMonoNs: mono,
		Values: map[string]float64{"accel_x": 0},
	}
	r = Evaluate(GatherIn{
		Now: wall.Add(back), NowMonoNs: mono,
		Cfg: cfg, IIONames: []string{"icm45686-accel"},
		Clock:  clock.DisciplineStatus{Available: true, Synced: true, PPSSteering: true},
		GPSFix: gps.Fix{HasFix: true, Mode: 3}, GPSClock: gps.ClockStatus{HasFix: true, Fresh: true},
		Hub: liveHub,
	})
	for _, name := range r.Missing {
		if name == "icm45686-accel" {
			t.Fatalf("backward step marked live ICM missing: %v", r.Missing)
		}
	}
}

func TestMissing_receiveStallAndDisconnect(t *testing.T) {
	now := time.Date(2026, 12, 20, 20, 43, 30, 0, time.UTC)
	cfg := config.Defaults()
	cfg.Devices = map[string]config.Device{
		"icm45686-accel": {Enabled: true, SampleHz: 25},
	}
	mono := int64(100 * time.Second)
	r := Evaluate(GatherIn{
		Now: now, NowMonoNs: mono,
		Cfg: cfg, IIONames: []string{"icm45686-accel"},
		Clock:  clock.DisciplineStatus{Available: true, Synced: true, PPSSteering: true},
		GPSFix: gps.Fix{HasFix: true, Mode: 3}, GPSClock: gps.ClockStatus{HasFix: true, Fresh: true},
		Hub: live.Snapshot{ServerTsNs: now.UnixNano(), ServerMonoNs: mono, Devices: map[string]live.Sample{
			"icm45686-accel": {
				Device: "icm45686-accel", TsNs: now.UnixNano(),
				RecvMonoNs: mono - int64(5*time.Second),
				Values:     map[string]float64{"accel_x": 0},
			},
			"system": {Device: "system", TsNs: now.UnixNano(), RecvMonoNs: mono, Values: map[string]float64{"supply_v": 5}},
		}},
	})
	found := false
	for _, name := range r.Missing {
		if name == "icm45686-accel" {
			found = true
		}
	}
	if !found {
		t.Fatalf("stalled ICM should be missing, got %v", r.Missing)
	}

	// Disconnect: device never published.
	r = Evaluate(GatherIn{
		Now: now, NowMonoNs: mono,
		Cfg: cfg, IIONames: []string{"icm45686-accel"},
		Clock:  clock.DisciplineStatus{Available: true, Synced: true, PPSSteering: true},
		GPSFix: gps.Fix{HasFix: true, Mode: 3}, GPSClock: gps.ClockStatus{HasFix: true, Fresh: true},
		Hub: live.Snapshot{ServerTsNs: now.UnixNano(), ServerMonoNs: mono, Devices: map[string]live.Sample{
			"system": {Device: "system", TsNs: now.UnixNano(), RecvMonoNs: mono, Values: map[string]float64{"supply_v": 5}},
		}},
	})
	found = false
	for _, name := range r.Missing {
		if name == "icm45686-accel" {
			found = true
		}
	}
	if !found {
		t.Fatalf("absent ICM should be missing, got %v", r.Missing)
	}
}

func TestMissing_reconnectFreshReceive(t *testing.T) {
	now := time.Date(2026, 12, 20, 20, 44, 0, 0, time.UTC)
	cfg := config.Defaults()
	cfg.Devices = map[string]config.Device{
		"icm45686-accel": {Enabled: true, SampleHz: 25},
	}
	mono := int64(200 * time.Second)
	r := Evaluate(GatherIn{
		Now: now, NowMonoNs: mono,
		Cfg: cfg, IIONames: []string{"icm45686-accel"},
		Clock:  clock.DisciplineStatus{Available: true, Synced: true, PPSSteering: true},
		GPSFix: gps.Fix{HasFix: true, Mode: 3}, GPSClock: gps.ClockStatus{HasFix: true, Fresh: true},
		Hub: live.Snapshot{ServerTsNs: now.UnixNano(), ServerMonoNs: mono, Devices: map[string]live.Sample{
			"icm45686-accel": {
				Device: "icm45686-accel", TsNs: now.UnixNano(), RecvMonoNs: mono,
				Values: map[string]float64{"accel_x": 0},
			},
			"system": {Device: "system", TsNs: now.UnixNano(), RecvMonoNs: mono, Values: map[string]float64{"supply_v": 5}},
		}},
	})
	for _, name := range r.Missing {
		if name == "icm45686-accel" {
			t.Fatalf("reconnected ICM should be fresh: %v", r.Missing)
		}
	}
}

func TestRemovedUPS_omitsGlyphEnergyAndMissing(t *testing.T) {
	now := time.Now()
	cfg := config.Defaults() // ups absent/disabled
	r := Evaluate(GatherIn{
		Now: now, Cfg: cfg, ExpectGPS: true,
		Clock:  clock.DisciplineStatus{Available: true, Synced: true, PPSSteering: true},
		GPSFix: gps.Fix{HasFix: true, Mode: 3}, GPSClock: gps.ClockStatus{HasFix: true, Fresh: true},
		UPS: ups.Snapshot{Enabled: false},
		Hub: live.Snapshot{ServerTsNs: now.UnixNano(), Devices: map[string]live.Sample{
			"gps":    {Device: "gps", TsNs: now.UnixNano(), Values: map[string]float64{"fix": 1}},
			"system": {Device: "system", TsNs: now.UnixNano(), Values: map[string]float64{"supply_v": 5}},
		}},
	})
	if c := check(r, "ups"); c.ID != "" {
		t.Fatalf("disabled UPS still has a glyph: %+v", c)
	}
	if r.Energy.UPS != "" {
		t.Fatalf("disabled UPS energy=%q", r.Energy.UPS)
	}
	for _, name := range r.Missing {
		if name == "ups" {
			t.Fatalf("disabled UPS listed missing: %v", r.Missing)
		}
	}
}

func TestEnabledUPS_absentGaugeStillReported(t *testing.T) {
	r := Evaluate(GatherIn{
		Cfg:    upsOn(),
		UPS:    ups.Snapshot{Enabled: true, Present: false},
		Clock:  clock.DisciplineStatus{Available: true, Synced: true, PPSSteering: true},
		GPSFix: gps.Fix{HasFix: true, Mode: 3}, GPSClock: gps.ClockStatus{HasFix: true, Fresh: true},
	})
	if c := check(r, "ups"); c.Level != LevelFail || c.Detail != "no gauge" {
		t.Fatalf("enabled missing UPS: %+v", c)
	}
}

func TestMissing_disabledIIOOmitted_enabledUnpluggedKept(t *testing.T) {
	now := time.Now()
	cfg := config.Defaults()
	cfg.Devices = map[string]config.Device{
		"bmp280":         {Enabled: false},
		"icm45686-accel": {Enabled: true, SampleHz: 25},
		"bmp580":         {Enabled: true, SampleHz: 10},
	}
	r := Evaluate(GatherIn{
		Now: now, Cfg: cfg,
		IIONames: []string{"bmp280", "icm45686-accel", "bmp580"},
		Clock:    clock.DisciplineStatus{Available: true, Synced: true, PPSSteering: true},
		GPSFix:   gps.Fix{HasFix: true, Mode: 3}, GPSClock: gps.ClockStatus{HasFix: true, Fresh: true},
		Hub: live.Snapshot{ServerTsNs: now.UnixNano(), Devices: map[string]live.Sample{
			"system": {Device: "system", TsNs: now.UnixNano(), Values: map[string]float64{"supply_v": 5}},
		}},
	})
	joined := strings.Join(r.Missing, ",")
	if strings.Contains(joined, "bmp280") {
		t.Fatalf("disabled bmp280 should not be missing: %v", r.Missing)
	}
	if !strings.Contains(joined, "icm45686-accel") || !strings.Contains(joined, "bmp581@hub") {
		t.Fatalf("enabled unplugged sensors should stay missing: %v", r.Missing)
	}
}

func TestFormatHours(t *testing.T) {
	if got := formatHours(4.1 * 3600); got != "4.1h" {
		t.Fatalf("got %q", got)
	}
	if got := formatHours(12 * 60); got != "12m" {
		t.Fatalf("got %q", got)
	}
}
