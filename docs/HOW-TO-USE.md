# WC3 Access 0.6 - How to use

WC3 Access makes Warcraft III: Reforged playable with a screen reader. It reads the menus and, in a match, tells you what is on the map and lets you give orders from the keyboard. It speaks through NVDA, JAWS or other screen readers (through Tolk), or through the Windows voice when no screen reader is running.

WC3 Access is one program, "WC3 Access.exe", that runs beside the game. It never changes a game file. It reads the game's memory but never writes to it.

The full list of keys is in "Controls" (CONTROLS.md).


## What you need

- Windows 10 or 11, 64-bit.
- Warcraft III: Reforged from Battle.net, game version 3.0.1.24371. The match keys read the game's memory at places that belong to this version: after a game patch the menus keep working, but the match keys may need a new WC3 Access.
- The game's language set to English or Polish (in Battle.net, the game's settings, Text Language). WC3 Access speaks English; with the Polish game it reads the game's own Polish names, quests, objectives and messages ("Strażnica, health 42 of 500").
- A screen reader is optional. Without one, the Windows voice speaks.
- Nothing else: Python, speech files and everything the program needs are inside WC3 Access.exe. Any screen size works; WC3 Access measures the game window.

The keys [ ] and \ are named for a US keyboard. On another layout they are the keys in the same places (right of P, and below Enter).


## Install

### With the setup (easiest)

1. Download "WC3.Access.Setup.exe" from the release page.
2. Close Warcraft III.
3. Run the setup. Windows may say "Windows protected your PC" because the setup is not signed: choose More info, then Run anyway. Answer Yes when Windows asks to let it make changes.
4. Press I to install. The setup finds Warcraft III (or asks where it is), puts the mod in your user folder, adds the menu helper next to the game's menu browser, and makes a "WC3 Access" shortcut on the desktop and in the Start menu.

Run the setup again to update, or press U in it to uninstall.

### By hand, from the zip

1. Download "WC3Access-0.6.zip" from the release page and unzip it to any folder (for example Documents\WC3 Access).
2. Close Warcraft III.
3. Double-click "Install.cmd" in that folder and answer Yes when Windows asks. It copies one file, winmm.dll, into the game's folder, next to BlizzardBrowser.exe. That file only lets WC3 Access read the menus.

If Warcraft III is not in "C:\Program Files (x86)\Warcraft III", run the installer from PowerShell (as administrator) with your game folder:

    powershell -ExecutionPolicy Bypass -File install.ps1 -GameDir "D:\Games\Warcraft III"


## Game settings

Set these once in the game's Options:

- Hotkeys: keep the default hotkeys, with the grid layout off. WC3 Access presses the game's own default keys.
- Sound: turn subtitles on, so campaign dialogue is read with the speaker's name.


## WC3 Access settings

Press Ctrl+F1 for the accessibility settings, in the menus or in a match. Up and Down go through them, Left and Right change a value, and Escape closes the menu.

- Voice: your screen reader, or the Windows voice.
- Speech rate: 50 percent is normal (with NVDA, your NVDA speed), 100 is twice as fast, 0 half as fast.
- Speech volume: 100 percent is full (with NVDA, your NVDA volume), down to 10 percent.

Rate and volume work with NVDA and with the Windows voice, and change only what WC3 Access says. Other screen readers, such as JAWS, keep their own rate and volume.

WC3 Access remembers your settings.


## Start playing

1. Start "WC3 Access.exe" (or the WC3 Access shortcut). It has no window. Start it once only: two copies would speak everything twice.
2. Start Warcraft III from Battle.net as usual. You can also start WC3 Access after the game.
3. When it finds the game it says "WC3 Access running". The menus are then read as they open.

WC3 Access keeps running in the background and waits for the next time you start the game. To stop it, end "WC3 Access" in Task Manager, or sign out or restart Windows.


## Your first skirmish

1. On the main menu, go with Down arrow to Single Player and press Enter. Then choose Custom Game.
2. In Create Game, type in the Quick Filter field to find a map, or go down the list of maps. Enter on a map selects it and reads its details (author, players, size). Then go to Create and press Enter.
3. In the lobby you hear the map and the teams. On an open slot, press Enter and pick Add Computer (or Computer Easy, Normal or Insane). Your Race, Team and Color dropdowns change with Left and Right arrows.
4. Go to Start Game and press Enter. On the loading screen WC3 Access says "Loaded. Press any key to start" when the game is waiting for you, and "In a match" once you are in.

When the match starts you hear something like "In a match. 12 bases. Control Page Down for the scanner."


## Playing a match

### Finding things: the scanner

- Ctrl+Page Down changes the category: Units, Buildings, Enemies, Resources, Creeps, Neutral, Items.
- Shift+Page Down changes the subcategory, for example Workers or Heroes.
- Creeps lists the creep camps with their level and creeps: "Creeps, level 9, 3 units: Ogre Mauler, Gnoll Brute, Gnoll Poacher". Camps you have cleared stay at the end of the list.
- Page Down and Page Up go through the things in the list, nearest to your main base first: "Peon, at B1, 2 of 5". The list stops at both ends: past the last thing it says the last one again.
- Alt+Down and Alt+Up go through the bases on the map: "B2 of 6, not seen, 3200 north-east of your main".
- End moves the camera to what you picked. Home selects it.
- Units and buildings whose health is down say it: "Watch Tower, health 42 of 500". The Damaged subcategory (Shift+Page Down) lists only those: the building to repair, the unit to pull back, the weakest enemy.

### In a fight: pause and look

Press Pause (Fn+P on many laptops) or Ctrl+Shift+P. The game stops (its menu opens, as with F10) and the mod says "Paused". Now go through the scanner at your own pace: your units, your buildings, the enemies, each with its health when hurt; the map cursor works too. Press Pause, Ctrl+Shift+P or Escape to play on. This works against the computer (the campaign, skirmishes); a game with other people does not stop.

### Walking around: the map cursor

The map is cut into squares, named like a chess board: letters from west to east, numbers from south to north (a1 is the south-west corner).

- The arrow keys move the cursor one square; Shift+arrows five; Ctrl+arrows jump to the next square with something on it. Each square says what is there: "r10, yours: 2 Grunts; low ground". A tone plays with each step.
- Backspace brings the cursor back to your selection; Shift+Backspace to your main base; / says the square in full.
- M moves your selection to the cursor's square, A attack-moves there, P patrols. The mod tells you when your units arrive: "Thrall arrived at aa9".
- A spell that needs a target (for example F, Far Sight): press its letter, move the cursor, press Enter.
- O opens a hero's skills as a menu.

Only what a sighted player could see is told. Enemy units are listed while your units see them; enemy buildings stay where you last saw them ("last seen").

### Getting your workers working

- Ctrl+F8 says how many workers are idle.
- Pick a gold mine (Resources category) or trees with the scanner and press Enter. Choose "Gather with the nearest idle worker" and press Enter again for each worker you want to send, or "Gather with all idle workers".
- Your workers say what they are doing in the Units list: "gathering gold", "gathering lumber", "working", "idle".

### Training units

1. Pick your building with the scanner (Buildings category), or select it, and press Enter.
2. The menu shows its queue, then its buttons with their cost: "Train Grunt, 200g, 3 food, key G. Can do", or why not: "Cannot yet: needs 20 more gold".
3. Press Enter on a button to train. You hear "Grunt ready" when it is done.

### Building

1. Press \ (the key below Enter) to select an idle worker and open its build list. Or press Enter on any worker and choose Build Structure.
2. Choose a building and press Enter.
3. Press Ctrl+Down to go through free building spots, then Enter to build there. Escape cancels.

### Fighting

- Ctrl+F3 selects your whole army. Press Ctrl+1 straight after to put it in control group 1; press 1 later to call it back.
- Pick an enemy with the scanner (Enemies category) and press ] to attack it, or press Enter and choose Attack Move.
- Alt+Down to a base, then ] sends your selection there. Or move the map cursor there and press M or A.
- Ctrl+Shift+E says the enemies you see and last saw. Ctrl+Shift+C says where your army is.

### Keeping track

- Ctrl+F2: gold, lumber and food.
- Ctrl+F5: the last game message (press again for older ones).
- Ctrl+Shift+S: the selected unit's health, level and stats.

### Leaving a match

Press F10 for the game menu; Up and Down go through it and Enter presses. Against the computer, use Quit Mission and start a new game rather than Restart Mission: Warcraft III itself often hangs on "Waiting for host" after a restart. If that happens, WC3 Access tells you and puts Disconnect first: press Enter. When a restart does work, WC3 Access says "Restarting the mission" and is ready again once the new match begins.


## The campaign

The campaign menus read like the others: each campaign, chapter and mission with its Play or Select button, and locked ones with the reason.

In a mission:

- The Objectives category in the scanner lists every open objective at its own place on the map, even through the fog. End moves the camera there; Enter reads all of the quest's objectives.
- When an objective has several places (four obelisks, six altars), its entry is at the next one. The Places subcategory (Shift+Page Down) lists them all, with their squares, the ones you have not been to yet first.
- After loading a saved game, the mod reads the game's own quest log: the quests told before, which are completed and which objectives are done.
- Something to build or train says "at your base". Conditions like "Arthas must survive" have no place.
- Ctrl+F7 reads your open objectives; Ctrl+Shift+F7 reads all of them.
- Quest messages and dialogue are spoken as they appear.
- Allies are in their own Allies category, never among the enemies.

The first time you start a mission, WC3 Access reads the campaign maps from your own game install to learn their quests. This takes about 20 seconds, once (and again after an update of WC3 Access that changes what it learns).


## Troubleshooting

- Nothing is said in the menus: check that winmm.dll is in the game's "_retail_\x86_64\BlizzardBrowser" folder (run the installer again with the game closed), and that WC3 Access.exe is running.
- Windows or your antivirus blocks WC3 Access.exe: it is not signed. In the "Windows protected your PC" box choose More info, then Run anyway; in an antivirus, allow the file.
- Everything is said twice: two copies of WC3 Access are running. End both in Task Manager and start one.
- The match keys say nothing or wrong things after a game update: the game version changed. Look for a newer WC3 Access.
- The camera lands beside what you picked on an unusual map: press End again, or use [ and ], which check and correct the camera.
- A click did nothing and WC3 Access says something covers the game: a Windows pop-up or another program is over the game window. Close it.
- The log: "%LOCALAPPDATA%\WC3 Access\wc3-access.log" holds every spoken line and key. Send it along when you report a problem.


## Uninstall

- With the setup: run it and press U.
- By hand: close Warcraft III, double-click "Uninstall.cmd" in the WC3 Access folder (it removes winmm.dll from the game folder), then delete the folder.


## Limits in 0.6

- Online play has been tried in a few Battle.net matches only.
- Only the selected unit's health is known (from its panel); the scanner does not give health yet.
- Tested in skirmishes on Lost Temple with every race, and in the campaign.
