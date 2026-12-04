package location

import "strings"

const (
	Hub    = "hub"
	Pod    = "pod"
	Calc   = "calc" // derived / model devices (not a physical sensor location)
	System = "system"
	Sep    = "@"
)

// Key is the unique live-hub / WS / UI id for a named chip at loc.
// "bmp581" at the cabin Pi becomes "bmp581@hub". An empty location is just name.
func Key(name, loc string) string {
	name = strings.TrimSpace(name)
	if name == "" {
		return ""
	}
	loc = Normalize(loc)
	if loc == "" {
		return name
	}
	return name + Sep + loc
}

// Split parses a Key into chip name and location. Only a known location
// suffix is stripped, so names that happen to contain "@" stay intact.
func Split(key string) (name, loc string) {
	key = strings.TrimSpace(key)
	i := strings.LastIndex(key, Sep)
	if i <= 0 || i == len(key)-1 {
		return key, ""
	}
	loc = Normalize(key[i+1:])
	if loc == "" {
		return key, ""
	}
	return key[:i], loc
}

// Normalize maps a location tag to its canonical value, or "" if it is not
// a known location.
func Normalize(loc string) string {
	switch strings.ToLower(strings.TrimSpace(loc)) {
	case Hub:
		return Hub
	case Pod:
		return Pod
	case Calc:
		return Calc
	case System:
		return System
	default:
		return ""
	}
}
