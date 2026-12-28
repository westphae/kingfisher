// Package derive computes secondary signals from raw sensor + GPS data:
// pressure altitude, magnetic declination, and AHRS attitude. Each derived
// stream publishes on its own virtual device so the UI and DB treat them
// uniformly.
package derive

import (
	"context"
	"log"
	"math"
	"strconv"
	"time"

	"github.com/westphae/goflying/sensors/bmp280"

	"github.com/westphae/kingfisher/internal/config"
	"github.com/westphae/kingfisher/internal/health"
	"github.com/westphae/kingfisher/internal/live"
	"github.com/westphae/kingfisher/internal/location"
	"github.com/westphae/kingfisher/internal/pod"
	"github.com/westphae/kingfisher/internal/pod/wire"
	"github.com/westphae/kingfisher/internal/store"
	"github.com/westphae/kingfisher/internal/units"
)

// pressure_source values stored on press_alt (numeric for Values map).
// 1 is the wing-pod static port; 2 is a hub/cabin baro (bmp581@hub, or a
// legacy cabin IIO column). The numeric codes are stable so older flight
// DBs keep their meaning.
const (
	PressureSourcePod = 1
	PressureSourceHub = 2
	// PressureSourceCabin is the historical name for PressureSourceHub.
	PressureSourceCabin = PressureSourceHub

	pressAltDeviceName = "press_alt"
	kollsmanAttrName   = "kollsman_inhg"
)

// AltitudeFromHub reads the latest pressure-bearing device snapshot every
// 200 ms and publishes pressure altitude as the "press_alt" virtual device.
// Wing-pod static pressure is preferred for pressure altitude; the hub
// BMP581 is the fallback and always supplies cabin_alt_ft when present.
// Pressure is Pa; pressure altitudes in ft and m. density_alt_ft uses the
// paired temperature from the same source as pressure altitude.
// baroVSITauS is the EMA time constant (seconds) for baro-derived vertical
// speed. Baro altitude is noisy, so the raw per-tick rate is heavily
// smoothed; ~2 s gives a responsive-but-stable VSI trend (real IVSIs lag
// similarly) that beats GPS climb's ~600-700 ms pipeline lag.
const baroVSITauS = 2.0

func AltitudeFromHub(ctx context.Context, holder *config.Holder, hub *live.Hub, buf *store.Buffer, st *store.Store) {
	t := time.NewTicker(200 * time.Millisecond)
	defer t.Stop()
	reload := holder.Subscribe()
	kollsman := holder.Get().KollsmanInHg()
	logPressAltAttrs(st, kollsman)
	var (
		prevAltM float64
		prevT    time.Time
		vsMs     float64
		haveVS   bool
	)
	for {
		select {
		case <-ctx.Done():
			return
		case <-reload:
			next := holder.Get().KollsmanInHg()
			if math.Abs(next-kollsman) > 1e-9 {
				kollsman = next
				logPressAltAttrs(st, kollsman)
			}
		case <-t.C:
			if holder.Get().StreamRemoved(pressAltDeviceName) {
				continue
			}
			snap := hub.SnapshotNow()
			pressPa, source, ok := findPressurePa(snap)
			if !ok {
				continue
			}
			hPa := pressPa / 100.0
			altFt := bmp280.CalcAltitude(hPa)
			altM := altFt * 0.3048
			indicatedFt := IndicatedAltFt(altFt, kollsman)
			indicatedM := indicatedFt * 0.3048
			vals := map[string]float64{
				"pressure_pa":      pressPa,
				"pressure_source":  source,
				"pressure_alt_ft":  altFt,
				"pressure_alt_m":   altM,
				"indicated_alt_ft": indicatedFt,
				"indicated_alt_m":  indicatedM,
				kollsmanAttrName:   kollsman,
			}
			if tempC, ok := findOATC(snap, source); ok {
				if da, ok := DensityAltFtFromPT(pressPa, tempC); ok {
					vals["density_alt_ft"] = da
				}
			}
			if cabFt, ok := cabinAltFt(snap); ok {
				vals["cabin_alt_ft"] = cabFt
			}
			// Baro vertical speed: EMA-smoothed rate of pressure altitude
			// (independent of altimeter setting). Reset across long gaps so
			// a skipped/stale interval can't produce a spurious spike.
			now := time.Now()
			if !prevT.IsZero() {
				dtSec := now.Sub(prevT).Seconds()
				switch {
				case dtSec > 0 && dtSec < 2.0:
					rate := (altM - prevAltM) / dtSec
					if haveVS {
						alpha := dtSec / (baroVSITauS + dtSec)
						vsMs += alpha * (rate - vsMs)
					} else {
						vsMs = rate
						haveVS = true
					}
				case dtSec >= 2.0:
					haveVS = false
				}
			}
			prevAltM = altM
			prevT = now
			if haveVS {
				vals["vs_ms"] = vsMs
			}
			sm := live.Sample{
				Device: pressAltDeviceName,
				TsNs:   now.UnixNano(),
				Values: vals,
			}
			hub.Publish(sm)
			if buf != nil {
				buf.Append(sm)
			}
		}
	}
}

// Standard-atmosphere constants matching goflying sensors/bmp280.CalcAltitude
// (US feet form). 29.92 inHg is defined as 1013.25 hPa for the Kollsman
// window; that is the altimetry convention, not the NIST inch of mercury.
const (
	pressAltScaleFt = 145366.45
	pressAltExp     = 0.190284
	isaP0HPa        = 1013.25
	tropopauseM     = 11000.0
	lapseKPerM      = 0.0065
	gravityMS2      = 9.80665
)

// IndicatedAltFt returns indicated altitude in feet for a pressure altitude
// and altimeter setting in inches of mercury. It inverts the same standard
// atmosphere used for pressure altitude and recomputes height against the
// Kollsman pressure. The "1000 ft per inHg" rule is about 8% high near sea
// level relative to that model, and it does not match a panel altimeter.
func IndicatedAltFt(pressureAltFt, kollsmanInHg float64) float64 {
	if math.IsNaN(pressureAltFt) || math.IsNaN(kollsmanInHg) || kollsmanInHg <= 0 {
		return pressureAltFt
	}
	pHPa, ok := pressureHPaFromAltFt(pressureAltFt)
	if !ok {
		return pressureAltFt
	}
	pSet := kollsmanInHg * (isaP0HPa / config.DefaultKollsmanInHg)
	return pressAltScaleFt * (1 - math.Pow(pHPa/pSet, pressAltExp))
}

func pressureHPaFromAltFt(altFt float64) (float64, bool) {
	ratio := 1 - altFt/pressAltScaleFt
	if ratio <= 0 || math.IsNaN(ratio) {
		return 0, false
	}
	return isaP0HPa * math.Pow(ratio, 1/pressAltExp), true
}

// DensityAltFt is the pilot rule of thumb: 120 ft per °C from ISA, with a
// 2 °C/1000 ft lapse. The recorder does not store this. Live density_alt_ft
// is DensityAltFtFromPT.
func DensityAltFt(pressureAltFt, oatC float64) float64 {
	isa := isaTempCAtPAFt(pressureAltFt)
	return pressureAltFt + 120.0*(oatC-isa)
}

// DensityAltFtFromPT returns density altitude in feet: the ISA altitude
// whose density equals P/(R T). Troposphere to 11 km, then the isothermal
// stratosphere. Temperature is the caller's sensor (pod static_temp_c or
// cabin temp), not a recovery-corrected OAT.
func DensityAltFtFromPT(pressPa, oatC float64) (float64, bool) {
	if !validPressurePa(pressPa) || !validTempC(oatC) {
		return 0, false
	}
	tK := oatC + 273.15
	rho := pressPa / (dryAirR * tK)
	rho0 := isaP0Pa / (dryAirR * isaT0K)
	if rho <= 0 || rho0 <= 0 || math.IsNaN(rho) {
		return 0, false
	}
	sigma := rho / rho0
	exp := gravityMS2/(dryAirR*lapseKPerM) - 1
	tTrop := isaT0K - lapseKPerM*tropopauseM
	sigmaTrop := math.Pow(tTrop/isaT0K, exp)
	var hM float64
	if sigma >= sigmaTrop {
		theta := math.Pow(sigma, 1/exp)
		hM = (isaT0K / lapseKPerM) * (1 - theta)
	} else {
		rhoTrop := rho0 * sigmaTrop
		hM = tropopauseM + (dryAirR*tTrop/gravityMS2)*math.Log(rhoTrop/rho)
	}
	if math.IsNaN(hM) {
		return 0, false
	}
	return hM / 0.3048, true
}

func isaTempCAtPAFt(paFt float64) float64 {
	return 15.0 - 2.0*(paFt/1000.0)
}

// findPressurePa returns barometric pressure in Pa and a pressure_source code.
// Prefers the wing-pod bmp581 static pressure for pressure altitude; falls
// back to the hub bmp581, then to a legacy cabin IIO pressure_pa column.
func findPressurePa(s live.Snapshot) (pa float64, source float64, ok bool) {
	if pa, ok := podStaticPa(s); ok {
		return pa, PressureSourcePod, true
	}
	if pa, ok := hubBMP581Pa(s); ok {
		return pa, PressureSourceHub, true
	}
	wingBaro := pod.DefaultDeviceName(wire.SensorStatic)
	for name, sm := range s.Devices {
		if name == "press_alt" || name == pod.DeviceName || name == wingBaro {
			continue
		}
		if pa, ok := cabinPressurePa(sm); ok {
			return pa, PressureSourceHub, true
		}
	}
	return 0, 0, false
}

func findOATC(s live.Snapshot, source float64) (float64, bool) {
	switch source {
	case PressureSourcePod:
		if sm, ok := podStaticSample(s); ok {
			return sampleTempC(sm, pod.ChStaticTemp)
		}
	case PressureSourceHub:
		if sm, ok := hubBMP581Sample(s); ok {
			if c, ok := sampleTempC(sm, pod.ChStaticTemp, "temp_c", "temp"); ok {
				return c, true
			}
		}
		wingBaro := pod.DefaultDeviceName(wire.SensorStatic)
		for name, sm := range s.Devices {
			if name == "press_alt" || name == pod.DeviceName || name == wingBaro {
				continue
			}
			if _, ok := cabinPressurePa(sm); ok {
				return sampleTempC(sm, pod.ChStaticTemp, "temp_c", "temp")
			}
		}
	}
	return 0, false
}

func wingBaroName() string {
	return pod.DefaultDeviceName(wire.SensorStatic)
}

func podStaticSample(s live.Snapshot) (live.Sample, bool) {
	name := wingBaroName()
	if sm, ok := s.Devices[name]; ok {
		return sm, true
	}
	if sm, ok := s.Devices[location.Key(name, location.Pod)]; ok {
		return sm, true
	}
	return live.Sample{}, false
}

// sampleFresh is false once the snapshot clock says this sample stopped
// updating. A zero timestamp (unit tests, a partial snapshot) stays fresh.
func sampleFresh(snap live.Snapshot, sm live.Sample) bool {
	if snap.ServerTsNs == 0 || sm.TsNs == 0 {
		return true
	}
	age := snap.ServerTsNs - sm.TsNs
	return age >= 0 && age <= int64(health.StaleAfter)
}

func podStaticPa(s live.Snapshot) (float64, bool) {
	sm, ok := podStaticSample(s)
	if !ok || !sampleFresh(s, sm) {
		return 0, false
	}
	v, ok := sm.Values[pod.ChStaticP]
	if !ok || !validPressurePa(v) {
		return 0, false
	}
	return v, true
}

func hubBMP581Sample(s live.Snapshot) (live.Sample, bool) {
	name := wingBaroName()
	if sm, ok := s.Devices[location.Key(name, location.Hub)]; ok {
		return sm, true
	}
	for key, sm := range s.Devices {
		n, loc := location.Split(key)
		if loc == "" {
			loc = location.Normalize(sm.Location)
		}
		if n == name && loc == location.Hub {
			return sm, true
		}
	}
	return live.Sample{}, false
}

func hubBMP581Pa(s live.Snapshot) (float64, bool) {
	sm, ok := hubBMP581Sample(s)
	if !ok || !sampleFresh(s, sm) {
		return 0, false
	}
	v, ok := sm.Values[pod.ChStaticP]
	if !ok || !validPressurePa(v) {
		return 0, false
	}
	return v, true
}

// cabinAltFt is the pressure altitude of the cabin, from the hub BMP581
// only. It is omitted when that chip is not publishing.
func cabinAltFt(s live.Snapshot) (float64, bool) {
	pa, ok := hubBMP581Pa(s)
	if !ok {
		return 0, false
	}
	return bmp280.CalcAltitude(pa / 100.0), true
}

func sampleTempC(sm live.Sample, keys ...string) (float64, bool) {
	for _, k := range keys {
		if v, ok := sm.Values[k]; ok && !math.IsNaN(v) {
			v = units.NormalizeTempC(v)
			if validTempC(v) {
				return v, true
			}
		}
	}
	return 0, false
}

func cabinPressurePa(sm live.Sample) (float64, bool) {
	if v, ok := sm.Values[pod.ChStaticP]; ok && validPressurePa(v) {
		return v, true
	}
	if v, ok := sm.Values["pressure_pa"]; ok && validPressurePa(v) {
		return v, true
	}
	// Legacy columns before SI normalization.
	if v, ok := sm.Values["pressure"]; ok && validPressurePa(v*1000) {
		return v * 1000, true // kPa
	}
	if v, ok := sm.Values["press"]; ok && validPressurePa(v*1000) {
		return v * 1000, true
	}
	if v, ok := sm.Values["pressure_hpa"]; ok && validPressurePa(v*100) {
		return v * 100, true // hPa
	}
	return 0, false
}

func validPressurePa(v float64) bool {
	// Lower bound rejects hPa/kPa mistaken for Pa; upper bound rejects a
	// glitch or a double kPa->Pa conversion (sea-level static maxes around
	// ~108 kPa even in a dive, so 120 kPa is generous headroom).
	return !math.IsNaN(v) && v > 10_000 && v < 120_000
}

func validTempC(v float64) bool {
	return !math.IsNaN(v) && v > -100 && v < 200
}

func logPressAltAttrs(st *store.Store, kollsman float64) {
	if st == nil {
		return
	}
	if err := st.LogAttrs(pressAltDeviceName, location.Hub, []store.AttrRecord{{
		Attr:  kollsmanAttrName,
		Value: strconv.FormatFloat(kollsman, 'f', 2, 64),
	}}); err != nil {
		log.Printf("derive: log press_alt attrs: %v", err)
	}
}
