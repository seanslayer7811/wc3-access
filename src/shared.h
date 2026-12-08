// Shared between the menu side (BlizzardBrowser.exe) and the in-game side (Warcraft III.exe).
#pragma once
#include <windows.h>
#include <string>

struct SharedState {
    volatile LONG menu;      // the menu page shows a menu with controls (1) or nothing (0, in a match)
    volatile LONG offline;   // the last way into a game went through Single Player
};
SharedState* GetShared();     // named mapping "Local\WC3AccessState"

void Log(const wchar_t* fmt, ...);
void InitSpeech();
void Speak(const std::wstring& text, bool interrupt);
extern wchar_t g_dllDir[MAX_PATH];

void StartInGame(HINSTANCE inst);   // ingame.cpp
