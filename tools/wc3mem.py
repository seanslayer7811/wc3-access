"""Dev tool: read-only access to a running Warcraft III (no writes, nothing injected).

usage: python -I wc3mem.py bytes <rva|0xaddr> [n]       hex bytes at an RVA (or absolute 0x7ff... address)
       python -I wc3mem.py qwords <addr> [n]            qwords at an absolute address
       python -I wc3mem.py follow <rva>                 rel32 target of the e8/e9 call/jmp at rva
"""
import ctypes
import ctypes.wintypes as w
import struct
import subprocess
import sys

k = ctypes.WinDLL('kernel32', use_last_error=True)
k.OpenProcess.restype = w.HANDLE


def game():
    out = subprocess.run(['powershell', '-NoProfile', '-Command',
                          "$p=Get-Process 'Warcraft III'; \"$($p.Id) $($p.MainModule.BaseAddress.ToInt64())\""],
                         capture_output=True, text=True).stdout.split()
    return int(out[0]), int(out[1])


PID, BASE = game()
H = k.OpenProcess(0x0410, False, PID)   # PROCESS_VM_READ | PROCESS_QUERY_INFORMATION


def read(addr, n):
    buf = ctypes.create_string_buffer(n)
    got = ctypes.c_size_t()
    k.ReadProcessMemory(H, ctypes.c_void_p(addr), buf, n, ctypes.byref(got))
    return buf.raw[:got.value]


def q(addr):
    d = read(addr, 8)
    return struct.unpack('<Q', d)[0] if len(d) == 8 else None


def d32(addr):
    d = read(addr, 4)
    return struct.unpack('<I', d)[0] if len(d) == 4 else None


def addr_of(s):
    v = int(s, 16)
    return v if v > 0x100000000 else BASE + v


if __name__ == '__main__':
    cmd = sys.argv[1]
    if cmd == 'bytes':
        a = addr_of(sys.argv[2]); n = int(sys.argv[3]) if len(sys.argv) > 3 else 64
        print('%x (rva %x): %s' % (a, a - BASE, read(a, n).hex(' ')))
    elif cmd == 'qwords':
        a = addr_of(sys.argv[2]); n = int(sys.argv[3]) if len(sys.argv) > 3 else 8
        print(' '.join('%x' % (q(a + 8 * i) or 0) for i in range(n)))
    elif cmd == 'follow':
        a = addr_of(sys.argv[2])
        rel = struct.unpack('<i', read(a + 1, 4))[0]
        print('target rva %x' % (a + 5 + rel - BASE))
