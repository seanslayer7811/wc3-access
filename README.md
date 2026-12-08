# WC3 Access 0.1

Screen reader access for the menus of Warcraft III (Battle.net version, Reforged 3.0.1.24371). Speech goes through Tolk, so it uses NVDA (or JAWS and others), or the Windows voice when no screen reader is running. No OCR: the mod reads the menus' own page code.

## Keys (in any menu)
- **Up / Down**, or **Tab / Shift+Tab**: previous / next control. Each one is read with its type, value and position ("Water, slider, Medium, 16 of 24").
- **Home / End**: first / last control.
- **Enter or Space**: press a button, tick a checkbox, select a tab. On a dropdown, Enter opens a list: Up / Down to move through it, Enter to pick, Escape to cancel.
- **Left / Right**: change a slider, dropdown or checkbox. On a tab, move to the tab before or after it.
- **F1**: help text (the tooltip) for the current control.
- **F2**: read the whole screen.
- **F3**: repeat the current control.
- **Escape**: back, as in the game. On the main menu Escape exits the game, so the first press only warns; press it again within 2 seconds to exit.

Keys held with Ctrl, Alt, Windows, Insert or Caps Lock pass through, so NVDA commands still work. The mod only takes these keys while Warcraft III is the active window and a menu with controls is on screen.

A new screen is announced when it has finished drawing ("Options, Video tab. Video, tab, selected, 1 of 24"). Pop-up dialogs, toasts, the login queue, and typing in edit fields (passwords are read as "star") are spoken too.

Buttons that share a label are read with the text of their own card, and a locked control says why when the game gives a reason. In the campaign menus that sounds like this:
- Campaign: "Reign of Chaos, Play, button", "Forsaken Kingdom, Play, button, unavailable, Requires purchase of Forsaken Kingdom Campaign".
- Chapters: "Human Campaign, The Scourge of Lordaeron, Select, button"; chapters you haven't unlocked are "unavailable".
- Missions: "Graphics, dropdown, Classic", "Difficulty, dropdown, Normal", "Load, button", "Chapter One, The Defense of Strahnbrad, button".
- Load Saved Game: the search field, the File Name and Date sort buttons, and each save ("QuickSave, 9/15/2026 8:37 PM, button").

F2 reads only what is on top, so a panel opened over another screen is read on its own.

Skirmish (Single Player, Custom Games):
- Create Game: "Quick Filter, edit" (type to filter the maps), "Game Speed, slider, Fast", the advanced option checkboxes (Lock Teams, Random Races, ...), "Observers, dropdown", "Visibility, dropdown", then the folders ("Download, folder") and maps ("Booty Bay, map, 2 players, selected"), and Create.
- Enter on a map selects it and reads its details: author, suggested players, map size, description. F1 on a map reads them again.
- Lobby: each control in a player row starts with that player's name: "Computer (Normal), Race, dropdown, Random", "BouncyKnight, Color, dropdown, Blue", "BouncyKnight, Team, dropdown, Team 1". Left / Right change race, team, color and handicap; Enter opens the list. Colors are read by name, and colors another player has are "taken".
- Player slots: "Team 2, Computer (Normal), player slot", "Team 0, Open Slot, player slot". Enter opens the slot's menu as a list: Computer (Easy), Computer (Normal), Computer (Insane), Close Slot, Open Slot, or on an open slot Add Computer and Close Slot. Up / Down, Enter picks, Escape closes it.
- Start Game starts the match.

## How it works
- Warcraft III draws its menus as web pages in BlizzardBrowser.exe, a Chromium 83 (CEF) program. The menu code uses Preact.
- `winmm.dll` goes next to BlizzardBrowser.exe, which loads it first. Every winmm function is forwarded to the Windows copy. In the browser's main process it adds `--remote-debugging-port=930x` (127.0.0.1 only) to the command line before Chromium reads it. No game file is changed.
- A thread in that DLL connects to the menu page over the DevTools protocol (WinHTTP WebSocket), injects `wc3access.js`, and speaks every line the script sends through Tolk.
- The game does not pass the arrow keys to the menu page, so the DLL catches the navigation keys with a low-level keyboard hook, only while Warcraft III is in front and a menu is up, and hands them to the script.
- `wc3access.js` finds the controls (Preact `_listeners`, `Primary-Button`, `Dropdown`, `Checkbox`, range sliders) and drops anything covered by another screen. Option names come from `Options-Label`, help text from the tooltips, and dropdown lists from the Preact component (`menuItemClick`).

## Files
- `src/wc3access.cpp`: the DLL (command-line patch, DevTools client, Tolk, keyboard hook).
- `src/winmm_exports.h`: winmm forwarders (generated from the system DLL).
- `src/wc3access.js`: the menu reader. It is read from the game folder at each start, so it can be changed without rebuilding.
- `third_party/tolk`: Tolk source (github.com/dkager/tolk), built as 64-bit `build/Tolk.dll`; `nvda/` holds Tolk's NVDA and System Access clients.
- `tools/cdp.ps1`: development tool. It runs JavaScript in the live menu page (`-Expr`, `-File`) or sends any DevTools method (`-Method`, `-Params`).

## Build and install
```
build.cmd
powershell -ExecutionPolicy Bypass -File install.ps1
```
Close the game before installing. To remove: `install.ps1 -Uninstall`. Start the game from Battle.net (or the desktop shortcut) as usual.

Log: `%LOCALAPPDATA%\WC3 Access\wc3access.log` (every spoken line, keys, page state, errors).

## Known gaps
- Only the menus so far; nothing in a match yet.
- In-game scanner (`src/ingame.cpp`, Ctrl+Page Up/Down categories, Page Up/Down results, Home camera): built but NOT installed. Warcraft III shuts itself down about 15 seconds after the main menu whenever any extra DLL is loaded into Warcraft III.exe, even one that does nothing; most likely its anti-cheat. Do not put winmm.dll next to Warcraft III.exe. The menu DLL next to BlizzardBrowser.exe is not affected.
- Tested: main menu, Single Player, Options (all tabs read), Campaign, chapters, the Reign of Chaos Human mission list, Load Saved Game, Custom Games (map list, options, map details), and the skirmish lobby (2- and 4-player maps: race, color, team, slot menus, adding a computer). Not yet walked through: opening a map folder, Custom Campaign, Multiplayer, Replay, the system menu.
- The game labels the free slots' group "Team 0"; the mod reads what the game shows.
- Starting a mission or loading a save was not tried, so the loading screen and briefing are not covered yet.
- Missions don't yet say whether they are completed or on which difficulty (the game shows that as an icon).
- Sub-screens without a title are named after the button that opened them.
- Sliders with many steps (FPS 10 to 300) move about 5% per press.
