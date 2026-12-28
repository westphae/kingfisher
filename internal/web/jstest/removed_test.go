package jstest

import (
	"os"
	"path/filepath"
	"testing"

	"github.com/dop251/goja"
)

func newRemovedVM(t *testing.T) *goja.Runtime {
	t.Helper()
	src, err := os.ReadFile(filepath.Join("..", "static", "removed.js"))
	if err != nil {
		t.Fatalf("read removed.js: %v", err)
	}
	vm := goja.New()
	if _, err := vm.RunString("var window = {};"); err != nil {
		t.Fatalf("init window: %v", err)
	}
	if _, err := vm.RunString(string(src)); err != nil {
		t.Fatalf("load removed.js: %v", err)
	}
	return vm
}

func removedBool(t *testing.T, vm *goja.Runtime, expr string) bool {
	t.Helper()
	v, err := vm.RunString(expr)
	if err != nil {
		t.Fatalf("%s: %v", expr, err)
	}
	return v.ToBoolean()
}

func TestRemovedFallbackIgnoresPostAck(t *testing.T) {
	vm := newRemovedVM(t)
	if _, err := vm.RunString(`
		var ack = {status: "ok"};
		var real = {
			aircraft: "N456T",
			ahrs: {enabled: true},
			compass: {enabled: true},
			ups: {enabled: false},
			system: {},
			devices: {}
		};
	`); err != nil {
		t.Fatal(err)
	}
	if removedBool(t, vm, `KFRemoved.configLooksLoaded(ack)`) {
		t.Fatal("POST ack must not look like a loaded config")
	}
	for _, name := range []string{"ahrs", "compass", "gps", "system"} {
		if removedBool(t, vm, `KFRemoved.fromConfig("`+name+`", ack)`) {
			t.Errorf("%s hidden by POST ack", name)
		}
	}
	if !removedBool(t, vm, `KFRemoved.fromConfig("ups", real)`) {
		t.Fatal("real config with ups.enabled false should remove ups")
	}
	if removedBool(t, vm, `KFRemoved.fromConfig("ahrs", real)`) {
		t.Fatal("enabled ahrs hidden")
	}
}

func TestRemovedPrefersServerList(t *testing.T) {
	vm := newRemovedVM(t)
	if _, err := vm.RunString(`
		var ready = true;
		var removed = new Set(["ups"]);
		var ack = {status: "ok"};
	`); err != nil {
		t.Fatal(err)
	}
	if !removedBool(t, vm, `KFRemoved.isRemoved("ups", removed, ready, ack)`) {
		t.Fatal("server list should hide ups")
	}
	if removedBool(t, vm, `KFRemoved.isRemoved("ahrs", removed, ready, ack)`) {
		t.Fatal("server list must not hide ahrs when only ups is removed")
	}
}

func TestRemovedFallbackMatchesStreamRemoved(t *testing.T) {
	vm := newRemovedVM(t)
	if _, err := vm.RunString(`
		var cfg = {
			aircraft: "N456T",
			ahrs: {enabled: true},
			compass: {enabled: true},
			ups: {enabled: true},
			system: {},
			devices: {
				pod: {enabled: false},
				bmp581: {enabled: true},
				"bmp581-cabin": {enabled: false},
				bmp580: {enabled: true, alias: "cabin_static"}
			}
		};
	`); err != nil {
		t.Fatal(err)
	}
	if removedBool(t, vm, `KFRemoved.fromConfig("bmp581", cfg)`) {
		t.Fatal("wing bmp581 with its own enabled row must stay visible when pod is disabled")
	}
	if !removedBool(t, vm, `KFRemoved.fromConfig("mmc5983", cfg)`) {
		t.Fatal("wing mag with no devices row should hide when pod is disabled")
	}
	if !removedBool(t, vm, `KFRemoved.fromConfig("bmp581@hub", cfg)`) {
		t.Fatal("disabled hub BMP58x kernel bmp581-cabin should remove bmp581@hub")
	}
	if removedBool(t, vm, `KFRemoved.fromConfig("cabin_static", cfg)`) {
		t.Fatal("explicit alias stream should follow its enabled row")
	}
	if got := evalRemovedStr(t, vm, `KFRemoved.streamName("bmp580", {enabled:true})`); got != "bmp581@hub" {
		t.Fatalf("bmp580 stream=%q", got)
	}
	if got := evalRemovedStr(t, vm, `KFRemoved.streamName("bmp581-cabin", {enabled:true})`); got != "bmp581@hub" {
		t.Fatalf("bmp581-cabin stream=%q", got)
	}
	if got := evalRemovedStr(t, vm, `KFRemoved.streamName("bmp581", {enabled:true})`); got != "bmp581" {
		t.Fatalf("pod bmp581 stream=%q", got)
	}
}

func TestRemovedHubBMP580WithoutAlias(t *testing.T) {
	vm := newRemovedVM(t)
	if _, err := vm.RunString(`
		var cfg = {
			ahrs: {enabled: true},
			compass: {enabled: true},
			ups: {enabled: false},
			devices: { bmp580: {enabled: false} }
		};
	`); err != nil {
		t.Fatal(err)
	}
	if !removedBool(t, vm, `KFRemoved.fromConfig("bmp581@hub", cfg)`) {
		t.Fatal("disabled bmp580 with no alias should remove bmp581@hub")
	}
	if removedBool(t, vm, `KFRemoved.fromConfig("bmp581", cfg)`) {
		t.Fatal("wing bmp581 must stay visible when only hub bmp580 is disabled")
	}
}

func TestRemovedStatusNullClearsStaleList(t *testing.T) {
	vm := newRemovedVM(t)
	if _, err := vm.RunString(`
		var previous = ["ups", "ahrs"];
		var fromNull = KFRemoved.listFromStatus(null);
		var fromEmpty = KFRemoved.listFromStatus([]);
		var fromMissing = KFRemoved.listFromStatus(undefined);
		var fromList = KFRemoved.listFromStatus(["ups"]);
	`); err != nil {
		t.Fatal(err)
	}
	if got := evalRemovedStr(t, vm, `JSON.stringify(fromNull)`); got != "[]" {
		t.Fatalf("null removed_streams should become [], got %s", got)
	}
	if got := evalRemovedStr(t, vm, `JSON.stringify(fromEmpty)`); got != "[]" {
		t.Fatalf("empty array should stay [], got %s", got)
	}
	if !removedBool(t, vm, `fromMissing === null`) {
		t.Fatal("missing removed_streams must not be treated as a new list")
	}
	if got := evalRemovedStr(t, vm, `JSON.stringify(fromList)`); got != `["ups"]` {
		t.Fatalf("array should pass through, got %s", got)
	}
	if removedBool(t, vm, `KFRemoved.isRemoved("ups", new Set(fromNull), true, {status:"ok"})`) {
		t.Fatal("after null status list, ups must not stay hidden")
	}
	if !removedBool(t, vm, `KFRemoved.isRemoved("ups", new Set(previous), true, {status:"ok"})`) {
		t.Fatal("sanity: previous list hid ups")
	}
}

func evalRemovedStr(t *testing.T, vm *goja.Runtime, expr string) string {
	t.Helper()
	v, err := vm.RunString(expr)
	if err != nil {
		t.Fatalf("%s: %v", expr, err)
	}
	return v.String()
}
