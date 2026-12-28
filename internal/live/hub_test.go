package live

import (
	"testing"
	"time"
)

func TestPublishStampsRecvMonoNs(t *testing.T) {
	h := NewHub()
	before := monotonicNs()
	h.Publish(Sample{Device: "icm45686-accel", TsNs: 1, Values: map[string]float64{"accel_x": 0}})
	after := monotonicNs()
	sm := h.SnapshotNow().Devices["icm45686-accel"]
	if sm.RecvMonoNs < before || sm.RecvMonoNs > after {
		t.Fatalf("RecvMonoNs %d not in [%d,%d]", sm.RecvMonoNs, before, after)
	}
	if h.SnapshotNow().ServerMonoNs == 0 {
		t.Fatal("snapshot missing ServerMonoNs")
	}
}

func TestForgetDropsLatestSample(t *testing.T) {
	h := NewHub()
	h.Publish(Sample{Device: "ups", TsNs: 1, Values: map[string]float64{"soc_pct": 50}})
	h.Publish(Sample{Device: "gps", TsNs: 2, Values: map[string]float64{"fix": 3}})
	h.Forget("ups")
	snap := h.SnapshotNow()
	if _, ok := snap.Devices["ups"]; ok {
		t.Fatal("forgotten ups still in snapshot")
	}
	if _, ok := snap.Devices["gps"]; !ok {
		t.Fatal("gps should remain")
	}
}

func TestPublishKeepsExplicitRecvMonoNs(t *testing.T) {
	h := NewHub()
	h.Publish(Sample{Device: "gps", TsNs: time.Now().UnixNano(), RecvMonoNs: 42})
	if got := h.SnapshotNow().Devices["gps"].RecvMonoNs; got != 42 {
		t.Fatalf("RecvMonoNs %d want 42", got)
	}
}
