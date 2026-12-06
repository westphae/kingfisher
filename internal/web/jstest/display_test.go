package jstest

import (
	"os"
	"path/filepath"
	"testing"

	"github.com/dop251/goja"
)

// newDisplayVM loads display.js and exposes its KFDisplay module (a top-level
// const, so we re-export it onto the window shim to survive across RunString
// calls). display.js is self-contained; no DOM is touched at load time.
func newDisplayVM(t *testing.T) *goja.Runtime {
	t.Helper()
	src, err := os.ReadFile(filepath.Join("..", "static", "display.js"))
	if err != nil {
		t.Fatalf("read display.js: %v", err)
	}
	vm := goja.New()
	if _, err := vm.RunString("var window = {};"); err != nil {
		t.Fatalf("init window: %v", err)
	}
	if _, err := vm.RunString(string(src) + "\nwindow.D = KFDisplay;"); err != nil {
		t.Fatalf("load display.js: %v", err)
	}
	return vm
}

func TestSystemOverviewCells(t *testing.T) {
	vm := newDisplayVM(t)
	cases := map[string]string{
		`window.D.formatOverviewCell('system','supply_v',5.0276,{})`:        "5.03 V",
		`window.D.formatOverviewCell('system','core_a',1.09839,{})`:         "1.10 A",
		`window.D.formatOverviewCell('system','cpu_temp_c',51.8,{})`:        "52°C",
		`window.D.formatOverviewCell('system','undervolt_now',0,{})`:        "✓",
		`window.D.formatOverviewCell('system','undervolt_now',1,{})`:        "⚠",
		`window.D.formatOverviewCell('system','throttled_since_boot',1,{})`: "⚠",
		`window.D.formatOverviewCell('system','cpu_pct',6.1,{})`:            "6%",
		`window.D.formatOverviewCell('system','disk_free_gb',792,{})`:       "792 GB",
		`window.D.formatOverviewCell('system','cpu_freq_mhz',2400,{})`:      "2.4 GHz",
		`window.D.formatOverviewCell('system','uptime_s',90061,{})`:         "1d 1h",
	}
	for expr, want := range cases {
		if got := evalStr(t, vm, expr); got != want {
			t.Errorf("%s = %q, want %q", expr, got, want)
		}
	}
}

func TestMagTotalDerivedAndFormat(t *testing.T) {
	vm := newDisplayVM(t)
	if got := evalStr(t, vm, `window.D.withDerived('mmc5983',{mag_x_ut:3,mag_y_ut:4,mag_z_ut:12}).mag_total`); got != "13" {
		t.Errorf("mag_total = %q, want 13", got)
	}
	if got := evalStr(t, vm, `window.D.channelLabel('mmc5983','mag_total')`); got != "Magnetic field Total" {
		t.Errorf("label = %q", got)
	}
	if got := evalStr(t, vm, `window.D.formatValue('mmc5983','mag_total',50,{}).text`); got != "50.00 µT" {
		t.Errorf("fmt = %q", got)
	}
	if got := evalStr(t, vm, `window.D.formatOverviewCell('geo','field_f_nt',51234,{})`); got != "51.23 µT" {
		t.Errorf("geo overview F = %q", got)
	}
	// Dual-cal applies when pod_mag is present (display.js reads global `state`).
	_, err := vm.RunString(`
		var state = { config: { calibration: { pod_mag: {
			soft_iron_diag: [1,1,1], hard_iron_ut: [0,0,0]
		}}}};
	`)
	if err != nil {
		t.Fatal(err)
	}
	if got := evalStr(t, vm, `String(window.D.channelHasTumbleCal('mmc5983','mag_total'))`); got != "true" {
		t.Errorf("hasTumbleCal mag_total = %q", got)
	}
	if got := evalStr(t, vm, `window.D.sortKeys('mmc5983',['mag_total','mag_x_ut'])[0]`); got != "mag_x_ut" {
		t.Errorf("sort first = %q", got)
	}
}

func TestSystemDetailLabelsAndFormat(t *testing.T) {
	vm := newDisplayVM(t)
	if got := evalStr(t, vm, `window.D.channelLabel('system','supply_v')`); got != "Supply (5V rail)" {
		t.Errorf("supply_v label = %q", got)
	}
	if got := evalStr(t, vm, `window.D.channelLabel('system','core_a')`); got != "Core current" {
		t.Errorf("core_a label = %q", got)
	}
	if got := evalStr(t, vm, `window.D.formatValue('system','core_a',1.09839,{}).text`); got != "1.098 A" {
		t.Errorf("core_a value = %q", got)
	}
	if got := evalStr(t, vm, `window.D.formatValue('system','cpu_temp_c',51.8,{}).text`); got != "51.8 °C" {
		t.Errorf("cpu_temp_c value = %q", got)
	}
	if got := evalStr(t, vm, `window.D.formatValue('system','undervolt_since_boot',1,{}).text`); got != "⚠ occurred" {
		t.Errorf("undervolt_since_boot value = %q", got)
	}
	// supply_v sorts first; layout yields three rows.
	if got := evalStr(t, vm, `window.D.sortKeys('system',['cpu_pct','supply_v','fan_rpm'])[0]`); got != "supply_v" {
		t.Errorf("sort first = %q", got)
	}
	if n := evalInt(t, vm, `window.D.overviewLayout('system',{supply_v:5,cpu_temp_c:50,cpu_pct:5,mem_used_pct:9,disk_used_pct:6,fan_rpm:3000,nvme_temp_c:38,uptime_s:100,undervolt_now:0}).subRows.length`); n != 3 {
		t.Errorf("overview rows = %d, want 3", n)
	}
	// Status flags must be excluded from smoothing.
	if got := evalStr(t, vm, `String(window.D.noSmoothChannel('undervolt_now'))`); got != "true" {
		t.Errorf("undervolt_now noSmooth = %q", got)
	}
}

func TestUPSAbsentOverview(t *testing.T) {
	vm := newDisplayVM(t)
	if got := evalStr(t, vm, `window.D.channelLabel('ups','gauge_ok')`); got != "Gauge" {
		t.Errorf("gauge_ok label = %q", got)
	}
	if got := evalStr(t, vm, `window.D.channelLabel('ups','pld_ok')`); got != "PLD" {
		t.Errorf("pld_ok label = %q", got)
	}
	if got := evalStr(t, vm, `window.D.formatValue('ups','gauge_ok',0,{}).text`); got != "—" {
		t.Errorf("gauge_ok=0 detail = %q, want em dash", got)
	}
	if got := evalStr(t, vm, `window.D.formatValue('ups','pld_ok',1,{}).text`); got != "OK" {
		t.Errorf("pld_ok=1 detail = %q, want OK", got)
	}
	if got := evalStr(t, vm, `window.D.formatOverviewCell('ups','gauge_ok',0,{gauge_ok:0,pld_ok:0})`); got != "—" {
		t.Errorf("gauge_ok=0 overview = %q, want em dash", got)
	}
	if got := evalStr(t, vm, `window.D.formatOverviewCell('ups','pld_ok',1,{gauge_ok:1,pld_ok:1})`); got != "OK" {
		t.Errorf("pld_ok=1 overview = %q, want OK", got)
	}
	if got := evalStr(t, vm, `window.D.formatOverviewCell('ups','ac_ok',0,{pld_ok:0})`); got != "—" {
		t.Errorf("ac_ok with pld down = %q, want em dash", got)
	}
	if got := evalStr(t, vm, `window.D.formatOverviewCell('ups','ac_ok',1,{pld_ok:1,ac_ok:1})`); got != "ext" {
		t.Errorf("ac_ok=1 overview = %q, want ext", got)
	}
	if got := evalStr(t, vm, `String(window.D.upsAbsent({gauge_ok:0,pld_ok:0}))`); got != "true" {
		t.Errorf("upsAbsent both down = %q", got)
	}
	if got := evalStr(t, vm, `String(window.D.upsAbsent({gauge_ok:1,pld_ok:1}))`); got != "false" {
		t.Errorf("upsAbsent both ok = %q", got)
	}
	if got := evalStr(t, vm, `window.D.overviewBlockClass('ups',{gauge_ok:0,pld_ok:0})`); got != "kf-absent" {
		t.Errorf("block class absent = %q", got)
	}
	if got := evalStr(t, vm, `window.D.overviewBlockClass('ups',{gauge_ok:1,pld_ok:1})`); got != "" {
		t.Errorf("block class present = %q, want empty", got)
	}
	if got := evalStr(t, vm, `window.D.overviewCellClass('ups','gauge_ok',0)`); got != "ovCellOff" {
		t.Errorf("cell class not ok = %q", got)
	}
	if got := evalStr(t, vm, `window.D.overviewCellClass('ups','gauge_ok',1)`); got != "ovCellOk" {
		t.Errorf("cell class ok = %q", got)
	}
	if got := evalStr(t, vm, `window.D.overviewLayout('ups',{gauge_ok:0,pld_ok:0}).subRows[1].cells[0].header`); got != "Gauge" {
		t.Errorf("layout gauge header = %q", got)
	}
	if got := evalStr(t, vm, `window.D.overviewLayout('ups',{gauge_ok:0,pld_ok:0}).subRows[1].cells[1].header`); got != "PLD" {
		t.Errorf("layout pld header = %q", got)
	}
	if got := evalStr(t, vm, `String(window.D.noSmoothChannel('gauge_ok'))`); got != "true" {
		t.Errorf("gauge_ok noSmooth = %q", got)
	}
}

func TestOverviewBMP581HubUsesShortPT(t *testing.T) {
	vm := newDisplayVM(t)
	// Hub and pod share the chip layout: P and T, not prettified column names.
	for _, dev := range []string{"bmp581", "bmp581@hub"} {
		gotP := evalStr(t, vm, `window.D.overviewLayout('`+dev+`',{static_pressure_pa:100599,static_temp_c:26.2}).subRows[0].cells[0].header`)
		gotT := evalStr(t, vm, `window.D.overviewLayout('`+dev+`',{static_pressure_pa:100599,static_temp_c:26.2}).subRows[0].cells[1].header`)
		if gotP != "P" || gotT != "T" {
			t.Fatalf("%s overview headers = %q %q, want P T", dev, gotP, gotT)
		}
	}
}

func TestOverviewCabinAltOnlyWhenPresent(t *testing.T) {
	vm := newDisplayVM(t)
	if got := evalStr(t, vm, `window.D.overviewLayout('press_alt',{indicated_alt_ft:10,pressure_alt_ft:20,density_alt_ft:30}).subRows[0].cells.map(c=>c.header).join(',')`); got != "IALT,PALT,DALT" {
		t.Fatalf("without cabin alt: %q", got)
	}
	if got := evalStr(t, vm, `window.D.overviewLayout('press_alt',{indicated_alt_ft:10,pressure_alt_ft:20,cabin_alt_ft:40,density_alt_ft:30}).subRows[0].cells.map(c=>c.header).join(',')`); got != "IALT,PALT,CALT,DALT" {
		t.Fatalf("with cabin alt: %q", got)
	}
	if got := evalStr(t, vm, `window.D.channelLabel('press_alt','cabin_alt_ft')`); got != "Cabin altitude" {
		t.Fatalf("label: %q", got)
	}
	if got := evalStr(t, vm, `window.D.formatValue('press_alt','pressure_source',1,{}).text`); got != "POD" {
		t.Fatalf("source pod: %q", got)
	}
	if got := evalStr(t, vm, `window.D.formatValue('press_alt','pressure_source',2,{}).text`); got != "HUB" {
		t.Fatalf("source hub: %q", got)
	}
}

func TestPublishingStale(t *testing.T) {
	vm := newDisplayVM(t)
	cases := []struct {
		expr string
		want string
	}{
		{`String(window.D.publishingStale(0, 1, 4000))`, "false"},
		{`String(window.D.publishingStale(10000000000, 0, 4000))`, "false"},
		{`String(window.D.publishingStale(10000000000, 9000000000, 4000))`, "false"},
		{`String(window.D.publishingStale(10000000000, 5000000000, 4000))`, "true"},
		{`String(window.D.publishingStale(10000000000, 11000000000, 4000))`, "false"},
	}
	for _, c := range cases {
		if got := evalStr(t, vm, c.expr); got != c.want {
			t.Errorf("%s = %q want %q", c.expr, got, c.want)
		}
	}
}
