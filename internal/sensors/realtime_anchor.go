package sensors

import (
	"log"
	"time"
)

// realtimeSlackNs is how far an IIO timestamp may sit ahead of the read
// before the capture anchor is treated as stuck in the future. A healthy
// hwfifo sample is slightly older than the read. 50 ms covers scheduling
// and the driver's own 20 ms FIFO grace without hiding a real lead.
const realtimeSlackNs = int64(50 * time.Millisecond)

// realtimeAnchor removes a lead from IIO timestamps.
//
// inv_icm45600's IRQ handler reads every frame currently in the hardware
// FIFO, but inv_sensors_timestamp_interrupt is told only the watermark
// count. Each extra frame is popped at the nominal period, so the anchor
// walks past the IRQ time. inv_sensors_timestamp_reset clears the init flag
// and not the anchor, and the next init only moves it forward, so the lead
// survives a buffer reopen and a kingfisher restart until the driver is
// reloaded. Gyro and accel each have their own kernel anchor; one capture
// loop owns this correction.
type realtimeAnchor struct {
	corr int64
	last int64
	has  bool
}

// apply returns the timestamp to store and the correction subtracted from
// kernelNs. nowNs is the wall clock at the read. A kernel timestamp that is
// already at or before the read drops the correction. The result never moves
// backward, and it is not left more than realtimeSlackNs ahead of nowNs.
func (a *realtimeAnchor) apply(kernelNs, nowNs int64) (ts int64, corr int64) {
	if kernelNs == 0 {
		return a.keep(nowNs), a.corr
	}
	if kernelNs <= nowNs+realtimeSlackNs {
		a.corr = 0
		return a.keep(kernelNs), 0
	}
	adjusted := kernelNs - a.corr
	if adjusted > nowNs+realtimeSlackNs {
		target := nowNs
		if a.has && target < a.last {
			target = a.last
		}
		a.corr = kernelNs - target
		adjusted = target
	}
	// The kernel anchor does not move while no frames are popped. After a
	// multi-second stall the corrected time would sit that far in the past
	// even though the frame just read is new (the reopen drains the queue).
	// Land it on the read, and shrink the correction to match.
	if a.corr > 0 && adjusted < nowNs-realtimeSlackNs {
		a.corr = kernelNs - nowNs
		if a.corr < 0 {
			a.corr = 0
		}
		adjusted = kernelNs - a.corr
	}
	if a.has && adjusted < a.last {
		adjusted = a.last
		a.corr = kernelNs - adjusted
	}
	a.last = adjusted
	a.has = true
	return adjusted, a.corr
}

func (a *realtimeAnchor) keep(ts int64) int64 {
	if a.has && ts < a.last {
		ts = a.last
	}
	a.last = ts
	a.has = true
	return ts
}

// noteTimestampLead applies the anchor and logs when a lead appears or
// clears. noted is per capture loop so a long lead logs once.
func noteTimestampLead(name string, a *realtimeAnchor, noted *bool, kernelNs, nowNs int64) int64 {
	ts, corr := a.apply(kernelNs, nowNs)
	switch {
	case corr > realtimeSlackNs && !*noted:
		log.Printf("sensors: %s: IIO timestamp led the wall clock by %s — anchoring samples to realtime",
			name, time.Duration(corr).Truncate(time.Millisecond))
		*noted = true
	case corr == 0 && *noted:
		log.Printf("sensors: %s: IIO timestamps back on the wall clock", name)
		*noted = false
	}
	return ts
}
