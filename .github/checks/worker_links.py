"""Optional Windows worker observation. Only the current job; no command lines or logs."""
import ctypes as c
import json
import os
from pathlib import Path
import sys
import time


def summary(intervals):
    end = ticks = count = longest = 0
    for start, stop in sorted(intervals):
        if not 0 < start < stop:
            continue
        count += 1
        longest = max(longest, stop - start)
        ticks += max(0, stop - max(end, start))
        end = max(end, stop)
    if count:
        return dict(count=count, wallMs=(ticks+9999)//10000, longestMs=(longest+9999)//10000)


class Job:
    def __init__(self):
        self.k = c.WinDLL('kernel32')
        self.k.OpenProcess.restype = c.c_void_p
        self.basic = c.WinDLL('ntdll').NtQueryInformationProcess

    def pids(self):
        # NULL selects the caller's immediate Job Object, not a system snapshot.
        class List(c.Structure):
            _fields_ = [('assigned', c.c_uint32), ('size', c.c_uint32), ('ids', c.c_size_t * 2048)]
        rows = List()
        if not self.k.QueryInformationJobObject(None, 3, c.byref(rows), c.sizeof(rows), None):
            raise OSError
        if rows.size != rows.assigned or rows.size > len(rows.ids):
            raise OSError
        return set(rows.ids[:rows.size])

    def times(self, handle):
        exited = self.k.WaitForSingleObject(handle, 0) == 0
        values = [c.c_uint64() for _ in range(4)]
        if not self.k.GetProcessTimes(handle, *(c.byref(v) for v in values)):
            raise OSError
        return values[0].value, values[1].value if exited else 0

    def open(self, pid):
        handle = c.c_void_p(self.k.OpenProcess(0x101000, False, pid))  # synchronize + limited query
        if not handle.value:
            raise OSError
        return handle

    def close(self, handle):
        self.k.CloseHandle(handle)

    def image(self, handle):
        buf = c.create_unicode_buffer(1024)
        size = c.c_uint32(len(buf))
        if not self.k.QueryFullProcessImageNameW(handle, 0, buf, c.byref(size)):
            raise OSError
        return os.path.basename(buf.value).lower()

    def parent(self, handle):
        # PROCESS_BASIC_INFORMATION: final pointer-sized field is InheritedFromUniqueProcessId.
        info = (c.c_size_t * 6)()
        if self.basic(handle, 0, c.byref(info), c.sizeof(info), None) != 0:
            raise OSError
        return info[5]


def linker(job, pid, members):
    child = job.open(pid)
    keep = False
    try:
        if job.image(child) not in ('link.exe', 'rust-lld.exe'):
            return None
        parent = job.parent(child)
        if parent not in members:
            return None
        rustc = job.open(parent)
        try:
            if (job.image(rustc) == 'rustc.exe' and job.times(rustc)[0] <= job.times(child)[0]
                    and {pid, parent} <= job.pids()):
                keep = True
                return child
        finally:
            job.close(rustc)
    finally:
        if not keep:
            job.close(child)


def observe(job, done):
    prior, pending, intervals = set(), [], []
    while True:
        finished = done.exists()
        members = job.pids()
        for pid in members - prior:
            try:
                handle = linker(job, pid, members)
                if handle:
                    pending.append(handle)
            except OSError:  # short-lived or inaccessible process
                continue
        prior = members
        for handle in pending[:]:
            start, stop = job.times(handle)
            if stop or finished:
                job.close(handle)
                pending.remove(handle)
                if stop:
                    intervals.append((start, stop))
        if finished:
            return summary(intervals)
        time.sleep(.5)


if __name__ == '__main__':
    try:
        print(json.dumps(observe(Job(), Path(sys.argv[1]))))
    except Exception:
        pass  # optional evidence; never include paths or exception text
