package sensors

import (
	"os"
	"slices"
	"testing"

	"github.com/westphae/kingfisher/internal/store"
)

type clockAttrReader struct {
	fakeReader
	clock string
}

func (c *clockAttrReader) Attr(name string) (string, error) {
	if name == "current_timestamp_clock" {
		return c.clock, nil
	}
	return "", os.ErrNotExist
}

func TestOptionsFromBracketRange_podStaticCap25(t *testing.T) {
	opts := optionsFromBracketRange("[1 1 25]")
	want := []string{"1", "2", "5", "10", "15", "20", "25"}
	if !slices.Equal(opts, want) {
		t.Fatalf("got %v want %v", opts, want)
	}
}

func TestSnapshotAttrsRecordsTimestampClock(t *testing.T) {
	r := &clockAttrReader{
		fakeReader: fakeReader{name: "bmp580", chs: []string{"pressure"}},
		clock:      "realtime\n",
	}
	recs := SnapshotAttrs(r)
	if got := attrValue(recs, "current_timestamp_clock"); got != "realtime" {
		t.Fatalf("pre-switch clock %q", got)
	}
	r.clock = "monotonic\n"
	recs = SnapshotAttrs(r)
	if got := attrValue(recs, "current_timestamp_clock"); got != "monotonic" {
		t.Fatalf("post-switch clock %q", got)
	}
	prev := []store.AttrRecord{{Attr: "current_timestamp_clock", Value: "realtime"}}
	diff := DiffAttrs(prev, recs)
	if attrValue(diff, "current_timestamp_clock") != "monotonic" {
		t.Fatalf("clock change not in diff: %+v", diff)
	}
}

func attrValue(recs []store.AttrRecord, attr string) string {
	for _, rec := range recs {
		if rec.Channel == "" && rec.Attr == attr {
			return rec.Value
		}
	}
	return ""
}

func TestOptionsFromBracketRange_wideMag(t *testing.T) {
	opts := optionsFromBracketRange("[1 1 50]")
	if len(opts) < 5 {
		t.Fatalf("expected preset list, got %v", opts)
	}
	if slices.Contains(opts, "17") {
		t.Fatalf("should not enumerate every integer: %v", opts)
	}
}
