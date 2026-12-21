package derive

import (
	"bytes"
	"log"
	"strings"
	"testing"
	"time"

	"github.com/westphae/goflying/ahrs"
	"github.com/westphae/kingfisher/internal/config"
	"github.com/westphae/kingfisher/internal/gps"
	"github.com/westphae/kingfisher/internal/live"
)

// A cabin IMU (accel/gyro, no mag) plus a pod MMC5983 must fuse the pod mag
// brought into the fuselage frame via the compass mount correction — NOT the
// raw pod-axis vector. With no SensorMountR configured, applySensorMount's
// default mmc5983 fix inverts Z, so M3 must be the negated pod Z.
func TestBuildMeasurementPodMagMountCorrected(t *testing.T) {
	now := time.Now().UnixNano()
	snap := live.Snapshot{
		ServerTsNs: now,
		Devices: map[string]live.Sample{
			"icm45686": {TsNs: now, Values: map[string]float64{
				"accel_x": 0, "accel_y": 0, "accel_z": 9.80665,
				"anglvel_x": 0, "anglvel_y": 0, "anglvel_z": 0,
			}},
			"mmc5983": {TsNs: now, Values: map[string]float64{
				"mag_x_ut": 20, "mag_y_ut": 5, "mag_z_ut": 40,
			}},
		},
	}
	m, magSrc := buildMeasurement(snap, gps.Fix{}, &config.Compass{})
	if m == nil {
		t.Fatal("nil measurement")
	}
	if magSrc != "mmc5983" {
		t.Fatalf("magSrc=%q want mmc5983", magSrc)
	}
	if !m.MValid {
		t.Fatal("MValid should be true for a fresh pod mag")
	}
	if m.M1 != 20 || m.M2 != 5 || m.M3 != -40 {
		t.Fatalf("pod mag not mount-corrected: M=(%v,%v,%v) want (20,5,-40)", m.M1, m.M2, m.M3)
	}
}

// A stale pod mag (last sample older than the TTL) must not be fused — the
// fused heading must fall back to attitude-only rather than locking to a
// frozen magnetic vector.
func TestBuildMeasurementRejectsStalePodMag(t *testing.T) {
	now := time.Now().UnixNano()
	snap := live.Snapshot{
		ServerTsNs: now,
		Devices: map[string]live.Sample{
			"icm45686": {TsNs: now, Values: map[string]float64{
				"accel_x": 0, "accel_y": 0, "accel_z": 9.80665,
				"anglvel_x": 0, "anglvel_y": 0, "anglvel_z": 0,
			}},
			"mmc5983": {TsNs: now - 5*int64(time.Second), Values: map[string]float64{
				"mag_x_ut": 20, "mag_y_ut": 5, "mag_z_ut": 40,
			}},
		},
	}
	m, magSrc := buildMeasurement(snap, gps.Fix{}, &config.Compass{})
	if m == nil {
		t.Fatal("nil measurement")
	}
	if m.MValid {
		t.Fatal("MValid should be false for a stale pod mag")
	}
	if magSrc != "mmc5983 (stale)" {
		t.Fatalf("magSrc=%q want \"mmc5983 (stale)\"", magSrc)
	}
}

// The cabin ICM-45686 is two IIO devices. Both must land in one measurement;
// picking either device alone zeros gyro or accel, and map iteration would
// flap between them.
func TestFindIMUMergesSplitAccelGyro(t *testing.T) {
	snap := live.Snapshot{
		Devices: map[string]live.Sample{
			"icm45686-accel": {TsNs: 10, Values: map[string]float64{
				"accel_x": 0, "accel_y": 0, "accel_z": 9.80665,
			}},
			"icm45686-gyro": {TsNs: 11, Values: map[string]float64{
				"anglvel_x": 0.01, "anglvel_y": -0.02, "anglvel_z": 0.03,
			}},
			"bmp581": {Values: map[string]float64{"static_pressure_pa": 101325}},
		},
	}
	var name string
	for i := 0; i < 30; i++ {
		n, sm, ok := findIMU(snap)
		if !ok {
			t.Fatal("expected merged IMU")
		}
		if i == 0 {
			name = n
		} else if n != name {
			t.Fatalf("IMU source flapped %q -> %q", name, n)
		}
		if sm.Values["accel_z"] != 9.80665 || sm.Values["anglvel_z"] != 0.03 {
			t.Fatalf("merged values = %+v", sm.Values)
		}
	}
	m, _ := buildMeasurement(snap, gps.Fix{}, nil)
	if m == nil {
		t.Fatal("nil measurement")
	}
	if m.A3 < 0.9 || m.A3 > 1.1 {
		t.Fatalf("A3=%v want ~1 g from the accel device", m.A3)
	}
	if m.B3 == 0 {
		t.Fatal("B3=0; gyro device was dropped")
	}
}

// A single-chip IMU+mag (icm magn_*) is used raw and is unaffected by the
// pod mount correction.
func TestBuildMeasurementSingleChipMagRaw(t *testing.T) {
	now := time.Now().UnixNano()
	snap := live.Snapshot{
		ServerTsNs: now,
		Devices: map[string]live.Sample{
			"icm20948": {TsNs: now, Values: map[string]float64{
				"accel_x": 0, "accel_y": 0, "accel_z": 9.80665,
				"anglvel_x": 0, "anglvel_y": 0, "anglvel_z": 0,
				"magn_x": 11, "magn_y": 22, "magn_z": 33,
			}},
		},
	}
	m, magSrc := buildMeasurement(snap, gps.Fix{}, &config.Compass{})
	if m == nil || !m.MValid {
		t.Fatal("expected valid measurement with mag")
	}
	if magSrc != "icm20948" {
		t.Fatalf("magSrc=%q want icm20948", magSrc)
	}
	if m.M1 != 11 || m.M2 != 22 || m.M3 != 33 {
		t.Fatalf("single-chip mag should be raw: M=(%v,%v,%v)", m.M1, m.M2, m.M3)
	}
}

func movingMeasurement(tSec, tw float64) *ahrs.Measurement {
	m := ahrs.NewMeasurement()
	m.T = tSec
	m.TW = tw
	m.WValid = true
	m.W1 = 0
	m.W2 = 80 // kt north, above minGS
	m.A1, m.A2, m.A3 = 0, 0, 1
	m.B1, m.B2, m.B3 = 0, 0, 0
	return m
}

func TestShouldComputeAHRS_holdsBetween10HzFixes(t *testing.T) {
	m := movingMeasurement(1.00, 100.0)
	if !shouldComputeAHRS(m, 0, 0) {
		t.Fatal("first GPS sample must compute")
	}
	if !shouldComputeAHRS(m, 99.9, 20*time.Millisecond) {
		t.Fatal("new TW must compute")
	}
	held := movingMeasurement(1.05, 100.0)
	if shouldComputeAHRS(held, 100.0, 50*time.Millisecond) {
		t.Fatal("held TW with fresh GPS must skip")
	}
	if !shouldComputeAHRS(held, 100.0, gpsTWHold) {
		t.Fatal("held TW after gpsTWHold must compute so a real stall logs")
	}
	noGPS := movingMeasurement(1.05, 100.0)
	noGPS.WValid = false
	if !shouldComputeAHRS(noGPS, 100.0, 0) {
		t.Fatal("attitude-only ticks must still compute")
	}
}

func TestAHRS_healthy10HzDoesNotLogStall(t *testing.T) {
	var buf bytes.Buffer
	prev := log.Writer()
	log.SetOutput(&buf)
	defer log.SetOutput(prev)

	provider := ahrs.NewSimpleAHRS()
	var lastTW float64
	t0 := 1_766_000_000.0
	// 3 s of 20 Hz AHRS with 10 Hz GPS: TW advances every other tick.
	for i := 0; i < 60; i++ {
		tSec := t0 + float64(i)*0.05
		tw := t0 + float64(i/2)*0.10
		age := time.Duration(i%2) * 50 * time.Millisecond
		m := movingMeasurement(tSec, tw)
		if !shouldComputeAHRS(m, lastTW, age) {
			continue
		}
		provider.Compute(m)
		lastTW = m.TW
	}
	text := buf.String()
	if strings.Contains(text, "GPS updates stalled") || strings.Contains(text, "GPS updates resumed") {
		t.Fatalf("healthy 10 Hz GPS logged a stall:\n%s", text)
	}
}

func TestAHRS_gpsOutageStillLogs(t *testing.T) {
	var buf bytes.Buffer
	prev := log.Writer()
	log.SetOutput(&buf)
	defer log.SetOutput(prev)

	provider := ahrs.NewSimpleAHRS()
	var lastTW float64
	t0 := 1_766_000_000.0
	tw := t0
	for i := 0; i < 10; i++ {
		tSec := t0 + float64(i)*0.05
		if i%2 == 0 {
			tw = tSec
		}
		m := movingMeasurement(tSec, tw)
		if shouldComputeAHRS(m, lastTW, time.Duration(i%2)*50*time.Millisecond) {
			provider.Compute(m)
			lastTW = m.TW
		}
	}
	// Freeze GPS for 2.5 s. Age grows; after gpsTWHold, Compute runs and
	// SimpleAHRS logs the stall once.
	heldTW := lastTW
	for i := 0; i < 50; i++ {
		tSec := t0 + 0.5 + float64(i)*0.05
		age := time.Duration(i+1) * 50 * time.Millisecond
		m := movingMeasurement(tSec, heldTW)
		if shouldComputeAHRS(m, lastTW, age) {
			provider.Compute(m)
			lastTW = m.TW
		}
	}
	text := buf.String()
	if !strings.Contains(text, "GPS updates stalled") {
		t.Fatalf("genuine outage did not log stall:\n%s", text)
	}
	if strings.Contains(text, "resumed after 0s") {
		t.Fatalf("outage resumed immediately:\n%s", text)
	}

	buf.Reset()
	resumeTW := t0 + 3.0
	m := movingMeasurement(t0+3.0, resumeTW)
	if !shouldComputeAHRS(m, lastTW, 0) {
		t.Fatal("resumed GPS must compute")
	}
	provider.Compute(m)
	text = buf.String()
	if !strings.Contains(text, "GPS updates resumed") {
		t.Fatalf("resume not logged:\n%s", text)
	}
	if strings.Contains(text, "after 0s") {
		t.Fatalf("resume reported 0s after a multi-second outage:\n%s", text)
	}
}

func TestGPSSampleAge_usesMonotonicReceive(t *testing.T) {
	snap := live.Snapshot{
		ServerTsNs:   2_000_000_000_000,
		ServerMonoNs: 5_000_000_000,
		Devices: map[string]live.Sample{
			"gps": {TsNs: 1, RecvMonoNs: 4_900_000_000},
		},
	}
	if got := gpsSampleAge(snap); got != 100*time.Millisecond {
		t.Fatalf("age %s want 100ms", got)
	}
	if got := gpsSampleAge(live.Snapshot{}); got != gpsTWHold {
		t.Fatalf("missing GPS age %s", got)
	}
}
