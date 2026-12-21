"""The flight-backup script and the JPI ingest unit have to stay wired.

JPI ingest rewrites closed flight DBs in place. The backup rsync uses
`--checksum` so that rewrite is copied even when size and mtime match,
and a successful ingest starts the backup unit through `OnSuccess=`.
"""

from __future__ import annotations

import os
import stat
import subprocess
import tempfile
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
BACKUP_SCRIPT = REPO / "deploy" / "backup" / "kingfisher-flight-backup.sh"
INGEST_UNIT = REPO / "deploy" / "jpi" / "kingfisher-jpi-ingest.service"
BACKUP_UNIT = REPO / "deploy" / "backup" / "kingfisher-flight-backup.service"


def _run_backup(root: Path) -> tuple[subprocess.CompletedProcess[str], Path]:
    bindir = root / "bin"
    bindir.mkdir()
    log = root / "rsync.args"
    flights = root / "flights"
    flights.mkdir()
    (flights / "closed.db").write_bytes(b"sqlite")
    secret = root / "backup.secret"
    secret.write_text("secret\n", encoding="utf-8")
    stubs = {
        "ip": "#!/bin/sh\necho '    inet 192.168.86.151/24 brd 192.168.86.255 scope global wlan1'\n",
        "nc": "#!/bin/sh\nexit 0\n",
        "rsync": (
            "#!/bin/sh\n"
            'printf \'%s\\n\' "$@" >> "$RSYNC_LOG"\n'
            'printf \'\\n\' >> "$RSYNC_LOG"\n'
            "exit 0\n"
        ),
        "pgrep": "#!/bin/sh\nexit 1\n",
    }
    for name, body in stubs.items():
        path = bindir / name
        path.write_text(body, encoding="utf-8")
        path.chmod(path.stat().st_mode | stat.S_IEXEC)
    conf = root / "backup.conf"
    conf.write_text(
        "\n".join(
            [
                f'SRC_DIR="{flights}"',
                'DEST_HOST="192.168.86.40"',
                'REQUIRE_IFACE="wlan1"',
                'TRANSPORT="rsyncd"',
                'RSYNC_USER="kingfisher"',
                'RSYNC_MODULE="kingfisher"',
                'RSYNC_MODULE_PATH="flights"',
                f'RSYNC_SECRET="{secret}"',
                "",
            ]
        ),
        encoding="utf-8",
    )
    env = os.environ.copy()
    env["PATH"] = f"{bindir}{os.pathsep}{env.get('PATH', '')}"
    env["HOME"] = str(root)
    env["KINGFISHER_BACKUP_CONF"] = str(conf)
    env["RSYNC_LOG"] = str(log)
    env["XDG_STATE_HOME"] = str(root / "state")
    proc = subprocess.run(
        ["sh", str(BACKUP_SCRIPT)],
        cwd=root,
        env=env,
        check=False,
        capture_output=True,
        text=True,
    )
    return proc, log


class BackupRsyncTests(unittest.TestCase):
    def test_copy_rsync_uses_checksum_and_never_deletes(self):
        with tempfile.TemporaryDirectory() as tmp:
            proc, log = _run_backup(Path(tmp))
            self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
            text = log.read_text(encoding="utf-8")
        blocks = [block.splitlines() for block in text.split("\n\n") if block.strip()]
        self.assertGreaterEqual(len(blocks), 1, text)
        copy_args = blocks[0]
        self.assertIn("--checksum", copy_args)
        self.assertIn("-a", copy_args)
        self.assertNotIn("--delete", copy_args)
        self.assertTrue(any(arg.endswith("flights/") for arg in copy_args), copy_args)


class IngestBackupUnitTests(unittest.TestCase):
    def test_successful_ingest_starts_the_backup_oneshot(self):
        unit = INGEST_UNIT.read_text(encoding="utf-8")
        unit_section = unit.split("[Service]", 1)[0]
        self.assertIn("[Unit]", unit_section)
        self.assertIn("OnSuccess=kingfisher-flight-backup.service", unit_section)
        self.assertIn("Type=oneshot", unit)
        self.assertNotIn("RemainAfterExit=yes", unit)
        backup = BACKUP_UNIT.read_text(encoding="utf-8")
        self.assertIn("Type=oneshot", backup)


if __name__ == "__main__":
    unittest.main()
