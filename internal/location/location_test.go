package location

import "testing"

func TestKeySplit(t *testing.T) {
	if Key("bmp581", Hub) != "bmp581@hub" {
		t.Fatalf("key: %q", Key("bmp581", Hub))
	}
	if Key("bmp581", "") != "bmp581" {
		t.Fatalf("empty loc: %q", Key("bmp581", ""))
	}
	name, loc := Split("bmp581@hub")
	if name != "bmp581" || loc != Hub {
		t.Fatalf("split hub: %q %q", name, loc)
	}
	name, loc = Split("bmp581")
	if name != "bmp581" || loc != "" {
		t.Fatalf("split bare: %q %q", name, loc)
	}
	name, loc = Split("foo@bar")
	if name != "foo@bar" || loc != "" {
		t.Fatalf("unknown suffix should stay intact: %q %q", name, loc)
	}
	name, loc = Split("icm45686-accel")
	if name != "icm45686-accel" || loc != "" {
		t.Fatalf("hyphen name: %q %q", name, loc)
	}
}
