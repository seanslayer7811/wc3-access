# WC3 Access 0.6 - Controls

Every key WC3 Access adds to Warcraft III: Reforged. The keys only work while Warcraft III is the window in front. Keys held with Insert, Caps Lock or the Windows key pass straight through, so your screen reader's own commands keep working.

For installing and a first game, see "How to use" (HOW-TO-USE.md).


## Accessibility settings

Ctrl+F1 opens the settings, in the menus and in a match.

- Up and Down arrows: the settings (Home and End: first and last).
- Left and Right arrows: change the value. Hold Shift for bigger steps. Enter also changes the voice.
- Escape or Ctrl+F1: close.

The settings are:

- Voice: your screen reader, or the Windows voice.
- Speech rate: how fast WC3 Access speaks, from 0 to 100 percent. 50 is normal: with NVDA, your NVDA speed. 100 is twice as fast, 0 is half as fast.
- Speech volume: how loud WC3 Access speaks, from 10 to 100 percent. 100 is full: with NVDA, your NVDA volume.
- Map cursor sounds: how loud the map cursor's tones are, from off to 100 percent.

Speech rate and volume work with NVDA (2024.1 or later) and with the Windows voice. They change only what WC3 Access says, not NVDA's own speech. Other screen readers, such as JAWS, keep their own rate and volume; there the menu says "for the Windows voice only". When no screen reader is running, WC3 Access uses the Windows voice. WC3 Access remembers your settings.


## Menus

These work in every menu screen: the main menu, Options, Single Player, Custom Games, the lobby, the campaign screens and the game's own pop-up dialogs.

- Up arrow or Shift+Tab: previous control.
- Down arrow or Tab: next control.
- Home: first control.
- End: last control.
- Enter or Space: press a button, tick a checkbox, select a tab or open a dropdown.
- Left and Right arrows: change a slider, dropdown or checkbox. On a tab, go to the tab before or after it.
- F1: the help text (tooltip) of the current control. On a map in Create Game: the map's details.
- F2: read the whole screen (only what is on top).
- F3: repeat the current control.
- Escape: back, as in the game. On the main menu the first Escape only warns; press it again within 2 seconds to exit the game.

In an open dropdown list or a lobby slot menu:

- Up and Down arrows: move through the list.
- Enter: pick.
- Escape: close without changing anything.

Each control is read with its type, value and position, for example "Water, slider, Medium, 16 of 24". Edit fields read what you type; passwords are read as "star".


## In a match: the scanner

The scanner lists what you can see on the map, nearest to your main base first. Points are said short: B1 is your main base, "B4 enemy", "B6 empty", "B7 not seen".

- Ctrl+Page Down / Ctrl+Page Up: next / previous category. Categories: Units, Buildings, Enemies, Resources, Creeps, Neutral, Items. In the campaign also Allies and Objectives. Empty categories are skipped. What comes into the scanner is said once, with its category: "New in Neutral: Goblin Merchant, at B2, k7" (creep camps, neutral buildings, items on the ground, gold mines, enemy buildings, allies' buildings and heroes).
- Shift+Page Down / Shift+Page Up: next / previous subcategory (for example Units: All, Heroes, Army, Air, Workers, then each kind; Creeps: Camps, Cleared). Units, Buildings, Enemies and Allies also have Damaged, whenever something is hurt.
- Units and buildings (yours, allies', enemies in sight) say their health when it is down: "Watch Tower, health 42 of 500, at B1". Whole health is not said.
- Creeps lists the creep camps: "Creeps, level 9, 3 units: Ogre Mauler, Gnoll Brute, Gnoll Poacher, north of B2". The level is the camp's creeps' levels added up. Home, Enter and the brackets act on the camp's strongest creep. A camp you have killed stays at the end: "Creeps cleared, level 9".
- Page Down / Page Up: next / previous thing in the list. Gold mines and trees go from the nearest to your main base to the farthest. The list stops at both ends: past the last thing it says the last one again.
- Ctrl+Home / Ctrl+End: first / last thing in the list.
- Two things with the same name at the same place also say their map square ("at B1, ac9"). Buildings not yours, gold mines and bases where one of your units has stood say "visited".
- Alt+Down / Alt+Up: next / previous base on the map (every gold mine and start position). The base becomes the pick, and the map cursor goes there.
- End: move the camera to the pick.
- Home: select the pick in the game (the camera goes there first).
- Enter: open the menu for the pick (see "Enter menus" below).
- [ (left bracket): left click on the pick, which selects it.
- ] (right bracket): right click on the pick: the game's normal order for your selection (attack, gather, move).
- Shift+[ or Shift+]: the same clicks, queued.

When the scanner picks something, the map cursor goes to it.


## In a match: the map cursor

The map is cut into squares of 512, named like a chess board: letters from west to east, numbers from south to north, so a1 is the south-west corner. The cursor starts on your selection.

- Arrow keys: move the cursor one square. Each square says its name and what is there: "r10, yours: 2 Grunts; allies: Circle of Power; low ground". The ground is said when it changes: high ground, low ground, ramp, cliff edge, shallow or deep water, no way through. Ground you have not explored says only "unexplored". "No path": your selected units cannot walk onto the square at all (a wood, a cliff top, an island: the map's ground and its trees), explored or not ("ac13, unexplored, no path").
- Shift+arrows: five squares at a time.
- Ctrl+arrows: jump to the next square in that direction with something on it.
- Backspace: the cursor to your selection. Shift+Backspace: to your main base.
- / (slash): the square in full, with its distance and direction from your main.
- End: the camera to the cursor's square.
- [ and ]: left click and right click on the cursor's square (] gives the game's normal order there, for example move).

A tone goes with each step: higher further north, left or right in the stereo by the column, and its sound tells the ground (low, high, blocked). A short chime after it tells what is there: yours, an ally, an enemy or a resource. Ctrl+F1 sets its volume (Map cursor sounds).

Orders go to the cursor:

- M, A, P (the game's Move, Attack and Patrol keys): your selection goes to the cursor's square ("Thrall: Move to aa9"). When the cursor stands on the scanner's pick, the order goes to the pick instead. Hold Shift to queue the order.
- Every other letter is pressed for the game, and the mod follows what the command card does: a card of its own (O for Hero Abilities, B for Build) opens as a menu; a spell that waits for a target uses the cursor (move it, then Enter).

When what the game has selected is not yours (Home on a neutral hut or an enemy selects it), the orders are not given: the mod says what is selected. F1, the game's own key, selects your hero again.

After a move, attack or right click the mod says when your units get there ("Thrall arrived at aa9"), or where they stopped ("Thrall stopped 2 squares short of aa9"); an attack says when they start fighting. When the square cannot be walked to at all (a forest, a cliff, water), the stop says so and names the nearest square your units can reach: "Thrall stopped 3 squares short of ab14: no way there. Nearest square in reach: y13". A gate (door, rocks, barricade) still standing on the way is named instead: "Peon stopped 9 squares short of the Watch Tower, h9: the Gate at s4 is in the way. Attack it to break it"; the cursor says "behind the Gate at s4" for the squares it shuts off.

Gates, doors, rocks and barricades (Neutral; in a campaign the gates the map wants broken also in Enemies) say their health and square: "Gate, objective, 500 health, south-east of B3, s4". One your selected units can't reach because another still stands in the way says "behind the Gate at s4"; so do the objective's towers and enemies behind it. "Attack the gate, key A" in its Enter menu is followed: "Peon attacking the Gate at s4, 500 health", then "The Gate at s4 is broken" or "Peon stopped attacking the Gate at s4, 438 health left". An attack on a gate behind another is told at once: "The Gate at h8 is behind the Gate at s4: break that one first".


## In a match: Enter menus

Press Enter on the scanner's pick, or with something selected.

- Up and Down arrows: move through the menu.
- Home and End: first and last entry.
- Enter: use the entry.
- Escape: close the menu.

What the menu holds:

- Your own unit or building: its command card as the game shows it, read from the game's own tooltips, with cost and whether you can afford it now ("Train Footman, 135g, 2 food, key F. Can do"). A building that trains or researches starts with its queue.
- A gold mine or trees: Gather with the nearest idle worker (press Enter again to send the next one), Gather with all idle workers, then orders for your selection.
- An enemy, an item or anything else not yours: orders for your selection there: right click, attack move, move, patrol, camera.
- A shop, the Tavern, a goblin shop or a mercenary camp: what it sells, and whether you can buy it now or why not.
- A hero's Hero Abilities: each skill and whether you can learn it.

Buttons that need a target or a place:

- Move the map cursor with the arrows and press Enter: the target is the cursor's square.
- Or pick a target with the scanner and press Enter.
- Ctrl+Down / Ctrl+Up: go through free building spots (no buildings, gold mines or known trees there); Enter builds there.
- Escape: cancel.

- \ (backslash, the key below Enter): select an idle worker with the game's idle worker button and open its build list.


## In a match: status keys

- Ctrl+F2: gold, lumber and food.
- Ctrl+Shift+F2: gold, lumber, food and upkeep.
- Ctrl+F3: select your whole army (every unit but workers). Then press Ctrl and a number to make it a control group.
- Ctrl+Shift+F3: say your army (how many of each kind, and where most of it is) without selecting it.
- Ctrl+F4: food and upkeep.
- Ctrl+F5: the last game message; press again for the one before.
- Ctrl+Shift+F5: forward through the game messages.
- Ctrl+F6: information on the scanner's pick (with its health), or on your selection.
- Pause (Fn+P on many laptops) or Ctrl+Shift+P: pause the game to look around. The game's menu opens (it stops a game against the computer); the scanner, the map cursor, Alt+Up / Down and the status keys still work. Pause, Ctrl+Shift+P or Escape again: play on.
- Ctrl+F7 (campaign): your open objectives, short.
- Ctrl+Shift+F7 (campaign): all objectives, finished ones too.
- Ctrl+F8: idle workers.
- Ctrl and a number (the game's own control group key): the mod says what went into the group and where. The number alone calls the group back and says the same.

The same with Ctrl+Shift and a letter:

- Ctrl+Shift+R: gold, lumber, food and upkeep.
- Ctrl+Shift+S: the selected unit's panel (health, level, damage, armor, stats).
- Ctrl+Shift+U: your units.
- Ctrl+Shift+B: your buildings.
- Ctrl+Shift+E: enemies seen and last seen.
- Ctrl+Shift+C: your army and where most of it is.
- Ctrl+Shift+I: idle workers.
- Ctrl+Shift+O: the scanner's pick again.
- Ctrl+Shift+K: where the camera is.
- Ctrl+Shift+M: the last game messages.
- Ctrl+Shift+J: repeat the last thing said.


## In a match: game dialogs and chat

- F10 (the game's key): the game menu. Victory and Defeat screens are read when they open.
- Up and Down arrows: move through a dialog's buttons.
- Enter: press the button.
- Shift+Enter: open the game's chat. Every key goes to the chat until you press Enter (send) or Escape (cancel).


## Said without a key

- The selection when it changes ("Peon, health 250 of 250").
- The game's messages ("Not enough gold").
- Units trained and lost, buildings placed, finished, upgraded and destroyed, research done.
- Enemies and creeps killed in sight, an enemy kind seen for the first time, enemies at your base, food capped.
- In the campaign: quest messages, objectives done, and the speakers' dialogue lines (turn subtitles on in Options, Sound).
