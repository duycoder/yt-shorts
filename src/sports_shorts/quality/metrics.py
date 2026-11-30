"""Privacy-safe local performance metrics recorder (never logs paths, URLs, or video content)."""

from __future__ import annotations

import json
import os
import threading
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any


@dataclass(frozen=True, slots=True)
class PerformanceMetric:
    operation: str
    status: str  # "completed" | "cancelled" | "failed"
    wall_ms: int
    media_duration_ms: int = 0
    width: int = 0
    height: int = 0
    encoder: str = ""
    concurrency: int = 1
    peak_rss_mb: float | None = None
    output_bytes: int = 0
    timestamp: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "time": self.timestamp or datetime.now(timezone.utc).isoformat(),
            "operation": self.operation,
            "status": self.status,
            "wall_ms": max(0, int(self.wall_ms)),
            "media_duration_ms": max(0, int(self.media_duration_ms)),
            "resolution": f"{self.width}x{self.height}" if self.width and self.height else "",
            "encoder": self.encoder,
            "concurrency": max(1, int(self.concurrency)),
            "peak_rss_mb": round(self.peak_rss_mb, 1) if self.peak_rss_mb is not None else None,
            "output_bytes": max(0, int(self.output_bytes)),
        }


def current_process_rss_mb() -> float | None:
    """Read current process working-set memory in MB using OS APIs without extra dependencies."""
    if os.name == "nt":
        try:
            import ctypes
            from ctypes import wintypes

            class _PROCESS_MEMORY_COUNTERS(ctypes.Structure):
                _fields_ = [
                    ("cb", wintypes.DWORD),
                    ("PageFaultCount", wintypes.DWORD),
                    ("PeakWorkingSetSize", ctypes.c_size_t),
                    ("WorkingSetSize", ctypes.c_size_t),
                    ("QuotaPeakPagedPoolUsage", ctypes.c_size_t),
                    ("QuotaPagedPoolUsage", ctypes.c_size_t),
                    ("QuotaPeakNonPagedPoolUsage", ctypes.c_size_t),
                    ("QuotaNonPagedPoolUsage", ctypes.c_size_t),
                    ("PagefileUsage", ctypes.c_size_t),
                    ("PeakPagefileUsage", ctypes.c_size_t),
                ]

            counters = _PROCESS_MEMORY_COUNTERS()
            counters.cb = ctypes.sizeof(counters)
            handle = ctypes.windll.kernel32.GetCurrentProcess()
            if ctypes.windll.psapi.GetProcessMemoryInfo(handle, ctypes.byref(counters), counters.cb):
                return counters.PeakWorkingSetSize / (1024 * 1024)
        except Exception:
            return None
    return None


def default_metrics_path() -> Path:
    root = Path(os.environ.get("LOCALAPPDATA", Path.home() / "AppData" / "Local"))
    return root / "AISportsShorts" / "logs" / "metrics.jsonl"


class PerformanceMetricsRecorder:
    """Append-only bounded JSONL recorder for anonymized local performance telemetry."""

    def __init__(self, path: Path | None = None, max_bytes: int = 2_000_000) -> None:
        self.path = path or default_metrics_path()
        self.max_bytes = max_bytes
        self._lock = threading.Lock()

    def record(self, metric: PerformanceMetric) -> None:
        line = json.dumps(metric.to_dict(), ensure_ascii=False) + "\n"
        with self._lock:
            try:
                self.path.parent.mkdir(parents=True, exist_ok=True)
                if self.path.exists() and self.path.stat().st_size > self.max_bytes:
                    rotated = self.path.with_suffix(".jsonl.1")
                    os.replace(self.path, rotated)
                with self.path.open("a", encoding="utf-8") as handle:
                    handle.write(line)
            except OSError:
                pass

    def recent(self, limit: int = 25) -> list[dict[str, Any]]:
        if not self.path.is_file():
            return []
        try:
            lines = self.path.read_text(encoding="utf-8").splitlines()
        except OSError:
            return []
        items: list[dict[str, Any]] = []
        for raw in lines[-max(1, limit) :]:
            try:
                parsed = json.loads(raw)
                if isinstance(parsed, dict):
                    items.append(parsed)
            except ValueError:
                continue
        return items
