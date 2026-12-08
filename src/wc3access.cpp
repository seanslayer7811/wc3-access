// WC3 Access for Warcraft III (Battle.net version).
// Built as winmm.dll and placed next to BlizzardBrowser.exe (the Chromium/CEF host that draws
// Warcraft III's menus). Every winmm export is forwarded to the system DLL. In the host process
// only (no --type= switch), it:
//  1. appends --remote-debugging-port=<9300+uid> to the command line before CEF reads it, so the
//     menu page can be reached over the DevTools protocol on 127.0.0.1;
//  2. starts a thread that connects to that port, injects wc3access.js (the menu reader) into
//     the page, and speaks every line the script sends through Tolk (NVDA, JAWS, ... or SAPI).
// The same DLL is also placed next to Warcraft III.exe, which loads WINMM.dll by name; there it
// runs the in-game scanner (ingame.cpp). The two processes share a little state (SharedState).
#include <windows.h>
#include <winternl.h>
#include <winhttp.h>
#include <share.h>
#include <stdint.h>
#include <stdio.h>
#include <wchar.h>
#include <string>
#include <mutex>
#include <atomic>
#include "winmm_exports.h"
#include "shared.h"

static wchar_t g_logPath[MAX_PATH];
wchar_t g_dllDir[MAX_PATH];
static HINSTANCE g_inst;
static int g_port = 0;
static DWORD g_clientPid = 0;            // Warcraft III.exe, from --client=
// Page state reported by wc3access.js ("#<menu><typing><main><offline>").
static std::atomic<bool> g_menu{false}, g_typing{false}, g_mainMenu{false};

SharedState* GetShared() {
    static SharedState* s = [] {
        HANDLE m = CreateFileMappingW(INVALID_HANDLE_VALUE, nullptr, PAGE_READWRITE, 0, sizeof(SharedState), L"Local\\WC3AccessState");
        return m ? (SharedState*)MapViewOfFile(m, FILE_MAP_ALL_ACCESS, 0, 0, sizeof(SharedState)) : nullptr;
    }();
    return s;
}

void Log(const wchar_t* fmt, ...) {
    if (!g_logPath[0]) return;
    FILE* f = _wfsopen(g_logPath, L"a, ccs=UTF-8", _SH_DENYNO);
    if (!f) return;
    SYSTEMTIME t; GetLocalTime(&t);
    fwprintf(f, L"%02d:%02d:%02d.%03d [%lu] ", t.wHour, t.wMinute, t.wSecond, t.wMilliseconds, GetCurrentProcessId());
    va_list a; va_start(a, fmt); vfwprintf(f, fmt, a); va_end(a);
    fputwc(L'\n', f);
    fclose(f);
}

static void InitLog() {
    wchar_t dir[MAX_PATH];
    if (!GetEnvironmentVariableW(L"LOCALAPPDATA", dir, MAX_PATH)) return;
    wcscat_s(dir, L"\\WC3 Access");
    CreateDirectoryW(dir, nullptr);
    swprintf_s(g_logPath, L"%s\\wc3access.log", dir);
}

// kernelbase!GetCommandLineW is "mov rax,[rip+disp32]; ret": it returns the Buffer of a cached
// UNICODE_STRING. Point that Buffer (and the PEB copy) at a longer string.
static bool ReplaceCommandLine(const wchar_t* oldCl, wchar_t* newCl) {
    BYTE* f = (BYTE*)GetProcAddress(GetModuleHandleW(L"kernelbase.dll"), "GetCommandLineW");
    if (!f || f[0] != 0x48 || f[1] != 0x8B || f[2] != 0x05 || f[7] != 0xC3) {
        Log(L"GetCommandLineW has unexpected bytes; debugging port not enabled");
        return false;
    }
    wchar_t** bufField = (wchar_t**)(f + 7 + *(int32_t*)(f + 3));
    if (*bufField != oldCl) { Log(L"GetCommandLineW global does not match; skipped"); return false; }
    UNICODE_STRING* us = (UNICODE_STRING*)((BYTE*)bufField - offsetof(UNICODE_STRING, Buffer));
    USHORT bytes = (USHORT)(wcslen(newCl) * sizeof(wchar_t));
    DWORD old;
    VirtualProtect(us, sizeof(*us), PAGE_READWRITE, &old);
    bool lengthOk = us->Length == wcslen(oldCl) * sizeof(wchar_t);
    us->Buffer = newCl;
    if (lengthOk) { us->Length = bytes; us->MaximumLength = bytes + sizeof(wchar_t); }
    VirtualProtect(us, sizeof(*us), old, &old);

    PEB* peb = NtCurrentTeb()->ProcessEnvironmentBlock;
    UNICODE_STRING& pc = peb->ProcessParameters->CommandLine;
    pc.Buffer = newCl; pc.Length = bytes; pc.MaximumLength = bytes + sizeof(wchar_t);
    return true;
}

static void EnableDevTools() {
    const wchar_t* cl = GetCommandLineW();
    if (wcsstr(cl, L"--type=")) return;          // CEF child process (gpu, renderer, utility)
    if (!wcsstr(cl, L"--client=")) return;        // not started by Warcraft III
    if (wcsstr(cl, L"--remote-debugging-port")) return;
    int uid = 0;
    if (const wchar_t* u = wcsstr(cl, L"--uid=")) uid = _wtoi(u + 6);
    if (const wchar_t* c = wcsstr(cl, L"--client=")) g_clientPid = (DWORD)_wtoi(c + 9);
    int port = 9300 + uid;
    size_t n = wcslen(cl) + 64;
    wchar_t* nc = (wchar_t*)HeapAlloc(GetProcessHeap(), 0, n * sizeof(wchar_t)); // kept for process life
    if (!nc) return;
    swprintf_s(nc, n, L"%s --remote-debugging-port=%d", cl, port);
    if (ReplaceCommandLine(cl, nc)) {
        g_port = port;
        Log(L"host uid=%d: DevTools on 127.0.0.1:%d", uid, port);
    }
}

// ---------------------------------------------------------------- speech (Tolk)
typedef void (__cdecl* TolkLoad_t)();
typedef void (__cdecl* TolkTrySAPI_t)(bool);
typedef bool (__cdecl* TolkOutput_t)(const wchar_t*, bool);
typedef const wchar_t* (__cdecl* TolkDetect_t)();
static TolkOutput_t g_tolkOutput;

void InitSpeech() {
    std::wstring path = std::wstring(g_dllDir) + L"\\Tolk.dll";
    HMODULE t = LoadLibraryW(path.c_str());
    if (!t) { Log(L"Tolk.dll not found at %s", path.c_str()); return; }
    auto load = (TolkLoad_t)GetProcAddress(t, "Tolk_Load");
    auto trySapi = (TolkTrySAPI_t)GetProcAddress(t, "Tolk_TrySAPI");
    auto detect = (TolkDetect_t)GetProcAddress(t, "Tolk_DetectScreenReader");
    g_tolkOutput = (TolkOutput_t)GetProcAddress(t, "Tolk_Output");
    if (!load || !g_tolkOutput) { g_tolkOutput = nullptr; Log(L"Tolk.dll is missing exports"); return; }
    if (trySapi) trySapi(true);
    load();
    const wchar_t* sr = detect ? detect() : nullptr;
    Log(L"Tolk loaded; screen reader: %s", sr ? sr : L"none (SAPI)");
}

void Speak(const std::wstring& text, bool interrupt) {
    Log(L"SPEAK%s %s", interrupt ? L"!" : L"+", text.c_str());
    if (g_tolkOutput) g_tolkOutput(text.c_str(), interrupt);
}

// ---------------------------------------------------------------- small helpers
static std::wstring Widen(const std::string& s) {
    if (s.empty()) return L"";
    int n = MultiByteToWideChar(CP_UTF8, 0, s.data(), (int)s.size(), nullptr, 0);
    std::wstring w(n, L'\0');
    MultiByteToWideChar(CP_UTF8, 0, s.data(), (int)s.size(), &w[0], n);
    return w;
}

static std::string JsonEscape(const std::string& s) {
    std::string o;
    o.reserve(s.size() + 16);
    for (unsigned char c : s) {
        switch (c) {
        case '"': o += "\\\""; break;
        case '\\': o += "\\\\"; break;
        case '\n': o += "\\n"; break;
        case '\r': o += "\\r"; break;
        case '\t': o += "\\t"; break;
        default:
            if (c < 0x20) { char b[8]; sprintf_s(b, "\\u%04x", c); o += b; }
            else o += (char)c;
        }
    }
    return o;
}

static void AppendUtf8(std::string& o, uint32_t cp) {
    if (cp < 0x80) o += (char)cp;
    else if (cp < 0x800) { o += (char)(0xC0 | (cp >> 6)); o += (char)(0x80 | (cp & 0x3F)); }
    else if (cp < 0x10000) { o += (char)(0xE0 | (cp >> 12)); o += (char)(0x80 | ((cp >> 6) & 0x3F)); o += (char)(0x80 | (cp & 0x3F)); }
    else { o += (char)(0xF0 | (cp >> 18)); o += (char)(0x80 | ((cp >> 12) & 0x3F)); o += (char)(0x80 | ((cp >> 6) & 0x3F)); o += (char)(0x80 | (cp & 0x3F)); }
}

// Returns the JSON string value of "key" found after position `from`, unescaped (UTF-8).
static bool JsonString(const std::string& j, const char* key, std::string& out, size_t from = 0) {
    std::string k = std::string("\"") + key + "\"";
    size_t p = j.find(k, from);
    if (p == std::string::npos) return false;
    p = j.find(':', p + k.size());
    if (p == std::string::npos) return false;
    p = j.find('"', p);
    if (p == std::string::npos) return false;
    out.clear();
    for (size_t i = p + 1; i < j.size(); i++) {
        char c = j[i];
        if (c == '"') return true;
        if (c != '\\' || i + 1 >= j.size()) { out += c; continue; }
        char e = j[++i];
        switch (e) {
        case 'n': out += '\n'; break;
        case 'r': out += '\r'; break;
        case 't': out += '\t'; break;
        case 'b': case 'f': out += ' '; break;
        case 'u': {
            if (i + 4 >= j.size()) return false;
            uint32_t cp = strtoul(j.substr(i + 1, 4).c_str(), nullptr, 16);
            i += 4;
            if (cp >= 0xD800 && cp < 0xDC00 && i + 6 < j.size() && j[i + 1] == '\\' && j[i + 2] == 'u') {
                uint32_t lo = strtoul(j.substr(i + 3, 4).c_str(), nullptr, 16);
                if (lo >= 0xDC00 && lo < 0xE000) { cp = 0x10000 + ((cp - 0xD800) << 10) + (lo - 0xDC00); i += 6; }
            }
            AppendUtf8(out, cp);
            break;
        }
        default: out += e;
        }
    }
    return false;
}

static bool ReadFileUtf8(const std::wstring& path, std::string& out) {
    HANDLE h = CreateFileW(path.c_str(), GENERIC_READ, FILE_SHARE_READ, nullptr, OPEN_EXISTING, 0, nullptr);
    if (h == INVALID_HANDLE_VALUE) return false;
    DWORD size = GetFileSize(h, nullptr), got = 0;
    out.assign(size, '\0');
    BOOL ok = ReadFile(h, &out[0], size, &got, nullptr);
    CloseHandle(h);
    out.resize(got);
    if (out.size() >= 3 && (unsigned char)out[0] == 0xEF) out.erase(0, 3);  // BOM
    return ok != FALSE;
}

// ---------------------------------------------------------------- DevTools client
static bool HttpGet(HINTERNET session, int port, const wchar_t* path, std::string& body) {
    bool ok = false;
    HINTERNET c = WinHttpConnect(session, L"127.0.0.1", (INTERNET_PORT)port, 0);
    HINTERNET r = c ? WinHttpOpenRequest(c, L"GET", path, nullptr, nullptr, nullptr, 0) : nullptr;
    if (r && WinHttpSendRequest(r, nullptr, 0, nullptr, 0, 0, 0) && WinHttpReceiveResponse(r, nullptr)) {
        body.clear();
        DWORD avail = 0;
        while (WinHttpQueryDataAvailable(r, &avail) && avail) {
            std::string chunk(avail, '\0');
            DWORD read = 0;
            if (!WinHttpReadData(r, &chunk[0], avail, &read)) break;
            body.append(chunk, 0, read);
        }
        ok = true;
    }
    if (r) WinHttpCloseHandle(r);
    if (c) WinHttpCloseHandle(c);
    return ok;
}

// Picks the first "page" target and returns its path, e.g. /devtools/page/ABC.
static bool FindPage(const std::string& json, std::string& wsPath, std::string& title) {
    size_t p = 0;
    while ((p = json.find('{', p)) != std::string::npos) {
        size_t end = json.find('}', p);
        if (end == std::string::npos) break;
        std::string obj = json.substr(p, end - p + 1);
        std::string type, url;
        if (JsonString(obj, "type", type) && type == "page" && JsonString(obj, "webSocketDebuggerUrl", url)) {
            JsonString(obj, "title", title);
            size_t s = url.find("/devtools/");
            if (s != std::string::npos) { wsPath = url.substr(s); return true; }
        }
        p = end + 1;
    }
    return false;
}

static std::mutex g_sendLock;   // the reader thread and the key hook thread both send

struct Socket {
    HINTERNET connect = nullptr, request = nullptr, ws = nullptr;
    int nextId = 1;
    ~Socket() {
        if (ws) { WinHttpWebSocketClose(ws, WINHTTP_WEB_SOCKET_SUCCESS_CLOSE_STATUS, nullptr, 0); WinHttpCloseHandle(ws); }
        if (request) WinHttpCloseHandle(request);
        if (connect) WinHttpCloseHandle(connect);
    }
    bool Open(HINTERNET session, int port, const std::string& path) {
        connect = WinHttpConnect(session, L"127.0.0.1", (INTERNET_PORT)port, 0);
        if (!connect) return false;
        request = WinHttpOpenRequest(connect, L"GET", Widen(path).c_str(), nullptr, nullptr, nullptr, 0);
        if (!request) return false;
        if (!WinHttpSetOption(request, WINHTTP_OPTION_UPGRADE_TO_WEB_SOCKET, nullptr, 0)) return false;
        if (!WinHttpSendRequest(request, nullptr, 0, nullptr, 0, 0, 0)) return false;
        if (!WinHttpReceiveResponse(request, nullptr)) return false;
        ws = WinHttpWebSocketCompleteUpgrade(request, 0);
        return ws != nullptr;
    }
    bool Send(const std::string& method, const std::string& paramsJson) {
        std::lock_guard<std::mutex> lock(g_sendLock);
        std::string m = "{\"id\":" + std::to_string(nextId++) + ",\"method\":\"" + method + "\",\"params\":" + paramsJson + "}";
        return WinHttpWebSocketSend(ws, WINHTTP_WEB_SOCKET_UTF8_MESSAGE_BUFFER_TYPE, (void*)m.data(), (DWORD)m.size()) == NO_ERROR;
    }
    bool Receive(std::string& msg) {
        msg.clear();
        char buf[16384];
        for (;;) {
            DWORD got = 0;
            WINHTTP_WEB_SOCKET_BUFFER_TYPE type;
            DWORD err = WinHttpWebSocketReceive(ws, buf, sizeof(buf), &got, &type);
            if (err != NO_ERROR) { Log(L"DevTools receive error %lu", err); return false; }
            if (type == WINHTTP_WEB_SOCKET_CLOSE_BUFFER_TYPE) return false;
            msg.append(buf, got);
            if (type == WINHTTP_WEB_SOCKET_UTF8_MESSAGE_BUFFER_TYPE || type == WINHTTP_WEB_SOCKET_BINARY_MESSAGE_BUFFER_TYPE) return true;
        }
    }
};

static Socket* g_sock;          // the live page connection, guarded by g_sockLock
static std::mutex g_sockLock;

static void SendKeyToPage(const char* key, bool shift) {
    std::lock_guard<std::mutex> lock(g_sockLock);
    if (!g_sock) return;
    std::string expr = std::string("window.__wc3a&&window.__wc3a.key('") + key + "'," + (shift ? "true" : "false") + ")";
    g_sock->Send("Runtime.evaluate", "{\"expression\":\"" + JsonEscape(expr) + "\"}");
}

static void RunSession(HINTERNET session) {
    std::string list, wsPath, title;
    if (!HttpGet(session, g_port, L"/json", list) || !FindPage(list, wsPath, title)) return;
    std::string script;
    std::wstring scriptPath = std::wstring(g_dllDir) + L"\\wc3access.js";
    if (!ReadFileUtf8(scriptPath, script)) { Log(L"cannot read %s", scriptPath.c_str()); Sleep(5000); return; }

    Socket s;
    if (!s.Open(session, g_port, wsPath)) { Log(L"DevTools connect failed (%lu)", GetLastError()); return; }
    Log(L"connected to page \"%s\"", Widen(title).c_str());
    std::string src = JsonEscape(script);
    s.Send("Runtime.addBinding", "{\"name\":\"wc3aSpeak\"}");
    s.Send("Runtime.enable", "{}");
    s.Send("Page.enable", "{}");
    s.Send("Page.addScriptToEvaluateOnNewDocument", "{\"source\":\"" + src + "\"}");
    s.Send("Runtime.evaluate", "{\"expression\":\"" + src + "\"}");
    { std::lock_guard<std::mutex> lock(g_sockLock); g_sock = &s; }
    struct Unset { ~Unset() { std::lock_guard<std::mutex> lock(g_sockLock); g_sock = nullptr; g_menu = false; } } unset;

    std::string msg, method, payload;
    while (s.Receive(msg)) {
        if (!JsonString(msg, "method", method)) {
            if (msg.find("\"exceptionDetails\"") != std::string::npos || msg.find("\"error\"") != std::string::npos)
                Log(L"DevTools reply: %s", Widen(msg.substr(0, 600)).c_str());
            continue;
        }
        if (method == "Runtime.bindingCalled") {
            std::string name;
            if (JsonString(msg, "name", name) && name == "wc3aSpeak" && JsonString(msg, "payload", payload) && !payload.empty()) {
                if (payload[0] == '#' && payload.size() >= 4) {
                    g_menu = payload[1] == '1'; g_typing = payload[2] == '1'; g_mainMenu = payload[3] == '1';
                    bool offline = payload.size() >= 5 && payload[4] == '1';
                    if (SharedState* sh = GetShared()) { sh->menu = g_menu ? 1 : 0; sh->offline = offline ? 1 : 0; }
                    Log(L"STATE menu=%d typing=%d main=%d offline=%d", (int)g_menu, (int)g_typing, (int)g_mainMenu, (int)offline);
                } else {
                    Speak(Widen(payload.substr(1)), payload[0] != '+');
                }
            }
        } else if (method == "Runtime.exceptionThrown" && msg.find("\"url\":\"http") == std::string::npos) {
            // Only exceptions from wc3access.js (no URL); the game's own page errors are ignored.
            Log(L"page exception: %s", Widen(msg.substr(0, 800)).c_str());
        } else if (method == "Inspector.detached" || method == "Inspector.targetCrashed") {
            Log(L"%s", Widen(method).c_str());
            return;
        }
    }
    Log(L"DevTools connection closed");
}

static DWORD WINAPI ReaderThread(LPVOID) {
    CoInitializeEx(nullptr, COINIT_APARTMENTTHREADED);
    InitSpeech();
    HINTERNET session = WinHttpOpen(L"WC3Access/0.1", WINHTTP_ACCESS_TYPE_NO_PROXY, WINHTTP_NO_PROXY_NAME, WINHTTP_NO_PROXY_BYPASS, 0);
    if (!session) { Log(L"WinHttpOpen failed"); return 0; }
    WinHttpSetTimeouts(session, 2000, 2000, 2000, 0);  // receive: wait forever for page events
    for (;;) {
        RunSession(session);
        Sleep(1000);
    }
}

// ---------------------------------------------------------------- keyboard hook
// The game does not pass the arrow keys (and others) on to the menu page, so the menu keys are
// taken here, only while Warcraft III is the foreground window and the page reports a menu with
// controls. Keys held with Ctrl, Alt, Windows, Insert or Caps Lock (screen reader keys) pass.
static bool WarcraftInFront() {
    DWORD pid = 0;
    GetWindowThreadProcessId(GetForegroundWindow(), &pid);
    return pid && pid == g_clientPid;
}

static const char* MenuKeyName(DWORD vk, bool typing) {
    switch (vk) {
    case VK_UP: return "ArrowUp";
    case VK_DOWN: return "ArrowDown";
    case VK_TAB: return "Tab";
    }
    if (typing) return nullptr;    // edit fields keep everything else
    switch (vk) {
    case VK_HOME: return "Home";
    case VK_END: return "End";
    case VK_LEFT: return "ArrowLeft";
    case VK_RIGHT: return "ArrowRight";
    case VK_RETURN: return "Enter";
    case VK_SPACE: return " ";
    case VK_F2: return "F2";
    case VK_F3: return "F3";
    }
    return nullptr;
}

static DWORD g_hookThread;
static bool g_swallowed[256];
static ULONGLONG g_escArmedAt;

static LRESULT CALLBACK KeyHook(int code, WPARAM wParam, LPARAM lParam) {
    if (code != HC_ACTION) return CallNextHookEx(nullptr, code, wParam, lParam);
    const KBDLLHOOKSTRUCT* k = (const KBDLLHOOKSTRUCT*)lParam;
    DWORD vk = k->vkCode & 0xFF;
    bool down = wParam == WM_KEYDOWN || wParam == WM_SYSKEYDOWN;
    if (!down) {
        if (g_swallowed[vk]) { g_swallowed[vk] = false; return 1; }
        return CallNextHookEx(nullptr, code, wParam, lParam);
    }
    if (!g_menu || !WarcraftInFront()) return CallNextHookEx(nullptr, code, wParam, lParam);
    auto held = [](int v) { return (GetAsyncKeyState(v) & 0x8000) != 0; };
    if (held(VK_CONTROL) || held(VK_MENU) || held(VK_LWIN) || held(VK_RWIN) || held(VK_INSERT) || held(VK_CAPITAL))
        return CallNextHookEx(nullptr, code, wParam, lParam);

    const char* name = MenuKeyName(vk, g_typing);
    if (vk == VK_ESCAPE && g_mainMenu && !g_typing) {
        // Escape on the main menu exits the game: the first press only warns.
        ULONGLONG now = GetTickCount64();
        if (now - g_escArmedAt > 2000) { g_escArmedAt = now; name = "Escape"; }
    }
    if (!name) return CallNextHookEx(nullptr, code, wParam, lParam);
    g_swallowed[vk] = true;
    bool shift = held(VK_SHIFT);
    PostThreadMessageW(g_hookThread, WM_APP, (WPARAM)name, shift);
    return 1;
}

static DWORD WINAPI HookThread(LPVOID) {
    MSG m;
    PeekMessageW(&m, nullptr, 0, 0, PM_NOREMOVE);  // create the message queue
    HHOOK hook = SetWindowsHookExW(WH_KEYBOARD_LL, KeyHook, g_inst, 0);
    Log(hook ? L"keyboard hook installed" : L"keyboard hook failed (%lu)", GetLastError());
    while (GetMessageW(&m, nullptr, 0, 0) > 0) {
        if (m.message == WM_APP) {
            Log(L"KEY %S%s", (const char*)m.wParam, m.lParam ? L" +shift" : L"");
            SendKeyToPage((const char*)m.wParam, m.lParam != 0);
        }
        TranslateMessage(&m);
        DispatchMessageW(&m);
    }
    if (hook) UnhookWindowsHookEx(hook);
    return 0;
}

BOOL WINAPI DllMain(HINSTANCE inst, DWORD reason, LPVOID) {
    if (reason == DLL_PROCESS_ATTACH) {
        g_inst = inst;
        DisableThreadLibraryCalls(inst);
        InitLog();
        GetModuleFileNameW(inst, g_dllDir, MAX_PATH);
        if (wchar_t* slash = wcsrchr(g_dllDir, L'\\')) *slash = 0;
        wchar_t exe[MAX_PATH];
        GetModuleFileNameW(nullptr, exe, MAX_PATH);
        const wchar_t* exeName = wcsrchr(exe, L'\\') ? wcsrchr(exe, L'\\') + 1 : exe;
        if (_wcsicmp(exeName, L"Warcraft III.exe") == 0) { StartInGame(inst); return TRUE; }
        EnableDevTools();
        if (g_port) {
            CloseHandle(CreateThread(nullptr, 0, ReaderThread, nullptr, 0, nullptr));
            CloseHandle(CreateThread(nullptr, 0, HookThread, nullptr, 0, &g_hookThread));
        }
    }
    return TRUE;
}
