package sensors

import (
	"testing"
	"time"

	"github.com/westphae/go-iio"
	"github.com/westphae/kingfisher/internal/config"
)

func TestDeviceWantBuffer(t *testing.T) {
	if (config.Device{}).WantBuffer(0) {
		t.Fatal("no scan channels")
	}
	falseVal := false
	if (config.Device{UseBuffer: &falseVal}).WantBuffer(3) {
		t.Fatal("explicit false")
	}
	if !(config.Device{}).WantBuffer(3) {
		t.Fatal("default on")
	}
}

func TestBoxcarMidNs(t *testing.T) {
	if got := boxcarMidNs(1000, 3000); got != 2000 {
		t.Fatalf("mid=%d want 2000", got)
	}
	if got := boxcarMidNs(3000, 1000); got != 2000 {
		t.Fatalf("reversed mid=%d want 2000", got)
	}
	if got := boxcarMidNs(50, 50); got != 50 {
		t.Fatalf("equal=%d", got)
	}
}

func TestRecordToValues(t *testing.T) {
	rec := iio.Record{
		Time: time.Unix(100, 0),
		Values: map[string]float64{
			"pressure": 101.325,
			"temp":     22.5,
		},
	}
	colMap := map[string]string{"accel_x": "ax"}
	vals := recordToValues(rec, colMap, "")
	if vals["pressure_pa"] != 101325 {
		t.Errorf("pressure: got %v want Pa", vals["pressure_pa"])
	}
	if vals["temp_c"] != 22.5 {
		t.Errorf("temp: got %v", vals["temp_c"])
	}
}

func TestBufferLengthForHz(t *testing.T) {
	if bufferLengthForHz(10) < minBufferLength {
		t.Fatalf("short buffer at 10 Hz")
	}
	if bufferLengthForHz(200) > maxBufferLength {
		t.Fatalf("capped buffer at 200 Hz")
	}
}

func TestTriggerNameSanitize(t *testing.T) {
	if triggerName("icm20948_2") != "kingfisher-icm20948-2" {
		t.Fatal(triggerName("icm20948_2"))
	}
}

func TestBufferHasFramesCountsSamplesNotBytes(t *testing.T) {
	// A 16-byte BMP58x frame must not require 16 samples before a read.
	if !bufferHasFrames(1, nil, 1) {
		t.Fatal("one frame is enough to read one")
	}
	if !bufferHasFrames(15, nil, 1) {
		t.Fatal("15 frames is enough to read 1; do not compare to FrameBytes")
	}
	if bufferHasFrames(15, nil, 16) {
		t.Fatal("15 is not 16 frames")
	}
	if bufferHasFrames(0, nil, 1) {
		t.Fatal("empty buffer is not ready")
	}
	if bufferHasFrames(4, assertErr{}, 1) {
		t.Fatal("error is not ready")
	}
	// A zero need is treated as one frame; an empty buffer is still not ready.
	if bufferHasFrames(0, nil, 0) {
		t.Fatal("empty buffer with need 0 should not be ready")
	}
}

type assertErr struct{}

func (assertErr) Error() string { return "nope" }
