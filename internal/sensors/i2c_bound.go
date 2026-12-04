package sensors

import (
	"os"
	"path/filepath"
	"slices"
	"strings"

	"github.com/westphae/kingfisher/internal/config"
	"github.com/westphae/kingfisher/internal/location"
)

// i2cDevicesRoot is the sysfs I2C device directory. Tests override it.
var i2cDevicesRoot = "/sys/bus/i2c/devices"

// BoundI2CClientNames returns the chip names bound as I2C clients, even
// when the IIO probe failed and no iio:device exists (e.g. icm45686
// still appears as 1-0068/name after the chip is unplugged).
func BoundI2CClientNames() []string {
	return boundI2CClientNames(i2cDevicesRoot)
}

func boundI2CClientNames(root string) []string {
	ents, err := os.ReadDir(root)
	if err != nil {
		return nil
	}
	var out []string
	seen := map[string]bool{}
	for _, e := range ents {
		namePath := filepath.Join(root, e.Name(), "name")
		b, err := os.ReadFile(namePath)
		if err != nil {
			continue
		}
		name := strings.TrimSpace(string(b))
		if name == "" || seen[name] {
			continue
		}
		// Adapter nodes are named "i2c-N"; skip names that look like bus
		// drivers rather than client chips. Client names are short tokens
		// (icm45686, bmp580). Adapter names typically contain '@' or spaces.
		if strings.Contains(name, " ") || strings.Contains(name, "@") {
			continue
		}
		seen[name] = true
		out = append(out, name)
	}
	slices.Sort(out)
	return out
}

// I2CClientMatches reports whether a bound I2C client name corresponds to
// a configured device (kernel name or stream id). "icm45686" matches
// "icm45686-accel" and "icm45686-gyro".
func I2CClientMatches(client, device string) bool {
	c := strings.ToLower(strings.TrimSpace(client))
	d := strings.ToLower(strings.TrimSpace(device))
	if base, loc := location.Split(d); loc != "" {
		d = strings.ToLower(base)
	}
	if c == "" || d == "" {
		return false
	}
	return d == c || strings.HasPrefix(d, c+"-")
}

// ConfiguredBoundHubStreams lists enabled configured hub devices whose
// kernel or stream name matches a bound I2C client. Pod telemetry names
// are excluded so a cabin BMP581 is not confused with the wing-pod bmp581
// config key. The returned names are the published stream ids.
func ConfiguredBoundHubStreams(cfg *config.Config, boundClients []string) []string {
	if cfg == nil || len(cfg.Devices) == 0 || len(boundClients) == 0 {
		return nil
	}
	var out []string
	seen := map[string]bool{}
	for kernel, d := range cfg.Devices {
		if !d.Enabled {
			continue
		}
		stream := d.StreamName(kernel)
		if isPodConfigKey(kernel, stream) {
			continue
		}
		matched := false
		for _, c := range boundClients {
			if I2CClientMatches(c, kernel) || I2CClientMatches(c, stream) {
				matched = true
				break
			}
		}
		if !matched {
			continue
		}
		name := stream
		if name == "" {
			name = kernel
		}
		if seen[name] {
			continue
		}
		seen[name] = true
		out = append(out, name)
	}
	slices.Sort(out)
	return out
}

func isPodConfigKey(kernel, stream string) bool {
	_, loc := location.Split(stream)
	if loc == location.Hub {
		return false
	}
	switch strings.ToLower(strings.TrimSpace(kernel)) {
	case "pod", "bmp581", "mmc5983", "ms4525", "bq27441":
		return true
	}
	return false
}
