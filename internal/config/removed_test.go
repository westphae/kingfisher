package config

import "testing"

func TestStreamRemoved_defaultsStayActive(t *testing.T) {
	c := Defaults()
	for _, name := range []string{
		"gps", "press_alt", "airspeed", "geo", "system", "ahrs", "compass",
		"bmp581", "mmc5983", "ms4525", "bq27441", "bmp581@hub", "icm45686-accel",
	} {
		if c.StreamRemoved(name) {
			t.Errorf("%s removed on Defaults()", name)
		}
	}
	if !c.StreamRemoved("ups") {
		t.Fatal("absent/disabled UPS should be removed")
	}
}

func TestStreamRemoved_systemEmptyObjectStaysOn(t *testing.T) {
	c := Defaults()
	c.System = System{}
	if c.StreamRemoved("system") {
		t.Fatal("system {} is default on")
	}
	off := false
	c.System.Enabled = &off
	if !c.StreamRemoved("system") {
		t.Fatal("system.enabled false should remove system")
	}
}

func TestStreamRemoved_explicitDisableAndAlias(t *testing.T) {
	c := Defaults()
	c.Devices = map[string]Device{
		"bmp580":         {Enabled: false, SampleHz: 10},
		"bmp581":         {Enabled: true, SampleHz: 20},
		"icm20948":       {Enabled: false},
		"icm45686-accel": {Enabled: true, SampleHz: 100},
	}
	if !c.StreamRemoved("bmp580") || !c.StreamRemoved("bmp581@hub") {
		t.Fatal("disabled bmp580 should remove kernel name and bmp581@hub")
	}
	if c.StreamRemoved("bmp581") {
		t.Fatal("pod bmp581 is a different stream from bmp581@hub")
	}
	if !c.StreamRemoved("icm20948") {
		t.Fatal("disabled icm20948")
	}
	if c.StreamRemoved("icm45686-accel") {
		t.Fatal("enabled accel")
	}
	if c.StreamRemoved("mmc5983") {
		t.Fatal("pod mag with no devices row stays active")
	}
}

func TestStreamRemoved_podDisableHidesWingStreams(t *testing.T) {
	c := Defaults()
	c.Devices = map[string]Device{
		"pod": {Enabled: false},
	}
	for _, name := range []string{"pod", "bmp581", "mmc5983", "ms4525", "bq27441"} {
		if !c.StreamRemoved(name) {
			t.Errorf("%s should be removed when pod is disabled", name)
		}
	}
	if c.StreamRemoved("bmp581@hub") {
		t.Fatal("hub baro is not a wing stream")
	}
}

func TestStreamRemoved_reenable(t *testing.T) {
	c := Defaults()
	c.UPS.Enabled = true
	if c.StreamRemoved("ups") {
		t.Fatal("ups.enabled true")
	}
	c.UPS.Enabled = false
	if !c.StreamRemoved("ups") {
		t.Fatal("ups.enabled false")
	}
	c.AHRS.Enabled = false
	if !c.StreamRemoved("ahrs") {
		t.Fatal("ahrs disabled")
	}
	c.Devices = map[string]Device{"gps": {Enabled: false}}
	if !c.StreamRemoved("gps") {
		t.Fatal("explicit devices.gps disable")
	}
}

func TestRemovedStreams_sorted(t *testing.T) {
	c := Defaults()
	c.Devices = map[string]Device{"bmp280": {Enabled: false}}
	got := c.RemovedStreams([]string{"gps", "ups", "bmp280", "system"})
	if len(got) != 2 || got[0] != "bmp280" || got[1] != "ups" {
		t.Fatalf("got %v", got)
	}
}

func TestRemovedStreams_emptyIsNonNil(t *testing.T) {
	c := Defaults()
	c.UPS.Enabled = true
	got := c.RemovedStreams([]string{"gps", "ups", "system", "ahrs", "compass"})
	if got == nil {
		t.Fatal("RemovedStreams must return []string{} when nothing is removed, not nil")
	}
	if len(got) != 0 {
		t.Fatalf("got %v", got)
	}
}
