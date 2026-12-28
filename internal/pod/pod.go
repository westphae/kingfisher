// Package pod is the Pi-side ingest path for the wing-pod telemetry. It
// owns a Transport (UDP today; ESP-NOW dongle later), decodes wire-format
// frames, performs a small EMA time-sync between pod uptime and Pi wall time,
// and republishes each Reading as a live.Sample under the device name "pod".
// The reconstructed TsNs lives on the same wall-clock base as buffered IIO,
// GPS, and derived streams once the Pi clock is GNSS-disciplined. A podReader
// is registered with sensors.Registry purely so the existing /api/devices UI
// can render and write per-sensor settings; the data path does NOT go through
// sensors.runOne.
package pod

import (
	"context"
	"log"
	"sync"
	"sync/atomic"
	"time"

	"github.com/westphae/kingfisher/internal/config"
	"github.com/westphae/kingfisher/internal/live"
	"github.com/westphae/kingfisher/internal/location"
	"github.com/westphae/kingfisher/internal/pod/wire"
	"github.com/westphae/kingfisher/internal/sensors"
	"github.com/westphae/kingfisher/internal/store"
)

const (
	pingInterval = 5 * time.Second
	cmdQueueSize = 16
	// emaShift = 4 → α = 1/16. Heavier on history, light on new samples;
	// at >10 batches/sec we converge in well under a second from cold
	// start while staying robust to single-packet transit jitter.
	emaShift = 4
	// tsClampPast / tsClampFuture bound a reconstructed reading's TsNs
	// around receive time. This is a CORRUPTION sanity ceiling (catch a
	// negative/underflowed TsNs that would store as a year-2262 row, or a
	// bogus pod uptime), NOT a legitimate-age limit: the pod's per-sensor
	// ring buffers up to BUFFER_MAX_READINGS (128) samples, so during a
	// link outage the oldest legitimately-buffered reading can be
	// 128 / min_rate ≈ 128/10 Hz ≈ 13 s old, and in burst mode the burst
	// store legitimately holds a full collect window (default 60 s, longer
	// when uplinks fail and the rings wrap). tsClampPast must stay well
	// above that so a real buffered backlog is preserved, not collapsed
	// onto recvNs. 10 min leaves huge margin while still catching insane
	// values. 1 s future covers minor offset overshoot / clock skew.
	tsClampPast   = int64(10 * time.Minute)
	tsClampFuture = int64(1 * time.Second)
)

// Client owns the pod ingest loop. One Client per pod (v1 supports one).
type Client struct {
	addr string

	transport Transport
	hub       *live.Hub
	buf       *store.Buffer
	st        *store.Store
	registry  *sensors.Registry
	cfg       *config.Holder

	learnedSaveMu   sync.Mutex
	lastSavedQmax   uint16
	lastSavedDesign uint16
	lastSavedAt     time.Time

	reader *reader

	// protoWarned is the last pod proto_version we logged a wire-mismatch
	// warning for (touched only on the recv goroutine in dispatch; 0 = none).
	protoWarned uint8

	loggedMu sync.Mutex
	logged   map[string][]store.AttrRecord
	cmdOut   chan outboundCmd

	cmdSeq    atomic.Uint32
	pending   map[uint32]pendingEntry
	pendingMu sync.Mutex

	lastRxNs atomic.Int64

	// tsClamped counts readings whose reconstructed timestamp landed
	// outside [recvNs-10s, recvNs+1s] and were fallback-stamped to recvNs.
	// Bumped from the recv goroutine, read by the status surface.
	tsClamped atomic.Uint64

	// offsetNs is (pi_wall_ns at receive) - (pod_uptime_ns of that batch),
	// EMA-smoothed. Set the first time a SampleBatch lands; updated on
	// every subsequent batch. Stored atomically so the AHRS hot path
	// could later read it without locking.
	offsetNs     atomic.Int64
	offsetInited atomic.Bool

	// linkSeq tracks the highest seq we've observed; gaps indicate loss.
	linkSeq   uint32
	rxBatches atomic.Uint64
	rxDropped atomic.Uint64
	txPackets atomic.Uint64

	// Drop recency: the cockpit chip warns only on drops the hub could have
	// received (not the pod's backlog from before we were listening) and only
	// for recentDropWindow after the last one.
	lastDropNs       atomic.Int64
	podDropBase      atomic.Uint64 // baseline of the pod's cumulative DroppedReadings
	podDropBaselined atomic.Bool

	lastStatusNs          atomic.Int64
	statusRssi            atomic.Int32
	statusBattery         atomic.Uint32
	statusPowerMode       atomic.Uint32
	statusSleepReason     atomic.Uint32
	statusBufferDepth     atomic.Uint32
	statusDroppedReadings atomic.Uint64

	lastBatteryTelemetryNs  atomic.Int64
	telemetryBatteryV       atomic.Uint32
	telemetryBatteryI       atomic.Uint32
	telemetryBatteryP       atomic.Uint32
	telemetryBatteryCap     atomic.Uint32
	telemetryBatteryTime    atomic.Uint32
	telemetryBatterySoc     atomic.Uint32
	telemetryBatteryLearned atomic.Uint32

	mu sync.Mutex
}

// New constructs a Client. Caller must call Run to start it. The hub and
// buffer must be the same instances the rest of kingfisher uses so the
// pod's samples land in the cockpit UI and the flight DB.
//
// transport is the link to the pod. Pass nil to skip wiring (useful for
// tests that drive the reader directly).
func New(addr string, transport Transport, hub *live.Hub, buf *store.Buffer, st *store.Store, reg *sensors.Registry, cfg *config.Holder) *Client {
	cmdOut := make(chan outboundCmd, cmdQueueSize)
	c := &Client{
		addr:      addr,
		transport: transport,
		hub:       hub,
		buf:       buf,
		st:        st,
		registry:  reg,
		cfg:       cfg,
		reader:    newReader(cmdOut),
		cmdOut:    cmdOut,
	}
	if reg != nil {
		reg.Register(c.reader, DeviceName, location.Pod)
		for _, name := range DefaultPodDeviceNames() {
			reg.RegisterAlias(name, c.reader, location.Pod)
		}
	}
	if cfg != nil {
		c.reader.SetDesignCapacityFromConfig(cfg.Get().PodBatteryCapacityMah())
		c.applySavedSettings(false)
		c.refreshRegistryViews()
	}
	c.logPodSensorAttrs()
	return c
}

// Run blocks until stop is closed. It runs four concurrent loops:
// recv (decodes frames from the transport), send (writes outbound Cmd
// frames), pinger (periodic time-sync probes), and the stop watcher.
func (c *Client) Run(stop <-chan struct{}) {
	if c.transport == nil {
		log.Printf("pod: no transport; idle")
		<-stop
		return
	}
	ctx, cancel := context.WithCancel(context.Background())
	defer cancel()

	var wg sync.WaitGroup
	wg.Add(1)
	go func() { defer wg.Done(); c.runRecv(ctx) }()
	wg.Add(1)
	go func() { defer wg.Done(); c.runSend(ctx) }()
	wg.Add(1)
	go func() { defer wg.Done(); c.runPinger(ctx) }()
	wg.Add(1)
	go func() { defer wg.Done(); c.runPendingExpiry(ctx) }()
	if c.cfg != nil {
		wg.Add(1)
		go func() { defer wg.Done(); c.runConfigReload(ctx) }()
	}

	<-stop
	cancel()
	_ = c.transport.Close()
	wg.Wait()
}

func (c *Client) runRecv(ctx context.Context) {
	for {
		frame, peer, err := c.transport.Recv(ctx)
		if err != nil {
			if ctx.Err() != nil {
				return
			}
			log.Printf("pod: recv: %v", err)
			continue
		}
		c.dispatch(frame, peer)
	}
}

func (c *Client) runSend(ctx context.Context) {
	for {
		select {
		case <-ctx.Done():
			return
		case out := <-c.cmdOut:
			seq := c.cmdSeq.Add(1)
			if out.HasPrev {
				if set, ok := out.Cmd.(wire.CmdSetRate); ok {
					c.trackPending(seq, set.Sensor, out.PrevHz)
				}
			}
			if out.HasDesign {
				c.trackPendingDesign(seq)
			}
			if err := c.transport.Send(wire.CmdFrame{Seq: seq, Cmd: out.Cmd}); err != nil {
				log.Printf("pod: send cmd seq=%d: %v", seq, err)
				if e, ok := c.clearPending(seq); ok {
					c.reader.setRateHz(e.rollbackSensor, e.rollbackHz)
				}
			} else {
				c.noteTxOK()
			}
		}
	}
}

func (c *Client) runPendingExpiry(ctx context.Context) {
	t := time.NewTicker(500 * time.Millisecond)
	defer t.Stop()
	for {
		select {
		case <-ctx.Done():
			return
		case <-t.C:
			c.expirePending()
		}
	}
}

func (c *Client) runPinger(ctx context.Context) {
	t := time.NewTicker(pingInterval)
	defer t.Stop()
	var seq uint32
	for {
		select {
		case <-ctx.Done():
			return
		case <-t.C:
			seq++
			// The pinger lives on the Pi; its "uptime" is wall-time ns.
			ping := wire.Ping{Seq: seq, SenderUptimeUs: uint64(time.Now().UnixNano() / 1000)}
			if err := c.transport.Send(ping); err != nil {
				// Most common cause is "no peer learned yet"; quiet log.
				log.Printf("pod: ping: %v", err)
			} else {
				c.noteTxOK()
			}
		}
	}
}

// dispatch routes one decoded frame to its handler.
func (c *Client) dispatch(frame wire.Frame, peer string) {
	c.noteRx()
	switch f := frame.(type) {
	case wire.Hello:
		log.Printf("pod: hello from %s fw=%#x sensors=%d", peer, f.FwVersion, len(f.Caps.Sensors))
		if f.ProtoVersion != wire.ProtoVersion && f.ProtoVersion != c.protoWarned {
			log.Printf("pod: WARNING: wire proto mismatch — pod reports proto_version=%d but Pi expects %d; reflash the pod to match (sensor frames may be mis-decoded)",
				f.ProtoVersion, wire.ProtoVersion)
			c.protoWarned = f.ProtoVersion
		}
		c.reader.applyHello(f)
		c.syncRegistryAliases()
		c.applySavedSettings(true)
		c.refreshRegistryViews()
		c.logPodSensorAttrs()
	case wire.Status:
		c.noteStatus(f)
		log.Printf("pod: status uptime=%dus batt=%.2fV rssi=%ddBm tx=%d", f.PodUptimeUs, f.BatteryV, f.RssiDBm, f.TxSeq)
	case wire.SampleBatch:
		c.onBatch(f)
	case wire.Ack:
		if e, ok := c.clearPending(f.ForSeq); ok {
			if !f.OK {
				if e.rollbackDesign {
					if mah, ok := c.reader.revertPendingDesign(); ok {
						c.revertPodBatteryCapacityConfig(mah)
					}
					log.Printf("pod: ack for_seq=%d rejected; reverted design capacity", f.ForSeq)
				} else {
					c.reader.setRateHz(e.rollbackSensor, e.rollbackHz)
					log.Printf("pod: ack for_seq=%d rejected; reverted %s to %d Hz", f.ForSeq, e.rollbackSensor, e.rollbackHz)
				}
				c.refreshRegistryViews()
			} else {
				if e.rollbackDesign {
					log.Printf("pod: ack for_seq=%d design capacity queued on pod", f.ForSeq)
				} else {
					c.logPodRateAck(e.rollbackSensor)
				}
				c.refreshRegistryViews()
			}
		} else {
			log.Printf("pod: ack for_seq=%d ok=%v (no pending)", f.ForSeq, f.OK)
		}
	case wire.Ping:
		// Echo back as a Pong. We don't pong-stamp our own uptime
		// because the pod side does the offset math.
		pong := wire.Pong{
			Seq:            f.Seq,
			SenderUptimeUs: uint64(time.Now().UnixNano() / 1000),
			EchoUptimeUs:   f.SenderUptimeUs,
		}
		if err := c.transport.Send(pong); err != nil {
			log.Printf("pod: pong send: %v", err)
		} else {
			c.noteTxOK()
		}
	case wire.Pong:
		c.maybeRefreshViewsAfterTraffic()
	case wire.CmdFrame:
		// We should never receive Cmd from the pod.
		log.Printf("pod: unexpected Cmd frame from %s", peer)
	}
}

// onBatch handles a SampleBatch: update sticky cache, refresh the pod->Pi wall
// clock offset, and publish one live.Sample per Reading using reconstructed
// measurement time on the shared host wall-clock base.
func (c *Client) onBatch(b wire.SampleBatch) {
	recvNs := time.Now().UnixNano()
	podUptimeNs := int64(b.PodUptimeUs) * 1000
	rawOffset := recvNs - podUptimeNs

	// Init/update of offset shares c.mu with linkSeq so concurrent batches
	// (unlikely with the single runRecv goroutine, but not enforced) can't
	// interleave first-batch Store with a follow-up EMA read of zero. Other
	// readers of offsetNs (e.g. status surface) still load atomically.
	c.mu.Lock()
	if !c.offsetInited.Load() {
		c.offsetNs.Store(rawOffset)
		c.offsetInited.Store(true)
	} else {
		cur := c.offsetNs.Load()
		// EMA: cur += (raw - cur) >> emaShift  ≈ cur*(1-α) + raw*α with α=1/16.
		c.offsetNs.Store(cur + (rawOffset-cur)>>emaShift)
	}
	offset := c.offsetNs.Load()
	if b.Seq > c.linkSeq+1 && c.linkSeq != 0 {
		gap := uint64(b.Seq - c.linkSeq - 1)
		c.rxDropped.Add(gap)
		c.lastDropNs.Store(time.Now().UnixNano())
		log.Printf("pod: seq gap %d -> %d (%d dropped)", c.linkSeq, b.Seq, gap)
	}
	c.linkSeq = b.Seq
	c.mu.Unlock()
	c.rxBatches.Add(1)

	capsAdded := false
	var designMah uint16 = config.DefaultPodBatteryCapacityMah
	if c.cfg != nil {
		designMah = c.cfg.Get().PodBatteryCapacityMah()
	}
	for _, rd := range b.Samples {
		if c.reader.ensureCapsFromReading(rd) {
			capsAdded = true
		}
		var dev string
		var values map[string]float64
		var ok bool
		var learned bool
		switch raw := rd.(type) {
		case wire.BatteryReading:
			if raw.DesignCapacityMah > 0 {
				prev := c.reader.designCapacityDisplayMah()
				if c.reader.syncDesignCapacityChip(raw.DesignCapacityMah) || c.reader.designCapacityDisplayMah() != prev {
					c.refreshRegistryViews()
				}
				designMah = raw.DesignCapacityMah
			}
			var packMah uint16 = config.DefaultPodBatteryCapacityMah
			if c.cfg != nil {
				packMah = c.cfg.Get().PodBatteryCapacityMah()
			}
			if packMah == 0 {
				packMah = designMah
			}
			learned = BatteryGaugeLearned(raw, packMah)
			br, _ := NormalizeBatteryReading(raw, packMah)
			dev, values, ok = c.reader.sampleBatteryValues(br, learned)
			rd = br
			if ok {
				c.noteBatteryTelemetry(br, learned)
				c.reader.applyReading(br, learned)
				if learned {
					c.maybePersistLearnedQmax(packMah, br.CapacityFullMah)
				}
			}
		default:
			rd = NormalizeReading(rd, designMah)
			dev, values, ok = c.reader.sampleDeviceValues(rd)
			if ok {
				c.reader.applyReading(rd, true)
			}
		}
		if !ok {
			continue
		}
		readingNs := podUptimeNs - int64(rd.AgeMicros())*1000 + offset
		// Guard against EMA cold-start, a bogus pod uptime, or anomalous
		// age values producing timestamps that fall outside the receive
		// window. A negative readingNs is the worst case (it survives
		// int64 store unchanged but presents as year 2262 if anything
		// downstream reads it unsigned).
		if readingNs < recvNs-tsClampPast || readingNs > recvNs+tsClampFuture {
			readingNs = recvNs
			c.tsClamped.Add(1)
			c.lastDropNs.Store(time.Now().UnixNano())
		}
		sm := live.Sample{
			Device:   dev,
			Location: location.Pod,
			TsNs:     readingNs,
			Values:   values,
		}
		if c.cfg != nil && c.cfg.Get().StreamRemoved(dev) {
			continue
		}
		c.hub.Publish(sm)
		if c.buf != nil {
			c.buf.Append(sm)
		}
	}
	if capsAdded {
		c.applySavedSettings(false)
		c.refreshRegistryViews()
	}
}

// maybeRefreshViewsAfterTraffic updates the registry when caps were inferred
// from traffic but Hello has not been processed yet.
func (c *Client) maybeRefreshViewsAfterTraffic() {
	if len(c.reader.SettingsAttrRecords()) == 0 {
		return
	}
	c.refreshRegistryViews()
}

func (c *Client) runConfigReload(ctx context.Context) {
	reload := c.cfg.Subscribe()
	for {
		select {
		case <-ctx.Done():
			return
		case <-reload:
			c.reader.SetDesignCapacityFromConfig(c.cfg.Get().PodBatteryCapacityMah())
			c.applySavedSettings(true)
			c.refreshRegistryViews()
			c.logPodSensorAttrDiff()
		}
	}
}

// applySavedSettings merges pod.attrs from config.json into the reader.
// When sendCmd is true, enqueues SetRate for each entry (after Hello or reload).
func (c *Client) applySavedSettings(sendCmd bool) {
	if c.cfg == nil {
		return
	}
	dev := c.cfg.Get().PodSettingsDevice()
	outs := c.reader.ApplyDeviceConfig(dev)
	if sendCmd {
		for _, o := range outs {
			c.enqueueOutbound(o)
		}
		for _, o := range c.batteryCapacityCmds() {
			c.enqueueOutbound(o)
		}
	}
}

func (c *Client) batteryCapacityCmds() []outboundCmd {
	if c.cfg == nil {
		return nil
	}
	cfg := c.cfg.Get()
	mah := cfg.PodBatteryCapacityMah()
	if mah == 0 {
		return nil
	}
	outs := []outboundCmd{{
		Cmd: wire.CmdSetAttr{
			Sensor: wire.SensorBattery,
			Key:    wire.AttrDesignCapacity,
			Value:  float32(mah),
		},
	}}
	if qmax := cfg.PodLearnedQmaxMah(mah); qmax > 0 {
		outs = append(outs, outboundCmd{
			Cmd: wire.CmdSetAttr{
				Sensor: wire.SensorBattery,
				Key:    wire.AttrQmaxCapacity,
				Value:  float32(qmax),
			},
		})
	}
	return outs
}

func (c *Client) enqueueOutbound(o outboundCmd) {
	select {
	case c.cmdOut <- o:
	default:
		log.Printf("pod: outbound queue full; dropped %T", o.Cmd)
	}
}

// TelemetryDeviceNames returns Hello-advertised (or defaulted) wing chip names.
func (c *Client) TelemetryDeviceNames() []string {
	if c == nil || c.reader == nil {
		return nil
	}
	return c.reader.TelemetryDeviceNames()
}

// RefreshRegistryViews updates registry attr snapshots for pod_* tabs.
func (c *Client) RefreshRegistryViews() { c.refreshRegistryViews() }

func (c *Client) syncRegistryAliases() {
	if c.registry == nil {
		return
	}
	for _, name := range c.reader.TelemetryDeviceNames() {
		c.registry.RegisterAlias(name, c.reader, location.Pod)
	}
}

// refreshRegistryViews resnaps the reader's attrs into the registry so
// the web UI sees the latest caps/rates on each wing sensor tab.
func (c *Client) refreshRegistryViews() {
	if c.registry == nil {
		return
	}
	for _, device := range c.reader.TelemetryDeviceNames() {
		attrs := c.reader.SettingsAttrRecordsForUIDevice(device)
		c.registry.Update(device, attrs)
	}
}
