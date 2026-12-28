package oled

import (
	"strings"
	"testing"
	"time"

	"github.com/westphae/kingfisher/internal/clock"
	"github.com/westphae/kingfisher/internal/config"
	"github.com/westphae/kingfisher/internal/gps"
	"github.com/westphae/kingfisher/internal/health"
	"github.com/westphae/kingfisher/internal/live"
)

func healthyReport() health.Report {
	now := time.Now()
	ns := now.UnixNano()
	return health.Evaluate(health.GatherIn{
		Now:      now,
		Clock:    clock.DisciplineStatus{Available: true, Synced: true, PPSSteering: true},
		GPSFix:   gps.Fix{HasFix: true, Mode: 3},
		GPSClock: gps.ClockStatus{HasFix: true, Fresh: true},
		Hub: live.Snapshot{ServerTsNs: ns, Devices: map[string]live.Sample{
			"system": {Device: "system", TsNs: ns, Values: map[string]float64{"supply_v": 5}},
		}},
	})
}

func TestRender_allOKHasAlertAndGlyphs(t *testing.T) {
	f := Render(View{
		Health:    healthyReport(),
		ClockHHMM: "14:32",
		Tail:      "N123KF",
	})
	dump := f.Dump()
	if !strings.Contains(dump, "#") {
		t.Fatal("empty frame")
	}
	if !f.RowHasPixels(0, 7) {
		t.Fatal("glyph row empty")
	}
	if !f.RowHasPixels(24, 39) {
		t.Fatal("alert row empty")
	}
	if !f.RowHasPixels(56, 63) {
		t.Fatal("footer empty")
	}
}

func TestRender_failInvertsAlertBand(t *testing.T) {
	rep := health.Evaluate(health.GatherIn{}) // no GPS → fail
	ok := Render(View{Health: healthyReport()})
	rev := Render(View{Health: rep, AlertFlash: true})
	norm := Render(View{Health: rep, AlertFlash: false})
	if !rev.RowHasPixels(22, 39) {
		t.Fatal("fail alert empty")
	}
	// Reverse phase fills the band; normal phase is just the text.
	var nOK, nRev, nNorm int
	for y := 22; y <= 39; y++ {
		for x := 0; x < width; x++ {
			p, bit := y/8, byte(1)<<uint(y%8)
			if ok.Pages[p][x]&bit != 0 {
				nOK++
			}
			if rev.Pages[p][x]&bit != 0 {
				nRev++
			}
			if norm.Pages[p][x]&bit != 0 {
				nNorm++
			}
		}
	}
	if nRev <= nOK {
		t.Fatalf("expected filled fail band (rev=%d ok=%d)", nRev, nOK)
	}
	if nNorm >= nRev {
		t.Fatalf("normal flash phase should not fill band (norm=%d rev=%d)", nNorm, nRev)
	}
}

func TestFormatCycle(t *testing.T) {
	hub := live.Snapshot{Devices: map[string]live.Sample{
		"airspeed": {Values: map[string]float64{"ias_kt": 142.2, "tas_kt": 150}},
		"ahrs": {Values: map[string]float64{
			"roll": -1.2, "pitch": 3.5, "yaw": 187, "g_load": 1.02,
			"slip_skid": 0.1, "turn_rate_deg_s": 2.5,
		}},
		"bmp581":     {Values: map[string]float64{"static_pressure_pa": 101325, "static_temp_c": 18.4}},
		"bmp581@hub": {Values: map[string]float64{"static_pressure_pa": 100599, "static_temp_c": 26.2}},
		"gps":        {Values: map[string]float64{"sats": 12, "gs": 50, "track": 270}},
		"compass":    {Values: map[string]float64{"heading_mag_deg": 265, "heading_true_deg": 270}},
	}}
	cases := []struct {
		dev, ch, want string
	}{
		{"airspeed", "ias_kt", "IAS 142 KT"},
		{"airspeed", "tas_kt", "TAS 150 KT"},
		{"ahrs", "roll", "ROLL -1 DEG"},
		{"ahrs", "pitch", "PITCH 4 DEG"},
		{"ahrs", "yaw", "YAW 187 DEG"},
		{"ahrs", "g_load", "G 1.02"},
		{"ahrs", "slip_skid", "SLIP 0.10"},
		{"ahrs", "turn_rate_deg_s", "TURN 2.5 /S"},
		{"bmp581", "static_pressure_pa", "POD P 29.92 IN"},
		{"bmp581", "static_temp_c", "POD T 18C"},
		{"bmp581@hub", "static_pressure_pa", "HUB P 29.71 IN"},
		{"bmp581@hub", "static_temp_c", "HUB T 26C"},
		{"gps", "sats", "SATS 12"},
		{"gps", "gs", "GS 97 KT"},
		{"gps", "track", "TRK 270 DEG"},
		{"compass", "heading_mag_deg", "HDG 265 DEG"},
		{"compass", "heading_true_deg", "THDG 270 DEG"},
	}
	for _, tc := range cases {
		got := FormatCycle(hub, config.OLEDCycleItem{Device: tc.dev, Channel: tc.ch})
		if got != tc.want {
			t.Errorf("%s.%s: got %q want %q", tc.dev, tc.ch, got, tc.want)
		}
		if len(got) > 21 {
			t.Errorf("%s.%s: %q exceeds 21 chars", tc.dev, tc.ch, got)
		}
	}
}

func TestText6x8_knownGlyph(t *testing.T) {
	var f Frame
	f.Text6x8(0, 0, "A")
	if !f.RowHasPixels(0, 6) {
		t.Fatal("A produced no pixels")
	}
}

func TestDirtyPagesEqual(t *testing.T) {
	a := Render(View{Health: healthyReport(), ClockHHMM: "00:00"})
	b := Render(View{Health: healthyReport(), ClockHHMM: "00:00"})
	if a.Pages != b.Pages {
		t.Fatal("deterministic render")
	}
}

func TestFormatCycleCabinPressureInHg(t *testing.T) {
	hub := live.Snapshot{Devices: map[string]live.Sample{
		"bmp581@hub": {Values: map[string]float64{"static_pressure_pa": 100599, "static_temp_c": 26.2}},
		"press_alt":  {Values: map[string]float64{"pressure_alt_ft": 452}},
	}}
	got := FormatCycle(hub, config.OLEDCycleItem{Device: "bmp581@hub", Channel: "static_pressure_pa"})
	if got != "HUB P 29.71 IN" {
		t.Fatalf("pressure: got %q", got)
	}
	got = FormatCycle(hub, config.OLEDCycleItem{Device: "bmp581@hub", Channel: "static_temp_c"})
	if got != "HUB T 26C" {
		t.Fatalf("temp: got %q", got)
	}
	got = FormatCycle(hub, config.OLEDCycleItem{Device: "press_alt", Channel: "pressure_alt_ft"})
	if got != "PALT 452 FT" {
		t.Fatalf("palt: got %q", got)
	}
}

func TestPickCycle_skipsRemovedUPS(t *testing.T) {
	cfg := config.Defaults()
	hub := live.Snapshot{Devices: map[string]live.Sample{
		"press_alt": {Values: map[string]float64{"cabin_alt_ft": 198}},
	}}
	items := []config.OLEDCycleItem{
		{Device: "ups", Channel: "soc_pct"},
		{Device: "press_alt", Channel: "cabin_alt_ft"},
	}
	got := pickCycle(hub, items, 0, cfg)
	if !strings.Contains(got, "CALT") {
		t.Fatalf("stale ups cycle row should be skipped, got %q", got)
	}
	cfg.UPS.Enabled = true
	hub.Devices["ups"] = live.Sample{Values: map[string]float64{"soc_pct": 87}}
	got = pickCycle(hub, items, 0, cfg)
	if !strings.Contains(got, "UPS") {
		t.Fatalf("re-enabled ups cycle: %q", got)
	}
}

func energyRowPixels(f Frame) int {
	n := 0
	for y := 10; y <= 17; y++ {
		for x := 64; x < width; x++ {
			p, bit := y/8, byte(1)<<uint(y%8)
			if f.Pages[p][x]&bit != 0 {
				n++
			}
		}
	}
	return n
}

func TestRender_disabledUPSOmitsEnergy(t *testing.T) {
	rep := healthyReport()
	if rep.Energy.UPS != "" {
		t.Fatalf("default health energy UPS=%q", rep.Energy.UPS)
	}
	off := Render(View{Health: rep, ClockHHMM: "14:32", Tail: "N123KF"})
	if energyRowPixels(off) != 0 {
		t.Fatal("disabled UPS still painted on the energy line")
	}
	rep.Energy.UPS = "-"
	on := Render(View{Health: rep, ClockHHMM: "14:32", Tail: "N123KF"})
	if energyRowPixels(on) == 0 {
		t.Fatal("enabled UPS energy missing")
	}
}

func TestFormatCycleCabinAltitude(t *testing.T) {
	hub := live.Snapshot{Devices: map[string]live.Sample{
		"press_alt": {Values: map[string]float64{"pressure_alt_ft": 452, "cabin_alt_ft": 198}},
	}}
	got := FormatCycle(hub, config.OLEDCycleItem{Device: "press_alt", Channel: "cabin_alt_ft"})
	if !strings.Contains(got, "CALT") || !strings.Contains(got, "198") {
		t.Fatalf("calt: got %q", got)
	}
	got = FormatCycle(hub, config.OLEDCycleItem{Device: "press_alt", Channel: "pressure_alt_ft"})
	if !strings.Contains(got, "PALT") || !strings.Contains(got, "452") {
		t.Fatalf("palt: got %q", got)
	}
}
