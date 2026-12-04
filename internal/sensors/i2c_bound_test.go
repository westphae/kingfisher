package sensors

import (
	"os"
	"path/filepath"
	"testing"

	"github.com/westphae/kingfisher/internal/config"
)

func TestI2CClientMatches(t *testing.T) {
	if !I2CClientMatches("icm45686", "icm45686-accel") || !I2CClientMatches("icm45686", "icm45686-gyro") {
		t.Fatal("prefix match")
	}
	if I2CClientMatches("icm45686", "bmp580") || I2CClientMatches("bmp580", "bmp581") {
		t.Fatal("false positive")
	}
	if I2CClientMatches("bmp580", "bmp581@hub") {
		t.Fatal("bmp580 should not match bmp581@hub via chip name")
	}
}

func TestBoundI2CClientNames(t *testing.T) {
	root := t.TempDir()
	mustWrite := func(dir, name, val string) {
		t.Helper()
		p := filepath.Join(root, dir)
		if err := os.MkdirAll(p, 0o755); err != nil {
			t.Fatal(err)
		}
		if err := os.WriteFile(filepath.Join(p, "name"), []byte(val+"\n"), 0o644); err != nil {
			t.Fatal(err)
		}
	}
	mustWrite("1-0068", "name", "icm45686")
	mustWrite("1-0047", "name", "bmp580")
	mustWrite("i2c-1", "name", "bcm2835 (i2c@7e804000)")
	got := boundI2CClientNames(root)
	want := map[string]bool{"icm45686": true, "bmp580": true}
	if len(got) != 2 || !want[got[0]] || !want[got[1]] {
		t.Fatalf("got %v", got)
	}
}

func TestConfiguredBoundHubStreams(t *testing.T) {
	cfg := &config.Config{Devices: map[string]config.Device{
		"icm45686-accel": {Enabled: true, SampleHz: 100},
		"icm45686-gyro":  {Enabled: true, SampleHz: 100},
		"bmp581":         {Enabled: true, SampleHz: 20},
		"bmp280":         {Enabled: true, SampleHz: 10},
		"icm20948":       {Enabled: false, SampleHz: 50},
		"bmp580":         {Enabled: true, SampleHz: 10},
	}}
	got := ConfiguredBoundHubStreams(cfg, []string{"icm45686", "bmp580"})
	has := map[string]bool{}
	for _, n := range got {
		has[n] = true
	}
	if !has["icm45686-accel"] || !has["icm45686-gyro"] {
		t.Fatalf("missing ICM: %v", got)
	}
	if has["bmp581"] || has["bmp280"] || has["icm20948"] {
		t.Fatalf("unexpected: %v", got)
	}
	if !has[config.HubBMP581Stream] {
		t.Fatalf("expected %s from bmp580 client: %v", config.HubBMP581Stream, got)
	}
}
