package oled

import (
	"fmt"
	"math"
	"strings"
	"time"

	"github.com/westphae/kingfisher/internal/config"
	"github.com/westphae/kingfisher/internal/health"
	"github.com/westphae/kingfisher/internal/live"
)

const glyphW = 21

// View is the renderer input (health + one cycle value + clock/tail).
type View struct {
	Health    health.Report
	AlertIdx  int
	CycleText string
	ClockHHMM string
	Tail      string // aircraft id, truncated
	Shift     int
	// AlertFlash is the 0.5 Hz phase for reverse fail styling: true = reverse
	// (filled invert), false = normal text. Toggled each second by Monitor.
	AlertFlash bool
}

// Render paints the home layout onto a new Frame.
func Render(v View) Frame {
	var f Frame
	drawGlyphs(&f, v.Health.Checks, v.AlertFlash)
	drawEnergy(&f, v.Health.Energy)
	text, fail := health.AlertLine(v.Health, v.AlertIdx)
	drawAlert(&f, text, fail, v.AlertFlash)
	drawCycle(&f, v.CycleText)
	drawFooter(&f, v.ClockHHMM, v.Tail)
	if v.Shift != 0 {
		f.Shift(v.Shift)
	}
	return f
}

func drawGlyphs(f *Frame, checks []health.Check, flash bool) {
	for i, c := range checks {
		x0 := i * glyphW
		x1 := x0 + glyphW - 2
		switch c.Level {
		case health.LevelFail:
			if flash {
				f.FillRect(x0, 0, x1, 7, true)
				var g Frame
				g.Text6x8(x0+1, 0, c.Label)
				for y := 0; y <= 7; y++ {
					for x := x0; x <= x1; x++ {
						p, bit := y/8, byte(1)<<uint(y%8)
						if g.Pages[p][x]&bit != 0 {
							f.Set(x, y, false)
						}
					}
				}
			} else {
				f.Text6x8(x0+1, 0, c.Label)
			}
		case health.LevelWarn:
			if flash {
				f.StrokeRect(x0, 0, x1, 7)
			}
			f.Text6x8(x0+1, 0, c.Label)
		default:
			f.Text6x8(x0+1, 0, c.Label)
		}
	}
}

func drawEnergy(f *Frame, e health.Energy) {
	if e.POD != "" {
		f.Text6x8(0, 10, "POD "+e.POD)
	}
	if e.UPS == "" {
		return
	}
	right := "UPS " + e.UPS
	x := width - len(strings.ToUpper(right))*6
	if x < 64 {
		x = 64
	}
	f.Text6x8(x, 10, right)
}

func drawAlert(f *Frame, text string, fail bool, flash bool) {
	if len(text) > 10 {
		text = text[:10]
	}
	w := len(text) * 12
	x := (width - w) / 2
	if x < 0 {
		x = 0
	}
	if fail && flash {
		f.FillRect(0, 22, width-1, 39, true)
		var g Frame
		g.Text12x16(x, 24, text)
		for y := 22; y <= 39; y++ {
			for col := 0; col < width; col++ {
				p, bit := y/8, byte(1)<<uint(y%8)
				if g.Pages[p][col]&bit != 0 {
					f.Set(col, y, false)
				}
			}
		}
		return
	}
	f.Text12x16(x, 24, text)
}

func drawCycle(f *Frame, text string) {
	if text == "" {
		return
	}
	if len(text) > 21 {
		text = text[:21]
	}
	f.Text6x8(0, 42, text)
}

func drawFooter(f *Frame, hhmm, tail string) {
	f.Text6x8(0, 56, hhmm)
	tail = strings.ToUpper(strings.TrimSpace(tail))
	if tail == "" {
		return
	}
	if len(tail) > 10 {
		tail = tail[:10]
	}
	x := width - len(tail)*6
	f.Text6x8(x, 56, tail)
}

func ClockHHMM(now time.Time) string {
	return now.UTC().Format("15:04")
}

// FormatCycle renders one hub channel for the 21-char cycle band.
// Labels are quantity-first mnemonics (ROLL, IAS, POD P) so related
// channels on the same device stay distinguishable on the OLED.
func FormatCycle(hub live.Snapshot, item config.OLEDCycleItem) string {
	if item.Device == "" || item.Channel == "" {
		return ""
	}
	label := shortLabel(item.Device, item.Channel)
	sm, ok := hub.Devices[item.Device]
	if !ok {
		return strings.ToUpper(label + " -")
	}
	v, ok := sm.Values[item.Channel]
	if !ok || math.IsNaN(v) {
		return strings.ToUpper(label + " -")
	}
	return strings.ToUpper(label + " " + formatValue(item.Channel, v))
}

func splitDevice(name string) (base, loc string) {
	base = name
	if i := strings.LastIndex(name, "@"); i > 0 {
		base = name[:i]
		loc = strings.ToLower(name[i+1:])
	}
	return strings.ToLower(base), loc
}

// shortLabel returns a quantity mnemonic for the cycle band.
// Location (pod/hub) is included when the same quantity exists in both places.
func shortLabel(device, channel string) string {
	base, loc := splitDevice(device)
	ch := strings.ToLower(channel)

	switch base {
	case "ahrs":
		switch ch {
		case "roll":
			return "roll"
		case "pitch":
			return "pitch"
		case "yaw":
			return "yaw"
		case "g_load":
			return "g"
		case "slip_skid":
			return "slip"
		case "turn_rate_deg_s":
			return "turn"
		}
	case "press_alt":
		switch ch {
		case "cabin_alt_ft":
			return "calt"
		case "indicated_alt_ft", "indicated_alt_m":
			return "ialt"
		case "density_alt_ft":
			return "dalt"
		case "pressure_alt_ft", "pressure_alt_m":
			return "palt"
		case "vs_ms":
			return "vs"
		case "pressure_pa":
			return "palt p"
		default:
			return "palt"
		}
	case "airspeed":
		switch ch {
		case "ias_kt":
			return "ias"
		case "tas_kt":
			return "tas"
		}
	case "gps":
		switch ch {
		case "sats":
			return "sats"
		case "gs":
			return "gs"
		case "track":
			return "trk"
		case "alt_msl":
			return "gpsalt"
		case "lat":
			return "lat"
		case "lon":
			return "lon"
		}
	case "compass":
		switch ch {
		case "heading_mag_deg":
			return "hdg"
		case "heading_true_deg":
			return "thdg"
		case "heading_sensor_deg":
			return "shdg"
		}
	case "geo":
		switch ch {
		case "declination":
			return "dec"
		case "inclination":
			return "inc"
		case "field_f_nt":
			return "btot"
		case "field_h_nt":
			return "bh"
		}
	case "system":
		switch ch {
		case "cpu_temp_c":
			return "cpu"
		case "supply_v":
			return "5v"
		case "core_v":
			return "core"
		case "disk_free_gb":
			return "disk"
		}
	case "ups":
		switch ch {
		case "soc_pct":
			return "ups %"
		case "voltage_v":
			return "ups v"
		case "time_remaining_s":
			return "ups t"
		}
	case "bq27441":
		switch ch {
		case "battery_soc_pct":
			return "pod %"
		case "battery_voltage_v":
			return "pod v"
		case "battery_current_a":
			return "pod i"
		case "battery_time_remain_s":
			return "pod t"
		}
	case "ms4525":
		switch ch {
		case "airspeed_dp_pa":
			return "dp"
		case "airspeed_temp_c":
			return "pitot t"
		}
	case "mmc5983":
		switch ch {
		case "mag_x_ut":
			return "mag x"
		case "mag_y_ut":
			return "mag y"
		case "mag_z_ut":
			return "mag z"
		case "mag_total":
			return "mag"
		}
	}

	if strings.HasPrefix(base, "icm45686-accel") || (strings.HasPrefix(base, "icm20948") && strings.Contains(base, "accel")) {
		switch ch {
		case "accel_x":
			return "ax"
		case "accel_y":
			return "ay"
		case "accel_z":
			return "az"
		case "temp_c", "temp":
			return "imu t"
		}
	}
	if strings.HasPrefix(base, "icm45686-gyro") || (strings.HasPrefix(base, "icm20948") && strings.Contains(base, "gyro")) {
		switch ch {
		case "anglvel_x":
			return "gx"
		case "anglvel_y":
			return "gy"
		case "anglvel_z":
			return "gz"
		case "temp_c", "temp":
			return "imu t"
		}
	}

	// Baro: pod static is unsuffixed bmp581; cabin publishes as bmp581@hub
	// (kernel name often bmp580). Label the end of the airplane, not the chip.
	if isBaroDevice(base) {
		where := baroWhere(base, loc)
		switch {
		case isTempChannel(ch):
			return where + " t"
		case isPressureChannel(ch):
			return where + " p"
		default:
			return where
		}
	}

	return shortDev(device)
}

func isBaroDevice(base string) bool {
	return base == "bmp581" || base == "bmp580" || base == "bmp280" ||
		strings.HasPrefix(base, "bmp581") || strings.HasPrefix(base, "bmp580") || strings.HasPrefix(base, "bmp280")
}

func baroWhere(base, loc string) string {
	switch loc {
	case "hub":
		return "hub"
	case "pod":
		return "pod"
	}
	// Kernel cabin chip name, or explicit hub stream without suffix.
	if base == "bmp580" || strings.HasPrefix(base, "bmp580") {
		return "hub"
	}
	return "pod"
}

func isTempChannel(ch string) bool {
	return ch == "temp_c" || ch == "temp" || ch == "static_temp_c" || strings.HasSuffix(ch, "_temp_c")
}

func isPressureChannel(ch string) bool {
	return ch == "pressure_pa" || ch == "static_pressure_pa" || strings.HasSuffix(ch, "_pressure_pa")
}

func shortDev(name string) string {
	base, _ := splitDevice(name)
	switch base {
	case "press_alt":
		return "palt"
	case "airspeed":
		return "ias"
	}
	if len(base) <= 6 {
		return base
	}
	return base[:6]
}

func formatValue(ch string, v float64) string {
	ch = strings.ToLower(ch)
	switch {
	case ch == "turn_rate_deg_s":
		return fmt.Sprintf("%.1f /s", v)
	case ch == "g_load" || ch == "slip_skid":
		return fmt.Sprintf("%.2f", v)
	case strings.HasSuffix(ch, "_kt") || ch == "gs":
		if ch == "gs" {
			v *= 1.94384
		}
		return fmt.Sprintf("%.0f kt", v)
	case strings.HasSuffix(ch, "_ft") || ch == "alt_msl":
		if ch == "alt_msl" {
			v *= 3.28084
		}
		return fmt.Sprintf("%.0f ft", v)
	case strings.HasSuffix(ch, "_c") || ch == "temp":
		return fmt.Sprintf("%.0fC", v)
	case strings.HasSuffix(ch, "_pa"):
		// Aviation altimeter units; 1 inHg = 3386.389 Pa.
		return fmt.Sprintf("%.2f in", v/3386.389)
	case strings.HasSuffix(ch, "_v") || ch == "supply_v":
		return fmt.Sprintf("%.1fV", v)
	case strings.HasSuffix(ch, "_pct") || ch == "sats":
		return fmt.Sprintf("%.0f", v)
	case strings.HasSuffix(ch, "_deg") || ch == "track" || ch == "roll" || ch == "pitch" || ch == "yaw":
		return fmt.Sprintf("%.0f deg", v)
	case strings.HasSuffix(ch, "_ut"):
		return fmt.Sprintf("%.1f uT", v)
	case strings.HasSuffix(ch, "_nt"):
		return fmt.Sprintf("%.0f nT", v)
	case ch == "declination" || ch == "inclination":
		return fmt.Sprintf("%.1f deg", v)
	default:
		if math.Abs(v) >= 100 {
			return fmt.Sprintf("%.0f", v)
		}
		return fmt.Sprintf("%.1f", v)
	}
}

func pickCycle(hub live.Snapshot, items []config.OLEDCycleItem, idx int, cfg *config.Config) string {
	active := activeCycle(items, cfg)
	if len(active) == 0 {
		return ""
	}
	if idx < 0 {
		idx = 0
	}
	return FormatCycle(hub, active[idx%len(active)])
}

// activeCycle drops stale oled.cycle rows whose device is removed in config.
func activeCycle(items []config.OLEDCycleItem, cfg *config.Config) []config.OLEDCycleItem {
	if len(items) == 0 {
		return nil
	}
	out := make([]config.OLEDCycleItem, 0, len(items))
	for _, item := range items {
		if item.Device == "" || item.Channel == "" {
			continue
		}
		if cfg != nil && cfg.StreamRemoved(item.Device) {
			continue
		}
		out = append(out, item)
	}
	return out
}
