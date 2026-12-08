// Dev tool: read-only memory probe for a running Warcraft III (ReadProcessMemory only).
//   probe find32 <hexvalue> [max]      private-heap addresses holding this dword (8-aligned when 'a' suffix)
//   probe findq <hexvalue> [max]       ... this qword
//   probe dump <hexaddr> [bytes]       hex + float view
//   probe base                         module base
#include <windows.h>
#include <tlhelp32.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <vector>

static HANDLE g_h;
static unsigned long long g_base;

static bool Open() {
    HANDLE snap = CreateToolhelp32Snapshot(TH32CS_SNAPPROCESS, 0);
    PROCESSENTRY32W pe{ sizeof(pe) };
    DWORD pid = 0;
    for (BOOL ok = Process32FirstW(snap, &pe); ok; ok = Process32NextW(snap, &pe))
        if (_wcsicmp(pe.szExeFile, L"Warcraft III.exe") == 0) pid = pe.th32ProcessID;
    CloseHandle(snap);
    if (!pid) return false;
    g_h = OpenProcess(PROCESS_VM_READ | PROCESS_QUERY_INFORMATION, FALSE, pid);
    HANDLE ms = CreateToolhelp32Snapshot(TH32CS_SNAPMODULE, pid);
    MODULEENTRY32W me{ sizeof(me) };
    if (Module32FirstW(ms, &me)) g_base = (unsigned long long)me.modBaseAddr;
    CloseHandle(ms);
    return g_h != nullptr;
}

template <class F> static void ForEachRegion(F f) {
    MEMORY_BASIC_INFORMATION m;
    unsigned long long a = 0x10000;
    std::vector<unsigned char> buf;
    while (VirtualQueryEx(g_h, (void*)a, &m, sizeof(m))) {
        if (m.State == MEM_COMMIT && m.Type == MEM_PRIVATE && (m.Protect & (PAGE_READWRITE | PAGE_EXECUTE_READWRITE)) &&
            !(m.Protect & PAGE_GUARD) && m.RegionSize < 0x80000000ull) {
            buf.resize(m.RegionSize);
            SIZE_T got = 0;
            if (ReadProcessMemory(g_h, m.BaseAddress, buf.data(), m.RegionSize, &got) && got)
                if (!f((unsigned long long)m.BaseAddress, buf.data(), got)) return;
        }
        a = (unsigned long long)m.BaseAddress + m.RegionSize;
    }
}

static void Dump(unsigned long long a, size_t n) {
    std::vector<unsigned char> b(n);
    SIZE_T got = 0;
    ReadProcessMemory(g_h, (void*)a, b.data(), n, &got);
    for (size_t i = 0; i < got; i += 16) {
        printf("+%03zx:", i);
        for (size_t j = 0; j < 16 && i + j < got; j += 4) {
            unsigned v; float f; memcpy(&v, &b[i + j], 4); memcpy(&f, &v, 4);
            if (fabsf(f) > 0.01f && fabsf(f) < 100000.f && f == f) printf(" %08x(%.1f)", v, f); else printf(" %08x", v);
        }
        printf("\n");
    }
}

int main(int argc, char** argv) {
    if (argc < 2 || !Open()) { printf("game not running or bad args\n"); return 1; }
    if (!strcmp(argv[1], "base")) { printf("%llx\n", g_base); return 0; }
    if (!strcmp(argv[1], "dump")) { Dump(strtoull(argv[2], 0, 16), argc > 3 ? atoi(argv[3]) : 128); return 0; }
    if (!strcmp(argv[1], "objs32")) {
        // For each dword hit, the closest qword before it (within 0x400) that points into .rdata
        // (a vtable): prints "vtable_rva offset count".
        unsigned v = (unsigned)strtoull(argv[2], 0, 16);
        unsigned long long r0 = g_base + 0x22eb000, r1 = g_base + 0x2f26000;
        struct K { unsigned long long vt; size_t off; int n; unsigned long long first; };
        std::vector<K> ks;
        int total = 0;
        ForEachRegion([&](unsigned long long base, unsigned char* p, size_t len) {
            for (size_t i = 0; i + 4 <= len; i += 4) {
                if (*(unsigned*)(p + i) != v) continue;
                total++;
                for (size_t back = 8; back <= 0x400 && back <= i; back += 8) {
                    size_t j = (i & ~7ull) - back + (i & 7 ? 8 : 0);
                    if (j >= len) break;
                    unsigned long long q = *(unsigned long long*)(p + j);
                    if (q >= r0 && q < r1) {
                        size_t off = i - j;
                        bool found = false;
                        for (auto& k : ks) if (k.vt == q && k.off == off) { k.n++; found = true; break; }
                        if (!found) ks.push_back({ q, off, 1, base + j });
                        break;
                    }
                }
            }
            return true;
        });
        printf("%d hits\n", total);
        for (auto& k : ks) if (k.n >= 2) printf("vtable rva %llx  id at +%zx  x%d  e.g. object %llx\n", k.vt - g_base, k.off, k.n, k.first);
        return 0;
    }
    if (!strcmp(argv[1], "units")) {
        // Objects whose first qword is the given vtable RVA: type id at +0x50, x/y at +0x888/+0x88c,
        // plus the dwords at the offsets given after it (hex), to study owner / life / flags.
        unsigned long long vt = g_base + strtoull(argv[2], 0, 16);
        std::vector<size_t> extra;
        for (int i = 3; i < argc; i++) extra.push_back(strtoull(argv[i], 0, 16));
        int n = 0;
        ForEachRegion([&](unsigned long long base, unsigned char* p, size_t len) {
            for (size_t i = 0; i + 0x950 <= len; i += 8) {
                if (*(unsigned long long*)(p + i) != vt) continue;
                unsigned id = *(unsigned*)(p + i + 0x50);
                float x = *(float*)(p + i + 0x888), y = *(float*)(p + i + 0x88c);
                auto alnum = [](char c) { return (c >= '0' && c <= '9') || (c >= 'a' && c <= 'z') || (c >= 'A' && c <= 'Z'); };
                if (!alnum((char)(id >> 24)) || !alnum((char)(id >> 16)) || !alnum((char)(id >> 8)) || !alnum((char)id)) continue;
                if (!(fabsf(x) < 20000.f && fabsf(y) < 20000.f) || (x == 0.f && y == 0.f)) continue;
                printf("%llx %c%c%c%c %7.0f %7.0f", base + i, (char)(id >> 24), (char)(id >> 16), (char)(id >> 8), (char)id, x, y);
                for (size_t o : extra) printf("  +%zx=%08x", o, *(unsigned*)(p + i + o));
                printf("\n");
                n++;
            }
            return true;
        });
        printf("(%d objects)\n", n);
        return 0;
    }
    if (!strcmp(argv[1], "fogsearch")) {
        // Byte grids: a run of 8..80 equal non-zero bytes, zero before and after, with a run of the
        // same value and similar length one row (stride) below and above. Prints address, stride,
        // value, run length, for strides 64..2048.
        int n = 0;
        ForEachRegion([&](unsigned long long base, unsigned char* p, size_t len) {
            for (size_t i = 1; i + 80 < len; i++) {
                unsigned char v = p[i];
                if (!v || p[i - 1] == v) continue;
                size_t L = 1;
                while (i + L < len && p[i + L] == v && L < 81) L++;
                if (L < 8 || L > 80 || p[i - 1] != 0 || p[i + L] != 0) { i += L - 1; continue; }
                for (size_t s = 64; s <= 2048; s *= 2) {
                    if (i < s * 3 || i + s * 3 + L >= len) continue;
                    int rows = 0;
                    for (int r = -3; r <= 3; r++) {
                        if (!r) continue;
                        const unsigned char* q = p + i + (long long)r * (long long)s;
                        int same = 0;
                        for (size_t k = 0; k < L; k++) same += q[k] == v;
                        if (same * 10 >= (int)L * 6) rows++;
                    }
                    if (rows >= 4) { printf("%llx stride %zu value %02x run %zu rows %d\n", base + i, s, v, L, rows); if (++n > 40) return false; }
                }
                i += L - 1;
            }
            return true;
        });
        printf("(%d)\n", n);
        return 0;
    }
    bool q = !strcmp(argv[1], "findq");
    unsigned long long v = strtoull(argv[2], 0, 16);
    int max = argc > 3 ? atoi(argv[3]) : 40, n = 0;
    size_t step = q ? 8 : 4;
    ForEachRegion([&](unsigned long long base, unsigned char* p, size_t len) {
        for (size_t i = 0; i + step <= len; i += step) {
            bool hit = q ? *(unsigned long long*)(p + i) == v : *(unsigned*)(p + i) == (unsigned)v;
            if (hit) { printf("%llx\n", base + i); if (++n >= max) return false; }
        }
        return true;
    });
    printf("(%d hits)\n", n);
    return 0;
}
