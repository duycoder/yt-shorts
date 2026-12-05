"""Zero-dependency development runner with auto-reload on file save (Python equivalent of `npm run dev`)."""

from __future__ import annotations

import argparse
import os
import subprocess
import sys
import time
from pathlib import Path
from typing import Callable, Iterable, Sequence

WATCH_EXTENSIONS: frozenset[str] = frozenset({".py", ".json"})
IGNORED_DIR_NAMES: frozenset[str] = frozenset({
    "__pycache__",
    ".git",
    ".venv",
    "venv",
    ".pytest_cache",
    "dist",
    "build",
})
DEFAULT_POLL_INTERVAL_S = 0.45
DEFAULT_DEBOUNCE_S = 0.30


def default_watch_root() -> Path:
    """Return the package directory (`src/sports_shorts`) to watch for source/preset edits."""
    return Path(__file__).resolve().parents[1]


def default_repo_root() -> Path:
    """Return the repository root containing `src/` and `tests/`."""
    return Path(__file__).resolve().parents[3]


def scan_watch_snapshot(
    watch_root: Path,
    *,
    extensions: frozenset[str] = WATCH_EXTENSIONS,
) -> dict[Path, tuple[int, int]]:
    """Snapshot `(mtime_ns, size)` for watched source files under `watch_root`."""
    snapshot: dict[Path, tuple[int, int]] = {}
    if not watch_root.exists():
        return snapshot

    stack = [watch_root]
    while stack:
        current = stack.pop()
        try:
            with os.scandir(current) as entries:
                for entry in entries:
                    name = entry.name
                    if name.startswith(".") or name.endswith("~"):
                        continue
                    try:
                        if entry.is_dir(follow_symlinks=False):
                            if name not in IGNORED_DIR_NAMES and not name.endswith(".egg-info"):
                                stack.append(Path(entry.path))
                            continue
                        if not entry.is_file(follow_symlinks=False):
                            continue
                        path = Path(entry.path)
                        if path.suffix.lower() not in extensions:
                            continue
                        stat = entry.stat(follow_symlinks=False)
                        snapshot[path] = (stat.st_mtime_ns, stat.st_size)
                    except OSError:
                        continue
        except OSError:
            continue
    return snapshot


def diff_snapshots(
    before: dict[Path, tuple[int, int]],
    after: dict[Path, tuple[int, int]],
) -> tuple[Path, ...]:
    """Return sorted paths added, modified, or removed between two snapshots."""
    changed: list[Path] = []
    for path, meta in after.items():
        if before.get(path) != meta:
            changed.append(path)
    for path in before:
        if path not in after:
            changed.append(path)
    return tuple(sorted(changed))


def terminate_process(proc: subprocess.Popen[object] | None, *, timeout_s: float = 3.0) -> None:
    """Stop a child app process cleanly, falling back to kill if it does not exit in time."""
    if proc is None or proc.poll() is not None:
        return
    try:
        proc.terminate()
    except OSError:
        return
    try:
        proc.wait(timeout=timeout_s)
    except subprocess.TimeoutExpired:
        try:
            proc.kill()
            proc.wait(timeout=2.0)
        except (OSError, subprocess.TimeoutExpired):
            pass


def build_app_command(python_exe: str | None = None, extra_args: Sequence[str] = ()) -> list[str]:
    """Build the command used to launch the desktop application."""
    return [python_exe or sys.executable, "-u", "-m", "sports_shorts.app.main", *extra_args]


def build_test_command(
    python_exe: str | None = None,
    test_args: Sequence[str] = (),
    *,
    tests_dir: Path | None = None,
) -> list[str]:
    """Build the `unittest` command for full suite or targeted test runs."""
    exe = python_exe or sys.executable
    if not test_args:
        target = str(tests_dir) if tests_dir is not None else "tests"
        return [exe, "-m", "unittest", "discover", "-s", target, "-v"]
    normalized: list[str] = []
    for arg in test_args:
        if (
            tests_dir is not None
            and not arg.startswith("-")
            and "/" not in arg
            and "\\" not in arg
            and "." not in arg
            and (tests_dir / f"{arg}.py").is_file()
        ):
            normalized.append(f"tests.{arg}")
        else:
            normalized.append(arg)
    if all(arg.startswith("-") for arg in normalized) or (
        normalized[0].startswith("-")
        and not any(arg.endswith(".py") or arg.startswith("tests.") for arg in normalized)
    ):
        target = str(tests_dir) if tests_dir is not None else "tests"
        return [exe, "-m", "unittest", "discover", "-s", target, "-v", *normalized]
    return [exe, "-m", "unittest", "-v", *normalized]


def _format_changed_paths(paths: Iterable[Path], root: Path) -> str:
    labels: list[str] = []
    for path in paths:
        try:
            labels.append(path.relative_to(root).as_posix())
        except ValueError:
            labels.append(path.name)
    if len(labels) <= 3:
        return ", ".join(labels)
    return f"{', '.join(labels[:3])} (+{len(labels) - 3} more)"


def run_dev_watcher(
    *,
    watch_root: Path | None = None,
    command: Sequence[str] | None = None,
    poll_interval_s: float = DEFAULT_POLL_INTERVAL_S,
    debounce_s: float = DEFAULT_DEBOUNCE_S,
    exit_on_clean_close: bool = False,
    max_restarts: int | None = None,
    popen_factory: Callable[..., subprocess.Popen[object]] = subprocess.Popen,
) -> int:
    """Launch the app and automatically restart it whenever watched source files change."""
    root = (watch_root or default_watch_root()).resolve()
    cmd = list(command or build_app_command())
    env = os.environ.copy()
    env.setdefault("PYTHONUNBUFFERED", "1")

    snapshot = scan_watch_snapshot(root)
    print(f"[dev] Watching {root} ({len(snapshot)} files). Press Ctrl+C to stop.", flush=True)

    proc: subprocess.Popen[object] | None = None
    restarts = 0
    notified_exit = False
    pending_changes: set[Path] = set()
    last_change_at: float | None = None

    def start_app() -> subprocess.Popen[object]:
        nonlocal notified_exit
        notified_exit = False
        print(f"[dev] Starting app: {' '.join(cmd)}", flush=True)
        return popen_factory(cmd, env=env)

    try:
        proc = start_app()
        while True:
            time.sleep(max(0.05, poll_interval_s))

            if proc is not None and proc.poll() is not None and not notified_exit:
                rc = proc.returncode
                notified_exit = True
                if rc == 0:
                    if exit_on_clean_close:
                        print("[dev] App closed cleanly (exit 0). Stopping dev runner.", flush=True)
                        return 0
                    print("[dev] App closed (exit 0). Save any file to relaunch, or press Ctrl+C to quit.", flush=True)
                else:
                    print(
                        f"[dev] App exited with code {rc}. Fix the error and save any file to auto-reload (Ctrl+C to quit).",
                        flush=True,
                    )

            current = scan_watch_snapshot(root)
            changed = diff_snapshots(snapshot, current)
            if changed:
                snapshot = current
                pending_changes.update(changed)
                last_change_at = time.monotonic()

            if pending_changes and last_change_at is not None and (time.monotonic() - last_change_at) >= debounce_s:
                summary = _format_changed_paths(sorted(pending_changes), root)
                pending_changes.clear()
                last_change_at = None
                print(f"[dev] Change detected ({summary}) -> restarting...", flush=True)
                terminate_process(proc)
                restarts += 1
                if max_restarts is not None and restarts > max_restarts:
                    return 0
                proc = start_app()
    except KeyboardInterrupt:
        print("\n[dev] Stopping dev runner...", flush=True)
        return 0
    finally:
        terminate_process(proc)


def run_once(extra_args: Sequence[str] = ()) -> int:
    """Launch the desktop app once in the foreground without auto-reload."""
    cmd = build_app_command(extra_args=extra_args)
    env = os.environ.copy()
    env.setdefault("PYTHONUNBUFFERED", "1")
    return subprocess.call(cmd, env=env)


def run_tests(test_args: Sequence[str] = ()) -> int:
    """Run the automated test suite offscreen."""
    repo_root = default_repo_root()
    tests_dir = repo_root / "tests"
    cmd = build_test_command(test_args=test_args, tests_dir=tests_dir if tests_dir.is_dir() else None)
    env = os.environ.copy()
    env.setdefault("QT_QPA_PLATFORM", "offscreen")
    env.setdefault("PYTHONUNBUFFERED", "1")
    print(f"[dev] Running tests: {' '.join(cmd)}", flush=True)
    return subprocess.call(cmd, cwd=str(repo_root), env=env)


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="dev",
        description="Development runner for AI Sports Shorts Generator (auto-reload, run, test).",
    )
    sub = parser.add_subparsers(dest="command")

    watch_p = sub.add_parser("watch", help="Launch app and auto-restart on .py/.json saves (default)")
    watch_p.add_argument("--interval", type=float, default=DEFAULT_POLL_INTERVAL_S, help="Poll interval in seconds")
    watch_p.add_argument("--debounce", type=float, default=DEFAULT_DEBOUNCE_S, help="Debounce window in seconds")
    watch_p.add_argument(
        "--exit-on-close",
        action="store_true",
        help="Exit the dev watcher when you close the app window normally",
    )

    sub.add_parser("run", help="Launch app once in foreground without auto-reload")

    test_p = sub.add_parser("test", help="Run unittest suite offscreen (optional test file/module args)")
    test_p.add_argument("test_args", nargs=argparse.REMAINDER, help="Optional unittest arguments or test paths")

    return parser


def main(argv: Sequence[str] | None = None) -> int:
    args_list = list(sys.argv[1:] if argv is None else argv)
    if args_list and args_list[0] == "test":
        if len(args_list) == 2 and args_list[1] in {"-h", "--help"}:
            _build_parser().parse_args(args_list)
            return 0
        return run_tests(args_list[1:])

    if not args_list or (args_list[0].startswith("-") and args_list[0] not in {"-h", "--help"}):
        args_list = ["watch", *args_list]

    parser = _build_parser()
    parsed = parser.parse_args(args_list)

    if parsed.command == "run":
        return run_once()
    return run_dev_watcher(
        poll_interval_s=parsed.interval,
        debounce_s=parsed.debounce,
        exit_on_clean_close=parsed.exit_on_close,
    )


if __name__ == "__main__":
    raise SystemExit(main())
