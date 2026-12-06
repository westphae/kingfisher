package sensors

import (
	"context"
	"fmt"
	"log"
	"math"
	"time"

	"github.com/westphae/go-iio"
)

// bmp58xPressAgreeKPa and bmp58xTempAgreeC are how close a buffered sample
// must be to the simultaneous sysfs reading. Sensor noise is about a pascal
// and a few hundredths of a degree. The swapped bmp580_trigger_handler is
// off by tens of kPa and tens of degrees (about 26.8 kPa / 98 °C against
// a true 100.6 kPa / 26.2 °C), so this window accepts a real buffer and
// rejects that layout, including at altitude where a range check would not.
const (
	bmp58xPressAgreeKPa = 0.5
	bmp58xTempAgreeC    = 1.0
)

const bmp58xCheckTrigger = "kingfisher-bmp58x-check"

// bmp58xSample is pressure in kPa and temperature in °C, the units go-iio
// returns from ReadFloat and from a decoded scan (temp already divided out
// of millidegrees).
type bmp58xSample struct {
	pressKPa float64
	tempC    float64
}

// bmp58xSamplesAgree reports whether a buffered pressure/temperature pair
// matches the sysfs pair. Both channels have to agree: the swapped layout
// misses on each of them.
func bmp58xSamplesAgree(sysfs, buf bmp58xSample) bool {
	if math.IsNaN(sysfs.pressKPa) || math.IsNaN(sysfs.tempC) ||
		math.IsNaN(buf.pressKPa) || math.IsNaN(buf.tempC) {
		return false
	}
	if math.Abs(sysfs.pressKPa-buf.pressKPa) > bmp58xPressAgreeKPa {
		return false
	}
	if math.Abs(sysfs.tempC-buf.tempC) > bmp58xTempAgreeC {
		return false
	}
	return true
}

// bmp58xBufferTrusted reads sysfs, then one short triggered-buffer burst,
// and reports whether the burst matches. The burst is not published.
// A setup or read failure is not trusted: the caller polls sysfs instead,
// which stays correct on both the swapped and the fixed driver.
func bmp58xBufferTrusted(r *iioReader, stream string, sampleHz float64) bool {
	sysfs, buf, err := probeBMP58xBuffer(r, sampleHz)
	if err != nil {
		log.Printf("sensors: %s: BMP58x buffer check failed (%v) — using polled reads", stream, err)
		return false
	}
	if !bmp58xSamplesAgree(sysfs, buf) {
		log.Printf("sensors: %s: buffered P %.0f Pa T %.2f C disagrees with sysfs P %.0f Pa T %.2f C — using polled reads",
			stream, buf.pressKPa*1000, buf.tempC, sysfs.pressKPa*1000, sysfs.tempC)
		return false
	}
	log.Printf("sensors: %s: buffer matches sysfs (P %.0f Pa, T %.2f C)",
		stream, sysfs.pressKPa*1000, sysfs.tempC)
	return true
}

func probeBMP58xBuffer(r *iioReader, sampleHz float64) (sysfs, buf bmp58xSample, err error) {
	p, err := r.ReadFloat("pressure")
	if err != nil {
		return bmp58xSample{}, bmp58xSample{}, fmt.Errorf("sysfs pressure: %w", err)
	}
	t, err := r.ReadFloat("temp")
	if err != nil {
		return bmp58xSample{}, bmp58xSample{}, fmt.Errorf("sysfs temp: %w", err)
	}
	sysfs = bmp58xSample{pressKPa: p, tempC: t}

	hz := int(math.Round(sampleHz))
	if hz < 1 {
		hz = 10
	}
	trig, err := iio.EnsureHRTimer(bmp58xCheckTrigger, hz)
	if err != nil {
		return sysfs, bmp58xSample{}, err
	}
	defer releaseHRTimer(trig)

	chans := r.bufferChannels()
	iobuf, err := r.openIIOBuffer(chans, 16, trig.Name())
	if err != nil {
		return sysfs, bmp58xSample{}, err
	}
	defer iobuf.Close()

	recs := make([]iio.Record, 4)
	ctx, cancel := context.WithTimeout(context.Background(), 2*time.Second)
	defer cancel()
	n, err := iobuf.Read(ctx, recs)
	if n < 1 {
		if err == nil {
			err = fmt.Errorf("no frames")
		}
		return sysfs, bmp58xSample{}, err
	}
	var sp, st float64
	used := 0
	for i := 0; i < n; i++ {
		pv, pok := recs[i].Values["pressure"]
		tv, tok := recs[i].Values["temp"]
		if !pok || !tok {
			continue
		}
		sp += pv
		st += tv
		used++
	}
	if used == 0 {
		return sysfs, bmp58xSample{}, fmt.Errorf("frames missing pressure or temp")
	}
	buf = bmp58xSample{pressKPa: sp / float64(used), tempC: st / float64(used)}
	return sysfs, buf, nil
}
