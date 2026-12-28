package store

import (
	"database/sql"
	"fmt"
	"os"
	"path/filepath"
	"testing"
	"time"

	"github.com/westphae/kingfisher/internal/live"
)

func openTemp(t *testing.T) *Store {
	t.Helper()
	dir := t.TempDir()
	s, err := Open(filepath.Join(dir, "f"), "N12345")
	if err != nil {
		t.Fatalf("open: %v", err)
	}
	return s
}

func TestStoreBufferFlushWritesRows(t *testing.T) {
	s := openTemp(t)
	defer s.Close()
	buf := NewBuffer(s, 100*time.Millisecond)

	for i := 0; i < 5; i++ {
		buf.Append(live.Sample{
			Device: "icm20948",
			TsNs:   int64(i + 1),
			Values: map[string]float64{"accel_x": float64(i), "accel_y": 0.5, "accel_z": -1},
		})
		buf.Append(live.Sample{
			Device: "bmp280",
			TsNs:   int64(i + 1),
			Values: map[string]float64{"pressure": 1013.25, "temp": 22.5},
		})
	}
	if err := buf.Flush(); err != nil {
		t.Fatalf("flush: %v", err)
	}

	var n int
	if err := s.DB().QueryRow(`SELECT COUNT(*) FROM icm20948`).Scan(&n); err != nil {
		t.Fatalf("query icm20948: %v", err)
	}
	if n != 5 {
		t.Fatalf("icm20948 rows: got %d, want 5", n)
	}
	if err := s.DB().QueryRow(`SELECT COUNT(*) FROM bmp280`).Scan(&n); err != nil {
		t.Fatalf("query bmp280: %v", err)
	}
	if n != 5 {
		t.Fatalf("bmp280 rows: got %d, want 5", n)
	}

	// Spot-check a value round-trips correctly.
	var ax float64
	if err := s.DB().QueryRow(`SELECT accel_x FROM icm20948 ORDER BY ts_ns DESC LIMIT 1`).Scan(&ax); err != nil {
		t.Fatalf("query ax: %v", err)
	}
	if ax != 4 {
		t.Fatalf("last accel_x: got %v, want 4", ax)
	}
}

func TestHistoricalUPSTableStillReadable(t *testing.T) {
	s := openTemp(t)
	buf := NewBuffer(s, 100*time.Millisecond)
	buf.Append(live.Sample{
		Device: "ups",
		TsNs:   1,
		Values: map[string]float64{"soc_pct": 76, "voltage_v": 3.9},
	})
	if err := buf.Flush(); err != nil {
		t.Fatalf("flush: %v", err)
	}
	path := s.Path()
	if err := s.Close(); err != nil {
		t.Fatalf("close: %v", err)
	}

	db, err := sql.Open("sqlite", path)
	if err != nil {
		t.Fatal(err)
	}
	defer db.Close()
	var n int
	if err := db.QueryRow(`SELECT COUNT(*) FROM ups`).Scan(&n); err != nil {
		t.Fatalf("historical ups table: %v", err)
	}
	if n != 1 {
		t.Fatalf("ups rows=%d", n)
	}
}

func TestStoreEnsureTableAddsMissingColumns(t *testing.T) {
	s := openTemp(t)
	defer s.Close()

	if err := s.EnsureTable("dev", []string{"a", "b"}); err != nil {
		t.Fatalf("ensure 1: %v", err)
	}
	if err := s.EnsureTable("dev", []string{"a", "b", "c"}); err != nil {
		t.Fatalf("ensure 2: %v", err)
	}
	rows, err := s.DB().Query(`PRAGMA table_info("dev")`)
	if err != nil {
		t.Fatal(err)
	}
	defer rows.Close()
	cols := map[string]bool{}
	for rows.Next() {
		var cid int
		var name, ctype string
		var notnull, pk int
		var dflt any
		if err := rows.Scan(&cid, &name, &ctype, &notnull, &dflt, &pk); err != nil {
			t.Fatal(err)
		}
		cols[name] = true
	}
	for _, want := range []string{"ts_ns", "a", "b", "c", "location"} {
		if !cols[want] {
			t.Fatalf("missing column %q in dev", want)
		}
	}
}

func TestFlushBatchSharesTableByLocation(t *testing.T) {
	s := openTemp(t)
	defer s.Close()
	if err := s.EnsureTable("bmp581", []string{"static_pressure_pa"}); err != nil {
		t.Fatal(err)
	}
	podRows := []live.Sample{{
		Device: "bmp581", Location: "pod", TsNs: 1,
		Values: map[string]float64{"static_pressure_pa": 101325},
	}}
	hubRows := []live.Sample{{
		Device: "bmp581@hub", TsNs: 2,
		Values: map[string]float64{"static_pressure_pa": 100000},
	}}
	if err := s.FlushBatch("bmp581", []string{"static_pressure_pa"}, podRows); err != nil {
		t.Fatal(err)
	}
	if err := s.FlushBatch("bmp581@hub", []string{"static_pressure_pa"}, hubRows); err != nil {
		t.Fatal(err)
	}
	var n int
	if err := s.DB().QueryRow(`SELECT COUNT(*) FROM bmp581`).Scan(&n); err != nil {
		t.Fatal(err)
	}
	if n != 2 {
		t.Fatalf("rows: got %d want 2", n)
	}
	var loc string
	var pa float64
	if err := s.DB().QueryRow(`SELECT location, static_pressure_pa FROM bmp581 WHERE ts_ns=2`).Scan(&loc, &pa); err != nil {
		t.Fatal(err)
	}
	if loc != "hub" || pa != 100000 {
		t.Fatalf("hub row: loc=%q pa=%v", loc, pa)
	}
	if err := s.DB().QueryRow(`SELECT location FROM bmp581 WHERE ts_ns=1`).Scan(&loc); err != nil {
		t.Fatal(err)
	}
	if loc != "pod" {
		t.Fatalf("pod loc: %q", loc)
	}
}

func TestStoreSizeIncludesWalShm(t *testing.T) {
	s := openTemp(t)
	defer s.Close()

	for name, size := range map[string]int64{
		s.Path() + "-wal": 5000,
		s.Path() + "-shm": 32_768,
	} {
		if err := os.WriteFile(name, make([]byte, size), 0o644); err != nil {
			t.Fatalf("write %s: %v", name, err)
		}
	}
	got := s.Size()
	if got < 5000+32_768 {
		t.Fatalf("Size()=%d want at least wal+shm", got)
	}
}

func TestStoreVolumeFreeBytes(t *testing.T) {
	s := openTemp(t)
	defer s.Close()
	free, err := s.VolumeFreeBytes()
	if err != nil {
		t.Skipf("volume free: %v", err)
	}
	if free <= 0 {
		t.Fatalf("VolumeFreeBytes=%d, want > 0", free)
	}
}

func TestStoreCheckpointWALTruncatesWal(t *testing.T) {
	s := openTemp(t)
	defer s.Close()
	buf := NewBuffer(s, time.Hour)
	buf.Append(live.Sample{
		Device: "dev",
		TsNs:   1,
		Values: map[string]float64{"x": 1},
	})
	if err := buf.Flush(); err != nil {
		t.Fatalf("flush: %v", err)
	}
	walPath := s.Path() + "-wal"
	if err := s.CheckpointWAL(); err != nil {
		t.Fatalf("checkpoint: %v", err)
	}
	fi, err := os.Stat(walPath)
	if err != nil {
		if !os.IsNotExist(err) {
			t.Fatalf("stat wal: %v", err)
		}
		return
	}
	if fi.Size() != 0 {
		t.Fatalf("wal size after checkpoint: got %d, want 0", fi.Size())
	}
}

func TestFlushBatchChunksPastVariableLimit(t *testing.T) {
	s := openTemp(t)
	defer s.Close()
	const (
		nRows = 2000
		nCols = 8
	)
	cols := make([]string, nCols)
	for i := range cols {
		cols[i] = fmt.Sprintf("c%d", i)
	}
	samples := make([]live.Sample, nRows)
	for i := range samples {
		vals := make(map[string]float64, nCols)
		for _, c := range cols {
			vals[c] = float64(i)
		}
		samples[i] = live.Sample{Device: "imu", TsNs: int64(i + 1), Values: vals}
	}
	if err := s.EnsureTable("imu", cols); err != nil {
		t.Fatal(err)
	}
	if err := s.FlushBatch("imu", cols, samples); err != nil {
		t.Fatalf("chunked flush: %v", err)
	}
	var n int
	if err := s.DB().QueryRow(`SELECT COUNT(*) FROM imu`).Scan(&n); err != nil {
		t.Fatal(err)
	}
	if n != nRows {
		t.Fatalf("rows=%d want %d", n, nRows)
	}
	var last float64
	if err := s.DB().QueryRow(`SELECT c0 FROM imu WHERE ts_ns=?`, int64(nRows)).Scan(&last); err != nil {
		t.Fatal(err)
	}
	if last != float64(nRows-1) {
		t.Fatalf("last c0=%v want %v", last, nRows-1)
	}
}

func TestSanitize(t *testing.T) {
	cases := map[string]string{
		"accel_x":    "accel_x",
		"Accel X":    "accel_x",
		"123abc":     "_123abc",
		"  pressure": "pressure",
		"":           "",
	}
	for in, want := range cases {
		if got := Sanitize(in); got != want {
			t.Errorf("Sanitize(%q)=%q want %q", in, got, want)
		}
	}
}
