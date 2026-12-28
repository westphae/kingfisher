package ups

import (
	"context"
	"encoding/json"
	"log"
	"math"
	"sync"
	"time"

	"github.com/westphae/kingfisher/internal/config"
	"github.com/westphae/kingfisher/internal/live"
	"github.com/westphae/kingfisher/internal/store"
)

// Device is the hub/SQLite device name.
const Device = "ups"

// openRetry spaces re-open attempts for a missing gauge or GPIO line; a HAT
// that is absent (or an unloaded i2c-dev module) is an expected state, not
// an error loop.
const openRetry = 30 * time.Second

// Monitor polls the X1200 fuel gauge and the driver's AC state and publishes
// the `ups` device. It never powers the machine off: the x120x kernel driver
// plus UPower own that decision, and systemd stops this service (SIGTERM,
// TimeoutStopSec=45) so the DB closes cleanly on the way down.
type Monitor struct {
	holder *config.Holder
	hub    *live.Hub
	buf    *store.Buffer
	st     *store.Store

	// injectable for tests
	openGauge func() (Gauge, error)
	openPLD   func() (PLD, error)

	gauge          Gauge
	pld            PLD
	gaugeNextTryNs int64
	pldNextTryNs   int64
	gaugeWasOK     bool
	pldWasOK       bool
	loggedAC       bool // force one AC-state log line even if it starts unavailable
	acWasOK        bool
	haveACState    bool
	wroteVersion   bool

	dec deciderState

	mu           sync.Mutex
	snap         Snapshot
	lastSampleNs int64
}

// New builds a Monitor. hub is required; buf/st may be nil (skip persistence
// / metadata).
func New(holder *config.Holder, hub *live.Hub, buf *store.Buffer, st *store.Store) *Monitor {
	return &Monitor{
		holder:    holder,
		hub:       hub,
		buf:       buf,
		st:        st,
		openGauge: openGauge,
		openPLD:   openPLD,
	}
}

// Status returns the latest snapshot for /api/status.
func (m *Monitor) Status() Snapshot {
	if m == nil || m.holder == nil || !m.holder.Get().UPS.Enabled {
		return Snapshot{Enabled: false}
	}
	m.mu.Lock()
	defer m.mu.Unlock()
	s := m.snap
	s.Enabled = true
	if m.lastSampleNs > 0 {
		s.SampleAgeS = float64(time.Now().UnixNano()-m.lastSampleNs) / 1e9
	}
	return s
}

// Run polls until ctx or stop is cancelled. The X1200 path stays in the
// binary; ups.enabled only starts or pauses sampling so a live disable
// stops recording and a later re-enable resumes without a restart.
func (m *Monitor) Run(ctx context.Context, stop <-chan struct{}) {
	reload := m.holder.Subscribe()
	defer m.closeAll()
	var ticker *time.Ticker
	stopTicker := func() {
		if ticker != nil {
			ticker.Stop()
			ticker = nil
		}
	}
	defer stopTicker()

	start := func() {
		cfg := m.holder.Get().UPS
		rate := cfg.RateHzEffective()
		log.Printf("ups: X1200 monitor at %.2f Hz (recording only; poweroff owned by x120x driver + UPower at %.0f%% SOC)",
			rate, cfg.PoweroffSocEffective())
		stopTicker()
		ticker = time.NewTicker(hzDur(rate))
		m.poll()
	}
	pause := func() {
		stopTicker()
		m.closeAll()
		m.mu.Lock()
		m.snap = Snapshot{Enabled: false}
		m.lastSampleNs = 0
		m.mu.Unlock()
		if m.hub != nil {
			m.hub.Forget(Device)
		}
		log.Printf("ups: disabled")
	}

	if m.holder.Get().UPS.Enabled {
		start()
	} else {
		pause()
	}
	for {
		var tick <-chan time.Time
		if ticker != nil {
			tick = ticker.C
		}
		select {
		case <-ctx.Done():
			return
		case <-stop:
			return
		case <-reload:
			cfg := m.holder.Get().UPS
			if !cfg.Enabled {
				if ticker != nil {
					pause()
				}
				continue
			}
			if ticker == nil {
				start()
				continue
			}
			ticker.Reset(hzDur(cfg.RateHzEffective()))
		case <-tick:
			if !m.holder.Get().UPS.Enabled {
				pause()
				continue
			}
			m.poll()
		}
	}
}

func (m *Monitor) poll() {
	now := time.Now()
	nowNs := now.UnixNano()
	cfg := m.holder.Get().UPS

	var (
		r       reading
		lastErr string
	)

	// Gauge: lazy open with backoff, drop the handle on read error so the
	// next cycle re-probes (a transient bus error then self-heals).
	if m.gauge == nil && nowNs >= m.gaugeNextTryNs {
		g, err := m.openGauge()
		if err != nil {
			m.gaugeNextTryNs = nowNs + openRetry.Nanoseconds()
			lastErr = err.Error()
		} else {
			m.gauge = g
			if !m.wroteVersion {
				if v, err := g.Version(); err == nil {
					log.Printf("ups: MAX17040 present (version 0x%04x)", v)
					if m.st != nil {
						_ = m.st.SetMeta("ups_gauge_version", jsonNum(v))
					}
					m.wroteVersion = true
				}
			}
		}
	}
	if m.gauge != nil {
		v, soc, err := m.gauge.ReadVoltageSOC()
		if err != nil {
			lastErr = err.Error()
			m.gauge.Close()
			m.gauge = nil
			m.gaugeNextTryNs = nowNs + openRetry.Nanoseconds()
		} else {
			r.gaugeOK = true
			r.voltageV = v
			r.socPct = soc
		}
	}
	if r.gaugeOK != m.gaugeWasOK {
		if r.gaugeOK {
			log.Printf("ups: fuel gauge online")
		} else {
			log.Printf("ups: fuel gauge unavailable: %s", lastErr)
		}
		m.gaugeWasOK = r.gaugeOK
	}

	// AC state from the driver's sysfs node, same shape.
	if m.pld == nil && nowNs >= m.pldNextTryNs {
		p, err := m.openPLD()
		if err != nil {
			m.pldNextTryNs = nowNs + openRetry.Nanoseconds()
			lastErr = err.Error()
		} else {
			m.pld = p
		}
	}
	if m.pld != nil {
		ac, err := m.pld.ACPresent()
		if err != nil {
			lastErr = err.Error()
			m.pld.Close()
			m.pld = nil
			m.pldNextTryNs = nowNs + openRetry.Nanoseconds()
		} else {
			r.pldOK = true
			r.acOK = ac
		}
	}
	if r.pldOK != m.pldWasOK || !m.loggedAC {
		if r.pldOK {
			log.Printf("ups: AC state online via %s (ac=%v)", acOnlinePath, r.acOK)
		} else {
			log.Printf("ups: AC state unavailable (is the x120x driver loaded?): %s", lastErr)
		}
		m.pldWasOK = r.pldOK
		m.loggedAC = true
	}

	v := decide(&m.dec, nowNs, r, cfg.PoweroffSocEffective())
	if r.pldOK {
		if m.haveACState && m.acWasOK != r.acOK {
			if r.acOK {
				log.Printf("ups: external power restored")
			} else {
				log.Printf("ups: external power lost — on battery (%.1fV, %.1f%%)", r.voltageV, r.socPct)
			}
		}
		m.acWasOK = r.acOK
		m.haveACState = true
	}

	vals := map[string]float64{
		"gauge_ok": b2f(r.gaugeOK),
		"pld_ok":   b2f(r.pldOK),
	}
	if r.gaugeOK {
		vals["voltage_v"] = r.voltageV
		vals["soc_pct"] = r.socPct
	}
	if r.pldOK {
		vals["ac_ok"] = b2f(r.acOK)
		vals["on_battery_s"] = v.onBatteryS
	}
	if !math.IsNaN(v.timeRemainingS) {
		vals["time_remaining_s"] = v.timeRemainingS
	}
	if !cfg.Enabled {
		return
	}
	sm := live.Sample{Device: Device, TsNs: nowNs, Values: vals}
	m.hub.Publish(sm)
	if m.buf != nil {
		m.buf.Append(sm)
	}

	tte := v.timeRemainingS
	if math.IsNaN(tte) {
		tte = -1
	}
	m.mu.Lock()
	m.snap = Snapshot{
		Enabled:        true,
		Present:        r.gaugeOK,
		PLDOk:          r.pldOK,
		VoltageV:       r.voltageV,
		SocPct:         r.socPct,
		ACOk:           r.acOK,
		OnBatteryS:     v.onBatteryS,
		TimeRemainingS: tte,
		PoweroffSocPct: cfg.PoweroffSocEffective(),
		LastError:      lastErr,
	}
	m.lastSampleNs = nowNs
	m.mu.Unlock()
}

func (m *Monitor) closeAll() {
	if m.gauge != nil {
		m.gauge.Close()
		m.gauge = nil
	}
	if m.pld != nil {
		m.pld.Close()
		m.pld = nil
	}
}

func jsonNum(v uint16) string {
	b, _ := json.Marshal(v)
	return string(b)
}

func b2f(b bool) float64 {
	if b {
		return 1
	}
	return 0
}

func hzDur(hz float64) time.Duration {
	if hz <= 0 {
		hz = 1
	}
	return time.Duration(float64(time.Second) / hz)
}
