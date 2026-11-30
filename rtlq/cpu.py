"""CPU budget control.

The tool is required to use at most N CPUs (default 4).  We enforce this in two ways:
  1. environment variables for thread pools (OpenMP/BLAS/Rayon/...) that child
     processes and native libraries honour;
  2. a hard process-affinity mask (Windows: SetProcessAffinityMask, Linux:
     sched_setaffinity).  Child processes (Yosys, iverilog, workers) inherit it.
"""

from __future__ import annotations

import os
import sys

DEFAULT_CPUS = 4

_THREAD_VARS = (
    "OMP_NUM_THREADS",
    "OPENBLAS_NUM_THREADS",
    "MKL_NUM_THREADS",
    "NUMEXPR_NUM_THREADS",
    "VECLIB_MAXIMUM_THREADS",
    "RAYON_NUM_THREADS",
)

_applied = None


def cpu_budget() -> int:
    try:
        return max(1, int(os.environ.get("RTLQ_CPUS", DEFAULT_CPUS)))
    except ValueError:
        return DEFAULT_CPUS


def limit_cpus(n: int | None = None) -> int:
    """Restrict this process (and its children) to ``n`` logical CPUs. Idempotent."""
    global _applied
    if n is None:
        n = cpu_budget()
    n = max(1, int(n))
    if _applied == n:
        return n
    os.environ["RTLQ_CPUS"] = str(n)
    for var in _THREAD_VARS:
        os.environ[var] = str(n)
    total = os.cpu_count() or n
    if n < total:
        try:
            if sys.platform == "win32":
                import ctypes

                mask = (1 << n) - 1
                k32 = ctypes.windll.kernel32
                k32.GetCurrentProcess.restype = ctypes.c_void_p
                k32.SetProcessAffinityMask.argtypes = [ctypes.c_void_p, ctypes.c_size_t]
                k32.SetProcessAffinityMask(k32.GetCurrentProcess(), mask)
            elif hasattr(os, "sched_setaffinity"):
                avail = sorted(os.sched_getaffinity(0))
                os.sched_setaffinity(0, set(avail[:n]))
        except Exception:  # pragma: no cover - best effort only
            pass
    _applied = n
    return n
