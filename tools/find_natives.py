"""Dev tool: find where Warcraft III.exe registers JASS natives.

Reads the exe (or a memory dump of its image), finds each native's name string and the
RIP-relative LEA instructions that reference it, and prints the bytes around them, so the
registration pattern (name, signature, function pointer) can be worked out.

usage: python -I find_natives.py <exe> <name> [<name> ...]
"""
import struct
import sys


def sections(data):
    pe = struct.unpack_from('<I', data, 0x3C)[0]
    nsec = struct.unpack_from('<H', data, pe + 6)[0]
    opt = struct.unpack_from('<H', data, pe + 20)[0]
    base = struct.unpack_from('<Q', data, pe + 24 + 24)[0]
    out = []
    for i in range(nsec):
        o = pe + 24 + opt + i * 40
        name = data[o:o + 8].rstrip(b'\0').decode(errors='replace')
        vsize, va, rsize, raw = struct.unpack_from('<IIII', data, o + 8)
        chars = struct.unpack_from('<I', data, o + 36)[0]
        out.append((name, va, vsize, raw, rsize, chars))
    return base, out


def off_to_rva(secs, off):
    for name, va, vs, raw, rs, ch in secs:
        if raw <= off < raw + rs:
            return va + off - raw
    return None


def rva_to_off(secs, rva):
    for name, va, vs, raw, rs, ch in secs:
        if va <= rva < va + rs:
            return raw + rva - va
    return None


def main():
    path, names = sys.argv[1], sys.argv[2:]
    data = open(path, 'rb').read()
    base, secs = sections(data)
    for s in secs:
        print('section %-8s rva=%08x vsize=%08x raw=%08x rsize=%08x chars=%08x' % s)
    code = [s for s in secs if s[5] & 0x20000000]   # executable
    for n in names:
        off = data.find(b'\0' + n.encode() + b'\0')
        if off < 0:
            print(n, 'not found')
            continue
        rva = off_to_rva(secs, off + 1)
        print('\n== %s string rva=%08x' % (n, rva))
        hits = 0
        for name, va, vs, raw, rs, ch in code:
            blob = data[raw:raw + rs]
            i = 0
            while True:
                i = blob.find(b'\x8d', i + 1)
                if i < 0 or hits > 6:
                    break
                if i < 1 or blob[i - 1] not in (0x48, 0x4C):
                    continue
                modrm = blob[i + 1] if i + 1 < len(blob) else 0
                if modrm & 0xC7 != 0x05:        # [rip+disp32]
                    continue
                disp = struct.unpack_from('<i', blob, i + 2)[0]
                insn_rva = va + i - 1
                if insn_rva + 7 + disp != rva:
                    continue
                hits += 1
                lo = max(0, i - 1 - 48)
                print('  lea at rva %08x' % insn_rva)
                print('   before:', blob[lo:i - 1].hex(' '))
                print('   insn  :', blob[i - 1:i + 6].hex(' '))
                print('   after :', blob[i + 6:i + 6 + 48].hex(' '))
        if not hits:
            print('  no RIP-relative LEA found (code may be encrypted on disk)')


main()
