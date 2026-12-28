// Package web serves the cockpit status UI and the JSON config API.
// Routes:
//
//	GET  /            — server-rendered index.html with the device list.
//	GET  /ws          — WebSocket; pushes live.Hub snapshots every 100ms.
//	GET  /api/config  — current config JSON.
//	POST /api/config  — replace config; persists to disk + signals reload.
//	GET  /api/status  — DB path, size, buffered rows, GPS fix state, clock health.
//	POST /api/clock/resync — light chronyc reselect or full chronyd+gpsd restart.
//	POST /api/power/off — flush flight DB, shut down kingfisher, power off Pi.
//	POST /api/compass/align — capture sensor→vehicle alignment (manual or GPS taxi).
//	POST /api/airspeed/zero — average pitot ΔP over 15s and save as zero offset.
//	GET/POST /api/calibrate/* — stationary calibration (accel 6-face / gyro still / mag).
//	GET/POST/PUT/DELETE /api/howgozit/* — manual log templates and flight rows.
//	GET  /terminal — browser shell (opt-in via config terminal.enabled).
//	GET  /api/terminal/auth — login methods (pubkey / password).
//	GET  /api/terminal/challenge — one-time challenge for pubkey login.
//	POST /api/terminal/login — pubkey signature or PAM password login.
//	GET  /api/terminal/ws — WebSocket PTY (requires session cookie).
package web

import (
	"context"
	"embed"
	"encoding/json"
	"fmt"
	"html/template"
	"io/fs"
	"log"
	"net/http"
	"net/url"
	"os"
	"path/filepath"
	"slices"
	"strconv"
	"strings"
	"time"

	"github.com/gorilla/websocket"

	"github.com/westphae/kingfisher/internal/calibrate"
	"github.com/westphae/kingfisher/internal/clock"
	"github.com/westphae/kingfisher/internal/config"
	"github.com/westphae/kingfisher/internal/derive"
	"github.com/westphae/kingfisher/internal/flights"
	"github.com/westphae/kingfisher/internal/gdl90"
	"github.com/westphae/kingfisher/internal/gps"
	"github.com/westphae/kingfisher/internal/health"
	"github.com/westphae/kingfisher/internal/live"
	"github.com/westphae/kingfisher/internal/location"
	"github.com/westphae/kingfisher/internal/pod"
	"github.com/westphae/kingfisher/internal/sensors"
	"github.com/westphae/kingfisher/internal/store"
	"github.com/westphae/kingfisher/internal/ups"
	"github.com/westphae/kingfisher/internal/web/terminal"
)

//go:embed templates/*.html static/*
var assets embed.FS

// sameOriginCheck accepts a WebSocket upgrade only when the Origin header
// matches the request Host (or is absent — Origin is browser-only and
// non-browser clients legitimately omit it). This is defence-in-depth on
// top of session cookies for /ws and the terminal route: a third-party
// page can't trick a logged-in browser into opening a WebSocket back to
// kingfisher behind the pilot's back.
func sameOriginCheck(r *http.Request) bool {
	origin := r.Header.Get("Origin")
	if origin == "" {
		return true
	}
	u, err := url.Parse(origin)
	if err != nil {
		return false
	}
	return strings.EqualFold(u.Host, r.Host)
}

type Server struct {
	cfg     *config.Holder
	hub     *live.Hub
	store   *store.Store
	buf     *store.Buffer
	gps     *gps.Client
	pod     *pod.Client
	reg     *sensors.Registry
	compass *derive.Engine
	nudger  *clock.AutoNudger
	ups     *ups.Monitor
	gdl90   *gdl90.Broadcaster

	requestShutdown func(powerOff bool)

	cal *calibrate.Service

	tpl        *template.Template
	devWebRoot string // non-empty: serve static/templates from disk each request
	httpSrv    *http.Server
	up         websocket.Upgrader
	term       *terminal.Handler
	flightsMgr *flights.Manager
}

// New builds the web server. devWebRoot, when non-empty, points at internal/web
// on disk (parent of static/ and templates/). UI assets are read on each
// request with Cache-Control: no-cache — no go build/restart needed for CSS/JS
// edits. Production binaries leave devWebRoot empty and use go:embed instead.
func New(cfg *config.Holder, hub *live.Hub, st *store.Store, buf *store.Buffer, gpsc *gps.Client, podc *pod.Client, reg *sensors.Registry, compass *derive.Engine, nudger *clock.AutoNudger, upsMon *ups.Monitor, requestShutdown func(powerOff bool), devWebRoot string, gdl90bc *gdl90.Broadcaster) (*Server, error) {
	tpl, err := template.ParseFS(assets, "templates/*.html")
	if err != nil {
		return nil, err
	}
	if devWebRoot != "" {
		if _, err := os.Stat(filepath.Join(devWebRoot, "static", "app.css")); err != nil {
			return nil, fmt.Errorf("web: dev root %q: missing static/app.css: %w", devWebRoot, err)
		}
		log.Printf("web: dev UI from %s (reload on refresh; no binary rebuild for static edits)", devWebRoot)
	}
	return &Server{
		cfg:             cfg,
		hub:             hub,
		store:           st,
		buf:             buf,
		gps:             gpsc,
		pod:             podc,
		reg:             reg,
		compass:         compass,
		nudger:          nudger,
		ups:             upsMon,
		gdl90:           gdl90bc,
		requestShutdown: requestShutdown,
		cal:             calibrate.New(hub, cfg, reg),
		tpl:             tpl,
		devWebRoot:      devWebRoot,
		up:              websocket.Upgrader{CheckOrigin: sameOriginCheck},
		term:            terminal.New(func() config.Terminal { return cfg.Get().Terminal }, tpl),
		flightsMgr:      flights.NewManager(cfg.Get().DBDir),
	}, nil
}

// Run starts the HTTP server and blocks until stop is closed.
func (s *Server) Run(addr string, stop <-chan struct{}) error {
	mux := http.NewServeMux()
	mux.HandleFunc("/", s.handleIndex)
	mux.HandleFunc("/ws", s.handleWS)
	mux.HandleFunc("/api/config", s.handleConfig)
	mux.HandleFunc("/api/status", s.handleStatus)
	mux.HandleFunc("/api/clock/resync", s.handleClockResync)
	mux.HandleFunc("/api/power/off", s.handlePowerOff)
	mux.HandleFunc("/api/devices", s.handleDevices)
	mux.HandleFunc("/api/devices/", s.handleDeviceSub)
	mux.HandleFunc("/api/recording", s.handleRecording)
	mux.HandleFunc("/api/compass/align", s.handleCompassAlign)
	mux.HandleFunc("/api/airspeed/zero", s.handleAirspeedZero)
	mux.HandleFunc("/api/calibrate/", s.handleCalibrate)
	mux.HandleFunc("/api/calibrate", s.handleCalibrate)
	mux.HandleFunc("/api/howgozit/", s.handleHowgozit)
	mux.HandleFunc("/api/howgozit", s.handleHowgozit)
	mux.HandleFunc("/api/flights", s.handleFlights)
	mux.HandleFunc("/api/flights/notes", s.handleFlightsNotes)
	mux.HandleFunc("/api/access", s.handleAccess)
	mux.HandleFunc("/api/access/add", s.handleAccessMutate)
	mux.HandleFunc("/api/access/remove", s.handleAccessMutate)
	mux.HandleFunc("/api/access/name", s.handleAccessName)
	s.term.Register(mux)

	staticFS, err := fs.Sub(assets, "static")
	if err != nil {
		return err
	}
	var staticHandler http.Handler
	if s.devWebRoot != "" {
		staticHandler = noCache(http.StripPrefix("/static/",
			http.FileServer(http.Dir(filepath.Join(s.devWebRoot, "static")))))
	} else {
		staticHandler = noCache(http.StripPrefix("/static/", http.FileServer(http.FS(staticFS))))
	}
	mux.Handle("/static/", staticHandler)

	// gateSensitive fronts the whole mux, blocking the root-equivalent paths
	// for untrusted AP clients (the app is the sole enforcer now that Caddy
	// binds loopback and no longer gates).
	s.httpSrv = &http.Server{Addr: addr, Handler: s.gateSensitive(mux), ReadHeaderTimeout: 5 * time.Second}
	go func() {
		<-stop
		ctx, cancel := context.WithTimeout(context.Background(), 3*time.Second)
		defer cancel()
		_ = s.httpSrv.Shutdown(ctx)
	}()
	log.Printf("web: listening on %s", addr)
	if err := s.httpSrv.ListenAndServe(); err != nil && err != http.ErrServerClosed {
		return err
	}
	return nil
}

type indexData struct {
	Aircraft string
	Devices  []string
}

func (s *Server) handleIndex(w http.ResponseWriter, r *http.Request) {
	if r.URL.Path != "/" {
		http.NotFound(w, r)
		return
	}
	snap := s.hub.SnapshotNow()
	data := indexData{Aircraft: s.cfg.Get().Aircraft, Devices: s.listedDevices(snap)}
	w.Header().Set("Content-Type", "text/html; charset=utf-8")
	w.Header().Set("Cache-Control", "no-cache, no-store, must-revalidate")
	w.Header().Set("Pragma", "no-cache")
	tpl := s.tpl
	if s.devWebRoot != "" {
		var err error
		tpl, err = template.ParseGlob(filepath.Join(s.devWebRoot, "templates", "*.html"))
		if err != nil {
			log.Printf("web: dev template: %v", err)
			http.Error(w, "template error", http.StatusInternalServerError)
			return
		}
	}
	if err := tpl.ExecuteTemplate(w, "index.html", data); err != nil {
		log.Printf("web: template: %v", err)
	}
}

func (s *Server) handleWS(w http.ResponseWriter, r *http.Request) {
	c, err := s.up.Upgrade(w, r, nil)
	if err != nil {
		return
	}
	defer c.Close()
	c.SetReadDeadline(time.Now().Add(60 * time.Second))
	c.SetPongHandler(func(string) error { c.SetReadDeadline(time.Now().Add(60 * time.Second)); return nil })
	// Drain reads so the pong handler fires.
	go func() {
		for {
			if _, _, err := c.NextReader(); err != nil {
				return
			}
		}
	}()

	ch := s.hub.Subscribe()
	defer s.hub.Unsubscribe(ch)
	ping := time.NewTicker(20 * time.Second)
	defer ping.Stop()
	for {
		select {
		case snap, ok := <-ch:
			if !ok {
				return
			}
			c.SetWriteDeadline(time.Now().Add(5 * time.Second))
			if err := c.WriteJSON(filterSnapshot(s.cfg.Get(), snap)); err != nil {
				return
			}
		case <-ping.C:
			c.SetWriteDeadline(time.Now().Add(5 * time.Second))
			if err := c.WriteMessage(websocket.PingMessage, nil); err != nil {
				return
			}
		}
	}
}

func (s *Server) handleConfig(w http.ResponseWriter, r *http.Request) {
	switch r.Method {
	case http.MethodGet:
		writeJSON(w, s.cfg.Get())
	case http.MethodPost:
		var nc config.Config
		if err := json.NewDecoder(r.Body).Decode(&nc); err != nil {
			http.Error(w, err.Error(), http.StatusBadRequest)
			return
		}
		config.MergeGyroTCODefaults(&nc.Calibration.GyroTCO)
		config.MergeOLEDDefaults(&nc.OLED)
		s.cfg.Set(&nc)
		if err := config.Save(s.cfg.Path(), &nc); err != nil {
			log.Printf("web: config save: %v", err)
			http.Error(w, err.Error(), http.StatusInternalServerError)
			return
		}
		writeJSON(w, map[string]string{"status": "ok"})
	default:
		http.Error(w, "method not allowed", http.StatusMethodNotAllowed)
	}
}

func (s *Server) handleStatus(w http.ResponseWriter, r *http.Request) {
	cfg := s.cfg.Get()
	st := map[string]any{
		"aircraft":           cfg.Aircraft,
		"aircraft_name":      cfg.AircraftName,
		"db_path":            s.store.Path(),
		"db_size_bytes":      s.store.Size(),
		"buffered_rows":      s.buf.BufferedRows(),
		"recording_paused":   s.buf.Paused(),
		"recording":          s.buf.RecordingState(),
		"poweroff_available": clock.HelperInstalled(cfg.Clock.PoweroffHelper),
	}
	if free, err := s.store.VolumeFreeBytes(); err == nil {
		st["db_volume_free_bytes"] = free
	}
	if s.gps != nil {
		fix := s.gps.LastFix()
		gpsView := map[string]any{
			"has_fix": fix.HasFix,
			"mode":    fix.Mode,
			"sats":    fix.SatsInUse,
			"lat":     fix.Lat,
			"lon":     fix.Lon,
			"alt_msl": fix.AltMSL,
		}
		if !fix.Time.IsZero() {
			gpsView["fix_time_utc"] = fix.Time.UTC().Format(time.RFC3339Nano)
		}
		st["gps"] = gpsView
		st["clock"] = clockStatusView(r.Context(), s.gps.ClockStatus(), s.nudger)
	}
	if s.pod != nil {
		st["pod"] = s.pod.LinkStats()
	} else {
		st["pod"] = pod.LinkStats{Enabled: false}
	}
	if s.gdl90 != nil {
		st["gdl90"] = s.gdl90.Stats()
	} else {
		st["gdl90"] = gdl90.Stats{Enabled: s.cfg.Get().GDL90.Enabled}
	}
	if s.ups != nil {
		st["ups"] = s.ups.Status()
	} else {
		st["ups"] = ups.Snapshot{Enabled: cfg.UPS.Enabled}
	}
	st["health"] = s.healthReport(r.Context(), cfg, st["db_volume_free_bytes"])
	st["removed_streams"] = removedStreams(cfg, s.listedDevices(s.hub.SnapshotNow()), s.cfg.IIODeviceNames())
	writeJSON(w, st)
}

func filterSnapshot(cfg *config.Config, snap live.Snapshot) live.Snapshot {
	if cfg == nil || len(snap.Devices) == 0 {
		return snap
	}
	out := snap
	out.Devices = make(map[string]live.Sample, len(snap.Devices))
	for name, sm := range snap.Devices {
		if cfg.StreamRemoved(name) {
			continue
		}
		out.Devices[name] = sm
	}
	return out
}

func removedStreams(cfg *config.Config, listed, iio []string) []string {
	cands := []string{"ups", "system", "gps", "ahrs", "compass", "press_alt", "airspeed", "geo", "pod",
		"bmp581", "mmc5983", "ms4525", "bq27441", "bmp581@hub"}
	cands = append(cands, listed...)
	cands = append(cands, iio...)
	if cfg != nil {
		for kernel, d := range cfg.Devices {
			cands = append(cands, kernel, d.StreamName(kernel))
		}
	}
	out := cfg.RemovedStreams(cands)
	if out == nil {
		return []string{}
	}
	return out
}

func (s *Server) healthReport(ctx context.Context, cfg *config.Config, free any) health.Report {
	hub := s.hub.SnapshotNow()
	in := health.GatherIn{
		Now:       time.Now(),
		NowMonoNs: hub.ServerMonoNs,
		UPSWarnS:  cfg.OLED.UPSWarnSeconds(),
		Hub:       hub,
		Cfg:       cfg,
		IIONames:  s.cfg.IIODeviceNames(),
		ExpectGPS: s.gps != nil,
		Recording: s.buf.RecordingState(),
		Clock:     clock.QueryDiscipline(ctx),
		UPS:       ups.Snapshot{Enabled: cfg.UPS.Enabled},
	}
	if n, ok := free.(int64); ok {
		in.DiskFree = &n
	}
	if s.gps != nil {
		in.GPSFix = s.gps.LastFix()
		in.GPSClock = s.gps.ClockStatus()
	}
	if s.pod != nil {
		in.Pod = s.pod.LinkStats()
		in.PodDevices = s.pod.TelemetryDeviceNames()
	} else {
		in.Pod = pod.LinkStats{Enabled: false}
	}
	if s.ups != nil {
		in.UPS = s.ups.Status()
	}
	return health.Evaluate(in)
}

// listedHubChipNames is discovered IIO streams plus configured hub chips
// whose I2C client is still bound, so an unplugged ICM stays on the hub list.
func (s *Server) listedHubChipNames() []string {
	seen := map[string]bool{}
	var out []string
	add := func(n string) {
		if n == "" || pod.HideLegacyTab(n) || seen[n] {
			return
		}
		seen[n] = true
		out = append(out, n)
	}
	cfg := s.cfg.Get()
	for _, n := range s.cfg.IIODeviceNames() {
		if cfg.StreamRemoved(n) {
			continue
		}
		add(n)
	}
	for _, n := range sensors.ConfiguredBoundHubStreams(cfg, sensors.BoundI2CClientNames()) {
		if cfg.StreamRemoved(n) {
			continue
		}
		add(n)
	}
	slices.Sort(out)
	return out
}

// listedDevices seeds the overview chip list: live snapshot, discovered IIO,
// and I2C-bound configured hub chips (shown absent until they publish).
func (s *Server) listedDevices(snap live.Snapshot) []string {
	seen := map[string]bool{}
	var out []string
	add := func(n string) {
		if n == "" || pod.HideLegacyTab(n) || seen[n] {
			return
		}
		seen[n] = true
		out = append(out, n)
	}
	cfg := s.cfg.Get()
	for d := range snap.Devices {
		if cfg.StreamRemoved(d) {
			continue
		}
		add(d)
	}
	for _, n := range s.listedHubChipNames() {
		if cfg.StreamRemoved(n) {
			continue
		}
		add(n)
	}
	slices.Sort(out)
	return out
}

// handleDevices returns one entry per hub IIO stream, including configured
// chips whose I2C client is bound but IIO is not present. The UI uses this
// to render per-device sample-rate inputs and to keep those chips listed.
func (s *Server) handleDevices(w http.ResponseWriter, r *http.Request) {
	cfg := s.cfg.Get()
	names := s.listedHubChipNames()
	type deviceView struct {
		Name        string   `json:"name"`
		SampleHz    float64  `json:"sample_hz"`
		Enabled     bool     `json:"enabled"`
		MaxSampleHz *float64 `json:"max_sample_hz,omitempty"`
	}
	out := make([]deviceView, 0, len(names))
	for _, n := range names {
		d := cfg.DeviceOrDefault(n, 10)
		v := deviceView{Name: n, SampleHz: d.SampleHz, Enabled: d.Enabled}
		if s.reg != nil {
			if max, ok := s.reg.MaxBufferedHzFor(n); ok && max > 0 {
				v.MaxSampleHz = &max
			}
		}
		out = append(out, v)
	}
	writeJSON(w, out)
}

// handleDeviceSub dispatches /api/devices/{name}/attrs (GET and POST).
func (s *Server) handleDeviceSub(w http.ResponseWriter, r *http.Request) {
	rest := strings.TrimPrefix(r.URL.Path, "/api/devices/")
	parts := strings.SplitN(rest, "/", 2)
	if len(parts) != 2 || parts[1] != "attrs" {
		http.NotFound(w, r)
		return
	}
	device := parts[0]
	if s.reg == nil {
		http.Error(w, "registry not configured", http.StatusServiceUnavailable)
		return
	}
	switch r.Method {
	case http.MethodGet:
		writeJSON(w, s.deviceAttrsResponse(device))
	case http.MethodPost:
		var body struct {
			Channel string `json:"channel"`
			Attr    string `json:"attr"`
			Value   string `json:"value"`
		}
		if err := json.NewDecoder(r.Body).Decode(&body); err != nil {
			http.Error(w, err.Error(), http.StatusBadRequest)
			return
		}
		if device == gpsDeviceName && body.Attr == "rate_hz" {
			if err := s.persistGPSRate(body.Value); err != nil {
				log.Printf("web: gps rate_hz=%q: %v", body.Value, err)
				http.Error(w, err.Error(), http.StatusBadRequest)
				return
			}
			writeJSON(w, s.deviceAttrsResponse(device))
			return
		}
		if device == pressAltDeviceName && body.Attr == "kollsman_inhg" {
			if err := s.persistPressAltKollsman(body.Value); err != nil {
				log.Printf("web: press_alt kollsman_inhg=%q: %v", body.Value, err)
				http.Error(w, err.Error(), http.StatusBadRequest)
				return
			}
			writeJSON(w, s.deviceAttrsResponse(device))
			return
		}
		if device == pod.BatteryDeviceName && body.Attr == pod.AttrDesignCapacityMah {
			if err := s.persistPodBatteryCapacity(body.Value); err != nil {
				log.Printf("web: bq27441 design_capacity_mah=%q: %v", body.Value, err)
				http.Error(w, err.Error(), http.StatusBadRequest)
				return
			}
			if err := s.reg.WriteAttr(device, body.Channel, body.Attr, body.Value); err != nil {
				log.Printf("web: %s/%s %s=%q: %v", device, body.Channel, body.Attr, body.Value, err)
				http.Error(w, err.Error(), http.StatusBadRequest)
				return
			}
			if s.pod != nil {
				s.pod.RefreshRegistryViews()
			}
			writeJSON(w, s.deviceAttrsResponse(device))
			return
		}
		if s.isIIODevice(device) && sensors.IsDeviceConfigAttr(body.Attr) {
			if err := s.persistIIODeviceSetting(device, body.Attr, body.Value); err != nil {
				log.Printf("web: %s %s=%q: %v", device, body.Attr, body.Value, err)
				http.Error(w, err.Error(), http.StatusBadRequest)
				return
			}
			writeJSON(w, s.deviceAttrsResponse(device))
			return
		}
		if err := s.reg.WriteAttr(device, body.Channel, body.Attr, body.Value); err != nil {
			log.Printf("web: %s/%s %s=%q: %v", device, body.Channel, body.Attr, body.Value, err)
			http.Error(w, err.Error(), http.StatusBadRequest)
			return
		}
		// Mirror the change into the live config so it persists across
		// restarts and survives a future config reload.
		if err := s.persistAttrChange(device, body.Channel, body.Attr, body.Value); err != nil {
			log.Printf("web: persist attr change: %v", err)
		}
		if s.pod != nil {
			s.pod.RefreshRegistryViews()
		}
		writeJSON(w, s.deviceAttrsResponse(device))
	default:
		http.Error(w, "method not allowed", http.StatusMethodNotAllowed)
	}
}

type deviceAttrsResponse struct {
	Location string             `json:"location"`
	Attrs    []sensors.AttrView `json:"attrs"`
}

func (s *Server) deviceAttrsResponse(device string) deviceAttrsResponse {
	if loc := derivedDeviceLocation(device); loc != "" {
		return deviceAttrsResponse{Location: loc, Attrs: s.deviceAttrViews(device)}
	}
	loc := location.Hub
	if s.reg != nil {
		if l := s.reg.Location(device); l != "" {
			loc = l
		} else if pod.IsTelemetryDevice(s.reg, device) {
			loc = location.Pod
		}
	} else if pod.IsTelemetryDevice(nil, device) {
		loc = location.Pod
	}
	return deviceAttrsResponse{Location: loc, Attrs: s.deviceAttrViews(device)}
}

func derivedDeviceLocation(device string) string {
	switch device {
	case "ahrs", pressAltDeviceName, "compass", "airspeed", "geo":
		return location.Calc
	default:
		return ""
	}
}

func (s *Server) isIIODevice(name string) bool {
	return slices.Contains(s.cfg.IIODeviceNames(), name)
}

// gpsDeviceName is the hub/UI device id for the gpsd source (see internal/gps).
const gpsDeviceName = "gps"

// pressAltDeviceName is the derived pressure-altitude device id.
const pressAltDeviceName = "press_alt"

// gpsAttrViews exposes the recorded GPS rate as a settings dropdown. The
// receiver runs at a fixed rate; internal/gps decimates to this value.
func gpsAttrViews(rateHz float64) []sensors.AttrView {
	if rateHz <= 0 {
		rateHz = 10
	}
	return []sensors.AttrView{{
		Attr:     "rate_hz",
		Value:    strconv.FormatFloat(rateHz, 'f', -1, 64),
		Writable: true,
		Options:  []string{"5", "10"},
	}}
}

// pressAltAttrViews exposes the altimeter setting used to derive indicated altitude.
func pressAltAttrViews(kollsmanInHg float64) []sensors.AttrView {
	return []sensors.AttrView{{
		Attr:     "kollsman_inhg",
		Value:    strconv.FormatFloat(kollsmanInHg, 'f', 2, 64),
		Writable: true,
	}}
}

// deviceAttrViews returns registry attrs plus config sample_hz/enabled for IIO tabs.
func (s *Server) deviceAttrViews(device string) []sensors.AttrView {
	if device == gpsDeviceName {
		return gpsAttrViews(s.cfg.Get().GPS.RateHz)
	}
	if device == pressAltDeviceName {
		return pressAltAttrViews(s.cfg.Get().KollsmanInHg())
	}
	var base []sensors.AttrView
	if s.reg != nil {
		base = s.reg.Get(device)
	}
	if device == pod.BatteryDeviceName {
		mah := s.cfg.Get().PodBatteryCapacityMah()
		if s.pod != nil {
			if dm := s.pod.DesignCapacityDisplayMah(); dm > 0 {
				mah = dm
			}
		}
		base = mergeBatteryCapacityAttr(base, mah, s.cfg.Get().PodLearnedQmaxMah(mah))
	}
	if !s.isIIODevice(device) {
		return base
	}
	dev := s.cfg.Get().DeviceOrDefault(device, 10)
	var max float64
	if s.reg != nil {
		max, _ = s.reg.MaxBufferedHzFor(device)
	}
	return append(sensors.ConfigAttrViews(dev, max), base...)
}

func (s *Server) persistIIODeviceSetting(device, attr, value string) error {
	cur := s.cfg.Get()
	cp := *cur
	cp.Devices = make(map[string]config.Device, len(cur.Devices))
	for k, v := range cur.Devices {
		cp.Devices[k] = copyDevice(v)
	}
	d, exists := cp.Devices[device]
	if !exists {
		d = cur.DeviceOrDefault(device, 10)
	}
	switch attr {
	case "sample_hz":
		hz, err := strconv.ParseFloat(strings.TrimSpace(value), 64)
		if err != nil || hz <= 0 {
			return fmt.Errorf("sample_hz: invalid %q", value)
		}
		if s.reg != nil {
			if max, ok := s.reg.MaxBufferedHzFor(device); ok && hz > max {
				return fmt.Errorf("sample_hz %.0f exceeds max %.0f for device", hz, max)
			}
		}
		d.SampleHz = hz
	case "enabled":
		v := strings.TrimSpace(strings.ToLower(value))
		d.Enabled = v == "true" || v == "1"
	default:
		return fmt.Errorf("unknown device setting %q", attr)
	}
	cp.Devices[device] = d
	s.cfg.Set(&cp)
	return config.Save(s.cfg.Path(), &cp)
}

// persistGPSRate stores the recorded GPS rate (Hz) in config and persists it.
// internal/gps reads cfg.GPS.RateHz live, so the change takes effect at once.
func (s *Server) persistGPSRate(value string) error {
	hz, err := strconv.ParseFloat(strings.TrimSpace(value), 64)
	if err != nil || hz <= 0 {
		return fmt.Errorf("rate_hz: invalid %q", value)
	}
	cur := s.cfg.Get()
	cp := *cur
	cp.GPS = config.GPS{RateHz: hz}
	s.cfg.Set(&cp)
	return config.Save(s.cfg.Path(), &cp)
}

func (s *Server) handleCompassAlign(w http.ResponseWriter, r *http.Request) {
	if r.Method != http.MethodPost {
		http.Error(w, "method not allowed", http.StatusMethodNotAllowed)
		return
	}
	if s.compass == nil {
		http.Error(w, "compass not enabled", http.StatusServiceUnavailable)
		return
	}
	var body struct {
		ManualHeadingDeg *float64 `json:"manual_heading_deg"`
		AlignMethod      string   `json:"align_method,omitempty"`
	}
	if err := json.NewDecoder(r.Body).Decode(&body); err != nil {
		http.Error(w, err.Error(), http.StatusBadRequest)
		return
	}
	decl := 0.0
	snap := s.hub.SnapshotNow()
	if geo, ok := snap.Devices["geo"]; ok {
		decl = geo.Values["declination"]
	}
	if err := s.compass.Align(body.ManualHeadingDeg, s.gps.LastFix(), decl, body.AlignMethod, snap); err != nil {
		http.Error(w, err.Error(), http.StatusBadRequest)
		return
	}
	writeJSON(w, map[string]string{"status": "ok"})
}

func (s *Server) handleAirspeedZero(w http.ResponseWriter, r *http.Request) {
	if r.Method != http.MethodPost {
		http.Error(w, "method not allowed", http.StatusMethodNotAllowed)
		return
	}
	avg, n, err := derive.SamplePitotDpAverage(r.Context(), s.hub, derive.AirspeedZeroSampleDuration)
	if err != nil {
		code := http.StatusServiceUnavailable
		if err == context.Canceled || err == context.DeadlineExceeded {
			code = http.StatusRequestTimeout
		}
		http.Error(w, err.Error(), code)
		return
	}
	cur := s.cfg.Get()
	cp := *cur
	cp.Airspeed = cur.Airspeed
	cp.Airspeed.DpZeroPa = avg
	s.cfg.Set(&cp)
	if err := config.Save(s.cfg.Path(), &cp); err != nil {
		log.Printf("web: airspeed zero save: %v", err)
		http.Error(w, err.Error(), http.StatusInternalServerError)
		return
	}
	writeJSON(w, map[string]any{
		"status":     "ok",
		"dp_zero_pa": avg,
		"samples":    n,
		"duration_s": derive.AirspeedZeroSampleDuration.Seconds(),
	})
}

func (s *Server) persistPressAltKollsman(value string) error {
	inhg, err := strconv.ParseFloat(strings.TrimSpace(value), 64)
	if err != nil || inhg < 20 || inhg > 35 {
		return fmt.Errorf("kollsman_inhg: invalid %q", value)
	}
	cur := s.cfg.Get()
	cp := *cur
	cp.PressAlt = cur.PressAlt
	cp.PressAlt.KollsmanInHg = inhg
	s.cfg.Set(&cp)
	return config.Save(s.cfg.Path(), &cp)
}

func (s *Server) persistPodBatteryCapacity(value string) error {
	mah64, err := strconv.ParseUint(strings.TrimSpace(value), 10, 16)
	if err != nil {
		return fmt.Errorf("design_capacity_mah: invalid %q", value)
	}
	mah := uint16(mah64)
	if mah < 100 || mah > 10000 {
		return fmt.Errorf("design_capacity_mah: %d out of range [100, 10000]", mah)
	}
	cur := s.cfg.Get()
	cp := *cur
	cp.Pod = copyPod(cur.Pod)
	cp.Pod.BatteryCapacityMah = mah
	s.cfg.Set(&cp)
	return config.Save(s.cfg.Path(), &cp)
}

func mergeBatteryCapacityAttr(base []sensors.AttrView, mah uint16, learned uint16) []sensors.AttrView {
	if mah == 0 {
		mah = config.DefaultPodBatteryCapacityMah
	}
	val := strconv.FormatUint(uint64(mah), 10)
	opts := make([]string, 0, len(config.StandardPodBatteryMah)+1)
	seen := map[string]bool{}
	for _, p := range config.StandardPodBatteryMah {
		s := strconv.FormatUint(uint64(p), 10)
		opts = append(opts, s)
		seen[s] = true
	}
	if !seen[val] {
		opts = append([]string{val}, opts...)
	}
	found := false
	for i := range base {
		if base[i].Channel == "" && base[i].Attr == pod.AttrDesignCapacityMah {
			base[i].Value = val
			base[i].Writable = true
			base[i].Options = opts
			found = true
			break
		}
	}
	if !found {
		base = append(base, sensors.AttrView{
			Channel:  "",
			Attr:     pod.AttrDesignCapacityMah,
			Value:    val,
			Writable: true,
			Options:  opts,
			Location: location.Pod,
		})
	}
	learnedVal := "—"
	if learned > 0 {
		learnedVal = strconv.FormatUint(uint64(learned), 10)
	}
	for i := range base {
		if base[i].Channel == "" && base[i].Attr == pod.AttrLearnedCapacityMah {
			base[i].Value = learnedVal
			base[i].Writable = false
			return base
		}
	}
	return append(base, sensors.AttrView{
		Channel:  "",
		Attr:     pod.AttrLearnedCapacityMah,
		Value:    learnedVal,
		Writable: false,
		Location: location.Pod,
	})
}

// persistAttrChange merges one attribute write into the live config's
// per-device Attrs map and writes the result to disk. The signal sent by
// Set causes the reader goroutine to re-apply the same value; that's a
// no-op at the sysfs level and produces no spurious sensor_attrs row.
func (s *Server) persistAttrChange(device, channel, attr, value string) error {
	cur := s.cfg.Get()
	cp := *cur
	key := sensors.JoinIIOAttr(channel, attr)
	if channel == "" {
		key = sensors.JoinIIOAttr(device, attr)
	}

	if pod.IsTelemetryDevice(s.reg, device) {
		cp.Pod = copyPod(cur.Pod)
		if cp.Pod.Attrs == nil {
			cp.Pod.Attrs = make(map[string]string)
		}
		cp.Pod.Attrs[key] = value
	}

	cp.Devices = make(map[string]config.Device, len(cur.Devices))
	for k, v := range cur.Devices {
		cp.Devices[k] = copyDevice(v)
	}
	d := cp.Devices[device]
	if _, exists := cp.Devices[device]; !exists {
		d = cur.DeviceOrDefault(device, 10)
	}
	if d.Attrs == nil {
		d.Attrs = make(map[string]string)
	}
	d.Attrs[key] = value
	cp.Devices[device] = d

	s.cfg.Set(&cp)
	return config.Save(s.cfg.Path(), &cp)
}

func copyPod(p config.Pod) config.Pod {
	out := p
	if len(p.Attrs) > 0 {
		out.Attrs = make(map[string]string, len(p.Attrs))
		for k, v := range p.Attrs {
			out.Attrs[k] = v
		}
	}
	out.BatteryLearnedMah = config.CopyBatteryLearnedMah(p.BatteryLearnedMah)
	return out
}

func copyDevice(d config.Device) config.Device {
	out := d
	if len(d.Attrs) > 0 {
		out.Attrs = make(map[string]string, len(d.Attrs))
		for k, v := range d.Attrs {
			out.Attrs[k] = v
		}
	}
	if len(d.Channels) > 0 {
		out.Channels = make(map[string]config.Channel, len(d.Channels))
		for k, v := range d.Channels {
			out.Channels[k] = v
		}
	}
	return out
}

// handleRecording reports or sets the paused state of the store buffer.
// GET returns {"paused": bool}; POST {"paused": bool} updates it.
func (s *Server) handleRecording(w http.ResponseWriter, r *http.Request) {
	switch r.Method {
	case http.MethodGet:
		writeJSON(w, map[string]bool{"paused": s.buf.Paused()})
	case http.MethodPost:
		var body struct {
			Paused bool `json:"paused"`
		}
		if err := json.NewDecoder(r.Body).Decode(&body); err != nil {
			http.Error(w, err.Error(), http.StatusBadRequest)
			return
		}
		if err := s.buf.SetPaused(body.Paused); err != nil {
			log.Printf("web: recording pause: %v", err)
			http.Error(w, err.Error(), http.StatusInternalServerError)
			return
		}
		writeJSON(w, map[string]bool{"paused": body.Paused})
	default:
		http.Error(w, "method not allowed", http.StatusMethodNotAllowed)
	}
}

// handlePowerOff flushes the flight DB and requests process shutdown. When the
// cockpit confirms, kingfisher exits cleanly and main runs the poweroff helper.
func (s *Server) handlePowerOff(w http.ResponseWriter, r *http.Request) {
	if r.Method != http.MethodPost {
		http.Error(w, "method not allowed", http.StatusMethodNotAllowed)
		return
	}
	if s.requestShutdown == nil {
		http.Error(w, "shutdown unavailable", http.StatusServiceUnavailable)
		return
	}
	cfg := s.cfg.Get()
	helper := cfg.Clock.PoweroffHelper
	if !clock.HelperInstalled(helper) {
		http.Error(w, "poweroff helper not installed: "+strings.TrimSpace(helper), http.StatusServiceUnavailable)
		return
	}
	var body struct {
		Confirm bool `json:"confirm"`
	}
	if err := json.NewDecoder(r.Body).Decode(&body); err != nil {
		http.Error(w, err.Error(), http.StatusBadRequest)
		return
	}
	if !body.Confirm {
		http.Error(w, "confirm required", http.StatusBadRequest)
		return
	}

	if err := s.buf.SetPaused(true); err != nil {
		log.Printf("web: power off flush: %v", err)
		http.Error(w, err.Error(), http.StatusInternalServerError)
		return
	}
	now := time.Now().UTC().Format(time.RFC3339Nano)
	if err := s.store.SetMeta("shutdown_reason", "cockpit_power_off"); err != nil {
		log.Printf("web: shutdown_reason: %v", err)
	}
	if err := s.store.SetMeta("shutdown_at_utc", now); err != nil {
		log.Printf("web: shutdown_at_utc: %v", err)
	}

	writeJSON(w, map[string]string{"status": "shutting_down"})

	go func() {
		time.Sleep(400 * time.Millisecond)
		s.requestShutdown(true)
	}()
}

func (s *Server) handleClockResync(w http.ResponseWriter, r *http.Request) {
	if r.Method != http.MethodPost {
		http.Error(w, "method not allowed", http.StatusMethodNotAllowed)
		return
	}
	if s.nudger == nil {
		http.Error(w, "clock resync unavailable", http.StatusServiceUnavailable)
		return
	}
	var body struct {
		Level string `json:"level"`
	}
	if err := json.NewDecoder(r.Body).Decode(&body); err != nil {
		http.Error(w, err.Error(), http.StatusBadRequest)
		return
	}
	level := clock.ResyncLevel(strings.TrimSpace(body.Level))
	switch level {
	case clock.ResyncLight, clock.ResyncFull:
	default:
		http.Error(w, `level must be "light" or "full"`, http.StatusBadRequest)
		return
	}
	if level == clock.ResyncFull && !clock.HelperInstalled(s.cfg.Get().Clock.ResyncHelper) {
		http.Error(w, "full resync helper not installed (see deploy/time-sync/verify.md §6)", http.StatusBadRequest)
		return
	}

	result := s.nudger.ManualResync(r.Context(), level)
	out := map[string]any{
		"level":        result.Level,
		"synced_after": result.SyncedAfter,
		"before":       disciplineView(result.Before),
		"after":        disciplineView(result.After),
		"discipline":   disciplineView(result.After),
	}
	if result.Err != "" {
		out["error"] = result.Err
	}
	if s.gps != nil {
		out["clock"] = clockStatusView(r.Context(), s.gps.ClockStatus(), s.nudger)
	}
	writeJSON(w, out)
}

func writeJSON(w http.ResponseWriter, v any) {
	w.Header().Set("Content-Type", "application/json")
	enc := json.NewEncoder(w)
	enc.SetIndent("", "  ")
	_ = enc.Encode(v)
}

func clockStatusView(ctx context.Context, st gps.ClockStatus, nudger *clock.AutoNudger) map[string]any {
	disc := clock.QueryDiscipline(ctx)
	rtc := clock.QueryRTC()

	out := map[string]any{
		"startup_fallback": st.StartupCheck.Fallback,
		"startup_state":    st.StartupCheck.State,
		"discipline":       disciplineView(disc),
		"gps_check":        gpsCrosscheckView(st),
		"rtc":              rtcView(rtc),
	}
	if nudger != nil {
		out["resync"] = resyncView(nudger.State(time.Now()))
	}
	if !st.StartupCheck.CheckedAt.IsZero() {
		out["startup_checked_at_utc"] = st.StartupCheck.CheckedAt.UTC().Format(time.RFC3339Nano)
	}
	if st.StartupCheck.Reason != "" {
		out["startup_reason"] = st.StartupCheck.Reason
	}
	if st.StartupCheck.HasFix {
		out["startup_offset_ms"] = float64(st.StartupCheck.Offset) / float64(time.Millisecond)
	}
	out["detail"] = clockDetailTooltip(disc, st, rtc)
	return out
}

func rtcView(rtc clock.RTCStatus) map[string]any {
	v := map[string]any{"held_time_at_boot": rtc.HeldTimeAtBoot}
	if rtc.BatteryVoltage > 0 {
		v["battery_v"] = rtc.BatteryVoltage
	}
	if rtc.ChargingVoltage > 0 {
		v["charging_v"] = rtc.ChargingVoltage
	}
	return v
}

func disciplineView(disc clock.DisciplineStatus) map[string]any {
	v := map[string]any{
		"available":    disc.Available,
		"synced":       disc.Synced,
		"source":       disc.Source,
		"source_label": disc.SourceLabel,
		"stratum":      disc.Stratum,
		"pps_present":  disc.PPSPresent,
		"pps_steering": disc.PPSSteering,
	}
	if disc.GPSState != "" {
		v["gps_state"] = disc.GPSState
	}
	if disc.PPSState != "" {
		v["pps_state"] = disc.PPSState
	}
	if disc.GPSOffsetMs != 0 || disc.GPSState != "" {
		v["gps_offset_ms"] = disc.GPSOffsetMs
	}
	if disc.PPSOffsetMs != 0 || disc.PPSState != "" {
		v["pps_offset_ms"] = disc.PPSOffsetMs
	}
	if disc.LastOffset != 0 || disc.Synced {
		v["last_offset_ns"] = disc.LastOffset.Nanoseconds()
	}
	if disc.RMSOffset != 0 || disc.Synced {
		v["rms_offset_ns"] = disc.RMSOffset.Nanoseconds()
	}
	return v
}

func resyncView(st clock.NudgeState) map[string]any {
	v := map[string]any{
		"auto_enabled":   st.AutoEnabled,
		"attempt_count":  st.AttemptCount,
		"max_attempts":   st.MaxAttempts,
		"full_available": st.FullAvailable,
		"cooldown_s":     st.Cooldown.Seconds(),
	}
	if st.LastResult != "" {
		v["last_result"] = st.LastResult
	}
	if !st.LastAttempt.IsZero() {
		v["last_attempt_utc"] = st.LastAttempt.UTC().Format(time.RFC3339)
	}
	if !st.NextEligibleAt.IsZero() {
		remain := time.Until(st.NextEligibleAt).Seconds()
		if remain < 0 {
			remain = 0
		}
		v["next_auto_eligible_s"] = remain
	}
	return v
}

func gpsCrosscheckView(st gps.ClockStatus) map[string]any {
	v := map[string]any{
		"state":       st.State,
		"has_fix":     st.HasFix,
		"fresh":       st.Fresh,
		"disciplined": st.Disciplined,
	}
	if !st.FixTime.IsZero() {
		v["fix_time_utc"] = st.FixTime.UTC().Format(time.RFC3339Nano)
		v["fix_age_s"] = st.FixAge.Seconds()
		v["pipeline_lag_ms"] = float64(st.Offset) / float64(time.Millisecond)
		if st.Baseline != 0 {
			v["baseline_lag_ms"] = float64(st.Baseline) / float64(time.Millisecond)
		}
		v["clock_error_ms"] = float64(st.Skew) / float64(time.Millisecond)
		v["baseline_ready"] = st.BaselineReady
	}
	return v
}

func clockDetailTooltip(disc clock.DisciplineStatus, st gps.ClockStatus, rtc clock.RTCStatus) string {
	var parts []string
	if disc.Available && disc.Synced {
		parts = append(parts, fmt.Sprintf("Pi wall clock steered by %s via chrony (stratum %d). Last correction: %s, RMS %s.",
			disc.SourceLabel, disc.Stratum, formatDurationHuman(disc.LastOffset), formatDurationHuman(disc.RMSOffset)))
		if disc.PPSPresent && !disc.PPSSteering {
			parts = append(parts, "PPS hardware is present but chrony is not steering from it.")
		}
	} else if disc.Available {
		parts = append(parts, "chrony is not synchronized to a time reference.")
		if disc.PPSPresent && !disc.PPSSteering && disc.PPSState == clock.SourceStateError {
			parts = append(parts, "PPS is present but marked in error (often waiting on GPS lock).")
		}
	} else {
		parts = append(parts, "chrony status unavailable.")
	}
	if st.HasFix {
		if st.BaselineReady {
			parts = append(parts, fmt.Sprintf("GPS fix cross-check: Pi clock differs from fix epoch by %s after subtracting typical receiver lag (%s).",
				formatDurationHuman(st.Skew), formatDurationHuman(st.Baseline)))
		} else {
			parts = append(parts, fmt.Sprintf("GPS fix cross-check warming up (fix epoch lag %s).", formatDurationHuman(st.Offset)))
		}
		if !st.Fresh {
			parts = append(parts, fmt.Sprintf("Last GPS fix time is %.1f s old.", st.FixAge.Seconds()))
		}
	} else {
		parts = append(parts, "No GPS fix for cross-check.")
	}
	if rtc.HeldTimeAtBoot == "no" {
		parts = append(parts, "RTC lost time across the last power-off — backup battery dead or unseated (battery_voltage reads the charger setpoint either way).")
	} else if rtc.BatteryVoltage > 0 {
		parts = append(parts, fmt.Sprintf("RTC battery %.3f V.", rtc.BatteryVoltage))
	}
	if st.StartupCheck.Fallback && st.StartupCheck.Reason != "" {
		parts = append(parts, "Startup: "+st.StartupCheck.Reason)
	}
	return strings.Join(parts, " ")
}

func formatDurationHuman(d time.Duration) string {
	abs := d
	sign := ""
	if d < 0 {
		abs = -d
		sign = "-"
	}
	switch {
	case abs < time.Microsecond:
		return fmt.Sprintf("%s%d ns", sign, abs.Nanoseconds())
	case abs < time.Millisecond:
		return fmt.Sprintf("%s%.1f µs", sign, float64(abs)/float64(time.Microsecond))
	case abs < time.Second:
		return fmt.Sprintf("%s%.2f ms", sign, float64(abs)/float64(time.Millisecond))
	default:
		return fmt.Sprintf("%s%.2f s", sign, float64(abs)/float64(time.Second))
	}
}
