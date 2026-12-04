package config

import (
	"os"
	"path/filepath"
	"testing"
)

func TestPodListenAddr_precedence(t *testing.T) {
	c := &Config{
		Pod: Pod{
			UDPAddr: "192.168.10.1:47808",
		},
		PodUDPAddr: ":9999",
	}
	if got := c.PodListenAddr(); got != ":47808" {
		t.Fatalf("pod.udp_addr: got %q want :47808", got)
	}

	c = &Config{PodUDPAddr: ":47808"}
	migratePod(c)
	if got := c.PodListenAddr(); got != ":47808" {
		t.Fatalf("legacy pod_udp_addr: got %q", got)
	}

	c = &Config{}
	if got := c.PodListenAddr(); got != ":47808" {
		t.Fatalf("default: got %q want :47808", got)
	}

	c = &Config{Pod: Pod{UDPAddr: ""}, PodUDPAddr: ""}
	if got := c.PodListenAddr(); got != ":47808" {
		t.Fatalf("empty fields should fall through to default: got %q", got)
	}
}

func TestLoad_migratesPodUDPAddr(t *testing.T) {
	dir := t.TempDir()
	path := filepath.Join(dir, "config.json")
	if err := os.WriteFile(path, []byte(`{"pod_udp_addr":":47808"}`), 0o644); err != nil {
		t.Fatal(err)
	}
	c, err := Load(path)
	if err != nil {
		t.Fatal(err)
	}
	if c.Pod.UDPAddr != ":47808" {
		t.Fatalf("migratePod: Pod.UDPAddr=%q", c.Pod.UDPAddr)
	}
	if c.PodListenAddr() != ":47808" {
		t.Fatalf("PodListenAddr=%q", c.PodListenAddr())
	}
}

func TestDefaults_pod(t *testing.T) {
	c := Defaults()
	if c.Pod.WiFiSSID != "kf-ap" {
		t.Fatalf("WiFiSSID=%q", c.Pod.WiFiSSID)
	}
	if got := c.PodListenAddr(); got != ":47808" {
		t.Fatalf("PodListenAddr=%q", got)
	}
}

func TestMergeOLEDDefaults(t *testing.T) {
	var o OLED
	MergeOLEDDefaults(&o)
	if o.Bus != DefaultOLEDBus || o.Addr != DefaultOLEDAddr || o.Contrast != DefaultOLEDContrast {
		t.Fatalf("defaults: %+v", o)
	}
	if o.ButtonGPIO != DefaultOLEDButtonGPIO || o.CycleS != DefaultOLEDCycleS {
		t.Fatalf("button/cycle: %+v", o)
	}
	o.Addr = 0x3C
	o.Contrast = 300
	MergeOLEDDefaults(&o)
	if o.Addr != 0x3C {
		t.Fatalf("addr overwritten: %d", o.Addr)
	}
	if o.Contrast != 255 {
		t.Fatalf("contrast clamp: %d", o.Contrast)
	}
}

func TestDefaults_kollsman(t *testing.T) {
	c := Defaults()
	if got := c.KollsmanInHg(); got != DefaultKollsmanInHg {
		t.Fatalf("KollsmanInHg()=%v want %v", got, DefaultKollsmanInHg)
	}
}

func TestKollsmanInHg_fallsBackWhenUnset(t *testing.T) {
	c := &Config{}
	if got := c.KollsmanInHg(); got != DefaultKollsmanInHg {
		t.Fatalf("KollsmanInHg()=%v want %v", got, DefaultKollsmanInHg)
	}
}

func TestMigrateCompassMounts_FromLegacyPodMount(t *testing.T) {
	c := Defaults()
	c.Compass.Magnetometer = "mmc5983"
	c.Compass.PodMountR = [3][3]float64{{1, 0, 0}, {0, 1, 0}, {0, 0, -1}}
	c.Compass.SensorMountR = nil
	MigrateCompassMounts(c)
	got, ok := c.Compass.SensorMountR["mmc5983"]
	if !ok {
		t.Fatal("expected migrated sensor mount for mmc5983")
	}
	if got[2][2] != -1 {
		t.Fatalf("migrated mount z,z=%v want -1", got[2][2])
	}
}

func TestMigrateCompassMounts_DefaultForMagnetometer(t *testing.T) {
	c := Defaults()
	c.Compass.Magnetometer = "mmc5983"
	c.Compass.SensorMountR = map[string][3][3]float64{}
	MigrateCompassMounts(c)
	got, ok := c.Compass.SensorMountR["mmc5983"]
	if !ok {
		t.Fatal("expected default sensor mount")
	}
	if got[2][2] != -1 {
		t.Fatalf("default mmc5983 mount z,z=%v want -1", got[2][2])
	}
}

func TestPodLearnedQmaxMah(t *testing.T) {
	c := &Config{Pod: Pod{
		BatteryCapacityMah: 2000,
		BatteryLearnedMah:  map[string]uint16{"2000": 1840, "750": 710},
	}}
	if got := c.PodLearnedQmaxMah(2000); got != 1840 {
		t.Fatalf("2000 pack: got %d", got)
	}
	if got := c.PodLearnedQmaxMah(750); got != 710 {
		t.Fatalf("750 pack: got %d", got)
	}
	if got := c.PodLearnedQmaxMah(850); got != 0 {
		t.Fatalf("unknown pack: got %d", got)
	}
	if CopyBatteryLearnedMah(nil) != nil {
		t.Fatal("nil map should stay nil")
	}
}

func TestStreamNameHubBMP581(t *testing.T) {
	if !IsBMP58x("bmp580") || !IsBMP58x("BMP581") || !IsBMP58x("bmp580-temp") {
		t.Fatal("IsBMP58x")
	}
	if IsBMP58x("bmp280") || IsBMP58x("icm45686-gyro") {
		t.Fatal("IsBMP58x false positive")
	}
	if (Device{}).StreamName("bmp580") != HubBMP581Stream {
		t.Fatalf("hub default: %q", (Device{}).StreamName("bmp580"))
	}
	if (Device{}).StreamName("bmp581") != "bmp581" {
		t.Fatalf("pod bmp581 must stay unsuffixed: %q", (Device{}).StreamName("bmp581"))
	}
	if (Device{Alias: "cabin_static"}).StreamName("bmp580") != "cabin_static" {
		t.Fatal("explicit alias")
	}
	if (Device{}).StreamName("icm45686-gyro") != "icm45686-gyro" {
		t.Fatal("passthrough")
	}
}

func TestDeviceOrDefaultMatchesAlias(t *testing.T) {
	c := &Config{Devices: map[string]Device{
		"bmp580": {Enabled: true, SampleHz: 15},
		"bmp581": {Enabled: true, SampleHz: 20},
	}}
	d := c.DeviceOrDefault("bmp581@hub", 10)
	if !d.Enabled || d.SampleHz != 15 {
		t.Fatalf("hub stream lookup: %+v", d)
	}
	d = c.DeviceOrDefault("bmp580", 10)
	if d.SampleHz != 15 {
		t.Fatalf("kernel lookup: %+v", d)
	}
	d = c.DeviceOrDefault("bmp581", 10)
	if d.SampleHz != 20 {
		t.Fatalf("pod lookup: %+v", d)
	}
	d = c.DeviceOrDefault("missing", 12)
	if !d.Enabled || d.SampleHz != 12 {
		t.Fatalf("default: %+v", d)
	}
}
