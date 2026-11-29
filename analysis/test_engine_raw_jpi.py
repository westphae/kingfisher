"""Raw JPI downloads are reviewed one file at a time, only when new or changed."""

from __future__ import annotations

import json
import os
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from analysis.engine.cache import file_stamp
from analysis.engine.limits import Limits, limits_fingerprint
from analysis.engine.run import review_all


def _download(name: str, n: int):
    return SimpleNamespace(
        flights=[SimpleNamespace(flight_id=i, samples=[1, 2, 3]) for i in range(1, n + 1)]
    )


def _review(session: str, t0: float) -> dict:
    return {
        "session": session,
        "source": "jpi",
        "overall": "pass",
        "counts": {"pass": 1, "caution": 0, "fail": 0, "skip": 0},
        "phases": [{"name": "cruise"}],
        "checks": [],
        "events": [],
        "metrics": {},
        "notes": [],
        "alt_source": None,
        "t0_unix": t0,
        "t1_unix": t0 + 600,
        "n_samples": 3,
    }


class RawJpiIncrementalTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        root = Path(self.tmp.name)
        self.flights = root / "flights"
        self.raw = root / "raw"
        self.cache = root / "cache"
        self.flights.mkdir()
        self.raw.mkdir()
        for i, name in enumerate(("U240101.JPI", "U240201.JPI", "U240301.JPI")):
            (self.raw / name).write_bytes(b"x" * (10 + i))
        self.parsed: list[str] = []
        self.t = [1_700_000_000.0]

    def tearDown(self):
        self.tmp.cleanup()

    def _run(self, **kw):
        def fake_parse(path):
            self.parsed.append(Path(path).name)
            return _download(Path(path).name, 2)

        def fake_review(flight, session, limits):
            self.t[0] += 100_000
            return _review(session, self.t[0])

        with (
            mock.patch("analysis.engine.run.parse_file", side_effect=fake_parse),
            mock.patch("analysis.engine.run.review_jpi_flight", side_effect=fake_review),
        ):
            return review_all(self.flights, kw.pop("limits", Limits()), cache_dir=self.cache, jpi_dir=self.raw, **kw)

    def test_unchanged_files_are_not_parsed_again(self):
        reviews, stats = self._run()
        self.assertEqual(sorted(self.parsed), ["U240101.JPI", "U240201.JPI", "U240301.JPI"])
        self.assertEqual(len(reviews), 6)
        self.parsed.clear()
        reviews, stats = self._run()
        self.assertEqual(self.parsed, [])
        self.assertEqual(stats["n_jpi_parsed"], 0)
        self.assertEqual(len(reviews), 6)

    def test_new_file_parses_only_that_file(self):
        self._run()
        self.parsed.clear()
        (self.raw / "U240401.JPI").write_bytes(b"new")
        reviews, stats = self._run()
        self.assertEqual(self.parsed, ["U240401.JPI"])
        self.assertEqual(len(reviews), 8)
        self.parsed.clear()
        p = self.raw / "U240201.JPI"
        p.write_bytes(b"changed bytes")
        os.utime(p, ns=(1, 2))
        self._run()
        self.assertEqual(self.parsed, ["U240201.JPI"])

    def test_reviewer_change_is_stale_not_reparsed_until_resync(self):
        self._run()
        self.parsed.clear()
        with mock.patch("analysis.engine.run.REVIEWER_VERSION", "99"):
            reviews, stats = self._run()
            self.assertEqual(self.parsed, [])
            self.assertEqual(stats["n_jpi_stale"], 3)
            self.assertEqual(len(reviews), 6)
            reviews, stats = self._run(resync_jpi=True)
            self.assertEqual(sorted(self.parsed), ["U240101.JPI", "U240201.JPI", "U240301.JPI"])
            self.parsed.clear()
            reviews, stats = self._run()
            self.assertEqual(self.parsed, [])
            self.assertEqual(stats["n_jpi_stale"], 0)

    def test_first_run_after_upgrade_seeds_from_previous_summary(self):
        # state.json and summary.json from before the per-file cache existed.
        self.cache.mkdir()
        stamps = {p.name: file_stamp(p) for p in sorted(self.raw.iterdir())}
        state = {
            "reviewer_version": "1",
            "limits_fingerprint": limits_fingerprint(Limits()),
            "dbs": {},
            "jpi": stamps,
        }
        (self.cache / "state.json").write_text(json.dumps(state), encoding="utf-8")
        rows = [
            {"session": f"{name}#flight1", "source": "jpi", "overall": "pass", "t0_unix": 1_600_000_000.0 + i * 1e5}
            for i, name in enumerate(stamps)
        ]
        (self.cache / "summary.json").write_text(json.dumps({"flights": rows}), encoding="utf-8")
        (self.raw / "U240401.JPI").write_bytes(b"new")
        reviews, stats = self._run()
        self.assertEqual(self.parsed, ["U240401.JPI"])
        sessions = {r["session"] for r in reviews}
        self.assertIn("U240101.JPI#flight1", sessions)
        self.assertEqual(stats["n_jpi_stale"], 3)

    def test_all_reparses_everything(self):
        self._run()
        self.parsed.clear()
        self._run(force=True)
        self.assertEqual(len(self.parsed), 3)


if __name__ == "__main__":
    unittest.main()
