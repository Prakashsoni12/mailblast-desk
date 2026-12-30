"""Cross-platform system RAM detection, memory budgeting, and runtime memory trimming."""

from __future__ import annotations

import ctypes
import gc
import os
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from mailblast.db.connection import Database

MEMORY_MODE_OPTIONS: tuple[tuple[str, str], ...] = (
    ("auto", "Auto (Adapts to device RAM)"),
    ("balanced", "Balanced (Faster caching)"),
    ("low_memory", "Low Memory (Best for 4-8 GB RAM / VMs)"),
)

LOW_RAM_THRESHOLD_MB = 8192  # <= 8 GB total RAM triggers low-memory defaults in 'auto' mode


@dataclass(frozen=True)
class MemoryBudget:
    """Runtime memory and batch-size limits derived from device RAM and user preference."""

    requested_mode: str
    effective_mode: str  # "low_memory" | "balanced"
    system_ram_mb: int | None
    inbox_page_limit: int
    imap_fetch_chunk_size: int
    imap_older_batch_size: int
    webengine_cache_mb: int
    idle_trim_seconds: int


def get_system_total_ram_mb() -> int | None:
    """Return total physical RAM in MiB across Windows, macOS, and Linux, or None if unknown."""
    try:
        if sys.platform == "win32":
            class _MemoryStatusEx(ctypes.Structure):
                _fields_ = [
                    ("dwLength", ctypes.c_ulong),
                    ("dwMemoryLoad", ctypes.c_ulong),
                    ("ullTotalPhys", ctypes.c_ulonglong),
                    ("ullAvailPhys", ctypes.c_ulonglong),
                    ("ullTotalPageFile", ctypes.c_ulonglong),
                    ("ullAvailPageFile", ctypes.c_ulonglong),
                    ("ullTotalVirtual", ctypes.c_ulonglong),
                    ("ullAvailVirtual", ctypes.c_ulonglong),
                    ("sullAvailExtendedVirtual", ctypes.c_ulonglong),
                ]

            stat = _MemoryStatusEx()
            stat.dwLength = ctypes.sizeof(_MemoryStatusEx)
            if ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(stat)):
                return int(stat.ullTotalPhys // (1024 * 1024))
        elif sys.platform == "darwin":
            import subprocess

            out = subprocess.check_output(["sysctl", "-n", "hw.memsize"], text=True, timeout=2)
            return int(int(out.strip()) // (1024 * 1024))
        else:
            meminfo = Path("/proc/meminfo")
            if meminfo.is_file():
                for line in meminfo.read_text(encoding="utf-8", errors="ignore").splitlines():
                    if line.startswith("MemTotal:"):
                        kb = int(line.split()[1])
                        return int(kb // 1024)
            if hasattr(os, "sysconf"):
                pages = os.sysconf("SC_PHYS_PAGES")
                page_size = os.sysconf("SC_PAGE_SIZE")
                if pages > 0 and page_size > 0:
                    return int((pages * page_size) // (1024 * 1024))
    except Exception:
        pass
    return None


def get_process_memory_mb() -> float | None:
    """Return current process resident set size (RSS / working set) in MiB."""
    try:
        if sys.platform == "win32":
            class _ProcessMemoryCounters(ctypes.Structure):
                _fields_ = [
                    ("cb", ctypes.c_ulong),
                    ("PageFaultCount", ctypes.c_ulong),
                    ("PeakWorkingSetSize", ctypes.c_size_t),
                    ("WorkingSetSize", ctypes.c_size_t),
                    ("QuotaPeakPagedPoolUsage", ctypes.c_size_t),
                    ("QuotaPagedPoolUsage", ctypes.c_size_t),
                    ("QuotaPeakNonPagedPoolUsage", ctypes.c_size_t),
                    ("QuotaNonPagedPoolUsage", ctypes.c_size_t),
                    ("PagefileUsage", ctypes.c_size_t),
                    ("PeakPagefileUsage", ctypes.c_size_t),
                ]

            counters = _ProcessMemoryCounters()
            counters.cb = ctypes.sizeof(_ProcessMemoryCounters)
            get_proc = ctypes.windll.kernel32.GetCurrentProcess
            get_proc.restype = ctypes.c_void_p
            get_mem = ctypes.windll.psapi.GetProcessMemoryInfo
            get_mem.argtypes = [ctypes.c_void_p, ctypes.POINTER(_ProcessMemoryCounters), ctypes.c_ulong]
            get_mem.restype = ctypes.c_bool
            handle = get_proc()
            if get_mem(handle, ctypes.byref(counters), counters.cb):
                return round(counters.WorkingSetSize / (1024 * 1024), 1)
        else:
            import resource

            usage = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
            # macOS reports ru_maxrss in bytes; Linux reports KiB
            divisor = (1024 * 1024) if sys.platform == "darwin" else 1024
            return round(usage / divisor, 1)
    except Exception:
        pass
    return None


def compute_memory_budget(
    memory_mode: str = "auto",
    system_ram_mb: int | None = None,
) -> MemoryBudget:
    """Compute a MemoryBudget from the user's mode and detected device RAM."""
    mode = (memory_mode or "auto").strip().lower()
    if mode not in ("auto", "balanced", "low_memory"):
        mode = "auto"

    ram_mb = system_ram_mb if system_ram_mb is not None else get_system_total_ram_mb()

    if mode == "low_memory":
        effective = "low_memory"
    elif mode == "balanced":
        effective = "balanced"
    else:
        effective = (
            "low_memory"
            if (ram_mb is not None and ram_mb <= LOW_RAM_THRESHOLD_MB)
            else "balanced"
        )

    if effective == "low_memory":
        return MemoryBudget(
            requested_mode=mode,
            effective_mode="low_memory",
            system_ram_mb=ram_mb,
            inbox_page_limit=200,
            imap_fetch_chunk_size=20,
            imap_older_batch_size=75,
            webengine_cache_mb=0,
            idle_trim_seconds=60,
        )
    return MemoryBudget(
        requested_mode=mode,
        effective_mode="balanced",
        system_ram_mb=ram_mb,
        inbox_page_limit=500,
        imap_fetch_chunk_size=50,
        imap_older_batch_size=200,
        webengine_cache_mb=16,
        idle_trim_seconds=300,
    )


def configure_webengine_profile(budget: MemoryBudget) -> bool:
    """Configure QtWebEngine's default profile to cap HTTP/cookie memory usage."""
    try:
        from PySide6.QtWebEngineCore import QWebEngineProfile

        profile = QWebEngineProfile.defaultProfile()
        if profile is None:
            return False
        if budget.webengine_cache_mb <= 0:
            profile.setHttpCacheType(QWebEngineProfile.HttpCacheType.NoCache)
            profile.setHttpCacheMaximumSize(0)
            profile.clearHttpCache()
        else:
            profile.setHttpCacheType(QWebEngineProfile.HttpCacheType.MemoryHttpCache)
            profile.setHttpCacheMaximumSize(budget.webengine_cache_mb * 1024 * 1024)
        profile.setPersistentCookiesPolicy(
            QWebEngineProfile.PersistentCookiesPolicy.NoPersistentCookies
        )
        return True
    except Exception:
        return False


def _trim_windows_working_set() -> bool:
    if sys.platform != "win32":
        return False
    try:
        get_proc = ctypes.windll.kernel32.GetCurrentProcess
        get_proc.restype = ctypes.c_void_p
        set_ws = ctypes.windll.kernel32.SetProcessWorkingSetSize
        set_ws.argtypes = [ctypes.c_void_p, ctypes.c_size_t, ctypes.c_size_t]
        set_ws.restype = ctypes.c_bool
        handle = get_proc()
        return bool(set_ws(handle, ctypes.c_size_t(-1), ctypes.c_size_t(-1)))
    except Exception:
        return False


def trim_process_memory(
    db: Database | None = None,
    release_spellcheck: bool = False,
    clear_webengine_cache: bool = True,
    trim_os_working_set: bool = True,
) -> dict[str, object]:
    """Reclaim Python, SQLite, WebEngine, and OS working-set memory; returns before/after stats."""
    before_mb = get_process_memory_mb()

    if clear_webengine_cache:
        try:
            from PySide6.QtWebEngineCore import QWebEngineProfile

            profile = QWebEngineProfile.defaultProfile()
            if profile is not None:
                profile.clearHttpCache()
        except Exception:
            pass

    spellcheck_released = False
    if release_spellcheck:
        try:
            from mailblast.core.spellcheck import release_spellcheck_service

            spellcheck_released = release_spellcheck_service()
        except Exception:
            pass

    if db is not None:
        try:
            db.shrink_memory()
        except Exception:
            pass

    collected = gc.collect()

    os_trimmed = False
    if trim_os_working_set:
        os_trimmed = _trim_windows_working_set()

    after_mb = get_process_memory_mb()
    freed_mb = (
        round(max(0.0, before_mb - after_mb), 1)
        if (before_mb is not None and after_mb is not None)
        else None
    )
    return {
        "before_mb": before_mb,
        "after_mb": after_mb,
        "freed_mb": freed_mb,
        "gc_collected": collected,
        "spellcheck_released": spellcheck_released,
        "os_trimmed": os_trimmed,
    }
