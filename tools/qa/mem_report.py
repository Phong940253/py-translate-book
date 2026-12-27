"""Where the commit charge went: process private bytes vs. everything else.

Windows' "commit" is every page allocated with ``MEM_COMMIT`` system-wide, so it
is *not* the sum of what Task Manager shows per app. When a machine looks full
while nothing is open, this prints the two halves and their difference:

* process private bytes (the part any process-level tool can see),
* kernel pools and the remaining "unattributed" commit (driver/GPU aperture,
  session space, kernel stacks, page tables).

Why it exists: an idle webui held 9.7 GB of commit and the system reported
61 GB used with only 21 GB accounted for by processes (see
``docs/tts-memory.md``). The TTS half of that was a real process charge per
pre-render worker; the rest is only visible here.

Usage::

    python tools/qa/mem_report.py            # report, top 10 processes
    python tools/qa/mem_report.py --top 20
    python tools/qa/mem_report.py --pid 25484   # what one process committed

``--pid`` answers the follow-up question: a process can hold gigabytes of commit
while its working set is small. The region walk below separates *private*
(allocated in-process), *mapped* (a file or shared memory) and *image* commit and
buckets the sizes, which is what tells an arena/pool apart from a leak of small
allocations.
"""

from __future__ import annotations

import argparse
import ctypes
from ctypes import wintypes

MB = 1024 * 1024
PROCESS_QUERY_INFORMATION = 0x0400
PROCESS_VM_READ = 0x0010
TH32CS_SNAPPROCESS = 0x00000002
MEM_COMMIT = 0x1000
MEM_IMAGE, MEM_MAPPED, MEM_PRIVATE = 0x1000000, 0x40000, 0x20000
PROTECTIONS = {0x01: "noaccess", 0x02: "r", 0x04: "rw", 0x08: "wc", 0x10: "x",
               0x20: "rx", 0x40: "rwx", 0x80: "wcx", 0x100: "guard"}
INVALID_HANDLE_VALUE = ctypes.c_void_p(-1).value


class PERFORMANCE_INFORMATION(ctypes.Structure):
    _fields_ = [
        ("cb", wintypes.DWORD),
        ("CommitTotal", ctypes.c_size_t),
        ("CommitLimit", ctypes.c_size_t),
        ("CommitPeak", ctypes.c_size_t),
        ("PhysicalTotal", ctypes.c_size_t),
        ("PhysicalAvailable", ctypes.c_size_t),
        ("SystemCache", ctypes.c_size_t),
        ("KernelTotal", ctypes.c_size_t),
        ("KernelPaged", ctypes.c_size_t),
        ("KernelNonpaged", ctypes.c_size_t),
        ("PageSize", ctypes.c_size_t),
        ("HandleCount", wintypes.DWORD),
        ("ProcessCount", wintypes.DWORD),
        ("ThreadCount", wintypes.DWORD),
    ]


class PROCESS_MEMORY_COUNTERS(ctypes.Structure):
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


class PROCESSENTRY32(ctypes.Structure):
    _fields_ = [
        ("dwSize", wintypes.DWORD),
        ("cntUsage", wintypes.DWORD),
        ("th32ProcessID", wintypes.DWORD),
        ("th32DefaultHeapID", ctypes.c_void_p),
        ("th32ModuleID", wintypes.DWORD),
        ("cntThreads", wintypes.DWORD),
        ("th32ParentProcessID", wintypes.DWORD),
        ("pcPriClassBase", wintypes.LONG),
        ("dwFlags", wintypes.DWORD),
        # WCHAR, not char: GetProcessMemoryInfo-style probes fail with a
        # 304-byte struct (the API wants 568 and returns ERROR_BAD_LENGTH).
        ("szExeFile", wintypes.WCHAR * 260),
    ]


def _dlls():
    kernel32 = ctypes.WinDLL("kernel32.dll")
    psapi = ctypes.WinDLL("psapi.dll")
    kernel32.GetCurrentProcess.restype = ctypes.c_void_p
    kernel32.OpenProcess.restype = ctypes.c_void_p
    kernel32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
    kernel32.CloseHandle.argtypes = [ctypes.c_void_p]
    kernel32.CreateToolhelp32Snapshot.restype = ctypes.c_void_p
    kernel32.CreateToolhelp32Snapshot.argtypes = [wintypes.DWORD, wintypes.DWORD]
    kernel32.Process32FirstW.argtypes = [ctypes.c_void_p, ctypes.POINTER(PROCESSENTRY32)]
    kernel32.Process32NextW.argtypes = [ctypes.c_void_p, ctypes.POINTER(PROCESSENTRY32)]
    psapi.GetPerformanceInfo.argtypes = [ctypes.POINTER(PERFORMANCE_INFORMATION),
                                        wintypes.DWORD]
    psapi.GetProcessMemoryInfo.argtypes = [ctypes.c_void_p,
                                          ctypes.POINTER(PROCESS_MEMORY_COUNTERS),
                                          wintypes.DWORD]
    return kernel32, psapi


def _performance(psapi) -> PERFORMANCE_INFORMATION:
    info = PERFORMANCE_INFORMATION()
    info.cb = ctypes.sizeof(info)
    if not psapi.GetPerformanceInfo(ctypes.byref(info), info.cb):
        raise OSError("GetPerformanceInfo failed")
    return info


def _processes(kernel32, psapi) -> list[tuple[int, str, float, float]]:
    """(pid, name, private bytes, working set bytes) for every process we may open.

    Protected processes (System, AV, some services) do not accept
    PROCESS_VM_READ, so they are missing from the list and from the sum; the
    "unattributed" line therefore over-reports by however much they hold.
    """
    rows = []
    size = ctypes.sizeof(PROCESSENTRY32)
    snapshot = kernel32.CreateToolhelp32Snapshot(TH32CS_SNAPPROCESS, 0)
    if not snapshot or snapshot == INVALID_HANDLE_VALUE:
        raise OSError("CreateToolhelp32Snapshot failed")
    try:
        entry = PROCESSENTRY32()
        entry.dwSize = size
        more = kernel32.Process32FirstW(snapshot, ctypes.byref(entry))
        while more:
            handle = kernel32.OpenProcess(
                PROCESS_QUERY_INFORMATION | PROCESS_VM_READ, False, entry.th32ProcessID)
            if handle:
                counters = PROCESS_MEMORY_COUNTERS()
                counters.cb = ctypes.sizeof(counters)
                if psapi.GetProcessMemoryInfo(handle, ctypes.byref(counters), counters.cb):
                    rows.append((entry.th32ProcessID,
                                 str(entry.szExeFile),
                                 counters.PagefileUsage,
                                 counters.WorkingSetSize))
                kernel32.CloseHandle(handle)
            entry.dwSize = size
            more = kernel32.Process32NextW(snapshot, ctypes.byref(entry))
    finally:
        kernel32.CloseHandle(snapshot)
    return rows


class MEMORY_BASIC_INFORMATION(ctypes.Structure):
    _fields_ = [
        ("BaseAddress", wintypes.LPVOID),
        ("AllocationBase", wintypes.LPVOID),
        ("AllocationProtect", wintypes.DWORD),
        ("RegionSize", ctypes.c_size_t),
        ("State", wintypes.DWORD),
        ("Protect", wintypes.DWORD),
        ("Type", wintypes.DWORD),
    ]


def process_regions(pid: int) -> list[tuple[int, str, str, int]]:
    """(size, kind, protection, allocation base) for every committed region.

    ``kind`` is ``private``/``mapped``/``image``: private means the heap or a
    VirtualAlloc of the process itself, mapped is file/shared memory, image is
    the executable's own code and data.
    """
    kernel32 = ctypes.WinDLL("kernel32.dll", use_last_error=True)
    kernel32.OpenProcess.restype = ctypes.c_void_p
    kernel32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
    kernel32.CloseHandle.argtypes = [ctypes.c_void_p]
    kernel32.VirtualQueryEx.argtypes = [ctypes.c_void_p, ctypes.c_void_p,
                                        ctypes.POINTER(MEMORY_BASIC_INFORMATION),
                                        ctypes.c_size_t]
    handle = kernel32.OpenProcess(PROCESS_QUERY_INFORMATION, False, pid)
    if not handle:
        raise OSError(ctypes.get_last_error(), f"OpenProcess({pid}) failed")
    kinds = {MEM_IMAGE: "image", MEM_MAPPED: "mapped", MEM_PRIVATE: "private"}
    info = MEMORY_BASIC_INFORMATION()
    address = 0
    rows = []
    try:
        while kernel32.VirtualQueryEx(handle, ctypes.c_void_p(address),
                                     ctypes.byref(info), ctypes.sizeof(info)):
            if info.State == MEM_COMMIT:
                rows.append((info.RegionSize,
                             kinds.get(info.Type, "?"),
                             PROTECTIONS.get(info.Protect & 0xFF, hex(info.Protect)),
                             int(info.AllocationBase or 0)))
            address += info.RegionSize
            if address >= 0x7FFF_FFFF_0000:
                break
    finally:
        kernel32.CloseHandle(handle)
    return rows


def region_buckets(sizes: list[int]) -> dict[str, int]:
    """Committed bytes per region-size class; a pool looks nothing like a leak."""
    limits = [("under 64 kB", 64 * 1024), ("64 kB - 1 MB", MB),
              ("1 - 16 MB", 16 * MB), ("16 - 256 MB", 256 * MB),
              ("over 256 MB", 1 << 62)]
    out = {name: 0 for name, _ in limits}
    for size in sizes:
        for name, limit in limits:
            if size < limit:
                out[name] += size
                break
    return out


def region_report(pid: int, name: str, committed: int, working: int,
                  rows: list[tuple[int, str, str, int]]) -> str:
    """The per-process section of ``--pid``; pure formatting over ``rows``."""
    if not rows:
        return f"  pid {pid} {name}: no readable regions (protected process?)"
    total = sum(row[0] for row in rows)
    ratio = (100.0 * working / committed) if committed else 0.0
    lines = [f"  pid {pid} {name}: commit {committed / MB:,.0f} MB, "
             f"resident {working / MB:,.0f} MB ({ratio:.0f} % touched)"]
    for kind in ("private", "mapped", "image"):
        part = [row[0] for row in rows if row[1] == kind]
        if part:
            lines.append(f"    {kind:<8} {sum(part) / MB:9,.0f} MB over "
                         f"{len(part):,} regions")
    bases = {}
    for size, kind, _protect, base in rows:
        if kind == "private":
            bases[base] = bases.get(base, 0) + size
    if bases:
        biggest = max(bases.values())
        lines.append(f"    private allocations: {len(bases):,} distinct "
                     f"(largest one {biggest / MB:,.0f} MB)")
    for label, size in region_buckets([row[0] for row in rows]).items():
        if size:
            lines.append(f"    {label:<14} {size / MB:9,.0f} MB")
    untouched = committed - working
    if untouched > 256 * MB:
        lines.append(f"    untouched: {untouched / MB:,.0f} MB of this commit is "
                     "not resident; Windows counts it against the commit limit "
                     "(RAM + pagefile) even though it holds no data yet")
    if total > committed * 3 // 2:
        lines.append("    note: the region walk sees more than the process "
                     "counters; write the two numbers down before comparing")
    return "\n".join(lines)


def report(top: int = 10, pids: tuple[int, ...] = ()) -> str:
    """The text the tool prints; separators so it is testable."""
    kernel32, psapi = _dlls()
    info = _performance(psapi)
    page = info.PageSize or 4096
    commit_used = info.CommitTotal * page
    commit_limit = info.CommitLimit * page
    rows = _processes(kernel32, psapi)
    private_sum = sum(row[2] for row in rows)
    gap = commit_used - private_sum
    percent = 100.0 * commit_used / commit_limit if commit_limit else 0.0

    lines = [
        f"commit        {commit_used / MB:9,.0f} / {commit_limit / MB:,.0f} MB ({percent:4.0f} %)",
        f"commit peak   {info.CommitPeak * page / MB:9,.0f} MB",
        f"RAM           {info.PhysicalAvailable * page / MB:9,.0f} free / "
        f"{info.PhysicalTotal * page / MB:,.0f} MB",
        f"kernel        {info.KernelTotal * page / MB:9,.0f} MB "
        f"(nonpaged {info.KernelNonpaged * page / MB:,.0f} + paged {info.KernelPaged * page / MB:,.0f})",
        f"file cache    {info.SystemCache * page / MB:9,.0f} MB",
        "",
        f"processes     {len(rows):9}     private {private_sum / MB:,.0f} MB "
        f"(working set {sum(r[3] for r in rows) / MB:,.0f} MB)",
        f"unattributed  {gap / MB:9,.0f} MB   <- not in any process: kernel pools, driver/GPU",
        "                                 aperture, session space, page tables",
        "",
    ]
    for pid, name, private, working in sorted(rows, key=lambda r: -r[2])[:top]:
        lines.append(f"  {private / MB:8,.0f} MB  {name[:28]:<28} pid {pid:<6} "
                     f"rss {working / MB:,.0f} MB")
    by_pid = {row[0]: row for row in rows}
    for pid in pids:
        row = by_pid.get(pid)
        try:
            regions = process_regions(pid)
        except OSError as err:
            lines.append(f"  pid {pid}: cannot open ({err})")
            continue
        lines.append("")
        lines.append(region_report(pid, row[1] if row else "?",
                                   row[2] if row else 0, row[3] if row else 0, regions))
    return "\n".join(lines)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--top", type=int, default=10, help="how many processes to list")
    parser.add_argument("--pid", type=int, action="append", default=[],
                        help="break one process's commit into regions (repeatable)")
    args = parser.parse_args()
    print(report(args.top, tuple(args.pid)))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
