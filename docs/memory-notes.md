# Warcraft III memory notes (3.0.1.24371, x64)

All places are offsets from the start of an object, or RVAs from the start of Warcraft III.exe. Everything is read from outside with ReadProcessMemory (an extra DLL inside Warcraft III.exe makes the game shut down). Found with the tools in `tools\`.

## Units, buildings, gold mines, items (vtable exe+0x230da08)
- +0x04c: 0 while the local player sees it; 0x8001 when hidden by the fog. It follows sight, not the camera (checked with the camera far away).
- +0x050: type id, bytes reversed (`aeph` = hpea). +0x054: name ("Peasant", "Gold Mine").
- +0x1a4: owner, 0..23 players, 24 neutral hostile (creeps), 27 neutral passive (shops, mines, critters).
- +0x1a8: flags; 0x800 when dead. +0x25c: 1 when dead. A hero that has fallen once has +0x25c 2 (and flag 0x800000) from then on, revived or not; while it lies dead the flags also have 0x100 and 0x8 (and +0x704 is 1). Seen 2026-12-15 on a Blademaster: alive 0x1201, dead 0x801349, revived 0x801241. Dead objects stay for a while (corpses, rubble) and are reused later, so check the type id too.
- +0x82c: kind, 2 ground, 4 air, 8 building, 0xffffffff item.
- +0x888 / 88c / 890: x, y, z (floats). +0x894 facing.
- +0x5c4 / +0x5c8: the current task's handle pair ('tskt'), -1 when the unit is idle (matches the game's idle worker count). +0x5f8 / +0x5fc: the order target's handle ('ordt'); a point target's object holds x at +0x60 and y at +0x70. Handles are not pointers: the objects that carry them are found only by searching memory, too slow for a key.
- Objects are 0x950 apart. Health: see "Found 2026-12-22" below.

## Trees and other destructables (same vtable exe+0x230da08, 0x210 long)
- +0x1b8 = exe+0x2339558 tells a destructable from a unit.
- +0x050 type id (reversed): LTlt (Lordaeron summer tree wall), YTct. Trees have T as the second letter and come in numbers.
- +0x04c: seen flag as for units (trees block sight, so only the front row of a forest is "seen").
- +0x160 points to the type's data for this one; x, y floats at +0x1c / +0x20 of it.
- +0x1c0: health (float, 50 for a summer tree); it goes down as workers chop, and a cut tree's object is freed soon after.

## Texts on the screen (vtable exe+0x23216b0, font strings)
- +0x088: place on the 0.8 x 0.6 interface: bottom, left, top, right.
- +0x118: text pointer (UTF-8, with |cAARRGGBB colour codes).
- Drawn only while +0x0e4 == 1 and its frame (+0x0d8) has byte +0x101 == 1. Hidden strings keep old text.
- Top bar: bottom 0.580; gold left 0.478, lumber 0.564, food 0.651, upkeep 0.724.
- Unit panel: name at about (0.103, 0.379), health "250 / 250" at (0.016, 0.214).
- Command card hotkey letters: rows bottom 0.120 / 0.076 / 0.032, columns left 0.622 / 0.666 / 0.708 / 0.753. Cell centres x 0.636 + 0.0435 c, y 0.113 - 0.044 r.
- Tooltip: left 0.49..0.62, bottom 0.13..0.5; title first ("Train Peon (|cffffcc00O|r)"), then the costs, then the description.
- Messages ("Not enough gold.", "... was defeated.", chat): bottom 0.16..0.55, left < 0.6.
- Idle workers count: bottom about 0.173, left 0.031.

## The game's dialogs (vtable exe+0x231a690)
- F10 menu, Victory / Defeat, Options, Alliances. Text pointer at +0x4c8 (hotkeys marked |CffffffffQ|R).
- Shown while byte +0x150 has bit 0x2 clear. Place at +0x1e0 (bottom, left, top, right).

## Camera (vtable exe+0x232cd78)
- Many model cameras share it; the game camera looks north (eye x == target x, eye y < target y), distance at +0x108 is over 900.
- Eye at +0x78, target at +0xc0.

## Minimap (screen, 16:9)
- u = height / 0.6, x0 = (width - 0.8 u) / 2. Centre x0 + 0.0790 u, bottom - 0.0783 u; 0.1421 u per 16218 world units on a 128 x 128 map. A click there moves the camera target there.

## Projection (clicking a unit on the screen)
- f = (width / 2) / tan(35 degrees); the centre is (width / 2, 0.4375 height); right = view x (0, 0, 1), up = right x view.

## Ground height (2026-12-14)
- Trees store no height (x, y only behind +0x160). The ground's height is the camera target's z (CAM +0xc0) when the camera looks at the spot, else a nearby unit's z. Lost Temple's starting plateau is at about 628, so z = 0 put clicks some 500 pixels low on a 4K screen.
- Haunted (ugol) and Entangled (egol) Gold Mines are player buildings standing on the neutral mine (ngol, owner 27), which stays in memory.
- A building's model catches clicks meant for a unit standing behind it (north of it on screen); a small drag box selects the unit, as the game's box prefers units.
- Unit +0x5f8: the order target handle; it changes on every new order, so comparing it before and after a click tells which unit took the order (the game keeps the selection by handle, not as pointers to the units: no 8-byte pointer to a selected unit exists).
- Tree +0x1e8: the ground height under the tree. A right click at a tree's foot counts as ground (a move); aim about 110 above it.
- F8 is not the idle worker key in this version (it selected the Tree of Life). The idle worker button above the minimap, where the count is drawn (left < 0.06, bottom 0.16 to 0.2), selects exactly one idle worker.
- Mining Peasants and Peons stay in the unit list while inside the mine, about 200 from its centre. Wisps sit inside their tree (distance 0) or 160 to 220 from an Entangled mine.

## Game files (campaign)
- Data\data is CASC (idx v7, BLTE chunks N/Z), as StarCraft II; `tools/casc.py` classifies all 75,000 blobs by their first bytes in about a minute. 466 are MPQ map archives (MPQ v1, 4 KB sectors, zlib), 164 of them with quests: every campaign map (Prologue, RoC, TFT, the Orc bonus campaign) in two versions, and a few custom maps.
- Campaign scripts are war3map.j (one Lua map). Quests use only the BJ calls: CreateQuestBJ, CreateQuestItemBJ, QuestSet(Discovered|Completed|Failed)BJ, QuestItemSetCompletedBJ, QuestItemSetDescriptionBJ, QuestMessageBJ. Message first lines: MAIN QUEST, OPTIONAL QUEST, MAIN QUEST UPDATE, ... COMPLETED, ... FAILED, MISSION FAILED, and "- objective" requirement lines.
- Pings: PingMinimapLocForForce with GetRectCenter(gg_rct_X) (Rect in CreateRegions), GetUnitLoc(gg_unit_X) (CreateAllUnits), or a udg_ point set just before.
- Reforged dialogue: SetDialogueSpeakerNameKey / SetDialogueTextKey on each gg_snd_; texts carry facial markup ["Happy" type=quad ...]...[/"Happy"].
- User slot: SetPlayerController(Player(n), MAP_CONTROL_USER); the Human campaign is Player(1), Orc04/05 Player(3).

## Found 2026-12-15 (campaign testing)
- Map edges: objects at exe+0x28690b0 hold the whole map as floats bottom, left, top, right at +0x0c (Prologue01: -4096, -8192, 8192, 8192). The minimap shows the whole map, its longer side filling the square, centred on the map's centre, not on 0, 0. tools/maprect.py lists them.
- Unit +0x40: the model in the world; 0 for a unit the map keeps out of play (a campaign's units waiting for their scene, +0x704 is then 1). A worker inside a gold mine may lack one too, but is busy.
- Fog: +0x4c bit 0x8000 is set when a unit you saw goes into the fog; a unit you have never seen has it clear. In Prologue02 every enemy in the black had it clear. The mod counts a thing as seen only within 1600 of your own (or shared-sight) units and buildings as well. Trees the same.
- A hero's panel: its own name ("Thrall") at bottom 0.103, "Level 2 Far Seer" under it at bottom 0.089.
- Tooltips: moving onto a button from an empty cell, the game waits a moment before the tooltip shows; between buttons it shows at once. The hotkey letters (see above) tell which cells hold a button.
- A leaderboard or timer ("Grunts Trained 2/5") is drawn with the dialog texts at the top right (left 0.742, bottom 0.54).
- Hero data: unit +0x730 points to the hero's data ("reHA", AHer reversed, at +0x70). In it: experience (int) +0x100, unspent skill points (int) +0x104, strength +0x108, agility (float) +0x118, mana max (float) +0x170. No level number: it follows from the experience (200, 500, 900, ... 5400). Checked 2026-12-15 in a skirmish (Blademaster learning Wind Walk, then going to level 2 with 322 xp); the older +0x178 / +0x1b4 / +0x128 readings were constants that happened to match in the campaign.
- Selection: a Shift box sent with the key code alone did not add to the selection; keys.down now sends the scan code too (to be confirmed).

## Testing the campaign without the game (tools/sim)
- `vgame.py` runs a mission's own script (war3map.j, through `jass.py`) in a small virtual game: units, areas, items, timers, quests, no fighting skill or pathing. `player.py <cache> [report.json]` plays every mission on it with the mod's real campaign and scanner code: it goes to the place the scanner says for each objective, does what the objective asks, and checks that the script marks it done; it also compares the mod's quest log with the script's after each step. `scanlist.py <cache>` pages through every scanner list (order, stops at both ends). `smoke.py <cache>` only runs each script for two minutes. The cache (maps from your own install, `data.py`) is never committed.
- Results: "right" the script completed it there; "right in its turn" the same once the steps before it were marked done; "along" it was completed while doing another; "wrong" the virtual player could not complete it there (often only its limits: transports, a certain hero, waves to survive); "unseen" it never got that far.

## Found 2026-12-21 (minimap, health)
- The minimap shows the map's playable area: the whole map (world.map_rect, from the terrain file war3map.w3e's place and size) less its border, whose width in tiles of 128 each side (left, right, bottom, top) is in war3map.w3i after the camera bounds. Centred, its longer side filling the square: side 0.13936 u, centre 0.07919 u right of the interface's left edge and 0.07606 u up from the bottom (u = height / 0.6). Checked against saved clicks on Lost Temple, Prologue01 and Human06: within 3 pixels on a 4K screen. src/mapindex.py, tools/w3iscan.py.
- The playable area is in memory as floats (bottom, left, top, right), but in plain blocks with no type, next to the lobby list's other maps' values (tools/playscan.py): not usable. Maps that share their edges are told apart by their camera limits (w3i, as left, bottom, right, top floats): the map being played has them in memory about 9 times, the lobby list's others 2 or 3.
- Unit health: not in the unit object, not within two pointer steps as a float, not scaled (Great Hall / Peon = 6), not XOR'd with one key (float or int), not next to a pointer back to the unit. Only the selected unit's panel text and a hero's maximum (hero data +0x128, float: 450 then 500 at level 2 for a Blood Mage) are readable. Next idea: follow the JASS native GetWidgetLife in the exe (tools/find_natives.py).
- Unit levels for creep camps: UnitBalance's "level" column (buttons.py, Book.level).

## Found 2026-12-22 (health, the game's clock)
- Unit health is in a small object of its own (vtable exe+0x2315480) that the unit names by a pair of ids: the unit's +0x2a0 (8 bytes; a sub-object with vtable exe+0x2339728 at +0x290 holds them at its +0x10) equals the object's +0x20. In that object, -0x20: health now, -0x18: 1.0, -0x10: the most (floats). The panel rounds up (41.54 is "42 of 500"). Checked on a damaged Watch Tower (Departures) and on every building and unit in sight (Great Hall 1500, War Mill 1000, Barracks 1200, Grunt 680...).
- The unit's other slots of that kind name other objects of the same vtable: a hero's mana at +0x7b0, ones whose most is 2048 (speeds?) or FLT_MAX (800 now: acquisition range?), (-0, 1000) ones. After loading a saved game, about 1 unit in 20 has +0x2a0 naming one of those, and its health in another slot (+0x3e0, +0x410) or nowhere in the unit at all (a Barracks' 1200/1200 was named only by an ability object 'Aque'). The mod takes another slot only when its most is the most of the others of the kind; else it does not tell the health.
- Neighbouring units are 0x950 apart: +0xbf0 of one is +0x2a0 of the next (not its own).
- The game's clock: exe+0x3023cf0, uint32, milliseconds of play since the map began. It stops while the game is paused (the F10 menu in a game against the computer; checked: no change in 5 s with the menu open, 1000 per second without). A saved game loaded goes on from the time it was saved (Departures, about 1,709,000). Other counters (exe+0x2f37eb8, +0x2ff8c84, +0x301a770) do not stop in the menu.
- The quest log (what F9 shows): a quest (CreateQuest) is an object with vtable exe+0x277b7b8, 0xd0 long, the agent base (exe+0x230da08) at +0x20 and its handle number at +0x18. +0x58: flags, 1 completed (seen: a main quest told 0x16, the same completed 0x17; the bits 2, 4, 0x10 are required, discovered and enabled in an order not worked out, 8 is likely failed). +0x78 title, +0x90 description, +0xa8 icon path: each a small text object (vtable exe+0x230d3f0) whose +0x10 points to a string node (vtable exe+0x230d340) with the UTF-8 characters' pointer at +0x38. An objective (QuestCreateItem): vtable exe+0x277b588, +0x58 1 when done, +0x60 its text; it holds no pointer to its quest (matched by text). Checked on Departures: Build a base 0x17 with its four objectives done, Rescue Grommash 0x16 with Find Grommash not done. The natives' code (QuestSetDiscovered...) has no plain references to their names in the exe, so the bits were not read from it.
