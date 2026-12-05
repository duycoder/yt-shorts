"""Tests for the zero-dependency Python development runner (`sports_shorts.app.dev`)."""

from __future__ import annotations

import subprocess
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path

from sports_shorts.app.dev import (
    build_app_command,
    build_test_command,
    diff_snapshots,
    run_dev_watcher,
    scan_watch_snapshot,
)


class DevRunnerTests(unittest.TestCase):
    def test_snapshot_tracks_py_and_json_and_ignores_pycache_and_temp_files(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "app.py").write_text("x = 1\n", encoding="utf-8")
            (root / "presets").mkdir()
            (root / "presets" / "style.json").write_text("{}\n", encoding="utf-8")
            (root / "__pycache__").mkdir()
            (root / "__pycache__" / "app.cpython-312.pyc").write_bytes(b"pyc")
            (root / "notes.txt").write_text("ignore me\n", encoding="utf-8")
            (root / ".hidden.py").write_text("ignore\n", encoding="utf-8")
            (root / "app.py~").write_text("backup\n", encoding="utf-8")

            before = scan_watch_snapshot(root)
            self.assertEqual(
                {p.relative_to(root).as_posix() for p in before},
                {"app.py", "presets/style.json"},
            )

            # Modify one file, add another, remove preset
            (root / "app.py").write_text("x = 222\n", encoding="utf-8")
            (root / "new_mod.py").write_text("y = 3\n", encoding="utf-8")
            (root / "presets" / "style.json").unlink()

            after = scan_watch_snapshot(root)
            changed = diff_snapshots(before, after)
            self.assertEqual(
                [p.relative_to(root).as_posix() for p in changed],
                ["app.py", "new_mod.py", "presets/style.json"],
            )

    def test_command_builders_handle_default_targeted_and_filter_args(self) -> None:
        app_cmd = build_app_command("python.exe")
        self.assertEqual(app_cmd, ["python.exe", "-u", "-m", "sports_shorts.app.main"])

        with tempfile.TemporaryDirectory() as tmp:
            tests_dir = Path(tmp) / "tests"
            tests_dir.mkdir()
            (tests_dir / "test_sample.py").write_text("", encoding="utf-8")

            self.assertEqual(
                build_test_command("python.exe", (), tests_dir=tests_dir),
                ["python.exe", "-m", "unittest", "discover", "-s", str(tests_dir), "-v"],
            )
            self.assertEqual(
                build_test_command("python.exe", ("test_sample",), tests_dir=tests_dir),
                ["python.exe", "-m", "unittest", "-v", "tests.test_sample"],
            )
            self.assertEqual(
                build_test_command("python.exe", ("-k", "badminton"), tests_dir=tests_dir),
                ["python.exe", "-m", "unittest", "discover", "-s", str(tests_dir), "-v", "-k", "badminton"],
            )

    def test_dev_watcher_restarts_process_on_file_save_and_cleans_up(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            watched_file = root / "module.py"
            watched_file.write_text("VALUE = 1\n", encoding="utf-8")

            launched_pids: list[int] = []
            original_popen = subprocess.Popen

            def tracking_popen(*args: object, **kwargs: object) -> subprocess.Popen[object]:
                proc = original_popen(*args, **kwargs)
                launched_pids.append(proc.pid)
                return proc

            def trigger_edits() -> None:
                time.sleep(0.25)
                watched_file.write_text("VALUE = 22\n", encoding="utf-8")
                time.sleep(0.35)
                watched_file.write_text("VALUE = 333\n", encoding="utf-8")

            editor = threading.Thread(target=trigger_edits, daemon=True)
            editor.start()

            dummy_cmd = [sys.executable, "-c", "import time; time.sleep(30)"]
            rc = run_dev_watcher(
                watch_root=root,
                command=dummy_cmd,
                poll_interval_s=0.05,
                debounce_s=0.08,
                max_restarts=1,
                popen_factory=tracking_popen,
            )
            editor.join(timeout=2.0)

            self.assertEqual(rc, 0)
            # Initial launch + 1 restart before hitting max_restarts=1 on second change
            self.assertEqual(len(launched_pids), 2)


if __name__ == "__main__":
    unittest.main()
