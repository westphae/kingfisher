package config

import (
	"sort"
	"strings"

	"github.com/westphae/kingfisher/internal/location"
)

// StreamRemoved reports whether live stream name is turned off in config.
//
// A stream is removed only when config explicitly disables its source, or
// when the source is opt-in and not enabled (UPS). Absence of a devices
// entry is not removal: discovered IIO chips, gps, press_alt, airspeed,
// geo, and pod telemetry stay active unless a matching entry sets
// enabled false. system stays on when the section is omitted or {}.
//
// Aliases count: disabling kernel bmp580 removes the published stream
// bmp581@hub. Disabling devices.pod removes the wing telemetry streams
// that have no devices row of their own.
func (c *Config) StreamRemoved(name string) bool {
	name = strings.TrimSpace(name)
	if name == "" {
		return false
	}
	if c == nil {
		c = Defaults()
	}
	switch name {
	case "ups":
		return !c.UPS.Enabled
	case "system":
		return !c.System.EnabledEffective()
	case "ahrs":
		return !c.AHRS.Enabled
	case "compass":
		return !c.Compass.Enabled
	}
	if d, ok := c.configuredDevice(name); ok {
		return !d.Enabled
	}
	if isWingStream(name) {
		if d, ok := c.configuredDevice(PodDeviceName); ok && !d.Enabled {
			return true
		}
	}
	return false
}

// RemovedStreams returns the removed names from candidates, sorted.
func (c *Config) RemovedStreams(candidates []string) []string {
	var out []string
	seen := map[string]bool{}
	for _, name := range candidates {
		if name == "" || seen[name] || !c.StreamRemoved(name) {
			continue
		}
		seen[name] = true
		out = append(out, name)
	}
	sort.Strings(out)
	if out == nil {
		return []string{}
	}
	return out
}

// configuredDevice finds a devices-map row for a kernel name, published
// stream id, or alias. The bool is false when no row matches.
func (c *Config) configuredDevice(name string) (Device, bool) {
	if c == nil || c.Devices == nil || name == "" {
		return Device{}, false
	}
	if d, ok := c.Devices[name]; ok {
		return d, true
	}
	for kernel, d := range c.Devices {
		if d.StreamName(kernel) == name {
			return d, true
		}
	}
	return Device{}, false
}

func isWingStream(name string) bool {
	if name == "" || strings.Contains(name, "@") {
		return false
	}
	base, _ := location.Split(name)
	if base == "" {
		base = name
	}
	switch strings.ToLower(base) {
	case "bmp581", "mmc5983", "ms4525", "bq27441":
		return true
	}
	return false
}
