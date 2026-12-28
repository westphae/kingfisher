package web

import (
	"encoding/json"
	"strings"
	"testing"

	"github.com/westphae/kingfisher/internal/config"
	"github.com/westphae/kingfisher/internal/live"
)

func TestFilterSnapshotDropsRemovedStreams(t *testing.T) {
	cfg := config.Defaults()
	cfg.Devices = map[string]config.Device{
		"bmp280": {Enabled: false},
		"bmp580": {Enabled: true, SampleHz: 10},
	}
	snap := live.Snapshot{Devices: map[string]live.Sample{
		"ups":        {Device: "ups", Values: map[string]float64{"soc_pct": 50}},
		"bmp280":     {Device: "bmp280", Values: map[string]float64{"pressure_pa": 1}},
		"bmp581@hub": {Device: "bmp581@hub", Values: map[string]float64{"pressure_pa": 2}},
		"gps":        {Device: "gps", Values: map[string]float64{"fix": 3}},
		"system":     {Device: "system", Values: map[string]float64{"supply_v": 5}},
	}}
	got := filterSnapshot(cfg, snap)
	for _, name := range []string{"ups", "bmp280"} {
		if _, ok := got.Devices[name]; ok {
			t.Errorf("%s should be filtered", name)
		}
	}
	for _, name := range []string{"bmp581@hub", "gps", "system"} {
		if _, ok := got.Devices[name]; !ok {
			t.Errorf("%s should stay in the live snapshot", name)
		}
	}

	cfg.UPS.Enabled = true
	got = filterSnapshot(cfg, snap)
	if _, ok := got.Devices["ups"]; !ok {
		t.Fatal("re-enabled ups should reappear")
	}
}

func TestRemovedStreamsStatusJSONEmptyArray(t *testing.T) {
	cfg := config.Defaults()
	cfg.UPS.Enabled = true
	got := removedStreams(cfg, nil, nil)
	if got == nil {
		t.Fatal("removed_streams must be a non-nil slice when nothing is removed")
	}
	if len(got) != 0 {
		t.Fatalf("got %v, want empty", got)
	}
	b, err := json.Marshal(map[string]any{"removed_streams": got})
	if err != nil {
		t.Fatal(err)
	}
	if strings.Contains(string(b), `"removed_streams":null`) {
		t.Fatalf("status JSON encoded null: %s", b)
	}
	if !strings.Contains(string(b), `"removed_streams":[]`) {
		t.Fatalf("status JSON = %s, want removed_streams:[]", b)
	}
}
