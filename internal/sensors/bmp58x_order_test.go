package sensors

import (
	"math"
	"testing"
)

func TestBMP58xSamplesAgree(t *testing.T) {
	sysfs := bmp58xSample{pressKPa: 100.5987, tempC: 26.189}
	matched := bmp58xSample{pressKPa: 100.5981, tempC: 26.212}
	if !bmp58xSamplesAgree(sysfs, matched) {
		t.Fatal("patched buffer should match sysfs")
	}
	// Stock 6.18 bmp580_trigger_handler on this Pi: scan-order decode of
	// the swapped frame, next to the same sysfs reading.
	swapped := bmp58xSample{pressKPa: 26.847, tempC: 98.243}
	if bmp58xSamplesAgree(sysfs, swapped) {
		t.Fatal("swapped buffer must not match sysfs")
	}
	// High altitude still has to match the sysfs pair, not a sea-level range.
	alt := bmp58xSample{pressKPa: 46.5, tempC: -12}
	if !bmp58xSamplesAgree(alt, bmp58xSample{pressKPa: 46.4, tempC: -11.8}) {
		t.Fatal("altitude pair")
	}
	if bmp58xSamplesAgree(alt, bmp58xSample{pressKPa: 26.8, tempC: 45}) {
		t.Fatal("altitude swap")
	}
	if bmp58xSamplesAgree(sysfs, bmp58xSample{pressKPa: math.NaN(), tempC: 26.2}) {
		t.Fatal("nan")
	}
}
