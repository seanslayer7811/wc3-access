// WC3 Access, in-game side: runs inside Warcraft III.exe (which loads this DLL as WINMM.dll).
//
// Scanner:  Ctrl+Page Up / Ctrl+Page Down  previous / next category (Trees, Gold Mines, Creep Camps)
//           Page Up / Page Down            previous / next result, nearest first
//           Home                           move the camera to the current result
// Results show only what the game shows the local player:
//   trees and gold mines once their ground is explored (not under the black mask),
//   creeps only while a unit of the player can see them.
//
// How: the game's JASS natives are found by name in its native table (records of
// {function, name string} in memory, filled when a map's script starts). On this 64-bit build
// handles and integers are passed in registers, real arguments as pointers to a float, and a
// real result comes back as float bits in eax. Natives are called only on the game window's
// thread (the window is subclassed), never from another thread.
#define NOMINMAX
#include <windows.h>
#include <stdint.h>
#include <string.h>
#include <math.h>
#include <string>
#include <vector>
#include <algorithm>
#include "shared.h"

typedef uint32_t H;     // a JASS handle
typedef uint32_t R;     // a JASS real returned as float bits

static float F(R bits) { float f; memcpy(&f, &bits, 4); return f; }

// ---------------------------------------------------------------- natives
static struct {
    H (*GetLocalPlayer)();
    H (*GetPlayerNeutralAggressive)();
    int (*IsVisibleToPlayer)(const float*, const float*, H);
    int (*IsMaskedToPlayer)(const float*, const float*, H);
    int (*IsUnitVisible)(H, H);
    R (*GetUnitX)(H);
    R (*GetUnitY)(H);
    int (*GetUnitTypeId)(H);
    H (*GetOwningPlayer)(H);
    int (*GetUnitLevel)(H);
    R (*GetWidgetLife)(H);
    H (*CreateGroup)();
    void (*DestroyGroup)(H);
    H (*GetWorldBounds)();
    void (*GroupEnumUnitsInRect)(H, H, H);
    void (*GroupEnumUnitsSelected)(H, H, H);
    H (*FirstOfGroup)(H);
    int (*GroupRemoveUnit)(H, H);
    int (*GetResourceAmount)(H);
    int (*GetDestructableTypeId)(H);
    R (*GetDestructableX)(H);
    R (*GetDestructableY)(H);
    R (*GetCameraTargetPositionX)();
    R (*GetCameraTargetPositionY)();
    void (*SetCameraPosition)(const float*, const float*);
} N;

static const char* kNames[] = {
    "GetLocalPlayer", "GetPlayerNeutralAggressive", "IsVisibleToPlayer", "IsMaskedToPlayer",
    "IsUnitVisible", "GetUnitX", "GetUnitY", "GetUnitTypeId", "GetOwningPlayer", "GetUnitLevel",
    "GetWidgetLife", "CreateGroup", "DestroyGroup", "GetWorldBounds", "GroupEnumUnitsInRect",
    "GroupEnumUnitsSelected", "FirstOfGroup", "GroupRemoveUnit", "GetResourceAmount",
    "GetDestructableTypeId", "GetDestructableX", "GetDestructableY", "GetCameraTargetPositionX",
    "GetCameraTargetPositionY", "SetCameraPosition",
};
static const int kCount = sizeof(kNames) / sizeof(kNames[0]);
static volatile LONG g_resolved;   // 1 once every native above is known
static uintptr_t g_text0, g_text1;

static void FindText() {
    BYTE* base = (BYTE*)GetModuleHandleW(nullptr);
    IMAGE_NT_HEADERS* nt = (IMAGE_NT_HEADERS*)(base + ((IMAGE_DOS_HEADER*)base)->e_lfanew);
    IMAGE_SECTION_HEADER* s = IMAGE_FIRST_SECTION(nt);
    for (int i = 0; i < nt->FileHeader.NumberOfSections; i++, s++) {
        if (memcmp(s->Name, ".text", 5) == 0) {
            g_text0 = (uintptr_t)base + s->VirtualAddress;
            g_text1 = g_text0 + s->Misc.VirtualSize;
        }
    }
}

// True when [p, p+n) is committed, readable memory. Checked before every read through a pointer
// found in memory: the game's protection watches for access faults, so none may happen.
static bool Readable(const void* p, size_t n) {
    MEMORY_BASIC_INFORMATION m;
    if (!VirtualQuery(p, &m, sizeof(m)) || m.State != MEM_COMMIT) return false;
    if (m.Protect & (PAGE_GUARD | PAGE_NOACCESS)) return false;
    if (!(m.Protect & (PAGE_READONLY | PAGE_READWRITE | PAGE_WRITECOPY | PAGE_EXECUTE_READ | PAGE_EXECUTE_READWRITE))) return false;
    return (const BYTE*)p + n <= (const BYTE*)m.BaseAddress + m.RegionSize;
}

// Checks one candidate record {func, strptr, len, cap} ending at p[i]; p[i+1] is readable.
static int MatchRecord(const uint64_t* p, size_t i, void** out) {
    uint64_t cap = p[i];
    uint32_t top = (uint32_t)(cap >> 56), c = (uint32_t)cap;
    if ((top != 0x80 && top != 0) || c < 3 || c >= 0x1000) return -1;
    uint64_t func = p[i - 3], sptr = p[i - 2], len = p[i - 1];
    if (func < g_text0 || func >= g_text1 || len < 6 || len > 40) return -1;
    const char* s = (const char*)sptr;
    if (sptr != (uint64_t)&p[i + 1] && !Readable(s, (size_t)len)) return -1;
    for (int k = 0; k < kCount; k++) {
        if (strlen(kNames[k]) == len && memcmp(kNames[k], s, len) == 0) { out[k] = (void*)func; return k; }
    }
    return -1;
}

static bool ResolveNatives() {
    void* found[kCount] = {};
    int have = 0;
    MEMORY_BASIC_INFORMATION mbi;
    uintptr_t a = 0x10000;
    while (have < kCount && VirtualQuery((void*)a, &mbi, sizeof(mbi))) {
        if (mbi.State == MEM_COMMIT && mbi.Type == MEM_PRIVATE && (mbi.Protect & (PAGE_READWRITE | PAGE_EXECUTE_READWRITE))
            && !(mbi.Protect & PAGE_GUARD) && mbi.RegionSize < 0x40000000) {
            const uint64_t* p = (const uint64_t*)mbi.BaseAddress;
            size_t n = mbi.RegionSize / 8;
            for (size_t i = 3; i + 1 < n && have < kCount; i++) {
                uint64_t cap = p[i];
                if ((cap >> 56) != 0x80 && (cap >> 56) != 0) continue;
                if ((uint32_t)cap < 3 || (uint32_t)cap >= 0x1000) continue;
                if (p[i - 3] < g_text0 || p[i - 3] >= g_text1) continue;
                int k = MatchRecord(p, i, found);
                if (k >= 0 && found[k]) { have = 0; for (void* f : found) if (f) have++; }
            }
        }
        a = (uintptr_t)mbi.BaseAddress + mbi.RegionSize;
    }
    if (have < kCount) {
        static bool logged;
        if (!logged) { logged = true; for (int k = 0; k < kCount; k++) if (!found[k]) Log(L"native not found yet: %S", kNames[k]); }
        return false;
    }
    memcpy(&N, found, sizeof(N));
    return true;
}

// ---------------------------------------------------------------- scanning
struct Result { float x, y; std::wstring text; };
enum { CAT_TREES, CAT_GOLD, CAT_CREEPS, CAT_COUNT };
static const wchar_t* kCatNames[] = { L"Trees", L"Gold Mines", L"Creep Camps" };
static int g_cat = 0, g_index = -1;
static std::vector<Result> g_results;
static ULONGLONG g_scannedAt;
static H g_world;   // GetWorldBounds makes a new rect each call: keep one

static void Origin(H me, float& x, float& y) {
    // From the selected unit; from the camera when nothing is selected.
    H g = N.CreateGroup();
    N.GroupEnumUnitsSelected(g, me, 0);
    H u = N.FirstOfGroup(g);
    N.DestroyGroup(g);
    if (u) { x = F(N.GetUnitX(u)); y = F(N.GetUnitY(u)); return; }
    x = F(N.GetCameraTargetPositionX()); y = F(N.GetCameraTargetPositionY());
}

static std::wstring Where(float ox, float oy, float x, float y) {
    // In terrain tiles (128 game units).
    int dx = (int)lroundf((x - ox) / 128.f), dy = (int)lroundf((y - oy) / 128.f);
    if (!dx && !dy) return L"here";
    std::wstring s;
    if (dy) s += std::to_wstring(abs(dy)) + (dy > 0 ? L" north" : L" south");
    if (dx) s += std::wstring(s.empty() ? L"" : L", ") + std::to_wstring(abs(dx)) + (dx > 0 ? L" east" : L" west");
    return s;
}

static bool IsTreeId(int id) {
    char c0 = (char)(id >> 24), c1 = (char)(id >> 16), c2 = (char)(id >> 8), c3 = (char)id;
    if (c0 < 'A' || c0 > 'Z' || c1 != 'T') return false;
    static const char* kinds[] = { "tr", "tw", "tc", "lt", "lb", "sh", "st", "wt", "ct", "iw", "ic" };
    for (const char* k : kinds) if (c2 == k[0] && c3 == k[1]) return true;
    return false;
}

struct Pt { float x, y; int level; };

// Groups points closer than `link` to each other (single linkage).
static std::vector<std::vector<int>> Cluster(const std::vector<Pt>& pts, float link) {
    std::vector<int> group(pts.size(), -1);
    std::vector<std::vector<int>> out;
    for (size_t i = 0; i < pts.size(); i++) {
        if (group[i] >= 0) continue;
        out.push_back({ (int)i });
        group[i] = (int)out.size() - 1;
        for (size_t q = 0; q < out.back().size(); q++) {
            const Pt& a = pts[out.back()[q]];
            for (size_t j = 0; j < pts.size(); j++) {
                if (group[j] >= 0) continue;
                float dx = pts[j].x - a.x, dy = pts[j].y - a.y;
                if (dx * dx + dy * dy <= link * link) { group[j] = group[i]; out.back().push_back((int)j); }
            }
        }
    }
    return out;
}

static void ScanTrees(H me, float ox, float oy, std::vector<Result>& out) {
    // Destructables have no group enumeration without a script callback, so handles are walked
    // directly: the handle table is dense from 0x100000; a non-destructable handle gives 0.
    std::vector<Pt> trees;
    int misses = 0;
    for (H h = 0x100000; h < 0x100000 + 600000 && misses < 40000; h++) {
        int id = N.GetDestructableTypeId(h);
        if (!id) { misses++; continue; }
        misses = 0;
        if (!IsTreeId(id) || F(N.GetWidgetLife(h)) <= 0.f) continue;
        float x = F(N.GetDestructableX(h)), y = F(N.GetDestructableY(h));
        if (N.IsMaskedToPlayer(&x, &y, me)) continue;   // never explored: the game hides it too
        trees.push_back({ x, y, 0 });
    }
    // Forest patches: trees within 3 tiles of each other. Each result is the patch's tree
    // nearest to you, so Home brings the camera to the edge you would harvest from.
    for (auto& c : Cluster(trees, 384.f)) {
        int best = c[0]; float bd = 1e30f;
        for (int i : c) {
            float dx = trees[i].x - ox, dy = trees[i].y - oy, d = dx * dx + dy * dy;
            if (d < bd) { bd = d; best = i; }
        }
        Result r{ trees[best].x, trees[best].y };
        r.text = std::to_wstring(c.size()) + (c.size() == 1 ? L" tree" : L" trees");
        out.push_back(r);
    }
}

static void ForEachUnit(void (*fn)(H, void*), void* ctx) {
    H g = N.CreateGroup();
    N.GroupEnumUnitsInRect(g, g_world, 0);
    for (int guard = 0; guard < 20000; guard++) {
        H u = N.FirstOfGroup(g);
        if (!u) break;
        N.GroupRemoveUnit(g, u);
        fn(u, ctx);
    }
    N.DestroyGroup(g);
}

struct GoldCtx { H me; std::vector<Result>* out; };
static void GoldUnit(H u, void* p) {
    GoldCtx* c = (GoldCtx*)p;
    int id = N.GetUnitTypeId(u);
    const wchar_t* kind = id == 'ngol' ? L"Gold mine" : id == 'egol' ? L"Entangled gold mine" : id == 'ugol' ? L"Haunted gold mine" : nullptr;
    if (!kind || F(N.GetWidgetLife(u)) <= 0.f) return;
    float x = F(N.GetUnitX(u)), y = F(N.GetUnitY(u));
    if (N.IsMaskedToPlayer(&x, &y, c->me)) return;     // unexplored
    Result r{ x, y };
    r.text = std::wstring(kind) + L", " + std::to_wstring(N.GetResourceAmount(u)) + L" gold";
    c->out->push_back(r);
}

struct CreepCtx { H me, hostile; std::vector<Pt>* pts; };
static void CreepUnit(H u, void* p) {
    CreepCtx* c = (CreepCtx*)p;
    if (N.GetOwningPlayer(u) != c->hostile || F(N.GetWidgetLife(u)) <= 0.405f) return;
    if (!N.IsUnitVisible(u, c->me)) return;            // only while in sight
    c->pts->push_back({ F(N.GetUnitX(u)), F(N.GetUnitY(u)), N.GetUnitLevel(u) });
}

static void ScanCreeps(H me, std::vector<Result>& out) {
    std::vector<Pt> pts;
    CreepCtx c{ me, N.GetPlayerNeutralAggressive(), &pts };
    ForEachUnit(CreepUnit, &c);
    for (auto& camp : Cluster(pts, 700.f)) {
        float x = 0, y = 0; int level = 0;
        for (int i : camp) { x += pts[i].x; y += pts[i].y; level += pts[i].level; }
        Result r{ x / camp.size(), y / camp.size() };
        r.text = L"Creep camp, " + std::to_wstring(camp.size()) + (camp.size() == 1 ? L" creep" : L" creeps")
            + L", level " + std::to_wstring(level);
        out.push_back(r);
    }
}

static void Rescan() {
    H me = N.GetLocalPlayer();
    if (!g_world) g_world = N.GetWorldBounds();
    float ox, oy;
    Origin(me, ox, oy);
    Result keep{};
    bool hadCurrent = g_index >= 0 && g_index < (int)g_results.size();
    if (hadCurrent) keep = g_results[g_index];
    g_results.clear();
    if (g_cat == CAT_TREES) ScanTrees(me, ox, oy, g_results);
    else if (g_cat == CAT_GOLD) { GoldCtx c{ me, &g_results }; ForEachUnit(GoldUnit, &c); }
    else ScanCreeps(me, g_results);
    std::sort(g_results.begin(), g_results.end(), [&](const Result& a, const Result& b) {
        return hypotf(a.x - ox, a.y - oy) < hypotf(b.x - ox, b.y - oy);
    });
    for (auto& r : g_results) r.text += L", " + Where(ox, oy, r.x, r.y);
    // Stay on the same thing if it is still listed.
    g_index = -1;
    if (hadCurrent) {
        float best = 400.f;
        for (size_t i = 0; i < g_results.size(); i++) {
            float d = hypotf(g_results[i].x - keep.x, g_results[i].y - keep.y);
            if (d < best) { best = d; g_index = (int)i; }
        }
    }
    g_scannedAt = GetTickCount64();
}

static void SayCurrent() {
    if (g_results.empty()) { Speak(std::wstring(L"No ") + kCatNames[g_cat], true); return; }
    const Result& r = g_results[g_index];
    Speak(r.text + L", " + std::to_wstring(g_index + 1) + L" of " + std::to_wstring(g_results.size()), true);
}

// One scanner key, on the game thread. Returns false when the scanner is not available.
static bool ScannerKey(WPARAM vk, bool ctrl) {
    if (vk == VK_PRIOR || vk == VK_NEXT) {
        int dir = vk == VK_NEXT ? 1 : -1;
        if (ctrl) {
            g_cat = (g_cat + dir + CAT_COUNT) % CAT_COUNT;
            g_index = -1;
            Rescan();
            Speak(std::wstring(kCatNames[g_cat]) + L", " + std::to_wstring(g_results.size())
                + (g_results.size() == 1 ? L" result" : L" results"), true);
            if (!g_results.empty()) { g_index = 0; }
            return true;
        }
        if (GetTickCount64() - g_scannedAt > 2000 || g_results.empty()) Rescan();
        if (g_results.empty()) { SayCurrent(); return true; }
        if (g_index < 0) g_index = dir > 0 ? 0 : (int)g_results.size() - 1;
        else g_index = std::min(std::max(g_index + dir, 0), (int)g_results.size() - 1);
        SayCurrent();
        return true;
    }
    if (vk == VK_HOME && !ctrl) {
        if (g_index < 0 || g_index >= (int)g_results.size()) { Speak(L"No result selected", true); return true; }
        const Result& r = g_results[g_index];
        N.SetCameraPosition(&r.x, &r.y);
        Speak(L"Camera moved", true);
        return true;
    }
    return false;
}

static int SafeScannerKey(WPARAM vk, bool ctrl) {
    __try { return ScannerKey(vk, ctrl) ? 1 : 0; }
    __except (EXCEPTION_EXECUTE_HANDLER) { Log(L"scanner fault %08lx", GetExceptionCode()); return -1; }
}

// ---------------------------------------------------------------- game window
static HWND g_wnd;
static WNDPROC g_origProc;
static bool g_swallowUp[256];

static bool ScannerActive() {
    SharedState* sh = GetShared();
    return g_resolved && sh && !sh->menu && sh->offline;
}

static LRESULT CALLBACK GameProc(HWND w, UINT msg, WPARAM wp, LPARAM lp) {
    if ((msg == WM_KEYDOWN || msg == WM_SYSKEYDOWN) && (wp == VK_PRIOR || wp == VK_NEXT || wp == VK_HOME)) {
        if (ScannerActive()) {
            int r = SafeScannerKey(wp, (GetKeyState(VK_CONTROL) & 0x8000) != 0);
            if (r < 0) Speak(L"Scanner error", true);
            if (r != 0) { g_swallowUp[wp & 0xFF] = true; return 0; }
        } else if (GetShared() && !GetShared()->menu) {
            SharedState* sh = GetShared();
            Speak(!sh->offline ? L"Scanner works in single player games only"
                : L"Scanner is still starting", true);
        }
    }
    if ((msg == WM_KEYUP || msg == WM_SYSKEYUP) && g_swallowUp[wp & 0xFF]) { g_swallowUp[wp & 0xFF] = false; return 0; }
    return CallWindowProcW(g_origProc, w, msg, wp, lp);
}

static BOOL CALLBACK FindGameWindow(HWND w, LPARAM lp) {
    DWORD pid = 0;
    GetWindowThreadProcessId(w, &pid);
    if (pid != GetCurrentProcessId() || !IsWindowVisible(w) || GetWindow(w, GW_OWNER)) return TRUE;
    RECT r; GetClientRect(w, &r);
    HWND* best = (HWND*)lp;
    RECT b{};
    if (*best) GetClientRect(*best, &b);
    if (!*best || (r.right * r.bottom > b.right * b.bottom)) *best = w;
    return TRUE;
}

// Development switches: a file with this name next to the DLL turns a part off.
static bool Flag(const wchar_t* name) {
    std::wstring p = std::wstring(g_dllDir) + L"\\" + name;
    return GetFileAttributesW(p.c_str()) != INVALID_FILE_ATTRIBUTES;
}

static DWORD WINAPI InGameThread(LPVOID) {
    if (Flag(L"wc3a-idle.flag")) { Log(L"in-game side idle (flag)"); return 0; }
    bool noSubclass = Flag(L"wc3a-nosubclass.flag");
    CoInitializeEx(nullptr, COINIT_APARTMENTTHREADED);
    InitSpeech();
    FindText();
    Log(L"in-game side started; code %p-%p%s", (void*)g_text0, (void*)g_text1, noSubclass ? L" (no subclass)" : L"");
    for (;;) {
        Sleep(2000);
        // Subclass the game window (again, if the game made a new one).
        HWND w = nullptr;
        if (!noSubclass) EnumWindows(FindGameWindow, (LPARAM)&w);
        if (w && (w != g_wnd || (WNDPROC)GetWindowLongPtrW(w, GWLP_WNDPROC) != GameProc)) {
            g_wnd = w;
            g_origProc = (WNDPROC)SetWindowLongPtrW(w, GWLP_WNDPROC, (LONG_PTR)GameProc);
            Log(L"game window %p subclassed", (void*)w);
        }
        // Natives are registered when a map's script starts: look for them only during a match
        // that started from Single Player, at most every 5 seconds.
        SharedState* sh = GetShared();
        static ULONGLONG lastTry;
        if (!g_resolved && sh && !sh->menu && sh->offline && GetTickCount64() - lastTry > 5000) {
            lastTry = GetTickCount64();
            ULONGLONG t = GetTickCount64();
            if (ResolveNatives()) {
                InterlockedExchange(&g_resolved, 1);
                Log(L"natives found in %llu ms", GetTickCount64() - t);
            }
        }
    }
}

void StartInGame(HINSTANCE) {
    CloseHandle(CreateThread(nullptr, 0, InGameThread, nullptr, 0, nullptr));
}
