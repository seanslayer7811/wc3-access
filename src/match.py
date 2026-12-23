"""Gameplay keys in a match, from outside the game: the DoW / StarCraft II Access scanner, status
keys, the camera and clicks. Everything is read from the game's memory (world.py, read-only);
the game gets only mouse clicks and its own keys.

  Alt+Down / Up          the map's bases (B1 your main first): camera there, its gold mine picked
  arrows, Shift+arrows   the map cursor (cursor.py): a square, five; M A P order there
  Ctrl+Page Down / Up    scanner category: Units, Buildings, Enemies, Resources, Creeps,
                         Neutral, Items, and Allies and Objectives in the campaign. Only what the game shows you: units in sight, enemy
                         buildings where last seen, trees you have explored; gold mines and
                         neutral buildings are on the minimap from the start.
  Shift+Page Down / Up   subcategory (All, then each kind)
  Page Down / Up         next / previous thing, nearest to your main first
  Ctrl+Home / End        first / last thing
  End                    camera to the pick (a click on the minimap)
  Home                   select the pick (yours by name; others while in sight)
  [ / ]                  left / right click on the pick (select it / order the selection there);
                         hold Shift to queue the order
  Ctrl+F2                gold, lumber and food; Ctrl+Shift+F2 also upkeep and help
  Ctrl+F3                select all your army (then Ctrl+number makes a group); Shift: say it
  Ctrl+number / number   (the game's control groups) the group's units and where are said
  Ctrl+F4                food and upkeep
  Ctrl+F5                the last message again; again: the one before (Shift: forward)
  Ctrl+F6                information on the pick or the selection
  Ctrl+F7                campaign: your open objectives (Shift: all, with the finished ones)
  Ctrl+F8                idle workers
  Ctrl+Shift+R           gold, lumber, food, upkeep
  Ctrl+Shift+S           the selected unit's panel
  Ctrl+Shift+U / B / E   your units / your buildings / enemies seen
  Ctrl+Shift+O           the pick again        Ctrl+Shift+K   where the camera is
  Ctrl+Shift+J           repeat
  Ctrl+Shift+I           idle workers
  Ctrl+Shift+C           your army: how many of each kind, and where
  Ctrl+Shift+M           the last game messages (each new one is said by itself)
  Selection changes ("Peon, health 250 of 250"), game messages, your units ready and lost,
  buildings placed, enemy kinds seen for the first time, enemies at your base and food capped
  are said by themselves. The game's own dialogs
  (F10 menu, Victory / Defeat) are read when they open: Up / Down, Enter presses.
  Enter                  menu of the pick (yours) or of the selection: its command card
  Enter on something not yours (enemy, gold mine, trees, item): orders for your selection
                         (gold mine, trees: first "Gather with the nearest idle worker")
                         there (right click, attack move, move, patrol)
  \\                      your worker nearest the pick (or your main) and its build list;
                         choosing a building: Ctrl+Down / Up free spots, Enter builds
  Shift+Enter            the game's chat (every key goes to the chat until Enter or Escape)
"""
import json
import math
import os
import re
import struct
import threading
import time

import gamemem
import keyhook
import keys
from cardmenu import CardMenu
from cursor import MapCursor
import campaign
from questscript import BUILD, KILL
import gamewin
import mouse
import paths
import speech
import world as W
from log import log

VK_PRIOR, VK_NEXT, VK_END, VK_HOME = 0x21, 0x22, 0x23, 0x24
VK_OEM_4, VK_OEM_6 = 0xDB, 0xDD        # [ ]
VK_OEM_5 = 0xDC                          # \ (below Enter)
VK_PAUSE, VK_F10, VK_ESCAPE = 0x13, 0x79, 0x1B
# Shift, Control, Alt, Caps Lock, Insert, the Windows keys, Apps, Num Lock, Scroll Lock.
PAUSE_PASS = {0x10, 0x11, 0x12, 0x14, 0x2D, 0x5B, 0x5C, 0x5D, 0x90, 0x91}
VK_P = 0x50
CTRL_SHIFT_KEYS = {ord(c): c for c in "RSUBEOKJMIC"}
VK_F2 = 0x71
# The game's prompt after an order key (English, Polish).
TARGET_MSG = re.compile(r"\s*(?:Select Target|Wybierz cel)\b", re.I)
# The minimap on the screen, in units of u (the screen's height / 0.6): its centre right of
# the 0.8 u interface's left edge and up from the bottom, and its square's side. The square
# shows the map's playable area, centred, its longer side filling it (mapindex.py).
MM_CX, MM_CY, MM_SIDE = 0.07919, 0.07606, 0.13936
MM_MODEL = 2                 # the saved minimap offsets of other reckonings are not used
CTRL_F_KEYS = {0x71: "F2", 0x72: "F3", 0x73: "F4", 0x74: "F5", 0x75: "F6", 0x76: "F7", 0x77: "F8"}

TEXT_LANG = ["enUS"]         # the game's text language (campaign.text_language)


def plural(name):
    """'Gnoll Poacher' -> 'Gnoll Poachers' (the last word: Harpies, Wolves, Footmen). In
    another language than English the name as the game writes it ("2 Siepacz")."""
    if not TEXT_LANG[0].startswith("en"):
        return name
    head, _, last = name.rpartition(" ")
    low = last.lower()
    if low in ("magi", "children", "men", "people") or low.endswith("men"):
        word = last
    elif low.endswith("man"):
        word = last[:-3] + "men"
    elif low.endswith("f") and low not in ("chief", "reef"):
        word = last[:-1] + "ves"
    elif low.endswith("y") and low[-2:-1] not in "aeiou":
        word = last[:-1] + "ies"
    elif low.endswith(("s", "x", "ch", "sh")):
        word = last + "es"
    else:
        word = last + "s"
    return f"{head} {word}" if head else word


# Scanner entries that are only a place: what Home, Enter and End say about them.
PLACE_WORDS = {b"strt": "A start position", b"gone": "Its gold mine collapsed",
               b"home": "Your main, no gold mine", b"camp": "A cleared creep camp"}
CAMP_LINK = 600              # creeps this near each other at the start are one camp
CAMP_JOIN = 900              # creeps that appear later this near a camp's home join it

TOWN_HALLS = {b"htow", b"hkee", b"hcas", b"ogre", b"ostr", b"ofrt", b"unpl", b"unp1", b"unp2",
              b"etol", b"etoa", b"etoe"}
CATEGORIES = ["Units", "Buildings", "Enemies", "Resources", "Creeps", "Neutral", "Items"]
CAMPAIGN_CATEGORIES = CATEGORIES + ["Objectives"]
CAMPAIGN_CATEGORIES_ALLIES = CATEGORIES + ["Allies", "Objectives"]
WORKERS = {b"hpea", b"opeo", b"uaco", b"ewsp"}
# Your buildings by what they are for (the Buildings sub-lists).
UNIT_MAKERS = {b"hbar", b"harm", b"hars", b"hgra", b"halt", b"obar", b"osld", b"obea", b"otto",
               b"oalt", b"usep", b"utod", b"uslh", b"ubon", b"uaod", b"eaom", b"eaow", b"eaoe",
               b"edos", b"eate"}
UPGRADERS = {b"hbla", b"hlum", b"ofor", b"ugrv", b"edob"}
TOWERS = {b"hwtw", b"hgtw", b"hctw", b"hatw", b"owtw", b"otrb", b"uzg1", b"uzg2", b"etrp"}
FOOD = {b"hhou", b"otrb", b"uzig", b"uzg1", b"uzg2", b"emow"}
GATHERERS = WORKERS | {b"ugho"}     # ghouls gather lumber but fight too: in the Army list
SIGHT = 900             # world units: what your units and buildings surely see around them
TREE_CELL = 512         # trees are told in groups of this square
EXPLORE_CELL = 256      # the explored map: squares this big
SELECT_MAX = 24         # the most units one selection holds (12 before patch 3.0)
AT_BASE = 1400          # world units: "at B3" within this of the base's gold mine

FOV_TAN = math.tan(math.radians(35))   # half of the 70 degree field of view, across the width
# How much of the screen's height the game's 3D view takes (the rest is under the bottom
# panel): its middle is half of that, and the view's height scales with it. 0.875 was taken
# from the game the mod was first made on; 0.815 measured on Reforged's own interface at
# 1920 x 1080 (feet 30 pixels higher than 0.875 puts them: a tight box missed a Grunt on a
# Circle of Power and took the circle). The one that works is learned from a selection
# (select_unit) and kept in VIEW_FILE.
VIEW_SHARES = (0.875, 0.815)
VIEW_FILE = "view.json"


def compass(dx, dy):
    a = math.degrees(math.atan2(dy, dx)) % 360
    names = ["east", "north-east", "north", "north-west", "west", "south-west", "south", "south-east"]
    return names[int((a + 22.5) // 45) % 8]


BEEN_THERE = 500            # your units this near a place of an objective have been there
OBJECTIVE_GUARD = 900       # enemies this near a place an objective names are part of it


def _helper(t):
    """A unit the map's script uses unseen (its name in capitals, "CONVERSIONMAN"): not news."""
    return len(t.name) > 3 and t.name.isupper() and " " not in t.name


def tree_cell(x, y):
    """The square a tree is told in."""
    return int(x // TREE_CELL), int(y // TREE_CELL)


def same_thing(a, b):
    """Is a (of the list as it is now) the thing b was?"""
    if a.kind == W.KIND_TREE or b.kind == W.KIND_TREE:     # the same square, though a tree was cut
        return a.kind == b.kind and tree_cell(a.x, a.y) == tree_cell(b.x, b.y)
    return a.addr == b.addr and bool(
        b.addr or (a.name == b.name and abs(a.x - b.x) < 1 and abs(a.y - b.y) < 1))


class Match(CardMenu, MapCursor):
    def __init__(self, pid, menus):
        self.pid, self.menus = pid, menus
        self.proc = gamemem.Process(pid)
        self.world = W.World(self.proc)
        TEXT_LANG[0] = campaign.text_language(campaign.game_dir(pid) or "")
        log(f"TEXT language {TEXT_LANG[0]}")
        self.stop_ev = threading.Event()
        self.active = False          # a match is on
        self.me = None
        self.main = (0.0, 0.0)       # your first town hall
        self.cat_now = "Units"        # the scanner's category
        self.cat_total = 0           # how many in it, all its sub-lists together
        self.message_times = []      # (when, text) of the game's messages, newest last
        self._pathing_busy = False   # the pathing grid is being searched for
        self._pathing_next = 0.0     # not before then (after a search found none)
        self.base_index = -1         # Alt+Down / Up: the base told last
        self._army_busy = False      # Ctrl+F3 is selecting the army
        self.sel_known = None        # (units the mod selected, the panel then)
        self.groups = {}             # control group number -> unit addresses (None: not known)
        self.sub = 0
        self.index = -1
        self.items = []              # (base label or None, Thing, kind name)
        self.pick = None
        self.last = ""
        self.mines = []              # gold mines, nearest to your main first
        self.bases = []              # the bases: gold mines, and start positions with none
        self.enemy_buildings = {}    # addr -> Thing last seen (buildings stay where seen)
        self.cal = [0.0, 0.0]        # learned minimap offset in pixels
        self._cam_edge = None        # (wanted x, y, camera x, y) where the camera stops short
        self._mm_samples = ([], [])  # (world, pixel) of minimap clicks, each way, this map
        self.game_target_at = 0.0    # when the game last said "Select Target" (an order key)
        self.cutscene = False        # a campaign cutscene plays: no news until it ends
        self._cut_votes = 0
        speech.quiet = lambda: self.cutscene
        self._cal_rect = None        # the map edges the offset was learned on
        self._play = None            # the playable area the minimap shows (mapindex.py)
        self._play_for = None        # (map edges, campaign map, maps read) it was found for
        self.chat = False            # the game's chat box is open
        self.sel_name = ""           # the selection's name last said
        self.hero_names = {}         # unit address -> a hero's own name, learned from the panel
        self._watching = False       # the selection and news thread runs
        self._begin_lock = threading.Lock()
        self._cam_lock = threading.Lock()
        self._begun_at = 0.0
        self.left_at = 0.0           # when you quit the match from the game's menu
        self.leaving = False         # quitting: the match's things are going away, say nothing
        self.restarting = False      # Restart Mission: loading the match again
        self.dialog_pressed = (0.0, "")   # (when, text) of the dialog entry Enter last pressed
        self.gathering = {}          # worker addr -> ("mine", mine addr) or ("tree", tree cell)
        self.last_seen = {}          # addr -> the thing as you last saw it (not yours)
        self.neutral_seen = set()    # hostile neutral buildings seen once
        self.camps = []              # creep camps (creep_camps): their creeps, home, level
        self._tree_index = (None, {})
        self.messages = []           # game messages said, newest last
        self.mines_seen = set()      # gold mines you have seen
        self.mines_ever = {}         # every gold mine known this match: addr -> (x, y)
        self.explored = set()        # explored squares (EXPLORE_CELL)
        self._explored_from = set()
        self.visited = set()         # buildings and bases one of your units stood by (visit_key)
        self.known = None            # your things last second, for the news
        self.beginning = False       # a restarted match: waiting to know which player is you
        self.campaign = campaign.Campaign(pid)   # the campaign map's quests (Objectives)
        self._identify_at = 0.0
        self._identified = None      # the campaign map already announced
        self.been = {}               # objective -> its places your units have been to
        self.enemy_kinds = set()
        self.foes_seen = {}        # enemies and creeps in sight lately: addr -> (thing, when)
        self.queues = {}
        self.raid_said = 0.0
        self.food_capped = False
        self.f5_at = 0.0
        self.f5_index = 0
        self.dialog = []             # the game's own dialog drawn now: [(addr, rect, text)]
        self.paused = False          # the mod's pause: the game's menu open, kept quiet (toggle_pause)
        self.board = []              # a mission's counters at the top right ("Grunts Trained 2/5")
        self._board_said = []
        self.dialog_index = 0
        self.card_init()
        self.cursor_init()

    # ------------------------------------------------------------ life
    def start(self):
        threading.Thread(target=self._watch, name="match", daemon=True).start()
        # The campaign maps' catalog: read (or built, the first time: about a minute of hard
        # work) now in the menus, not when a match begins. Built at the start of an online
        # match, it slowed every key and held back the enemy news for that minute.
        self.campaign.start_loading()

    def stop(self):
        self.stop_ev.set()

    def _watch(self):
        """Starts the world reader when a match begins (no menu page for a few seconds)."""
        searching = None
        off_since = None
        while not self.stop_ev.is_set():
            in_menu = self.menus.menu or not self.menus.connected
            off_since = None if in_menu else (off_since or time.time())
            if off_since and time.time() - off_since > 1.0 and searching is None:
                searching = threading.Event()
                threading.Thread(target=self.world.run, args=(searching,), name="world", daemon=True).start()
                threading.Thread(target=self._begin, name="begin", daemon=True).start()
                if not self.active:
                    # A Battle.net match found or a game started: its loading screen has no
                    # menu (keys there said only "Nothing to select").
                    speech.speak("Loading the match", interrupt=False)
            if in_menu and searching is not None and time.time() - self.menus.state_changed > 3:
                searching.set()
                searching = None
                if self.active:
                    log("MATCH over (menus again)")
                self.active = False
                self.world.hurry = True       # the next match loads: search at full speed
                self.leaving = False
                self.restarting = False
                self.me = None
                self.world.eye_owners = None
                self.dialog = []
                self._reset_match_memory()
                self.mines_seen = set()
                self.explored = set()
                self._explored_from = set()
                self.visited = set()
                self.known = None
                self.enemy_kinds = set()
                self.foes_seen = {}        # enemies and creeps in sight lately: addr -> (thing, when)
                self.menu_items = None
                self.targeting = None
                self.enemy_buildings = {}
                self.world.camera_addr = 0
                self.cutscene = False
                speech.release()
                self.world._fonts = {}
                self.world.ready.clear()
            self.stop_ev.wait(0.5)

    def _begin(self, delay=0.0, force=False):
        time.sleep(delay)
        if not self.world.ready.wait(60):
            return
        with self._begin_lock:
            if not force and self.active and time.time() - self._begun_at < 20:
                return                        # started a moment ago by the other path
            self._begin_now()
            self._begun_at = time.time()

    def _begin_now(self):
        me = None
        self.leaving = False
        t_end = time.time() + 90
        while time.time() < t_end:
            if self.stop_ev.is_set() or (self.menus.connected and self.menus.menu):
                self.beginning = False
                self.restarting = False
                return                    # back in the menus (you quit): no match to begin
            things = self.world.snapshot()
            me = self.world.local_player(things)
            if me is not None:
                break
            time.sleep(0.3)               # the world search finds them: looked at often
        self.beginning = False
        if me is None:
            log("MATCH no units of yours found")
            self.restarting = False
            return
        self.me = me
        self.world.eye_owners = {me}
        halls = [t for t in things if t.owner == self.me and t.tid in TOWN_HALLS]
        first = halls[0] if halls else next((t for t in things if t.owner == self.me), None)
        self.main = (first.x, first.y) if first else (0.0, 0.0)
        # A campaign map is told before anything is said, so its fog rules and its allies
        # hold from the first word (the catalog comes from its cache in a moment).
        self.campaign.start_loading()
        self.campaign.loaded.wait(2)
        self._identify_at = 0.0
        self._campaign_check(things)
        # Read again now your eyes are known: only what they see counts as seen.
        self.world.eye_owners = self._eye_owners()
        if self.campaign.map is None and not self.world.camera():
            if not self._wait_for_start():
                self.restarting = False
                return                    # back to the menus while it loaded
            self._kill_quiet = time.time() + 6
            self.foes_seen = {}
        things = self.world.snapshot()
        self._explore(things)
        self.mines = self._known_mines(things, every=True)
        # Creep camps as they stand at the start, every creep at home.
        self.camps = []
        self._update_camps()
        self.active = True
        self.restarting = False
        self.world.hurry = False          # a match is on: the searches give the game way
        if not self._watching:
            self._watching = True
            threading.Thread(target=self._selection_watch, name="selection", daemon=True).start()
        log(f"MATCH you are player {self.me}, main at {self.main[0]:.0f},{self.main[1]:.0f}, {len(self.mines)} gold mines")
        self.recentre("the match started")
        if self.campaign.map is None:
            speech.speak(f"In a match. {len(self._base_list(self.mines))} bases. Control Page Down for the scanner.")
        # The match's panel, command card and tooltip texts are new: found in the
        # background now, so the first menu does not wait for them.
        self.world.refresh_text_areas_soon(delay=1.0, every=0)
        # Objects of the last match can linger in memory for a moment: search again soon.
        self.world.want_full = True

    def _wait_for_start(self):
        """The loading screen ("Press any key to continue"): the map is loaded, but the
        match begins when the game's camera does. "In a match" is said then, not before.
        (The game also clears the creeps at unused start positions then: not kills.)"""
        log("MATCH loaded; waiting for the game to begin (no camera yet)")
        t0 = time.time()
        told = False
        while not self.stop_ev.is_set() and time.time() - t0 < 900:
            if self.menus.menu and self.menus.connected:
                return False                  # back to the menus
            if self.world.recheck_camera() and self.world.camera():
                log(f"MATCH began after {time.time() - t0:.1f} s")
                return True
            if not told and time.time() - t0 > 3:
                speech.speak("Loaded. Press any key to start", interrupt=False)
                told = True
            time.sleep(0.2)
        return not self.stop_ev.is_set()

    @staticmethod
    def _message_zone(r):
        """Game messages: errors in the middle, chat and game news on the left, above the
        bottom panel and below the top bar; not the tooltip, the card or the panel."""
        bottom, left, top, right = r
        if not (0.16 < bottom < 0.55) or right <= left:
            return False
        if left < 0.06 and bottom < 0.2:
            return False          # the idle workers count above the minimap
        if right - left < 0.2:
            return False          # floating labels over the map ("1/5" over a gold mine)
        if 0.49 < left < 0.62 and right <= 0.81:
            return False          # the command card's tooltip
        return left < 0.6

    # ------------------------------------------------------------ the game's dialogs
    @staticmethod
    def _dialog_label(t):
        m = re.search(r"\|[cC][0-9a-fA-F]{8}(.)\|[rR]", t)
        label = W.strip_colours(t).strip()
        return f"{label}, key {m.group(1).upper()}" if m else label

    @staticmethod
    def _quits(t):
        """A dialog entry that leaves the match: Quit Mission, Exit Game, Disconnect..."""
        t = W.strip_colours(t).strip().lower()
        return t == "exit" or t.startswith(("quit", "exit game", "disconnect", "leave game", "surrender"))

    def _dialog_check(self):
        """The game's own dialogs (F10 menu, Victory / Defeat): said when they open; while
        one is open Up / Down go through its texts and Enter clicks one."""
        drawn = [(a, r, t) for a, r, t in self.world.dialog_now() if r[0] > 0.16]
        # A leaderboard or timer at the top right is no dialog: it waits for nothing, and
        # taking the keys for it would leave you stuck. Its changes are said instead.
        board = lambda r: r[1] > 0.6 and r[0] > 0.45          # the top right corner
        self._board_check([W.strip_colours(t).strip() for _, r, t in drawn if board(r)])
        items = [(a, r, t) for a, r, t in drawn if not board(r)]
        names = [t for _, _, t in items]
        if names == [t for _, _, t in self.dialog]:
            self.dialog = items          # places may move a little
            return
        was = self.dialog
        self.dialog = items
        if self.paused:
            if items:
                log(f"DIALOG (paused) {'. '.join(self._dialog_label(t) for t in names)}")
                return
            log("DIALOG closed: the pause is over")
            self.paused = False
            speech.speak("Playing", interrupt=True)
            return
        if not items:
            log("DIALOG closed")
            when, pressed = self.dialog_pressed
            if time.time() - when < 4 and pressed.startswith("restart"):
                # Restart Mission (its dialog also lists Quit and Exit: not quitting).
                self._restarting("Restart Mission pressed")
                return
            if any(self._quits(t) for _, _, t in was):
                # Closed from a menu that quits (its key, Q or X, pressed in the game): the
                # match may be ending.
                self.left_at = max(self.left_at, time.time() - 1)
            return
        self.card_abort = True            # a button read behind stops: the dialog gets the mouse
        keyed = [i for i, (_, _, t) in enumerate(items) if re.search(r"\|[cC][0-9a-fA-F]{8}.\|[rR]", t)]
        self.dialog_index = keyed[0] if keyed else 0
        text = ". ".join(self._dialog_label(t) for t in names)
        log(f"DIALOG {text}")
        plain = [W.strip_colours(t).strip().lower() for t in names]
        if any(t.startswith("waiting for host") for t in plain):
            # A Warcraft III bug, mostly after F10 Restart in a game against the computer:
            # the game never comes back.
            stop = [i for i, t in enumerate(plain) if t.startswith("disconnect")]
            if stop:
                self.dialog_index = stop[0]
            speech.speak("Waiting for host. The game has stopped; this is a Warcraft III fault, "
                         "most often after Restart Mission. Disconnect is selected: press Enter, "
                         "then start a new game from the menus.", interrupt=True)
            return
        speech.speak(f"{text}. Up and Down to move, Enter to press.", interrupt=True)

    def _board_check(self, texts):
        texts = [t for t in texts if t]
        if texts == self.board:
            return
        new = [t for t in texts if t not in self.board]
        self.board = texts
        # A countdown changes every second: said only when it first shows.
        said = [self.board_line(t) for t in new
                if not (re.search(r"\d+:\d\d", t) and any(re.sub(r"[\d:]", "", t) == re.sub(r"[\d:]", "", o)
                                                        for o in self._board_said))]
        self._board_said = list(texts)
        if said:
            log(f"BOARD {'. '.join(said)}")
            speech.speak(". ".join(said), interrupt=False)

    @staticmethod
    def board_line(t):
        """"Grunts Trained 2/5" -> "Grunts Trained 2 of 5"."""
        return re.sub(r"(\d+)\s*/\s*(\d+)", r"\1 of \2", t)

    # ------------------------------------------------------------ pause
    @staticmethod
    def _pause_key(vk, ctrl, shift, alt):
        """Pause (Fn+P on many laptops), or Ctrl+Shift+P."""
        return not alt and (vk == VK_PAUSE and not ctrl and not shift or ctrl and shift and vk == VK_P)

    # While paused: what only reads the game (the scanner, the map cursor, the bases, the
    # status keys). Not what clicks, moves the camera or presses the game's keys: the
    # game's menu is over the view and would take them.
    PAUSE_CTRL_F = {0x71, 0x73, 0x74, 0x75, 0x76, 0x77}     # F2, F4, F5, F6, F7, F8

    def _pause_allows(self, vk, ctrl, shift, alt):
        if vk in (VK_PRIOR, VK_NEXT):
            return True
        if vk in (VK_HOME, VK_END):
            return ctrl                   # the first / last entry; not select or camera
        if alt:
            return vk in (0x26, 0x28) and not ctrl and not shift
        if vk in (0x25, 0x26, 0x27, 0x28, 0x08, 0xBF):
            return True                   # the map cursor: arrows, Backspace, /
        if ctrl and vk in self.PAUSE_CTRL_F:
            return True
        if ctrl and vk == 0x72:
            return shift                  # Ctrl+Shift+F3 says the army; Ctrl+F3 selects it
        return ctrl and shift and vk in CTRL_SHIFT_KEYS

    def toggle_pause(self):
        """The game paused for a look around: its menu (F10) opened, which stops a game
        against the computer, and kept quiet; the scanner and the map cursor go on. Again,
        or Escape: the menu closed and the game goes on."""
        if self.paused:
            self.paused = False
            if self.dialog:
                self._press_bare(VK_ESCAPE)   # closes the game's menu
            log("PAUSE over")
            self.say("Playing", remember=False)
            return
        if self.dialog:
            self.say("A game dialog is open: close it first", remember=False)
            return
        if self.menu_items is not None or self.targeting is not None:
            self.say("Close the menu first", remember=False)
            return
        self.paused = True
        self.say("Paused. The scanner, the map cursor and the status keys work. "
                 "Pause or Control Shift P to play on", remember=False)

        def check():
            # The menu must show (it is what pauses the game): else no pause. And the game's
            # clock must stand (a game with other people goes on behind the menu).
            time.sleep(1.5)
            ms = self.world.game_ms()
            time.sleep(0.5)
            if self.paused and not self.dialog:
                self.paused = False
                log("PAUSE failed: the game's menu did not open")
                self.say("The game's menu did not open: not paused", remember=False)
                return
            later = self.world.game_ms()
            if self.paused and ms is not None and later is not None and later - ms > 250:
                log(f"PAUSE: the clock goes on ({later - ms} ms in half a second)")
                self.say("The game goes on behind its menu: a game with other people does not "
                         "pause. Pause again to close the menu", remember=False)
        self._press_bare(VK_F10, then=check)
        log("PAUSE: the game's menu opened")

    @staticmethod
    def _press_bare(vk, then=None):
        """vk for the game once Control, Shift and Alt are let go (from Ctrl+Shift+P the
        game would get Ctrl+Shift+F10 or Ctrl+Shift+Escape, which its menu ignores), as a
        keyboard sends it (scan code and all). Then then(), on the same thread."""
        def run():
            end = time.time() + 3
            while time.time() < end and any(keyhook.is_down(m) for m in (0x10, 0x11, 0x12)):
                time.sleep(0.02)
            keys.down(vk)
            time.sleep(0.03)
            keys.up(vk)
            if then:
                then()
        threading.Thread(target=run, name="pause key", daemon=True).start()

    def dialog_key(self, vk):
        n = len(self.dialog)
        if vk in (0x26, 0x28):
            self.dialog_index = (self.dialog_index + (1 if vk == 0x28 else -1)) % n
        elif vk == VK_HOME:
            self.dialog_index = 0
        elif vk == VK_END:
            self.dialog_index = n - 1
        elif vk in (0x0D, 0x20):
            a, r, t = self.dialog[self.dialog_index]
            sc = self._screen()
            if sc:
                left, top, w, h, u, x0 = sc
                # Noted before the click: the dialog can close (and be seen closed by the
                # watch) before the click returns.
                self.dialog_pressed = (time.time(), W.strip_colours(t).strip().lower())
                if not self.tap(x0 + (r[1] + r[3]) / 2 * u, top + h - (r[0] + r[2]) / 2 * u):
                    self.dialog_pressed = (0.0, "")
                    return
                log(f"CLICK dialog {W.strip_colours(t)}")
                if self._quits(t):
                    self.left_at = time.time()
                self.say(self._dialog_label(t), remember=False)
            return
        _, _, t = self.dialog[self.dialog_index]
        warn = ""
        if W.strip_colours(t).strip().lower().startswith("restart mission"):
            warn = (". Warning: in games against the computer, Warcraft III often hangs on "
                    "Waiting for host after a restart; Quit Mission and a new game is safer")
        self.say(f"{self._dialog_label(t)}, {self.dialog_index + 1} of {n}{warn}", remember=False)

    def _restarting(self, why, say=True):
        """Restart Mission: the match loads again. Its old things go, and the new match is
        found and begun as at the start (its loading screen, then "In a match"). say:
        False when a restart is only likely (the menus may still come: then nothing)."""
        log(f"MATCH restarting ({why})")
        if say:
            speech.speak("Restarting the mission. Loading the match", interrupt=True)
        self.restarting = True
        self.leaving = False
        self.beginning = True             # no news until the new match is known
        self.world.hurry = True
        self.left_at = 0.0
        self.dialog = []
        self._reset_match_memory()
        self.world.forget_match()
        threading.Thread(target=self._begin, args=(3.0, True), name="begin", daemon=True).start()

    def _news(self):
        """Said by itself, about once a second: your units ready and lost, buildings placed,
        enemy kinds seen for the first time, enemies at your buildings, food capped."""
        if self.leaving and not self.restarting and time.time() - self.left_at > 6 \
                and not (self.menus.connected and self.menus.menu):
            # "You quit", but no menus came: the game restarted the mission (its R key, or
            # a load) and a new match is loading.
            self._restarting("left the match but no menus came", say=False)
            return
        if self.beginning:
            return
        # Hidden units too: one that goes out of play for a while (in a burrow or a
        # transport) is not lost.
        self.world.eye_owners = self._eye_owners()
        things = self.world.snapshot(hidden=True)
        self._explore(things)
        self._note_seen(things)
        self._remember_enemy_buildings(things)
        self._track_gathering(things)
        self._campaign_check(things)
        self.objectives_seen(things)
        mine = {t.addr: t for t in things if t.owner == self.me}
        say = []
        if self.known and len(self.known) >= 3:
            gone = sum(1 for a, t in self.known.items() if a not in mine or mine[a].tid != t.tid)
            if gone >= 0.7 * len(self.known) and time.time() - self.left_at < 20:
                # You quit: the match is being taken down, and the menus come next.
                log(f"MATCH ending (you quit; {gone} of {len(self.known)} gone)")
                self.leaving = True
                self.beginning = True             # no news while it goes
                self.known = None
                return
            if gone >= 0.7 * len(self.known):
                # Nearly all of yours vanished at once: a restart or a loaded game, not a battle.
                log(f"MATCH restarted or loaded ({gone} of {len(self.known)} gone)")
                self._reset_match_memory()
                self.beginning = True             # no news until it is known which player is you
                self.world.want_full = True       # new objects: search all memory again soon
                threading.Thread(target=self._begin, args=(4.0, True), name="begin", daemon=True).start()
                return
        alive = {t.addr: t for t in things}
        ready, upgraded = [], []
        if self.known:                    # not the first look at a match: say what changed
            for a, t in mine.items():
                old = self.known.get(a)
                if old is not None and old.tid != t.tid:
                    # The same unit as another kind: an upgrade (Town Hall to Keep) or a form.
                    say.append(f"{old.name} upgraded to {t.name}" if t.kind == W.KIND_BUILDING
                               else f"{old.name} became {t.name}")
                    upgraded.append(a)
                elif old is None:
                    if t.kind == W.KIND_BUILDING:
                        say.append(f"{t.name} placed")
                    else:
                        say.append(f"{t.name} ready")
                        ready.append(t)
            for a, t in self.known.items():
                if a not in mine and not (a in alive and alive[a].tid == t.tid):
                    say.append(f"{t.name} {'destroyed' if t.kind == W.KIND_BUILDING else 'lost'}")
        self.known = mine
        try:
            self.queue_tick(things, ready, upgraded)
        except Exception as e:
            log(f"QUEUE tick failed: {e!r}")
        # Enemies and creeps in sight a moment ago that are gone now: killed (one that walks
        # into the fog stays in memory, so only the dead go).
        now_t = time.time()
        for a, (t, when) in list(self.foes_seen.items()):
            u = alive.get(a)
            if u is None or u.tid != t.tid:
                if u is None and now_t - when < 3 and now_t > getattr(self, "_kill_quiet", 0):
                    kind = "destroyed" if t.kind == W.KIND_BUILDING else "killed"
                    say.append(f"{'Enemy ' if t.owner != W.NEUTRAL_HOSTILE else ''}{t.name} {kind}")
                del self.foes_seen[a]
            elif now_t - when > 30:
                del self.foes_seen[a]
        if self.campaign.catalog is None and self.campaign._loading:
            enemies = []          # allies are not known yet: say no enemies rather than wrong ones
        else:
            enemies = [t for t in things if self.is_enemy(t.owner) and t.seen and t.in_play]
        foe_addrs = {e.addr for e in enemies}
        for t in things:
            if t.seen and t.in_play and t.kind != W.KIND_ITEM and not _helper(t) and (
                    t.owner == W.NEUTRAL_HOSTILE or t.addr in foe_addrs):
                self.foes_seen[t.addr] = (t, now_t)
        for t in enemies:
            if _helper(t):
                continue
            if t.tid not in self.enemy_kinds:
                self.enemy_kinds.add(t.tid)
                say.append(f"Enemy {t.name} spotted, {self.where(t.x, t.y)}")
        homes = [t for t in mine.values() if t.kind == W.KIND_BUILDING]
        raiders = [e for e in enemies if e.kind != W.KIND_BUILDING
                   and any(e.dist(h.x, h.y) < 1000 for h in homes)]
        if raiders and time.time() - self.raid_said > 20:
            self.raid_said = time.time()
            say.append(f"{len(raiders)} enemies at your base, {self.where(raiders[0].x, raiders[0].y)}")
        food = self.world.top_bar().get("food", "")
        m = re.match(r"(\d+)/(\d+)", food)
        capped = bool(m) and int(m.group(1)) >= int(m.group(2)) > 0
        if capped and not self.food_capped:
            say.append(f"Food capped, {m.group(1)} of {m.group(2)}")
        self.food_capped = capped
        # The same news more than once: one item with its count ("3 Enemy Footman killed").
        counted = {}
        for x in say:
            counted[x] = counted.get(x, 0) + 1
        say = [x if n == 1 else f"{n} {x}" for x, n in counted.items()]
        if len(say) > 4:
            say = say[:4] + [f"and {len(say) - 4} more"]
        if say:
            text = ". ".join(say)
            speech.speak(text, interrupt=False)
            log(f"NEWS {text}")

    SCAN_NEWS = ("Creeps", "Neutral", "Items", "Resources", "Enemies", "Allies")

    def _scanner_news(self):
        """What comes into the scanner, said once with its category: "New in Neutral:
        Goblin Merchant, at B2, k7". Creep camps, neutral buildings, items on the ground,
        gold mines, enemy buildings, allies' buildings and heroes. Enemy units have their own
        news (a kind spotted), your units theirs (ready); quests the game says itself. What
        the scanner holds when a match is first looked at (or the campaign map is told, its
        explored ground back) is taken in quietly."""
        if self.beginning or self.cutscene or self.leaving or self.me is None:
            return
        if self.campaign.catalog is None and self.campaign._loading:
            return
        mark = (self.me, self._identified)
        if getattr(self, "_scan_mark", None) != mark:
            # What comes in the first seconds is what was there (gates and cages found by a
            # later search, the map's border read): taken in quietly too.
            self._scan_quiet_until = time.time() + 10
        quiet = time.time() < self._scan_quiet_until
        seen = self.__dict__.setdefault("scan_seen", set())
        things = self.world.snapshot()
        fresh = []
        for cat in self.categories():
            if cat not in self.SCAN_NEWS:
                continue
            if cat == "Resources":
                entries = [(f"{m.name}, {lab}", m, "Gold mines") for lab, m in self.base_states(things)]
            else:
                entries = self.collect(cat, reach=False)
            for e in entries:
                k = self._scan_key(cat, e)
                if k is None or k in seen:
                    continue
                seen.add(k)
                if not quiet:
                    fresh.append((cat, e))
        self._scan_mark = mark
        if not fresh:
            return
        said = []
        for cat, (lab, t, _) in fresh[:3]:
            if lab and lab.startswith("Creeps, "):
                lab = lab[len("Creeps, "):]
            text = lab or f"{self.named(t)}, {self.where(t.x, t.y)}"
            sq = self.square_of(t.x, t.y) if self.grid() else None
            if sq and not text.endswith(f", {self.square_name(*sq)}"):
                text += f", {self.square_name(*sq)}"     # (a gate's label has it already)
            said.append(f"New in {cat}: {text}")
        if len(fresh) > 3:
            said.append(f"and {len(fresh) - 3} more new in the scanner")
        msg = ". ".join(said)
        speech.speak(msg, interrupt=False)
        log(f"SCAN NEWS {msg}")
        self.messages.append(msg)
        del self.messages[:-30]

    def _scan_key(self, cat, e):
        """What a scanner entry is, for _scanner_news (None: not news). Things that stay put
        by kind and place (a camp by where it was found, as its creeps wander); the others by
        address."""
        lab, t, sub = e
        if sub == "Cleared" or t.kind == W.KIND_OBJECTIVE and sub != "Camps":
            return None
        if sub == "Camps":
            c = next((c for c in self.camps if t.addr in c["members"]), None)
            return ("camp", round(c["x"]), round(c["y"])) if c else None
        if cat in ("Enemies", "Allies") and t.kind not in (W.KIND_BUILDING, W.KIND_OBSTACLE) \
                and not (lab and ", objective" in lab) and not (cat == "Allies" and t.tid[:1].isupper()):
            return None                   # units: their own news
        if t.kind == W.KIND_ITEM or (t.addr and t.kind not in (W.KIND_BUILDING, W.KIND_OBSTACLE)):
            return (cat, t.addr, t.tid)
        return (cat, t.tid, round(t.x) // 64, round(t.y) // 64)

    def _panel_name_hp(self, texts=None):
        """(name, health text) from their places in the unit panel: the name centred over
        x 0.40 at bottom 0.10, the health under the portrait at bottom 0.016."""
        name = hp = ""
        for _, r, t in (self.world.texts_now() if texts is None else texts):
            mid = (r[1] + r[3]) / 2
            if 0.09 < r[0] < 0.118 and 0.36 < mid < 0.45 and not W.strip_colours(t).strip().isdigit():
                # (a number there is a hero's level badge over its head in the world)
                name = W.strip_colours(t).strip()
            elif 0.005 < r[0] < 0.03 and 0.18 < r[1] < 0.3:
                m = re.match(r"\s*(\d+)\s*/\s*(\d+)\s*$", t)
                if m:
                    hp = f"health {m.group(1)} of {m.group(2)}"
        return name, hp

    def _reset_match_memory(self):
        self.campaign.reset()
        self.been = {}
        self._identified = None
        # The cards read before stay (checked against the card's hotkey letters when used).
        self.tip_fonts = set()        # the tooltip's text objects are new in a new match
        self.data_off = set()         # a new match: the game's data is trusted again
        self.data_off_all = False
        self.gather_sent = {}
        self.gathering = {}
        self.last_seen = {}
        self.neutral_seen = set()
        self.camps = []
        self.scan_seen = set()        # what the scanner has listed this match (_scanner_news)
        self.paused = False
        self._scan_mark = None
        self.known = None
        self.enemy_kinds = set()
        self.foes_seen = {}        # enemies and creeps in sight lately: addr -> (thing, when)
        self.queues = {}
        self.enemy_buildings = {}
        self.mines_seen = set()
        self.mines_ever = {}
        self.explored = set()
        self._explored_from = set()
        self.visited = set()
        self.messages = []
        self.world.fallen = {}
        self.pick = None
        self.items = []
        self.index = -1
        self.base_index = -1
        self.cur = None
        self.cur_on_pick = False
        self.cur_ground = None
        self.menu_items = None
        self.targeting = None
        self.sel_name = ""
        self.hero_names = {}
        self.bases = []
        self.sel_known = None
        self.groups = {}
        self.board = []
        self._board_said = []

    def _panel_class(self, texts=None):
        """A hero's kind from the line under its name in the panel ('Level 2 Far Seer'
        under 'Thrall'; in Polish 'Poziom 2: Widzący'), or ''."""
        for _, r, t in (self.world.texts_now() if texts is None else texts):
            mid = (r[1] + r[3]) / 2
            if 0.075 < r[0] < 0.1 and 0.36 < mid < 0.45:
                m = re.match(r"\s*\w+\s+\d+:?\s+(.+?)\s*$", W.strip_colours(t))
                if m:
                    return m.group(1)
        return ""

    def _hero_fell(self, msg):
        """"Arthas the Paladin (level 7) has fallen.": that hero of yours is out of play
        (not in the army, the scanner or Control F3) until revived."""
        m = re.match(r"\s*(.+?)\s+the\s+(.+?)\s+\(level \d+\) has (?:fallen|been slain)",
                     W.strip_colours(msg))
        if not m:
            return
        own, kind = m.group(1).strip(), m.group(2).strip()
        heroes = [t for t in self.world.snapshot(hidden=True)
                  if t.owner == self.me and t.tid[:1].isupper() and t.kind != W.KIND_BUILDING
                  and t.addr not in self.world.fallen]
        named = [t for t in heroes if self.hero_names.get(t.addr) == own]
        kinds = [t for t in heroes if t.name == kind and self.hero_names.get(t.addr) in (None, own)]
        pick = named or (kinds if len(kinds) == 1 else [])
        for t in pick[:1]:
            self.world.fallen[t.addr] = (t.x, t.y)
            log(f"HERO fallen: {own} the {kind}, out of play until revived")
        if not pick:
            log(f"HERO fallen: {own} the {kind}, not told apart from {len(kinds)} {kind}")

    def panel_is(self, t):
        """(selected, name to say): whether the panel shows this thing, a hero by its own
        name ('Thrall') with its kind under it ('Level 2 Far Seer')."""
        texts = self.world.texts_now()
        name = self._panel_name_hp(texts)[0]
        if not name:
            return False, ""
        if name == t.name:
            return True, name
        if self._panel_class(texts) == t.name:
            if t.addr:
                self.hero_names[t.addr] = name
            return True, f"{name}, {t.name}"
        return False, name

    def selection_line(self, texts=None):
        """'Peon, health 250 of 250': the panel's name and health."""
        name, hp = self._panel_name_hp(texts)
        return f"{name}, {hp}" if name and hp else name

    def _tree_cells(self):
        """Trees in squares of 256, rebuilt only when the tree list changes."""
        trees = self.world.trees
        if self._tree_index[0] is not trees:
            idx = {}
            for x, y in ((v[1], v[2]) for v in trees.values()):
                idx.setdefault((int(x // 256), int(y // 256)), []).append((x, y))
            self._tree_index = (trees, idx)
        return self._tree_index[1]

    def _track_gathering(self, things):
        """A busy worker at a gold mine or next to a tree is gathering there; it keeps that
        while it carries the load home, and loses it when it goes idle or far away."""
        mines = [t for t in things if t.is_mine]
        idx = self._tree_cells()
        alive = set()
        for w in things:
            if w.owner != self.me or w.tid not in GATHERERS:
                continue
            alive.add(w.addr)
            if not w.busy:
                self.gathering.pop(w.addr, None)
                continue
            m = min(mines, key=lambda t: t.dist(w.x, w.y), default=None)
            if m is not None and m.dist(w.x, w.y) < 330 and w.tid != b"ugho":
                self.gathering[w.addr] = ("mine", m.addr, m.x, m.y)
                continue
            cx, cy = int(w.x // 256), int(w.y // 256)
            near = None
            for dx in (-1, 0, 1):
                for dy in (-1, 0, 1):
                    for x, y in idx.get((cx + dx, cy + dy), ()):
                        if math.hypot(x - w.x, y - w.y) < 150:
                            near = (x, y)
                            break
            if near and w.tid != b"uaco":
                self.gathering[w.addr] = ("tree", tree_cell(*near[:2]),
                                          near[0], near[1])
                continue
            g = self.gathering.get(w.addr)
            if g and math.hypot(g[2] - w.x, g[3] - w.y) > 2500:
                self.gathering.pop(w.addr, None)
        for a in [a for a in self.gathering if a not in alive]:
            del self.gathering[a]

    QUEST_FILE = "campaign-state.json"
    EXPLORED_FILE = "explored.json"
    FRESH_SHARE = 0.7            # this share of a map's placed things where placed: a new start
    FRESH_SECONDS = 90           # or the game's clock under this when the map is told

    def fresh_start(self):
        """A mission begun anew, not a saved game loaded: the game's clock (which a saved
        game carries on) under FRESH_SECONDS when the campaign map was told. Without the clock,
        most of the map's things still where the map places them (a saved game made early on
        looks the same). Decided once for the map."""
        mark = (self.campaign.map_key, self._identified)
        got = self.__dict__.get("_fresh")
        if got and got[0] == mark:
            return got[1]
        ms = self.world.game_ms()
        if ms is not None:
            fresh = ms < self.FRESH_SECONDS * 1000
            how = f"game clock {ms / 1000:.0f} s"
        else:
            fresh = self.campaign.placed_share >= self.FRESH_SHARE
            how = f"{self.campaign.placed_share:.0%} of its things where placed"
        log(f"CAMPAIGN {'a new start' if fresh else 'a game going on'} ({how})")
        self._fresh = (mark, fresh)
        return fresh

    def _explored_back(self):
        """The ground explored on this campaign map in earlier sessions (a saved game
        loaded, the mod started again): the mod sees only what your units see while it
        runs. A mission begun anew (its things where the map places them) starts clean."""
        import json
        import paths
        key = self.campaign.map_key
        self._explored_saved = None
        try:
            with open(paths.data(self.EXPLORED_FILE), encoding="utf-8") as f:
                allm = json.load(f)
        except (OSError, ValueError):
            allm = {}
        if self.fresh_start():
            if allm.pop(key, None) is not None:
                log(f"EXPLORED {key}: a new start, the saved ground forgotten")
                self._explored_write(allm)
            return
        cells, visits, main = self._explored_entry(allm.get(key))
        before = len(self.explored)
        self.explored |= {(int(c[0]), int(c[1])) for c in cells}
        self.visited |= set(visits)
        log(f"EXPLORED {key}: {len(self.explored) - before} squares back from earlier sessions, "
            f"{len(visits)} places visited")
        # Your main without a town hall is where your units stood when the mod began: on a
        # saved game, where the hero happened to be. The one kept for this map instead, so
        # the bases' numbers and distances stay the same from one session to the next.
        halls = [t for t in self.world.snapshot() if t.owner == self.me and t.tid in TOWN_HALLS]
        if main and not halls:
            self.main = (float(main[0]), float(main[1]))
            self.bases = []
            self.base_index = -1
            log(f"MAIN kept for this map: {self.main[0]:.0f},{self.main[1]:.0f}")

    @staticmethod
    def _explored_entry(e):
        """(cells, visited, main) of one map in the saved file (an older one held the cells
        only)."""
        if isinstance(e, dict):
            return e.get("cells") or [], e.get("visited") or [], e.get("main")
        return e or [], [], None

    def _explored_save(self):
        """The explored ground of this campaign map, when it grew (read back by
        _explored_back)."""
        key = self.campaign.map_key
        sig = (len(self.explored), len(self.visited), self.main)
        if key is None or self._identified != key or sig == getattr(self, "_explored_saved", None):
            return
        import json
        import paths
        try:
            with open(paths.data(self.EXPLORED_FILE), encoding="utf-8") as f:
                allm = json.load(f)
        except (OSError, ValueError):
            allm = {}
        cells, visits, _ = self._explored_entry(allm.pop(key, None))
        allm[key] = {"cells": sorted({(c[0], c[1]) for c in cells} | self.explored),   # newest last
                     "visited": sorted(set(visits) | self.visited),
                     "main": [round(self.main[0]), round(self.main[1])]}
        for k in list(allm)[:-12]:
            del allm[k]                    # the last dozen maps played
        if self._explored_write(allm):
            self._explored_saved = sig

    def _explored_write(self, allm):
        import json
        import paths
        try:
            os.makedirs(os.path.dirname(paths.data(self.EXPLORED_FILE)), exist_ok=True)
            with open(paths.data(self.EXPLORED_FILE), "w", encoding="utf-8") as f:
                json.dump(allm, f)
            return True
        except OSError as e:
            log(f"EXPLORED not saved: {e!r}")
            return False

    def _cutscene_check(self):
        """A cutscene in the campaign: the game's camera turned from the player's view (at a
        map's start no camera is the player's yet). Two looks in a row agree before it
        changes; when it ends, the news kept for after it."""
        if not self.in_campaign() or self.dialog:
            now = False
        else:
            c = self.world.cinematic()
            # No camera known yet: only early in a map (its opening cutscene), never for long.
            now = bool(c) if c is not None else (bool(self.world.cam_candidates)
                                                 and time.time() - self._begun_at < 60)
        if now != self.cutscene:
            # A third of a second of looks agreeing: a quick camera pan is no cutscene.
            self._cut_votes += 1
            if self._cut_votes >= 6:
                self._cut_votes = 0
                self.cutscene = now
                log("CUTSCENE " + ("started: the mod keeps still" if now else "ended"))
                if not now:
                    self._cam_edge = None     # a stop learned while it had the camera
                    speech.release()
        else:
            self._cut_votes = 0

    def _saved_map_key(self):
        """The campaign map saved for this very game (same process), if any."""
        import json
        import paths
        try:
            with open(paths.data(self.QUEST_FILE), encoding="utf-8") as f:
                st = json.load(f)
            return st.get("key") if st.get("pid") == self.pid else None
        except (OSError, ValueError):
            return None

    def _anchors(self, things):
        return sorted(t.addr for t in things if t.owner < 24 and t.kind == W.KIND_BUILDING)[:40]

    def _quests_back(self, things):
        """The quests the game told before the mod started (a restart in the middle of a
        mission): the state saved for this very game, then the quest messages the game's
        message lines still hold."""
        import json
        import paths
        got = ""
        try:
            with open(paths.data(self.QUEST_FILE), encoding="utf-8") as f:
                st = json.load(f)
            now = set(self._anchors(things))
            if st.get("pid") == self.pid and st.get("name") == self.campaign.map.get("name") \
                    and now & set(st.get("anchors", [])):
                if st.get("key") in (self.campaign.catalog or {}):
                    self.campaign.map_key = st["key"]
                    self.campaign.map = self.campaign.catalog[st["key"]]
                    self._identified = st["key"]
                self.campaign.restore(st["quests"])
                got = "saved state"
            elif st.get("key") == self.campaign.map_key and st.get("quests") \
                    and not self.fresh_start():
                # A saved game of the same mission loaded (not a new start): the quests as
                # they stood when the mod last played it.
                self.campaign.restore(st["quests"])
                got = "the last session on this map"
        except (OSError, ValueError, KeyError, TypeError):
            pass
        try:
            vt = struct.pack("<Q", self.world.p.base + W.FONT_VT)
            lines = []
            regions = list(self.world.font_regions) or None   # the areas that hold texts
            for a in self.world.p.find_all(vt, 8, regions):
                d = self.world.p.read(a + 0x88, 0x98)
                if len(d) < 0x98:
                    continue
                tp = struct.unpack_from("<Q", d, 0x90)[0]
                if tp and tp > 0x10000:
                    t = self.world.p.cstr(tp, 600)
                    if self.campaign.is_quest_message(t):
                        lines.append((struct.unpack_from("<f", d, 0)[0], t))
            lines.sort(key=lambda e: -e[0])          # higher on the screen: older
            n = self.campaign.recover([t for _, t in lines])
            if n:
                got += (", " if got else "") + f"{n} quest messages the game still holds"
        except Exception as e:
            log(f"CAMPAIGN recover failed: {e!r}")
        if got:
            log(f"CAMPAIGN quests back from {got}: {len(self.campaign.objectives())} known")
        if self._quests_from_game():
            # The game's own quest log: what it told, what is done, whatever the mod heard.
            log(f"CAMPAIGN the game's quest log read: {len(self.campaign.objectives())} quests told")
        elif not self.fresh_start():
            # Not a new start, and still no quest: the main quests from the map file.
            n = self.campaign.assume_main()
            if n:
                log(f"CAMPAIGN {n} main quest{'s' if n != 1 else ''} assumed from the map file")
        self._quest_saved = None

    def _quests_from_game(self):
        """The game's own quest log (World.quest_log) into the campaign's quests: when the
        map is told, then every few seconds, so what the mod did not hear (a saved game
        loaded, the mod started late, a message missed) is right. How many of the map's
        quests the log holds (0: not read)."""
        if self.campaign.map is None:
            return 0
        try:
            found, changed = self.campaign.from_game(*self.world.quest_log())
        except Exception as e:
            log(f"CAMPAIGN quest log not read: {e!r}")
            return 0
        if changed:
            log(f"CAMPAIGN from the game's quest log: {'; '.join(changed)}")
        return found

    def _quests_save(self):
        """The quest state, for this game, when it changed (read back after a restart)."""
        if self.campaign.map is None or self._identified is None:
            return
        import json
        import paths
        st = self.campaign.saved()
        sig = json.dumps(st, sort_keys=True)
        if sig == getattr(self, "_quest_saved", None):
            return
        self._quest_saved = sig
        try:
            os.makedirs(os.path.dirname(paths.data(self.QUEST_FILE)), exist_ok=True)
            with open(paths.data(self.QUEST_FILE), "w", encoding="utf-8") as f:
                json.dump({"pid": self.pid, "key": self.campaign.map_key,
                           "name": self.campaign.map.get("name"),
                           "anchors": self._anchors(self.world.snapshot()), "quests": st}, f)
        except OSError as e:
            log(f"CAMPAIGN state not saved: {e!r}")

    def _pathing_check(self):
        """Finds the map's pathing grid once per map, in the background (a few seconds).
        The map file's own grid (cursor.py) is taken first: no search of the game's memory."""
        if not self.world.pathing and self.world.map_rect and not self._pathing_busy:
            try:
                self.terrain()
            except Exception as e:
                log(f"TERRAIN failed: {e!r}")
        if self.world.pathing or self._pathing_busy or not self.world.map_rect \
                or time.time() < self._pathing_next:
            return
        self._pathing_busy = True

        def run():
            t0 = time.time()
            try:
                got = self.world.find_pathing()
                log(f"PATHING {'found ' + str(got[1]) + ' x ' + str(got[2]) if got else 'not found'}"
                    f", {time.time() - t0:.1f} s")
                if not got:
                    self._pathing_next = time.time() + 60
            except Exception as e:
                log(f"PATHING failed: {e!r}")
                self._pathing_next = time.time() + 60
            finally:
                self._pathing_busy = False
        threading.Thread(target=run, name="pathing", daemon=True).start()

    def gatherers(self, kind, key):
        return sum(1 for g in self.gathering.values() if g[0] == kind and g[1] == key)

    def _selection_watch(self):
        try:
            self._watch_loop()
        finally:
            self._watching = False

    def _watch_loop(self):
        """Says the selection's name when it changes (clicks, groups, the game's own keys)
        and every new game message ("Not enough gold.", "... was defeated.")."""
        seen = {}
        first = True
        tick = 0
        news_at = slow_at = 0.0
        seen_all = {}
        while self.active and not self.stop_ev.is_set():
            try:
                texts = self.world.texts_now()
                now = {}
                for a, r, t in texts:
                    if self._message_zone(r):
                        now[a] = t
                fresh = [W.strip_colours(t).strip() for a, t in now.items() if seen.get(a) != t]
                seen = now
                if self.campaign.map is not None:
                    # Dialogue lines of the campaign map, wherever the game draws them.
                    lines = {}
                    for a, r, t in texts:
                        if seen_all.get(a) != t:
                            d = self.campaign.dialogue(W.strip_colours(t))
                            if d:
                                lines[a] = d
                    seen_all = {a: t for a, _, t in texts}
                    for who, line in lines.values():
                        if not first:
                            speech.speak(f"{who}: {campaign.plain(line)}" if who else campaign.plain(line),
                                         interrupt=False)
                            log(f"DIALOGUE {who}: {line}")
                            self.messages.append(f"{who}: {campaign.plain(line)}")
                    said = {campaign.norm(l) for _, l in lines.values()}
                    fresh = [x for x in fresh if campaign.norm(x) not in said]
                if any(TARGET_MSG.match(x) for x in fresh):
                    if time.time() - getattr(self, "_own_key_at", 0.0) < 2.0:
                        # The mod's own order key: it gives the target itself, or says how.
                        fresh = [x for x in fresh if not TARGET_MSG.match(x)]
                    else:
                        self.game_target_at = time.time()   # the game waits for a target
                for x in fresh:
                    self.campaign.on_message(x)
                    try:
                        self._hero_fell(x)
                    except Exception as e:
                        log(f"HERO fallen check failed: {e!r}")
                if fresh and not first:
                    fresh = [" ".join(x.split()) for x in fresh]      # "Jubei  the Blademaster"
                    msg = " ".join(x if x[-1] in ".!?" else x + "." for x in fresh if x)
                    if msg:
                        speech.speak(msg, interrupt=False, keep="QUEST" in msg or "ZADANIE" in msg)
                        log(f"MESSAGE {msg}")
                        if re.search(r"was victorious|has been defeated|has left the game", msg):
                            self._kill_quiet = time.time() + 5   # units the game clears away
                        self.messages.append(msg)
                        del self.messages[:-30]
                        self.message_times.append((time.time(), msg))
                        del self.message_times[:-30]
                first = False
                tick += 1
                if tick % 2 == 0 or self.dialog:
                    self._dialog_check()
                try:
                    if not self.world.camera_addr:
                        self.world.recheck_camera()   # found as soon as the map's camera is
                    self._cutscene_check()
                except Exception as e:
                    log(f"WATCH camera check failed: {e!r}")
                if time.time() - news_at >= 0.25:
                    # News four times a second (it takes a millisecond): a kill is said
                    # as it happens. The slower checks once a second.
                    news_at = time.time()
                    try:
                        self._news()
                    except Exception as e:
                        log(f"NEWS failed: {e!r}")
                if time.time() - slow_at >= 1.0:
                    slow_at = time.time()
                    if not self.world.dest_names and self.campaign.dest_names:
                        self.world.dest_names = self.campaign.dest_names
                    self._pathing_check()
                    if self._identified is not None and self.campaign.map_key == self._identified \
                            and time.time() - getattr(self, "_quest_log_at", 0.0) >= 5:
                        self._quest_log_at = time.time()
                        self._quests_from_game()
                    self._quests_save()
                    if time.time() - getattr(self, "_scan_news_at", 0.0) >= 2.0:
                        self._scan_news_at = time.time()
                        try:
                            self._scanner_news()
                        except Exception as e:
                            log(f"SCAN news failed: {e!r}")
                    if time.time() - getattr(self, "_explored_at", 0.0) > 10:
                        self._explored_at = time.time()
                        self._explored_save()
                sk = self.sel_known
                if sk and len(sk[0]) == 1 and sk[0][0].kind == W.KIND_BUILDING \
                        and sk[0][0].owner == self.me:
                    # Your building selected: its queue's time from the panel.
                    pn = self._panel_name_hp(texts)[0]
                    if pn == sk[0][0].name:
                        self.queue_sync(sk[0][0].addr, texts, pn)
                if gamewin.in_front() and self.menu_items is None and not self.dialog \
                        and not self.leaving:
                    name = self._panel_name_hp(texts)[0]
                    if name and name != self.sel_name:
                        if time.time() - self._begun_at < 180:
                            # Early in a match each new selection can draw its card's texts
                            # somewhere new: looked for in the background.
                            self.world.refresh_text_areas_soon(delay=0.4)
                        self.sel_name = name
                        line = self.selection_line(texts)
                        speech.speak(line, interrupt=False)
                        log(f"SELECTION {line}")
                        if name not in self.hero_names.values():
                            try:
                                self.my_hero_selected()   # a hero's own name, learned now
                            except Exception as e:
                                log(f"HERO name not learned: {e!r}")
                    elif not name:
                        self.sel_name = ""
            except Exception as e:
                log(f"WATCH failed: {e!r}")
            time.sleep(0.05)

    # ------------------------------------------------------------ keys
    def wants(self, vk, ctrl, shift, alt):
        if not self.active or self.restarting:
            return False              # restarting: keys are the game's (its loading screen)
        if self._pause_key(vk, ctrl, shift, alt):
            return not self.chat and not self.leaving
        if self.paused:
            # The game's menu is open behind: Escape closes it (the game goes on). The keys
            # that would press its buttons (letters, digits, Enter, Space, Tab, F keys) are
            # the mod's; Windows' and the screen reader's pass (Shift, Control, Alt+Tab,
            # Insert, Caps Lock, the number pad, the Windows key, the volume keys).
            if vk == VK_ESCAPE or vk in PAUSE_PASS or 0x60 <= vk <= 0x6F or 0xA0 <= vk <= 0xB7:
                return False
            if alt:
                return not ctrl and not shift and vk in (0x26, 0x28)     # the bases
            return True
        if alt:
            # The map's bases (Alt+Down / Up); other Alt keys stay the game's.
            return (not ctrl and not shift and vk in (0x26, 0x28) and not self.chat
                    and not self.dialog and not self.leaving)
        if self.chat:
            if vk in (0x0D, 0x1B):
                self.chat = False
            return False
        if self.dialog and not ctrl and vk in (0x26, 0x28, 0x24, 0x23, 0x0D, 0x20):
            return True
        if self.dialog and not ctrl and 0x41 <= vk <= 0x5A:
            # The game's own letter for a dialog entry (R: Restart Mission): the game takes
            # it; noted, so the dialog closing is understood (a restart is not quitting).
            for _, _, t in self.dialog:
                m = re.search(r"\|[cC][0-9a-fA-F]{8}(.)\|[rR]", t)
                if m and m.group(1).upper() == chr(vk):
                    self.dialog_pressed = (time.time(), W.strip_colours(t).strip().lower())
                    break
            return False
        if self.leaving and not ctrl and vk in (VK_PRIOR, VK_NEXT, VK_HOME, VK_END, 0x0D):
            return True                   # said below: the match is ending
        if vk == 0x0D and shift and not ctrl:
            self.chat = True
            return True
        if self.menu_items is not None and vk in (0x26, 0x28, 0x24, 0x23, 0x0D, 0x1B):
            return True
        if self.targeting is not None and (vk in (0x0D, 0x1B) or (ctrl and vk in (0x26, 0x28))):
            return True
        if self.menu_items is not None and vk in (0x25, 0x27):
            return False                  # a menu is open: Left / Right stay the game's
        if self.cursor_wants(vk, ctrl, shift, alt):
            return True                   # the map cursor (arrows, Backspace, /)
        if self.letter_wants(vk, ctrl, shift, alt) and self.menu_items is None:
            return True                   # the game's letter keys, followed (cursor.py)
        if vk == 0x0D and not ctrl:
            return True
        if vk in (VK_PRIOR, VK_NEXT):
            return True
        if vk == VK_HOME:
            return ctrl or not shift      # Shift+Home is the game's (adding to a selection)
        if vk == VK_END:
            return True
        if vk in (VK_OEM_4, VK_OEM_6):
            return not ctrl
        if vk == VK_OEM_5:
            return not ctrl and not shift
        if ctrl and vk in CTRL_F_KEYS:
            return True
        return ctrl and shift and vk in CTRL_SHIFT_KEYS

    def key(self, vk, ctrl, shift, alt):
        used = mouse.used
        try:
            self._key(vk, ctrl, shift, alt)
        finally:
            if mouse.used != used:
                self.recentre()           # the mod used the mouse: back to the middle

    def recentre(self, why=""):
        """The mouse to the middle of the game's view: off the screen's edges (which scroll
        the camera) and off the panels. Left where you put it until the mod uses it."""
        if not gamewin.in_front():
            return
        c = self.view_centre()
        if c:
            mouse.move(*c)
            if why:
                log(f"MOUSE centred ({why})")

    def _key(self, vk, ctrl, shift, alt):
        t0 = time.time()
        self.world.key_at = t0               # the background search steps aside a moment
        self._cam_token = getattr(self, "_cam_token", 0) + 1   # a camera check behind: no more clicks
        if vk == 0x0D and shift and self.chat:
            keys.press(0x0D)              # opens the game's chat
            log("CHAT open")
            return
        if self.leaving and not self.dialog:
            self.say("The match is ending", remember=False)
            return
        if self._pause_key(vk, ctrl, shift, alt):
            self.toggle_pause()
            log(f"MKEY pause {1000 * (time.time() - t0):.0f} ms")
            return
        if self.paused and not self._pause_allows(vk, ctrl, shift, alt):
            self.say("Paused. Pause or Control Shift P to play on", remember=False)
            return
        if self.dialog and not self.paused and not ctrl and vk in (0x26, 0x28, 0x24, 0x23, 0x0D, 0x20):
            self.dialog_key(vk)
            log(f"MKEY dialog {vk:#x} {1000 * (time.time() - t0):.0f} ms")
            return
        if self.menu_items is not None and self.menu_key(vk, ctrl, shift):
            log(f"MKEY menu {vk:#x} {1000 * (time.time() - t0):.0f} ms")
            return
        if self.targeting is not None and self.target_key(vk, ctrl, shift):
            log(f"MKEY target {vk:#x} {1000 * (time.time() - t0):.0f} ms")
            return
        if vk in (0x26, 0x28) and alt:
            self.base_step(1 if vk == 0x28 else -1)
            log(f"MKEY base {vk:#x} {1000 * (time.time() - t0):.0f} ms")
            return
        if self.cursor_wants(vk, ctrl, shift, alt):
            self.cursor_key(vk, ctrl, shift)
            log(f"MKEY cursor {vk:#x} ctrl={int(ctrl)} shift={int(shift)} {1000 * (time.time() - t0):.0f} ms")
            return
        if self.letter_wants(vk, ctrl, shift, alt):
            self.game_letter(vk, shift)
            log(f"MKEY letter {chr(vk)} shift={int(shift)} {1000 * (time.time() - t0):.0f} ms")
            return
        if vk == 0x0D:
            self.open_menu()
            log(f"MKEY enter menu {1000 * (time.time() - t0):.0f} ms")
            return
        if vk in (VK_PRIOR, VK_NEXT):
            step = 1 if vk == VK_NEXT else -1
            if ctrl:
                self.category(step)
            elif shift:
                self.subcategory(step)
            else:
                self.move(step)
        elif vk == VK_HOME and ctrl:
            self.jump(0)
        elif vk == VK_HOME:
            self.select_pick()
        elif vk == VK_END and ctrl:
            self.jump(-1)
        elif vk == VK_END:
            if self.cur is not None and not self.on_target() and self.grid():
                self.camera_to_cursor()
            else:
                self.camera_to_pick()
        elif vk in (VK_OEM_4, VK_OEM_6):
            if self.cur is not None and not self.on_target() and self.grid():
                self.click_cursor(right=vk == VK_OEM_6)
            elif vk == VK_OEM_6:
                self.pick_right_click()
            else:
                self.click_pick(right=False)
        elif vk == VK_OEM_5:
            self.build_key()
        elif ctrl and vk in CTRL_F_KEYS:
            getattr(self, "fkey_" + CTRL_F_KEYS[vk])(shift)
        else:
            getattr(self, "status_" + CTRL_SHIFT_KEYS[vk])()
        log(f"MKEY {vk:#x} ctrl={int(ctrl)} shift={int(shift)} {1000 * (time.time() - t0):.0f} ms")

    def say(self, text, remember=True):
        if remember:
            self.last = text
        speech.speak(text)

    # ------------------------------------------------------------ places
    def base_of(self, x, y):
        """(number, distance) of the nearest base (gold mine)."""
        best = None
        if not self.bases and self.mines:
            self.bases = self._base_list(self.mines)
        for i, m in enumerate(self.bases or self.mines):
            d = math.hypot(m.x - x, m.y - y)
            if best is None or d < best[1]:
                best = (i + 1, d)
        return best

    def where(self, x, y):
        b = self.base_of(x, y)
        if not b:
            # No gold mine known (campaign maps without mines, or none seen yet): from the start.
            if math.hypot(x - self.main[0], y - self.main[1]) <= AT_BASE:
                return "near the start"
            return f"{compass(x - self.main[0], y - self.main[1])} of the start"
        n, d = b
        if d <= AT_BASE:
            return f"at B{n}"
        m = (self.bases or self.mines)[n - 1]
        return f"{compass(x - m.x, y - m.y)} of B{n}"

    def owner_word(self, owner):
        if owner == self.me:
            return "yours"
        if owner == W.NEUTRAL_HOSTILE:
            return "creeps"
        if owner >= 24:
            return "neutral"
        if self.campaign.map is not None:
            return self.campaign.relation(owner, self.me)     # ally, neutral or enemy
        return "enemy"

    def is_enemy(self, owner):
        return owner < 24 and owner != self.me and self.owner_word(owner) == "enemy"

    def is_friend(self, owner):
        """A player who is not you and won't attack you (campaign allies, neutral players)."""
        return owner < 24 and owner != self.me and not self.is_enemy(owner)

    def in_campaign(self):
        return self.campaign.map is not None

    def _eye_owners(self):
        """You, and in the campaign the players who share their sight with you."""
        owners = {self.me}
        if self.campaign.map is not None:
            owners |= {a for (a, b), st in self.campaign.alliance.items() if b == self.me and st[1]}
        return owners

    def _known_mines(self, things, every=False):
        """The gold mines the scanner tells. In a skirmish all, as the minimap shows them; in
        the campaign only the ones you have seen or whose ground you have explored.
        every: all the map's gold mines, fog or not (the bases' numbers, Alt+Down / Up)."""
        mines = [t for t in things if t.is_mine]
        if not every and self.in_campaign() and not self.campaign.mask_off:
            mines = [m for m in mines if m.addr in self.mines_seen or m.seen or self.explored_at(m.x, m.y)
                     or any(h.dist(m.x, m.y) < AT_BASE for h in things
                            if h.owner == self.me and h.kind == W.KIND_BUILDING)]
        return sorted(mines, key=lambda t: t.dist(*self.main))

    # ------------------------------------------------------------ scanner
    def _explore(self, things):
        """Marks the ground within sight of your units and buildings as explored, as the
        game lifts its black mask there for good."""
        r = SIGHT // EXPLORE_CELL
        eyes = self._eye_owners()
        for t in things:
            if not t.in_play:
                continue                  # kept hidden by the map: it sees nothing
            if t.seen and t.kind != W.KIND_ITEM:
                # The game shows it now (a region the map reveals, an ally's sight): its ground
                # is explored too.
                self.explored.add((int(t.x // EXPLORE_CELL), int(t.y // EXPLORE_CELL)))
            if t.owner not in eyes:
                continue
            cx, cy = int(t.x // EXPLORE_CELL), int(t.y // EXPLORE_CELL)
            if (cx, cy) in self._explored_from:
                continue
            self._explored_from.add((cx, cy))
            for dx in range(-r, r + 1):
                for dy in range(-r, r + 1):
                    if dx * dx + dy * dy <= r * r:
                        self.explored.add((cx + dx, cy + dy))
        try:
            self._visit(things)
        except Exception as e:
            log(f"VISITED check failed: {e!r}")

    def explored_at(self, x, y):
        return (int(x // EXPLORE_CELL), int(y // EXPLORE_CELL)) in self.explored

    VISIT = 500                  # world units: one of your units this near a building has been there

    @staticmethod
    def visit_key(t):
        """A building or base by its kind and place (its address changes with a saved game)."""
        return f"{t.tid.decode('latin1', 'replace')}:{round(t.x / 64)}:{round(t.y / 64)}"

    def _visit(self, things):
        """Marks the buildings not yours (shops, huts, enemy buildings, gold mines) and the
        bases one of your units has stood by as visited."""
        mine = [u for u in things if u.owner == self.me and u.kind != W.KIND_BUILDING and u.in_play]
        if not mine:
            return
        places = [t for t in things if t.kind == W.KIND_BUILDING and t.owner != self.me]
        places += [b for b in self.bases if b.tid in (b"strt", b"gone")]
        r = self.VISIT
        for t in places:
            k = self.visit_key(t)
            if k in self.visited:
                continue
            if any(abs(u.x - t.x) < r and abs(u.y - t.y) < r and math.hypot(u.x - t.x, u.y - t.y) < r
                   for u in mine):
                self.visited.add(k)
                log(f"VISITED {t.name} at {t.x:.0f},{t.y:.0f}")

    def was_visited(self, t):
        return t.owner != self.me and (t.kind == W.KIND_BUILDING or t.tid in (b"strt", b"gone")) \
            and self.visit_key(t) in self.visited

    def _my_eyes(self, things):
        eyes = self._eye_owners()
        return [(t.x, t.y) for t in things if t.owner in eyes]

    def _in_sight(self, x, y, eyes):
        return any(math.hypot(ex - x, ey - y) < SIGHT for ex, ey in eyes)

    def fog_view(self, t):
        """What you know of t now, by the fog of war: yours, gold mines and trees as they are;
        anything else as it is while in sight, else as you last saw it (place, name)."""
        if t is None or not t.addr or t.is_mine or t.kind == W.KIND_OBJECTIVE:
            return t
        n = self.world.reread(t)
        if n is not None and n.owner == self.me:
            return n
        if n is not None and n.seen:
            self.last_seen[t.addr] = n
            return n
        last = self.last_seen.get(t.addr, t)
        return W.Thing(last.addr, last.tid, last.name, last.owner, last.kind, last.x, last.y, last.z,
                       False, last.busy, last.order)

    def fog_word(self, t):
        """Out of sight: "last seen" when you saw it (told where), else "not in sight"."""
        return "last seen" if t.addr in self.last_seen else "not in sight"

    def _note_seen(self, things):
        for t in things:
            if t.seen and t.owner != self.me and t.addr and t.in_play:
                self.last_seen[t.addr] = t

    def _remember_enemy_buildings(self, things):
        """Enemy buildings stay where you last saw them, as the game draws them in the fog.
        One is forgotten only when you see its place again and it is gone."""
        me = self.me
        alive = {t.addr: t for t in things}
        for t in things:
            if self.is_enemy(t.owner) and t.kind == W.KIND_BUILDING and t.seen:
                self.enemy_buildings[t.addr] = t
            if t.is_mine and t.seen:
                self.mines_seen.add(t.addr)
            if t.owner in (W.NEUTRAL_HOSTILE, W.NEUTRAL_PASSIVE) and t.kind == W.KIND_BUILDING and t.seen:
                self.neutral_seen.add(t.addr)
        # A player who is no longer an enemy (the campaign changed sides): not in Enemies.
        for a in [a for a, b in self.enemy_buildings.items() if not self.is_enemy(b.owner)]:
            del self.enemy_buildings[a]
        eyes = None
        for a, b in list(self.enemy_buildings.items()):
            now = alive.get(a)
            if now is not None and now.tid == b.tid:
                continue
            if eyes is None:
                eyes = self._my_eyes(things)
            if self._in_sight(b.x, b.y, eyes):
                del self.enemy_buildings[a]

    def base_states(self, things, every=False):
        """[(label, mine)]: B1 your main, then by distance; each yours, enemy (last seen),
        empty or not seen, as the minimap and the fog show it. The numbers count all the
        map's gold mines; every=False lists only the ones the scanner may tell."""
        me = self.me
        self.mines = self._known_mines(things, every=True)
        for m in self.mines:
            if m.addr:
                self.mines_ever[m.addr] = (m.x, m.y)
        shown = {m.addr for m in self._known_mines(things)}
        self.bases = self._base_list(self.mines)
        mine_halls = [t for t in things if t.owner == me and t.kind == W.KIND_BUILDING]
        enemy = list(self.enemy_buildings.values())
        out = []
        for i, m in enumerate(self.bases):
            if m.tid in (b"strt", b"gone", b"home") and not every:
                continue                      # the scanner lists gold mines only
            if any(h.dist(m.x, m.y) < AT_BASE for h in mine_halls) or (m.owner == me):
                state = "yours"
            else:
                near = [self.fog_view(e) for e in enemy if e.dist(m.x, m.y) < AT_BASE]
                if near:
                    state = "enemy" if any(e.seen for e in near) else "enemy, last seen"
                elif (m.addr and m.addr in self.mines_seen) or m.seen or self.explored_at(m.x, m.y):
                    state = "empty"
                else:
                    state = "not seen"
            if every or m.addr in shown:
                out.append((f"B{i + 1} {state}", m))
        return out

    def _base_list(self, mines):
        """The map's bases, B1 your main, then nearest first: its gold mines, and the
        players' start positions (from the map) that have no gold mine by them."""
        out = list(mines)
        # A gold mine that collapsed keeps its base (the numbers never move in a match).
        now = {m.addr for m in mines}
        for a, (x, y) in getattr(self, "mines_ever", {}).items():
            if a not in now and all(math.hypot(m.x - x, m.y - y) > AT_BASE for m in out):
                out.append(W.Thing(0, b"gone", "Collapsed gold mine", W.NEUTRAL_PASSIVE,
                                   W.KIND_OBJECTIVE, x, y, 0.0, False, busy=True))
        mx, my = self.main
        if (mx, my) != (0.0, 0.0) and all(math.hypot(m.x - mx, m.y - my) > AT_BASE for m in out):
            if self._main_had_mine(mx, my):
                # Your main whose gold mine is gone (collapsed before the mod started): still B1.
                out.append(W.Thing(0, b"gone", "Collapsed gold mine", W.NEUTRAL_PASSIVE,
                                   W.KIND_OBJECTIVE, float(mx), float(my), 0.0, False, busy=True))
            else:
                # A campaign mission whose map puts no gold mine there (the Prologue's camp).
                out.append(W.Thing(0, b"home", "Your main", self.me if self.me is not None else W.NEUTRAL_PASSIVE,
                                   W.KIND_OBJECTIVE, float(mx), float(my), 0.0, False, busy=True))
        info = self.campaign.map if self.in_campaign() else None
        for n, x, y in (info or {}).get("starts", []):
            if all(math.hypot(m.x - x, m.y - y) > AT_BASE for m in out):
                out.append(W.Thing(0, b"strt", "Start position", W.NEUTRAL_PASSIVE, W.KIND_OBJECTIVE,
                                   float(x), float(y), 0.0, False, busy=True))
        mx, my = self.main
        return sorted(out, key=lambda t: math.hypot(t.x - mx, t.y - my))

    def _main_had_mine(self, mx, my):
        """Whether your main had a gold mine: in a skirmish always; in the campaign when the
        map places one there."""
        if not self.in_campaign() or self.campaign.map is None:
            return True
        mines = {t.decode() for t in W.MINE_IDS}
        return any(tid in mines and math.hypot(x - mx, y - my) <= AT_BASE
                   for tid, x, y in self.campaign.map.get("placed") or [])

    def base_step(self, step):
        """Alt+Down / Up: the map's bases (its gold mines you know), B1 your main first, as
        Dawn of War IV's start positions: "B3 of 6, enemy, 3200 north-east of your main".
        The camera goes there and the base's gold mine becomes the pick (End, [, ], Enter)."""
        # Every base on the map, fog or not: the one place the mod tells what the fog hides
        # (as Dawn of War IV tells its start positions).
        bases = self.base_states(self.world.snapshot(), every=True)
        if not bases:
            self.say("This map has no bases: no gold mines or start positions", remember=False)
            return
        if self.base_index < 0:
            self.base_index = 0 if step > 0 else len(bases) - 1
            if step > 0 and len(bases) > 1:
                self.base_index = 1           # B1 is yours: the first press goes to the next
        else:
            self.base_index = (self.base_index + step) % len(bases)
        lab, m = bases[self.base_index]
        n, state = lab.split(" ", 1)
        mx, my = self.main
        d = math.hypot(m.x - mx, m.y - my)
        place = "your main" if self.base_index == 0 and state == "yours" else \
            f"{int(round(d, -2))} {compass(m.x - mx, m.y - my)} of your main" if d > 300 else "at your main"
        self.pick = m
        self.index = -1
        self.cursor_follow_pick()
        what = {b"strt": "a start position, no gold mine",
                b"gone": "its gold mine collapsed",
                b"home": "no gold mine"}.get(m.tid, "")
        loading = self.campaign.catalog is None and self.campaign._loading
        more = (". Still reading the campaign maps for the others; try again in a moment" if loading
                else ". This map has no other bases") if len(bases) == 1 else ""
        # Said only: no camera move or mouse here (a click right after the speech cut it off
        # in NVDA). End moves the camera there, as for any pick.
        visited = ", visited" if state != "yours" and self.was_visited(m) else ""
        self.say(f"{n} of {len(bases)}, {state}{visited}, {place}" + (f", {what}" if what else "") + more,
                 remember=False)

    def tree_groups(self):
        """Known trees in squares of TREE_CELL: [(Thing at the tree nearest your main, count)]."""
        cells = {}
        mx, my = self.main
        for x, y in self.world.known_trees(self.explored_at):
            k = tree_cell(x, y)
            c = cells.setdefault(k, [0, None, 0.0])
            c[0] += 1
            d = math.hypot(x - mx, y - my)
            if c[1] is None or d < c[2]:
                c[1], c[2] = (x, y), d
        out = []
        for n, (x, y), _ in cells.values():
            out.append((W.Thing(0, b"tree", "Trees", W.NEUTRAL_PASSIVE, W.KIND_TREE, x, y, 0.0, True), n))
        return out

    # ------------------------------------------------------------ creep camps
    def _update_camps(self):
        """Creeps grouped into camps as they stand at the start; creeps that appear later
        (a campaign's) join the camp near them or make a new one. A camp's creeps are known
        by address and type, so one that wanders off chasing someone is still counted."""
        everything = self.world.snapshot(hidden=True)
        alive = {t.addr: t for t in everything
                 if t.owner == W.NEUTRAL_HOSTILE and t.kind in (W.KIND_GROUND, W.KIND_AIR, 1)}
        known = {a for c in self.camps for a in c["members"]}
        new = [t for t in alive.values() if t.in_play and t.addr not in known]
        # New creeps: those near each other are one group.
        groups = []
        for t in new:
            near = [g for g in groups if any(math.hypot(t.x - o.x, t.y - o.y) < CAMP_LINK for o in g)]
            merged = [t]
            for g in near:
                merged += g
                groups.remove(g)
            groups.append(merged)
        for g in groups:
            x = sum(t.x for t in g) / len(g)
            y = sum(t.y for t in g) / len(g)
            home = min(self.camps, key=lambda c: math.hypot(c["x"] - x, c["y"] - y), default=None)
            if home is None or math.hypot(home["x"] - x, home["y"] - y) > CAMP_JOIN:
                home = {"x": x, "y": y, "members": {}, "names": {}, "seen": False}
                self.camps.append(home)
            for t in g:
                home["members"][t.addr] = t.tid
                home["names"][t.addr] = t.name
        for c in self.camps:
            c["alive"] = [alive[a] for a, tid in c["members"].items()
                          if a in alive and alive[a].tid == tid]
            if any(t.seen for t in c["alive"]):
                c["seen"] = True
        return self.camps

    def _level(self, tids):
        book = self.campaign.book
        return sum(book.level(t) for t in tids) if book else 0

    def creep_camps(self, things):
        """Scanner entries: each creep camp with its level (its creeps' levels added up, as
        players count them), how many creeps and which; then the cleared camps. In a skirmish
        every camp, as the minimap marks them; in the campaign the ones seen or explored."""
        out = []
        for c in self._update_camps():
            if self.in_campaign() and not (c["seen"] or self.explored_at(c["x"], c["y"])):
                continue
            where = self.where(c["x"], c["y"])
            if c["alive"]:
                live = c["alive"]
                kinds = {}
                for t in sorted(live, key=lambda t: -self._level([t.tid])):
                    kinds[t.name] = kinds.get(t.name, 0) + 1
                who = ", ".join(n if k == 1 else f"{k} {plural(n)}" for n, k in kinds.items())
                lvl = self._level([t.tid for t in live])
                size = f"{len(live)} {'unit' if len(live) == 1 else 'units'}"
                text = f"Creeps, {f'level {lvl}, ' if lvl else ''}{size}: {who}, {where}"
                # The strongest creep stands for the camp: Home selects it, Enter orders there.
                lead = max(live, key=lambda t: (self._level([t.tid]), -t.dist(c["x"], c["y"])))
                out.append((text, lead, "Camps"))
            else:
                lvl = self._level(list(c["members"].values()))
                text = f"Creeps cleared, {f'level {lvl}, ' if lvl else ''}{where}"
                t = W.Thing(0, b"camp", "Cleared creep camp", W.NEUTRAL_HOSTILE, W.KIND_OBJECTIVE,
                            c["x"], c["y"], 0.0, False, busy=True)
                out.append((text, t, "Cleared"))
        out.sort(key=lambda e: (e[2] == "Cleared", e[1].dist(*self.main)
                                if e[2] == "Cleared" else self._camp_dist(e)))
        return out

    def _camp_dist(self, e):
        """An open camp's distance from your main: from its home, not from where its
        strongest creep has wandered."""
        c = next((c for c in self.camps if e[1].addr in c["members"]), None)
        return math.hypot(c["x"] - self.main[0], c["y"] - self.main[1]) if c else e[1].dist(*self.main)

    def collect(self, name, reach=True):
        """The scanner's entries of a category: [(label, thing, sub-list)]. reach: the way
        there told for your selected walkers ("behind the Gate at s4"); not for the news."""
        if name == "Objectives":
            return self._objectives()
        things = self.world.snapshot()
        self._explore(things)
        self._note_seen(things)
        self._remember_enemy_buildings(things)
        me = self.me
        if name == "Creeps":
            return self.creep_camps(things)
        if name == "Resources":
            out = []
            # Both lists strictly from the nearest to your main to the farthest.
            for lab, m in sorted(self.base_states(things), key=lambda b: b[1].dist(*self.main)):
                k = self.gatherers("mine", m.addr)
                text = f"{m.name}, {lab}"
                if k:
                    text = f"Gathering, {text}, {k} {'worker' if k == 1 else 'workers'}"
                out.append((text, m, "Gold mines"))
            groups = sorted(self.tree_groups(), key=lambda g: g[0].dist(*self.main))
            for t, n in groups:
                k = self.gatherers("tree", tree_cell(t.x, t.y))
                text = f"{n} {'tree' if n == 1 else 'trees'}, {self.where(t.x, t.y)}"
                if k:
                    text = f"Gathering, {text}, {k} {'worker' if k == 1 else 'workers'}"
                out.append((text, t, "Trees"))
            return out
        out = []
        for t in things:
            if name == "Units" and t.owner == me and t.kind in (W.KIND_GROUND, W.KIND_AIR, 1):
                out.append(t)
            elif name == "Buildings" and t.owner == me and t.kind == W.KIND_BUILDING:
                out.append(t)
            elif name == "Enemies" and self.is_enemy(t.owner) and t.seen \
                    and t.kind in (W.KIND_GROUND, W.KIND_AIR, 1):
                out.append(t)
            elif name == "Allies" and self.is_friend(t.owner) and t.seen \
                    and t.kind in (W.KIND_GROUND, W.KIND_AIR, 1, W.KIND_BUILDING):
                out.append(t)
            elif name == "Neutral" and t.kind == W.KIND_BUILDING and not t.is_mine and (
                    # shops and the like: on the minimap in a skirmish; in the campaign once seen
                    (t.owner == W.NEUTRAL_PASSIVE and (not self.in_campaign() or self.campaign.mask_off
                                                       or t.addr in self.neutral_seen or t.seen
                                                       or self.explored_at(t.x, t.y)))
                    or (t.owner == W.NEUTRAL_HOSTILE and t.addr in self.neutral_seen)):
                out.append(t if t.owner == W.NEUTRAL_PASSIVE else self.fog_view(t))
            elif name == "Items" and t.kind == W.KIND_ITEM and t.seen:
                out.append(t)
        if name == "Enemies":
            out += [self.fog_view(t) for t in self.enemy_buildings.values()]
        out.sort(key=self._scan_order)
        objective = {}
        if name == "Enemies" and self.in_campaign():
            objective = self._objective_enemies(things)
            out = [t for t in out if t.addr not in objective]
        entries = [(None, t, t.name) for t in out]
        if objective:
            # What the open objectives are about (towers to destroy, a hero to kill): where it
            # is now, through fog, the objectives' exception to the fog rule.
            obj = []
            for t, title in objective.values():
                behind = self.behind_words(t.x, t.y) if reach else ""
                obj.append((f"{self.named(t)}{self.health_words(t)}, objective, {title}, "
                            f"{self.where(t.x, t.y)}{', ' + behind if behind else ''}", t, t.name))
            obj.sort(key=lambda e: e[1].dist(*self.main))
            entries = obj + entries
        if name in ("Neutral", "Enemies"):
            # Gates, rock chunks, barricades, cages: things to break or open. Neutral: all
            # you have seen or explored; Enemies: the gates and doors among them. The ones the
            # map's script uses (the gate it wants broken) through the fog, as objectives.
            obs = []
            for a, tid, oname, x, y, z, hp in self.world.known_obstacles(self._obstacle_known):
                mark = ""
                if name == "Enemies":
                    # In a campaign: the gates and doors the map's script uses (one to break).
                    if not ("Gate" in oname or "Door" in oname) or not self._script_dest(tid, x, y):
                        continue
                    mark = "objective, "
                t = W.Thing(0, tid, oname, W.NEUTRAL_PASSIVE, W.KIND_OBSTACLE, x, y, z, True)
                # Its square always (two gates "south-east of B3" told apart, the square the
                # cursor's "behind the Gate at s4" names), and when your selection can't get
                # to it for another gate standing.
                sq = self.square_of(x, y) if self.grid() else None
                at = f", {self.square_name(*sq)}" if sq else ""
                r = self.block_radius(oname)
                behind = self.behind_words(x, y, r + 64 if r else 200) if reach else ""
                obs.append((f"{oname}, {mark}{hp:.0f} health, {self.where(x, y)}{at}"
                            f"{', ' + behind if behind else ''}", t, oname))
            obs.sort(key=lambda e: e[1].dist(*self.main))
            entries += obs
        return entries

    def _objective_enemies(self, things):
        """{addr: (thing, quest title)} of the enemy units and buildings the open objectives
        are about, wherever they are."""
        found = {}
        by_addr = {t.addr: t for t in things}
        def hostile(t):
            return t.owner != self.me and t.in_play and t.kind not in (W.KIND_ITEM, W.KIND_OBJECTIVE) \
                and (self.is_enemy(t.owner) or t.owner == W.NEUTRAL_HOSTILE)
        for q in self.campaign.objectives():
            addrs, places = [], []
            for key, goal in self.campaign.goals(q):
                places += self.objective_targets(q, key, goal, things, addrs)
            for a in addrs:
                t = by_addr.get(a)
                if t is not None and a not in found and hostile(t):
                    found[a] = (t, q.title)
            # A place to reach ("Find Grommash" at a gate): the enemies that guard it.
            spots = [(x, y) for x, y, what, build in places if not what and not build]
            for t in things:
                if t.addr not in found and hostile(t) and \
                        any(math.hypot(t.x - x, t.y - y) < OBJECTIVE_GUARD for x, y in spots):
                    found[t.addr] = (t, q.title)
        return found

    def _obstacle_known(self, tid, x, y):
        """A gate or rocks to list though not in sight now: on explored ground, or one the
        map's script uses."""
        return self.explored_at(x, y) or self._script_dest(tid, x, y)

    def _script_dest(self, tid, x, y):
        """A destructable the campaign map's script uses (a gate it checks, a cage it opens)."""
        m = self.campaign.map if self.in_campaign() else None
        if m:
            t = tid.decode("latin1", "replace")
            return any(d[0] == t and abs(d[1] - x) < 64 and abs(d[2] - y) < 64 for d in m.get("dests", []))
        return False

    def cat_name(self):
        """The category shown now, by name (Allies may join the list during a campaign map,
        which would move the others along)."""
        names = self.categories()
        if self.cat_now not in names:
            self.cat_now = names[0]
        return self.cat_now

    def refresh(self):
        name = self.cat_name()
        entries = self.collect(name)
        self.cat_total = len(entries)
        groups = {}
        if name in ("Units", "Buildings", "Enemies", "Allies"):
            # Hurt in a fight, a building attacked: the ones whose health is down.
            groups["Damaged"] = lambda e: self.hurt(e[1]) is not None
        if name == "Units":
            groups["Heroes"] = lambda e: e[1].tid[:1].isupper()
            groups["Army"] = lambda e: e[1].tid not in WORKERS
            groups["Air"] = lambda e: e[1].kind == W.KIND_AIR
            groups["Workers"] = lambda e: e[1].tid in WORKERS
        elif name == "Buildings":
            groups["Town halls"] = lambda e: e[1].tid in TOWN_HALLS
            groups["Unit makers"] = lambda e: e[1].tid in UNIT_MAKERS
            groups["Upgrades"] = lambda e: e[1].tid in UPGRADERS
            groups["Defense"] = lambda e: e[1].tid in TOWERS
            groups["Food"] = lambda e: e[1].tid in FOOD
        elif name in ("Enemies", "Allies"):
            groups["Units"] = lambda e: e[1].kind not in (W.KIND_BUILDING, W.KIND_OBSTACLE)
            groups["Buildings"] = lambda e: e[1].kind == W.KIND_BUILDING
            if name == "Enemies":
                groups["Objective"] = lambda e: bool(e[0]) and ", objective" in e[0]
        elif name == "Objectives":
            groups["Places"] = lambda e: e[2] == "Places"
            entries = [e for e in entries if e[2] != "Places"] + [e for e in entries if e[2] == "Places"]
            self.cat_total -= sum(1 for e in entries if e[2] == "Places")
        kinds = []
        for e in entries:
            if e[2] not in kinds and e[2] != "Places":
                kinds.append(e[2])
        # Each kind after the groups: units first, then buildings (nearest first in each).
        built = {e[2] for e in entries if e[1].kind in (W.KIND_BUILDING, W.KIND_OBSTACLE)}
        kinds.sort(key=lambda k: k in built)
        subs = ["All"]
        for g, f in groups.items():
            if any(f(e) for e in entries) and (g == "Damaged" or not all(f(e) for e in entries)):
                subs.append(g)
        if len(kinds) > 1 or name == "Resources":
            subs += kinds
        if name == "Resources":
            # Gold mines first, then trees (whichever is nearer).
            subs = sorted([k for k in subs if k != "All"], key=lambda k: "tree" in k.lower()) or ["All"]
        if self.sub >= len(subs):
            self.sub = 0
        # The sub-list by its name: when one comes or goes (the last hero died), the one you
        # were in stays, not whatever now has its place.
        key = getattr(self, "sub_key", None)
        if key and key[0] == name and key[1] in subs:
            self.sub = subs.index(key[1])
        self.sub_key = (name, subs[self.sub])
        kind = subs[self.sub]
        if kind in groups:
            self.items = [e for e in entries if groups[kind](e)]
        else:
            self.items = [e for e in entries if (kind == "All" and e[2] != "Places") or e[2] == kind]
        return subs

    def categories(self):
        if not self.campaign.active:
            return CATEGORIES
        friends = self.campaign.map is not None and any(
            b == self.me and a < 24 and a != self.me and st[0] for (a, b), st in self.campaign.alliance.items())
        return CAMPAIGN_CATEGORIES_ALLIES if friends else CAMPAIGN_CATEGORIES

    def objective_targets(self, q, key, goal, things=None, addrs=None):
        """Where an objective (goal, its text; key, its name in the map's script) is now,
        through fog (the one other exception to the fog rule, with the bases):
        [(x, y, name, build)], places you have not been to yet first, then nearest you. From
        the map's script: the units its triggers name where they stand now (gone when killed),
        every unit of a kind it counts, the ones in an area or of a player it must beat, an
        item where it lies, its fixed places; else the units the objective names ("Return to
        Drek'Thar"). build: (type id, how many) of a thing to make, at your base."""
        if things is None:
            things = self.world.snapshot()
        alive = [t for t in things if t.kind != W.KIND_OBJECTIVE and t.in_play]
        units = [t for t in alive if t.kind != W.KIND_ITEM]
        out, seen = [], set()

        def add(x, y, name, k, build=None):
            if k not in seen:
                seen.add(k)
                out.append((x, y, name, build))
                if addrs is not None and isinstance(k, int):
                    addrs.append(k)           # a unit or building, by address

        def unit(t):
            add(t.x, t.y, self.hero_names.get(t.addr) or t.name, t.addr)
        for places in self.campaign.place_lists(q, key):
            for x, y, ref in places:
                kind, _, rest = ref.partition(":")
                if not ref:
                    add(x, y, "", (round(x) // 64, round(y) // 64))
                elif kind == "type":
                    tid, _, n = rest.partition(":")
                    for t in units:
                        if t.tid == tid.encode("latin1") and (t.owner == int(n) if n else t.owner != self.me):
                            unit(t)
                elif kind == "player":
                    theirs = [t for t in units if t.owner == int(rest) != self.me]
                    for t in [t for t in theirs if t.kind == W.KIND_BUILDING] or theirs:
                        unit(t)
                elif kind == "area":
                    x0, y0, x1, y1, n = rest.split(":")
                    for t in units:
                        if int(x0) <= t.x <= int(x1) and int(y0) <= t.y <= int(y1) and (
                                t.owner == int(n) if n != "*" else t.owner != self.me
                                and (self.is_enemy(t.owner) or t.owner == W.NEUTRAL_HOSTILE)):
                            unit(t)
                elif kind == "item":
                    for t in alive:
                        if t.kind == W.KIND_ITEM and t.tid == rest.encode("latin1"):
                            unit(t)
                elif kind == "own":
                    tid, _, n = rest.partition(":")
                    add(self.main[0], self.main[1], "", "own", (tid, int(n or 1)))
                else:
                    u = self.campaign.unit_kind(ref)
                    if not u:
                        continue
                    tid = u[0].encode("latin1")
                    near = [t for t in units if t.tid == tid and t.dist(u[1], u[2]) < 3000]
                    if near:
                        unit(min(near, key=lambda t: t.dist(u[1], u[2])))
            if not out:
                # Nobody to be seen in the areas it names: the areas themselves; units not made
                # yet: where the script makes them.
                for x, y, ref in places:
                    if ref.startswith("area:") or ref.startswith("type:") and (x or y):
                        add(x, y, "", (round(x) // 64, round(y) // 64))
            if out:
                break                     # the best list that still has places
        if not out:
            self._targets_named(goal, units, unit, add)
        been = self.been.get(q.key + "|" + (key or ""), ())
        # Places to go to: the ones you have not been to first. Been to: in this session,
        # or on ground explored before (kept per map: a saved game loaded later).
        out.sort(key=lambda p: (not p[2] and ((round(p[0]) // 64, round(p[1]) // 64) in been
                                              or self.explored_at(p[0], p[1])),
                                math.hypot(p[0] - self.main[0], p[1] - self.main[1])))
        return out

    def _targets_named(self, goal, units, unit, add):
        """The script names no place that is still there: the objective's own words. A thing to
        build: your base. A base by its colour ("Destroy the green Undead base"), else a unit
        it names ("Return to Drek'Thar")."""
        if BUILD.match(goal):
            mines = self.mines if re.search(r"\bgold mine\b|\bkopalni\w* złota\b", goal, re.I) else ()
            for m in mines:
                add(m.x, m.y, m.name, m.addr)
            if not mines:
                add(self.main[0], self.main[1], "", "own", ("", 1))
            return
        if KILL.search(goal):
            theirs = [p for p in self.campaign.color_players(goal) if p != self.me]
            base = [t for t in units if t.owner in theirs and t.kind == W.KIND_BUILDING]
            for t in base:
                unit(t)
            if base:
                return
        words = goal.lower()
        for t in units:
            n = (self.hero_names.get(t.addr) or t.name)
            if t.owner != self.me and len(n) >= 4 and \
                    re.search(r"\b" + re.escape(n.lower()) + r"(?:e?s)?\b", words):
                unit(t)

    def objective_goals(self, things=None):
        """Every open objective with its places: [(quest, key, text, targets)]."""
        if things is None:
            things = self.world.snapshot()
        return [(q, key, text, self.objective_targets(q, key, text, things))
                for q in self.campaign.objectives() for key, text in self.campaign.goals(q)]

    def objectives_seen(self, things):
        """Notes the places of open objectives your units have been to: the ones left to
        search come first in the scanner."""
        mine = [t for t in things if t.owner == self.me and t.kind != W.KIND_BUILDING and t.in_play]
        with self.campaign.lock:
            open_ = [(q, key) for q in self.campaign.quests.values() if q.known
                     for key, _ in self.campaign.goals(q)]
        for q, key in open_:
            lists = self.campaign.place_lists(q, key)
            spots = [(x, y) for x, y, ref in (lists[0] if lists else ()) if not ref or ref.startswith("area:")]
            if len(spots) < 2:
                continue
            for x, y in spots:
                if any(t.dist(x, y) < BEEN_THERE for t in mine):
                    self.been.setdefault(q.key + "|" + (key or ""), set()).add((round(x) // 64, round(y) // 64))

    def _target_words(self, target, explored=False):
        """"north of B2, k7": where a target is, with the map cursor's square (explored: and
        whether that ground is explored, for a place)."""
        x, y, what, build = target
        if build:
            return "at your base"
        text = f"{what + ' ' if what else ''}{self.where(x, y)}"
        sq = self.square_of(x, y) if self.grid() else None
        if sq:
            text += f", {self.square_name(*sq)}"
        if explored and not what and self.explored_at(x, y):
            text += ", explored"
        return text

    def _objectives(self):
        """The open objectives of the quests the game has told, as scanner entries, each at its
        next place (through fog); then those with no place known and the finished quests. The
        Places list has every place of the objectives with several."""
        out, places = [], []
        things = self.world.snapshot()

        def thing(q, x, y, placed):
            return W.Thing(0, b"ques", q.title, W.NEUTRAL_PASSIVE, W.KIND_OBJECTIVE, x, y, 0.0, True, busy=placed)
        for q in self.campaign.objectives():
            over = q.done or q.failed
            sub = "Finished" if over else "Main quests" if q.required else "Optional quests"
            # Objectives of one quest at the very same places ("Follow the narrator's
            # directions" and "Find the Prophet", both along the narrator's ten circles): one
            # entry, and their places listed once.
            groups = []
            for key, goal in self.campaign.goals(q) or [(None, None)]:
                targets = self.objective_targets(q, key, goal, things) if goal else []
                sig = tuple((round(p[0]) // 64, round(p[1]) // 64, p[2]) for p in targets)
                same = next((g for g in groups if targets and g[2] == sig), None)
                if same:
                    same[0].append(goal)
                else:
                    groups.append(([goal], targets, sig))
            for goal_list, targets, _ in groups:
                goal = goal_list[0] if len(goal_list) == 1 else goal_list
                text = self.campaign.line(q, goal)
                if not targets:
                    out.append((text, thing(q, self.main[0], self.main[1], False), sub))
                    continue
                text += ", " + self._target_words(targets[0])
                if len(targets) > 1:
                    text += f", 1 of {len(targets)} places"
                    what = goal if len(goal_list) == 1 else q.title
                    for i, p in enumerate(targets):
                        places.append((f"{self._target_words(p, explored=True)}, place {i + 1} of {len(targets)} for {what}",
                                       thing(q, p[0], p[1], True), "Places"))
                out.append((text, thing(q, targets[0][0], targets[0][1], True), sub))
        out.sort(key=lambda e: (e[2] == "Finished", not e[1].busy, e[2] != "Main quests",
                                e[1].dist(*self.main) if e[1].busy else 0))
        return out + places

    def objective_of(self, t):
        return next((q for q in self.campaign.objectives() if q.title == t.name), None)

    def say_objective(self, t):
        if t.tid in PLACE_WORDS:
            self.say(f"{PLACE_WORDS[t.tid]}, nothing there to use: End moves the camera there",
                     remember=False)
            return
        q = self.objective_of(t)
        if not q:
            self.say(f"{t.name}: no longer in the quest log")
            return
        text = self.campaign.details(q)
        things = self.world.snapshot()
        goals = self.campaign.goals(q)
        for key, goal in goals:
            targets = self.objective_targets(q, key, goal, things)
            if targets:
                text += (f". Places for {goal}: " if len(goals) > 1 else ". Places: ") + ", ".join(
                    self._target_words(p) for p in targets[:6])
        self.say(text)

    def _slot_check(self, things):
        """The map's own user slot is you, as soon as it has a thing on the map. Checked on
        every look, not once: an opening cutscene can keep your hero off the map (the first
        Prologue mission: Thrall), and the guess at the start then took the player whose
        units stood there (the grunts waiting for him). The scanner saw only through their
        eyes and Thrall was not yours until a saved game was loaded."""
        slot = self.campaign.user_slot()
        if slot is None or slot == self.me:
            return
        theirs = [t for t in things if t.owner == slot and t.kind != W.KIND_ITEM]
        if not theirs:
            return
        log(f"CAMPAIGN you are player {slot} (the map's user slot), not {self.me}")
        self.me = slot
        self.world.eye_owners = self._eye_owners()
        halls = [t for t in theirs if t.tid in TOWN_HALLS]
        first = halls[0] if halls else next((t for t in theirs if t.in_play), theirs[0])
        self.main = (first.x, first.y)
        self.known = None
        self.bases = []
        # What was seen through the wrong player's eyes is not yours: seen again from now.
        self.explored, self._explored_from = set(), set()
        self.visited = set()
        self.neutral_seen, self.mines_seen = set(), set()
        self.enemy_buildings, self.last_seen = {}, {}
        self.pick, self.index = None, -1

    def _campaign_check(self, things):
        """Tells the campaign map (every 3 seconds for the first minutes of a match); then
        the map's own user slot decides which player is you."""
        if self.campaign.map_key is not None and self.campaign.map_key == self._identified:
            self._slot_check(things)
            return
        if self.campaign.catalog is None:
            return
        if self.campaign.map is None:
            if time.time() < self._identify_at:
                return
            self._identify_at = time.time() + 3
            if not self.campaign.identify(things, prefer=self._saved_map_key()):
                return
        self._identified = self.campaign.map_key
        self.bases = []                       # again, with the map's start positions
        self._quests_back(things)
        self._slot_check(things)
        try:
            self._explored_back()
        except Exception as e:
            log(f"EXPLORED not read back: {e!r}")
        name = self.campaign.map.get("name") or "a campaign map"
        n = len(self.campaign.objectives())
        # A map that opens with a cutscene: quiet from the start (the check in the watch
        # loop wants two looks), so this line waits for its end.
        c = self.world.cinematic()
        if c or (c is None and self.world.cam_candidates):
            self.cutscene = True
            log("CUTSCENE at the map's start: the mod keeps still")
        # The Objectives category only once it holds something (an empty one is skipped).
        objs = f" {n} objective{'s' if n != 1 else ''} in the scanner." if n else ""
        speech.speak(f"Campaign: {name}. Control Page Down for the scanner.{objs}",
                     interrupt=False, keep=True)

    def label(self, entry, i):
        lab, t, _ = entry
        n = f"{i + 1} of {len(self.items)}"
        if t.kind == W.KIND_OBJECTIVE:
            return f"{lab}, {n}"
        if lab:          # a base, a gold mine, trees or a creep camp
            extra = "" if t.name == "Gold Mine" or t.kind == W.KIND_TREE or lab.startswith(t.name) \
                or entry[2] == "Camps" \
                or ", objective" in lab \
                else f", {t.name}"
            if self.was_visited(t) and " yours" not in lab:
                extra += ", visited"
            return f"{lab}{extra}{self._twin_square(entry, i)}, {n}"
        text = self.named(t) + self.health_words(t)
        if t.owner == self.me and t.tid in GATHERERS:
            g = self.gathering.get(t.addr)
            text += ", gathering gold" if g and g[0] == "mine" else ", gathering lumber" if g \
                else ", working" if t.busy else ", idle"
        if t.owner not in (self.me, W.NEUTRAL_PASSIVE) and not t.seen:
            text += ", last seen"
        if t.owner == self.me and t.kind == W.KIND_BUILDING and t.addr in self.queues:
            q = self.queue_count_text(t.addr)
            if q:
                text += f", {q}"
        if self.was_visited(t):
            text += ", visited"
        where = self.where(t.x, t.y)
        return f"{text}, {where}{self._twin_square(entry, i, where)}, {n}"

    def health_of(self, t):
        """(now, most) of a unit or building in sight (yours, or another's seen now), or None
        when not known (one seen last through fog; now and then the game keeps a unit's
        health where the mod does not find it: the panel then tells it when selected).
        Kept half a second: a list asks for each entry more than once."""
        if not t.addr or not (t.seen or t.owner == self.me) \
                or t.kind not in (W.KIND_GROUND, W.KIND_AIR, W.KIND_BUILDING, 1):
            return None
        now = time.time()
        cache = self.__dict__.setdefault("_hp_cache", {})
        hit = cache.get(t.addr)
        if hit and now - hit[0] < 0.5:
            return hit[1]
        hp = self.world.health(t)
        if len(cache) > 3000:
            cache.clear()
        cache[t.addr] = (now, hp)
        return hp

    def hurt(self, t):
        """(now, most) as the panel shows them (now rounded up) when the health is down."""
        hp = self.health_of(t)
        if not hp:
            return None
        most = round(hp[1])
        now = min(math.ceil(hp[0] - 1e-3), most)
        return (now, most) if now < most else None

    def health_words(self, t):
        """", health 42 of 500" for one whose health is down; nothing when whole or not known."""
        h = self.hurt(t)
        return f", health {h[0]} of {h[1]}" if h else ""

    def _twin_square(self, entry, i, where=None):
        """", ac9": the map cursor's square, when another entry of the list sounds the same
        (the same name at the same place: two huts at B1), so the two are told apart."""
        lab, t, _ = entry
        for j, (lab2, t2, _) in enumerate(self.items):
            if j == i or t2.kind == W.KIND_OBJECTIVE:
                continue
            if lab:
                same = lab2 == lab
            else:
                same = not lab2 and t2.name == t.name and self.where(t2.x, t2.y) == where
            if same:
                sq = self.square_of(t.x, t.y) if self.grid() else None
                return f", {self.square_name(*sq)}" if sq else ""
        return ""

    def named(self, t):
        """'Thrall, level 2 Far Seer' for a hero whose own name the panel has shown, else
        'level 2 Far Seer'; others by their kind."""
        own = self.hero_names.get(t.addr) if t.addr else None
        kind = t.name
        info = W.hero_info(self.world.p, t) if t.addr else None
        if info:
            kind = f"level {info[0]} {t.name}"
        return f"{own}, {kind}" if own and own != t.name else kind

    def my_hero_selected(self):
        """Your hero the panel shows now, or None."""
        name = self.selected_name()
        if not name:
            return None
        heroes = [t for t in self.world.snapshot() if t.owner == self.me and t.tid[:1].isupper()
                  and t.kind != W.KIND_BUILDING]
        for t in heroes:
            if name in (t.name, self.hero_names.get(t.addr)):
                return t
        # Selected some other way than by the mod (a click, F1, a saved game loaded): the
        # hero's kind under its own name ('Thrall' over 'Level 2 Far Seer'), so its own
        # name is learned.
        kind = self._panel_class()
        same = [t for t in heroes if t.name == kind and self.hero_names.get(t.addr) in (None, name)]
        if len(same) == 1:
            self.hero_names[same[0].addr] = name
            log(f"HERO {name} is the {kind} at {same[0].x:.0f},{same[0].y:.0f}")
            return same[0]
        return None

    def category(self, step):
        """The next category with something in it: empty ones are skipped."""
        names = self.categories()
        start = names.index(self.cat_name())
        for k in range(1, len(names) + 1):
            self.cat_now = names[(start + step * k) % len(names)]
            self.sub = 0
            self.index = -1
            self.pick = None
            subs = self.refresh()
            if self.cat_total:
                if not self.items and len(subs) > 1:     # the first sub-list is empty: the next
                    self.sub = next((i for i in range(len(subs)) if self._sub_count(subs, i)), 0)
                    self.refresh()
                break
        else:
            self.cat_now = names[start]
            self.refresh()
            self.say("Nothing to scan yet")
            return
        subs = self.refresh()
        sub = subs[self.sub] if subs and subs[self.sub] != "All" else ""
        self.say(f"{self.cat_now}, {sub + ', ' if sub else ''}{len(self.items)}")

    def _sub_count(self, subs, i):
        keep = self.sub
        self.sub = i
        self.refresh()
        n = len(self.items)
        self.sub = keep
        return n

    def subcategory(self, step):
        subs = self.refresh()
        self.sub = (self.sub + step) % len(subs)
        self.sub_key = (self.cat_name(), subs[self.sub])
        self.index = -1
        self.pick = None
        self.refresh()
        self.say(f"{subs[self.sub]}, {len(self.items)}")

    def _scan_order(self, t):
        """Nearest your main first. Units at one base keep one order among themselves
        (workers walking to and from the mine would swap places between two keys)."""
        b = self.base_of(t.x, t.y)
        if b and b[1] <= AT_BASE and t.kind != W.KIND_BUILDING:
            base = (self.bases or self.mines)[b[0] - 1]
            return (base.dist(*self.main), 1, float(t.addr))
        return (t.dist(*self.main), 0, 0.0)

    def move(self, step):
        prev = self.pick
        self.refresh()
        if not self.items:
            self.pick = None
            self.say(f"No {self.cat_name().lower()} now")
            return
        opened = self.index >= 0
        if prev is not None:        # keep the place when the list changed under us
            same = [i for i, e in enumerate(self.items) if same_thing(e[1], prev)]
            if same:                # (objectives of one quest can share a place: the nearest in the list)
                self.index = min(same, key=lambda i: abs(i - self.index))
                opened = True
            elif self.index >= 0 and step > 0:
                self.index -= 1     # it is gone: the next one has its place now
            if prev.kind == W.KIND_TREE and self.index >= 0:
                # Trees fall all the time, and their group moves down the list with its nearest
                # one: go on from the distance you were at, so none is skipped.
                d = prev.dist(*self.main)
                far = [i for i, e in enumerate(self.items) if e[1].dist(*self.main) >= d]
                if step > 0:
                    far = [i for i in far if not same_thing(self.items[i][1], prev)]
                    self.index = far[0] - 1 if far else len(self.items) - 1
                else:
                    self.index = far[0] if far else len(self.items)
        # The list stops at both ends (the end's entry is said again: no "Top" or "Bottom", the
        # player asked); it opens at its top whichever key comes first.
        last = len(self.items) - 1
        to = max(self.index, -1 if step > 0 else 0) + step if opened else 0
        self.index = max(0, min(last, to))
        self.choose()

    def jump(self, where):
        self.refresh()
        if not self.items:
            self.say(f"No {self.cat_name().lower()} now")
            return
        self.index = 0 if where == 0 else len(self.items) - 1
        self.choose()

    def choose(self, before=""):
        e = self.items[self.index]
        self.pick = e[1]
        self.cursor_follow_pick()
        self.say(before + self.label(e, self.index))

    # ------------------------------------------------------------ camera and clicks
    def tap(self, x, y, right=False):
        """A click for the game, only when the game's own window is under the point: never
        on a Windows popup, the taskbar or another program over the game."""
        pid, cls = gamewin.owner_at(x, y)
        if pid != self.pid:
            log(f"CLICK refused at {x:.0f},{y:.0f}: window {cls!r} of process {pid} covers the game")
            self.say("Another window covers the game there. Click on the game or press Escape, "
                     "then try again", remember=False)
            return False
        with self.mouse_hold():
            mouse.tap(x, y, right=right)
        return True

    def _screen(self):
        h = gamewin.window()
        r = gamewin.client_rect(h)
        if not r:
            return None
        left, top, w, h_ = r
        if w < 200 or h_ < 200 or left < -10000 or gamewin.user32.IsIconic(h):
            return None                   # minimized
        h = h_
        u = h / 0.6                       # the interface is 0.8 x 0.6 units, centred
        x0 = left + (w - 0.8 * u) / 2
        return left, top, w, h, u, x0

    def _minimap_point(self, x, y):
        s = self._screen()
        if not s:
            return None
        left, top, w, h, u, x0 = s
        # The minimap shows the map's playable area (the whole map less its border), centred,
        # its longer side MM_SIDE * u across; measured on Lost Temple, Prologue and Human06.
        m = self.world.map_rect
        if m and m != self._cal_rect:
            self._cal_rect = m
            self._cam_edge = None
            # What earlier games on this map size and screen taught (saved): the first
            # End of a match lands at once instead of after two or three clicks.
            self._mm_key = f"{[round(v) for v in m]}|{left},{top},{w}x{h}"
            saved = self._mm_load().get(self._mm_key) or {}
            # An offset learned against the old reckoning (whole map, not its playable
            # area) is wrong now; where the clicks went stays true.
            self.cal = list(saved.get("cal") or [0.0, 0.0]) if saved.get("model") == MM_MODEL else [0.0, 0.0]
            sm = saved.get("samples") or [[], []]
            self._mm_samples = ([tuple(q) for q in sm[0]], [tuple(q) for q in sm[1]])
        if m:
            # Again when the maps are read or the campaign map is known.
            want = (m, self.campaign.map_key, self.campaign.maps is not None)
            if self._play is None or self._play_for != want:
                self._play_for = want
                self._play = self._playable(m)
        p = self._play if m else (-7936.0, -8192.0, 7936.0, 7680.0)    # no edges: Lost Temple's
        k = MM_SIDE * u / max(p[2] - p[0], p[3] - p[1])                  # pixels per world unit
        cx, cy = (p[0] + p[2]) / 2, (p[1] + p[3]) / 2
        px = x0 + MM_CX * u + (x - cx) * k + self.cal[0]
        py = top + h - MM_CY * u - (y - cy) * k + self.cal[1]
        # Learned from where earlier clicks took the camera (the minimap may show only the
        # map's playable part, smaller than its edges): pixel = a * world + b, each way.
        fx, fy = self._mm_fit(0, k), self._mm_fit(1, -k)
        if fx:
            px = fx[0] * x + fx[1]
        if fy:
            py = fy[0] * y + fy[1]
        return px, py, k

    def _playable(self, m):
        """The playable area of the map whose edges are m, from its map file's border
        (mapindex.py); the editor's default border when the map is not known (yet). Maps
        that share these edges but not the border: the likeliest now, and the one whose
        camera limits the game holds settled in the background."""
        import mapindex
        idx = self.campaign.maps
        key = self.campaign.map_key if self.in_campaign() else None
        cands = mapindex.candidates(idx, m, key)
        if not cands:
            log(f"MAP border not known ({'maps not read yet' if idx is None else 'map not found'}): "
                f"the default {mapindex.DEFAULT_MARGINS}")
            return mapindex.playable(m, mapindex.DEFAULT_MARGINS)
        margins, names, _ = cands[0]
        self._border_names = names
        log(f"MAP border {margins} ({', '.join(names[:3])}"
            f"{f'; {len(cands)} borders share these edges' if len(cands) > 1 else ''})")
        if len(cands) > 1:
            want = self._play_for
            threading.Thread(target=self._settle_border, args=(m, cands, want),
                             name="border", daemon=True).start()
        return mapindex.playable(m, margins)

    def _settle_border(self, m, cands, want):
        """Of maps with the same edges, the one whose camera limits (left, bottom, right,
        top) are in the game's memory most often: the map being played (the lobby's map
        list keeps the others' once or twice). A memory search of a few seconds."""
        import mapindex
        best, most = None, 0
        for margins, names, cams in cands:
            n = 0
            for c in cams:
                try:
                    n += len(self.world.p.find_all(struct.pack("<4f", *c), 4, limit=50))
                except Exception as e:
                    log(f"MAP border search failed: {e!r}")
                    return
            if n > most:
                best, most = (margins, names), n
        if best and self._play_for == want and best[0] != cands[0][0]:
            self._play = mapindex.playable(m, best[0])
            self._border_names = best[1]
            log(f"MAP border {best[0]} ({', '.join(best[1][:3])}): its camera limits are in memory {most} times")

    def _mm_fit(self, axis, k):
        """(a, b) with pixel = a * world + b along one axis, from the clicks so far; None
        while too few or too close together. k: the expected pixels per world unit."""
        pts = self._mm_samples[axis]
        if len(pts) < 3:
            return None
        for _ in range(2):
            n = len(pts)
            mw = sum(w for w, _ in pts) / n
            mp = sum(q for _, q in pts) / n
            vw = sum((w - mw) ** 2 for w, _ in pts)
            if vw < 600.0 ** 2 * n / 4:
                return None               # all in one spot: no slope from it
            a = sum((w - mw) * (q - mp) for w, q in pts) / vw
            b = mp - a * mw
            # Drop the camera stopped at the map's edge and readings taken mid-glide.
            keep = [(w, q) for w, q in pts if abs(a * w + b - q) < 6]
            if len(keep) == n or len(keep) < 3:
                break
            pts = keep
        if not 0.5 < a / k < 2.0:
            return None
        return a, b

    def camera_to(self, x, y, near=160):
        """Moves the camera over (x, y) with a click on the minimap; checks where it went
        (near: how close is close enough; a selection only needs the thing on the view)."""
        if not gamewin.in_front():
            return False
        if self.cutscene:
            log("CAMERA not moved: a cutscene has the camera")
            return None
        cam = self.world.camera()
        if cam and math.hypot(cam[0][0] - x, cam[0][1] - y) < near:
            return True                       # already there: no click
        edge = self._cam_edge
        if cam and edge and math.hypot(edge[0] - x, edge[1] - y) < 64 and \
                math.hypot(cam[0][0] - edge[2], cam[0][1] - edge[3]) < 64:
            return True                       # as near as the camera goes (the map's edge)
        last, learned = None, None
        for _ in range(3):
            p = self._minimap_point(x, y)
            if not p:
                return False
            px, py, k = p
            before = self.world.camera()
            if not self.tap(px, py):
                return None
            cam = self._camera_settled(before)
            if not cam:
                return True
            tx, ty = cam[0][0], cam[0][1]
            ex, ey = tx - x, ty - y
            log(f"CAMERA wanted {x:.0f},{y:.0f} got {tx:.0f},{ty:.0f} (click {px:.0f},{py:.0f})")
            if before and math.hypot(before[0][0] - tx, before[0][1] - ty) > 1:
                for axis, w, q in ((0, tx, px), (1, ty, py)):
                    self._mm_samples[axis].append((w, q))
                    del self._mm_samples[axis][:-40]
                self._mm_save()
            if math.hypot(ex, ey) < near:
                return True
            if self.cutscene or self.world.cinematic():
                return None                   # a cutscene took the camera: nothing to learn
            if last and math.hypot(tx - last[0], ty - last[1]) < 48 and \
                    math.hypot(px - last[2], py - last[3]) >= 3:
                # It did not move: the camera stops short of the map's edge there. Not the
                # minimap's fault, so the offset learned from it goes back; no more clicks.
                if learned:
                    self.cal[:] = learned
                self._cam_edge = (x, y, tx, ty)
                log(f"CAMERA stops at {tx:.0f},{ty:.0f} (the map's edge)")
                return True
            last = (tx, ty, px, py)
            # Learn the minimap's offset a little at a time.
            learned = list(self.cal)
            self.cal[0] = max(-60.0, min(60.0, self.cal[0] - ex * k))
            self.cal[1] = max(-60.0, min(60.0, self.cal[1] + ey * k))
        return True

    MM_FILE = "minimap.json"

    def _mm_load(self):
        if getattr(self, "_mm_all", None) is None:
            try:
                with open(paths.data(self.MM_FILE), encoding="utf-8") as f:
                    self._mm_all = json.load(f)
            except (OSError, ValueError):
                self._mm_all = {}
        return self._mm_all

    def _mm_save(self):
        """The minimap's learned fit, kept for the next game (at most every few seconds)."""
        key = getattr(self, "_mm_key", None)
        if not key:
            return
        allm = self._mm_load()
        allm[key] = {"model": MM_MODEL, "cal": list(self.cal),
                     "samples": [list(map(list, self._mm_samples[0])), list(map(list, self._mm_samples[1]))]}
        if time.time() - getattr(self, "_mm_saved_at", 0.0) < 3:
            return
        self._mm_saved_at = time.time()
        try:
            tmp = paths.data(self.MM_FILE + ".tmp")
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump(allm, f)
            os.replace(tmp, paths.data(self.MM_FILE))
        except OSError as e:
            log(f"CAMERA could not save the minimap fit: {e!r}")

    def camera_go(self, x, y, near=160):
        """End: one minimap click now, the key answered at once; the camera's glide is
        checked behind, and a second click sent only if it landed far off and no other key
        came meanwhile (the minimap fit learns from it either way)."""
        if not gamewin.in_front():
            return False
        if self.cutscene:
            log("CAMERA not moved: a cutscene has the camera")
            return None
        cam = self.world.camera()
        if cam and math.hypot(cam[0][0] - x, cam[0][1] - y) < near:
            return True                       # already there: no click
        edge = self._cam_edge
        if cam and edge and math.hypot(edge[0] - x, edge[1] - y) < 64 and \
                math.hypot(cam[0][0] - edge[2], cam[0][1] - edge[3]) < 64:
            return True
        p = self._minimap_point(x, y)
        if not p:
            return False
        px, py, k = p
        if not self.tap(px, py):
            return None
        self._cam_token = getattr(self, "_cam_token", 0) + 1
        token = self._cam_token

        def check():
            try:
                got = self._camera_settled(cam)
                if not got:
                    return
                tx, ty = got[0][0], got[0][1]
                log(f"CAMERA wanted {x:.0f},{y:.0f} got {tx:.0f},{ty:.0f} (click {px:.0f},{py:.0f}, checked behind)")
                if cam and math.hypot(cam[0][0] - tx, cam[0][1] - ty) > 1:
                    for axis, w, q in ((0, tx, px), (1, ty, py)):
                        self._mm_samples[axis].append((w, q))
                        del self._mm_samples[axis][:-40]
                    self._mm_save()
                if math.hypot(tx - x, ty - y) < near or token != self._cam_token:
                    return                    # there, or you have moved on
                if self.cutscene or self.world.cinematic():
                    return
                self.cal[0] = max(-60.0, min(60.0, self.cal[0] - (tx - x) * k))
                self.cal[1] = max(-60.0, min(60.0, self.cal[1] + (ty - y) * k))
                with self._cam_lock:
                    if token == self._cam_token:
                        self.camera_to(x, y, near)
                        if token == self._cam_token:
                            self.recentre()
            except Exception as e:
                log(f"CAMERA check failed: {e!r}")
        threading.Thread(target=check, name="camera", daemon=True).start()
        return True

    def _camera_settled(self, before, most=0.45):
        """The camera once it has stopped after a minimap click: it glides there, and a
        reading on the way is hundreds of units short (and taught the minimap's offset
        wrong). The same reading three times, 20 ms apart."""
        t0 = time.time()
        seen = []
        while time.time() - t0 < most:
            time.sleep(0.02)
            cam = self.world.camera()
            if not cam:
                return None
            if before and cam[0] == before[0] and time.time() - t0 < 0.2:
                continue                      # not moving yet
            seen.append(cam[0])
            if len(seen) >= 3 and seen[-1] == seen[-2] == seen[-3]:
                return cam                    # still over 40 ms: stopped
        return self.world.camera()

    def project(self, x, y, z):
        """Where the point (x, y, z) is on the screen now, or None."""
        cam = self.world.camera()
        s = self._screen()
        if not cam or not s:
            return None
        (tx, ty, tz), (ex, ey, ez) = cam
        left, top, w, h, u, x0 = s
        d = (tx - ex, ty - ey, tz - ez)
        n = math.sqrt(sum(c * c for c in d))
        d = tuple(c / n for c in d)
        rn = math.hypot(d[0], d[1]) or 1.0
        r = (d[1] / rn, -d[0] / rn, 0.0)    # right = d x (0, 0, 1)
        up = (r[1] * d[2] - r[2] * d[1], r[2] * d[0] - r[0] * d[2], r[0] * d[1] - r[1] * d[0])
        v = (x - ex, y - ey, z - ez)
        zc = sum(a * b for a, b in zip(v, d))
        if zc <= 1:
            return None
        f = (w / 2) / FOV_TAN
        sx = left + w / 2 + f * sum(a * b for a, b in zip(v, r)) / zc
        share = self.view_share()
        sy = top + share / 2 * h - f * (share / VIEW_SHARES[0]) * sum(a * b for a, b in zip(v, up)) / zc
        return sx, sy

    def view_share(self):
        """The share of the screen's height the game's 3D view takes (VIEW_SHARES)."""
        share = getattr(self, "_view_share", None)
        if share is None:
            share = VIEW_SHARES[0]
            try:
                import json
                import paths
                with open(paths.data(VIEW_FILE), encoding="utf-8") as f:
                    got = float(json.load(f).get("share", share))
                if 0.5 < got < 1.0:
                    share = got
            except (OSError, ValueError, TypeError, AttributeError):
                pass
            self._view_share = share
        return share

    def _view_keep(self, share):
        """The view's share that a selection proved right: used from now on, and kept."""
        self._view_share = share
        log(f"VIEW the game's 3D view takes {share} of the screen's height: kept")
        try:
            import json
            import paths
            with open(paths.data(VIEW_FILE), "w", encoding="utf-8") as f:
                json.dump({"share": share}, f)
        except OSError as e:
            log(f"VIEW not saved: {e!r}")

    def _on_view(self, sx, sy, x=None, y=None):
        """On the game's view, not under the interface. With the world point: also near the
        camera's target (a point far away can project onto the screen by error)."""
        left, top, w, h = self._screen()[:4]
        if not (left + 4 < sx < left + w - 4 and top + 0.04 * h < sy < top + 0.74 * h):
            return False
        if x is not None:
            cam = self.world.camera()
            if cam and math.hypot(cam[0][0] - x, cam[0][1] - y) > 2200:
                return False
        return True

    def camera_to_pick(self):
        if not self.pick:
            self.say("Nothing picked", remember=False)
            return
        if self.pick.kind == W.KIND_OBJECTIVE:
            if not self.pick.busy:
                self.say("No place known for this objective", remember=False)
                return
            t = self.pick
            if not gamewin.in_front():
                self.say("The game is not in front", remember=False)
                return
            # Said at once; the camera glides there meanwhile.
            self.say(f"Camera on {t.name}" if t.tid in PLACE_WORDS else
                     f"Camera on the place for {t.name}", remember=False)
            self.camera_go(t.x, t.y)
            return
        t = self.fog_view(self.pick)
        if not gamewin.in_front():
            self.say("The game is not in front", remember=False)
            return
        self.say(f"Camera on {t.name}", remember=False)
        if self.camera_go(t.x, t.y) is None:
            self.say("The camera did not move: something covers the minimap", remember=False)
            return
        self.recentre()                   # the middle of the view: on the pick

    def ground_z(self, x, y):
        """The ground's height at (x, y): the camera's target height when it looks near
        there, else the height of the nearest unit or building."""
        cam = self.world.camera()
        if cam and math.hypot(cam[0][0] - x, cam[0][1] - y) < 500:
            return cam[0][2]
        near = [t for t in self.world.snapshot() if t.kind != W.KIND_ITEM and t.dist(x, y) < 1500]
        return min(near, key=lambda t: t.dist(x, y)).z if near else 0.0

    def _z(self, t):
        if t.kind == W.KIND_TREE:
            # Aim at the trunk, well above the foot: a click at the foot counts as ground
            # (a move, not a harvest).
            return (self.world.tree_z(t.x, t.y) or self.ground_z(t.x, t.y)) + 110
        return t.z

    def _central(self, sx, sy):
        left, top, w, h = self._screen()[:4]
        return left + 0.2 * w < sx < left + 0.8 * w and top + 0.2 * h < sy < top + 0.6 * h

    def select_unit(self, t, box_first=True, anywhere=False, escaped=False, other_view=False):
        """Selects one unit of yours, the camera centred on it first: a tight drag box
        around its feet (the box takes only units whose place is inside it, so not a
        neighbour, and not a building behind it), then a click on it. True when the panel
        then names it."""
        if not self.world.camera() and not (self.world.recheck_camera() and self.world.camera()):
            log("SELECT no camera yet")
            return False
        t = self.world.reread(t) or t
        p = self.project(t.x, t.y, t.z + 40)
        if not p or not (anywhere or self._central(*p)) or not self._on_view(*p, t.x, t.y) \
                or gamewin.owner_at(*p)[0] != self.pid:      # another window over it
            if self.camera_to(t.x, t.y, near=450) is None:
                return False
        tries = ("box", "click") if box_first else ("click", "box")
        if t.kind != W.KIND_BUILDING and not any(
                o.owner == self.me and o.addr != t.addr and o.kind != W.KIND_BUILDING
                and o.dist(t.x, t.y) < 450 for o in self.world.snapshot()):
            # Alone: a wider box finds it even hidden behind a building (a drag box takes
            # your own units only, so the building or creeps around are not picked).
            tries += ("wide",)
        for how in tries:
            t = self.world.reread(t) or t
            p = self.project(t.x, t.y, t.z + 40)
            feet = self.project(t.x, t.y, t.z)
            if not p or not feet or not self._on_view(*p):
                break
            if how == "click":
                if not self.tap(*p):
                    return False
                log(f"CLICK select {t.name} at {p[0]:.0f},{p[1]:.0f}")
            else:
                if gamewin.owner_at(*feet)[0] != self.pid:
                    return False
                b = (0.04 if how == "wide" else 0.008) * self._screen()[3]
                with self.mouse_hold():
                    mouse.box(feet[0] - b, feet[1] - b, feet[0] + b, feet[1] + b)
                log(f"BOX{' wide' if how == 'wide' else ''} select {t.name} around {feet[0]:.0f},{feet[1]:.0f}")
            if self._panel_wait(t, 0.3):
                self.sel_name = self.selected_name()
                self.sel_known = ([t], self._panel_sig())
                return True
            if not self.selected_name() and t.owner == self.me:
                # The panel shows nothing: its texts are new to the mod (the first selection
                # of a match draws them where it has not searched; a search takes seconds).
                # A tight box around your own unit's feet selects it: taken as selected now,
                # the texts looked for in the background (the panel's name is said then).
                self.world.refresh_text_areas_soon(every=3)
                log(f"SELECT {t.name}: the panel's texts are not known yet; taken as selected")
                self.unverified = (t.addr, t.name, time.time())
                self.sel_known = ([t], self._panel_sig())
                return True
        log(f"SELECT failed: {t.name}, panel says {self.selected_name()!r}")
        if not other_view:
            # Aimed beside it? The game's view may be another height than the mod takes it
            # for (VIEW_SHARES): the other one tried, and kept when it selects.
            keep = self.view_share()
            for share in VIEW_SHARES:
                if share == keep:
                    continue
                self._view_share = share
                log(f"SELECT {t.name} again, the view taken as {share} of the screen's height")
                if self.select_unit(t, box_first, anywhere, escaped=True, other_view=True):
                    self._view_keep(share)
                    return True
            self._view_share = keep
        if not escaped and self._clear_target_mode():
            return self.select_unit(t, box_first, anywhere, escaped=True)
        return False

    def _panel_wait(self, t, secs):
        """True when the unit panel names t within secs."""
        end = time.time() + secs
        while time.time() < end:
            time.sleep(0.01)
            if self.panel_is(t)[0]:
                return True
        return False

    def _clear_target_mode(self):
        """The game waits for a target or a building's place (the card shows only Cancel):
        a click would be that order, not a selection. Escape ends it. Never with a building
        selected (Escape there cancels its work) or anything else on the card."""
        lets = self._letters()
        if set(lets) - {(3, 2)}:
            return False
        name = self.selected_name()
        mine = {t.name for t in self.world.snapshot() if t.owner == self.me
                and t.kind != W.KIND_BUILDING} | set(self.hero_names.values())
        if not name or name not in mine or self.panel_work() is not None:
            return False
        keys.press(0x1B)
        self.game_target_at = 0.0
        log(f"SELECT the game waited for a target ({name} selected): Escape first")
        time.sleep(0.06)
        return True

    def view_centre(self):
        """The middle of the game's view on the screen (above the bottom panel)."""
        sc = self._screen()
        if not sc:
            return None
        left, top, w, h = sc[:4]
        return left + w / 2, top + self.view_share() / 2 * h

    def _centred(self, p):
        """True when the screen point is in the middle of the view."""
        c, sc = self.view_centre(), self._screen()
        return bool(p and c) and abs(p[0] - c[0]) < 0.1 * sc[2] and abs(p[1] - c[1]) < 0.1 * sc[3]

    def _place_words(self, t):
        """"the place for Rescue Grommash"; a base without a gold mine by its number."""
        if t.tid in PLACE_WORDS:
            b = self.base_of(t.x, t.y)
            what = {b"strt": "start position", b"gone": "collapsed gold mine",
                    b"home": "main"}.get(t.tid, t.name.lower())
            return f"B{b[0]}, the {what}" if b and t.tid != b"camp" else f"the {what}"
        return f"the place for {t.name}"

    def click_pick(self, right, quiet=False):
        """[ / ]: a left or right click in the middle of the screen. The camera centres on the
        scanner's pick first (an objective's or start position's place too), so the click is
        on it; with nothing picked, the middle of the view as it is. True when given."""
        if not gamewin.in_front():
            self.say("The game is not in front", remember=False)
            return False
        if not self.pick or self.pick.kind == W.KIND_OBJECTIVE:
            if right:
                self.game_target_at = 0.0     # a right click ends the game's target mode
            if self.pick and self.pick.busy and self.aiming() and not right:
                # The game waits for a target and the place is ground: the place on the screen,
                # else the minimap there (where a click while aiming is the order itself).
                x, y = self.pick.x, self.pick.y
                q = self.project(x, y, self.ground_z(x, y))
                if not (q and self._on_view(*q, x, y)):
                    q = self._minimap_point(x, y)
                if not q or not self.tap(q[0], q[1], right=right):
                    return False
                log(f"CLICK target {self.pick.name} at {q[0]:.0f},{q[1]:.0f}")
                if not quiet:
                    self.say(f"{self.targeting or 'Target'}: {self._place_words(self.pick)}", remember=False)
                self.targeting = None
                self.game_target_at = 0.0
                return True
            if self.pick and self.pick.busy and self.camera_to(self.pick.x, self.pick.y, near=120) is None:
                return False
            c = self.view_centre()
            if self.pick and self.pick.busy:
                # The camera may stop short of it (the map's edge): the place itself, on screen.
                x, y = self.pick.x, self.pick.y
                q = self.project(x, y, self.ground_z(x, y))
                if q and not self._centred(q) and self._on_view(*q, x, y):
                    c = q
            if not c or not self.tap(c[0], c[1], right=right):
                return False
            what = self._place_words(self.pick) if self.pick and self.pick.busy else "the middle of the screen"
            log(f"CLICK {'right' if right else 'left'} centre at {c[0]:.0f},{c[1]:.0f} ({what})")
            if right:
                self.targeting = None
            if not quiet:
                self.say(f"{'Right click' if right else 'Click'} on {what}", remember=False)
            return True
        t = self.fog_view(self.pick)
        if right and not self.aiming() and t.owner == W.NEUTRAL_PASSIVE \
                and t.kind == W.KIND_BUILDING and not t.is_mine:
            # A shop, the tavern, a mercenary camp: a right click on it does not walk your
            # units there, so a move to the ground beside it, on your side (close enough to
            # buy from it).
            # On the side your selection comes from (the far side can be trees).
            sel = [u for u in (self.world.reread(x) for x in (self.sel_known or ([], None))[0])
                   if u is not None] if self.sel_known else []
            fx, fy = ((sum(u.x for u in sel) / len(sel), sum(u.y for u in sel) / len(sel))
                      if sel else self.main)
            d = math.hypot(fx - t.x, fy - t.y) or 1.0
            gx, gy = t.x + (fx - t.x) / d * 200, t.y + (fy - t.y) / d * 200
            if self.camera_to(gx, gy, near=120) is None:
                return False
            self._own_key_at = time.time()
            keys.press(0x4D)                  # M, the game's Move key: the click is its target
            time.sleep(0.05)
            self.targeting = "Move"
            try:
                ok = self.click_ground(gx, gy, False, quiet=True)
            finally:
                self.targeting = None
            if ok and not quiet:
                self.say(f"Moving beside the {t.name}", remember=False)
            return bool(ok)
        p = self.project(t.x, t.y, self._z(t) + 40)
        if right:
            self.game_target_at = 0.0
        aiming = self.aiming() and not right
        if aiming and p and self._on_view(*p, t.x, t.y):
            pass                              # on the screen: the target click as it is
        elif aiming:
            # A minimap click now would be the order itself, at the ground there: cancel it,
            # the camera to the pick, and the order again from you.
            keys.press(0x1B)
            self.game_target_at = 0.0
            self.targeting = None
            time.sleep(0.05)
            self.camera_to(t.x, t.y, near=120)
            self.say(f"{t.name} was off the screen: order cancelled, camera on it. "
                     "Give the order again, then left bracket", remember=False)
            return False
        elif not (p and self._centred(p) and self._on_view(*p, t.x, t.y)):
            # Centred on it: the camera goes there (once: near the map's edge it stops short,
            # and the thing is then off centre but on the screen).
            if self.camera_to(t.x, t.y, near=120) is None:
                return False
            t = self.fog_view(self.pick)
            p = self.project(t.x, t.y, self._z(t) + 40)
        if not p or not self._on_view(*p, t.x, t.y):
            self.say("Can't reach it on the screen", remember=False)
            return False
        if not self.tap(p[0], p[1], right=right):     # a held Shift reaches the game too: queued order
            return False
        log(f"CLICK {'right' if right else 'left'} {t.name} at {p[0]:.0f},{p[1]:.0f}")
        if quiet:
            if right:
                self.targeting = None
            return True
        if right:
            self.targeting = None            # a right click ends the game's target mode too
            self.say(f"Right click on {t.name}", remember=False)
            return True
        if aiming:
            self.say(f"{self.targeting or 'Target'}: {t.name}", remember=False)
            self.targeting = None
            self.game_target_at = 0.0
            return True
        time.sleep(0.12)
        name = self.selected_name()
        self.sel_name = name or self.sel_name
        self.say(f"Selected {name}" if name else f"Clicked {t.name}", remember=False)
        return True

    def aiming(self):
        """The game waits for a target (an order key, yours or the mod's)."""
        return self.targeting is not None or time.time() - self.game_target_at < 10

    def select_pick(self):
        """Home: the game selects the scanner's pick (a left click), told by the unit panel.
        Your own things are selected by name (a box around their feet, then a click) as for
        their menu; others by a click on them while in sight."""
        t = self.pick
        if t is None:
            self.say("Nothing picked", remember=False)
            return
        if t.kind == W.KIND_OBJECTIVE:
            self.say(f"{PLACE_WORDS[t.tid]}: End moves the camera there" if t.tid in PLACE_WORDS else
                     "An objective: Enter reads it, End moves the camera to its place", remember=False)
            return
        if t.kind == W.KIND_TREE:
            self.say("Trees can't be selected; Enter gives orders there", remember=False)
            return
        if t.kind == W.KIND_OBSTACLE:
            self.say(f"A {t.name.lower()} can't be selected; Enter attacks it with your selection",
                     remember=False)
            return
        if self.targeting is not None:
            # The game waits for a target: a click now would give that order.
            self.say(f"Choosing a target for {self.targeting}: Enter or left bracket uses the pick, "
                     "Escape cancels", remember=False)
            return
        if not gamewin.in_front():
            self.say("The game is not in front", remember=False)
            return
        now = self.world.reread(t) if t.addr else None
        if now is not None and now.tid == t.tid and not now.in_play:
            self.say(f"The {t.name} is not on the map now", remember=False)
            return
        if t.owner == self.me:
            if now is None or now.tid != t.tid or now.owner != self.me:
                self.say(f"The {t.name} is gone", remember=False)
                return
            if now.hidden:
                self.say(f"The {t.name} is inside a building or a gold mine at work; it can be "
                         "selected when it comes out", remember=False)
                return
            if not self.select_unit(now, box_first=now.kind != W.KIND_BUILDING):
                why = ("the mod is still finding the camera; try again in a moment"
                       if not self.world.camera() else "try again")
                self.say(f"Could not select the {t.name}; {why}", remember=False)
                return
            self.say(f"Selected {self.named(now)}", remember=False)
            return
        v = self.fog_view(t)
        if not (v.seen or v.is_mine):
            self.say(f"The {t.name} is not in sight; only what you see can be selected", remember=False)
            return
        if now is not None and now.tid != t.tid:
            self.say(f"The {t.name} is gone", remember=False)
            return
        if not self.click_pick(right=False, quiet=True):
            return
        ok, name = False, ""
        for _ in range(10):
            time.sleep(0.03)
            ok, name = self.panel_is(t)
            if ok:
                break
        if not ok and not name and self.world.refresh_text_areas():
            # The panel's texts were new to the mod: looked at again now they are known.
            for _ in range(10):
                time.sleep(0.03)
                ok, name = self.panel_is(t)
                if ok:
                    break
        if name:
            self.sel_name = self.selected_name()
        if ok:
            self.say(f"Selected {name}, {self.owner_word(t.owner)}", remember=False)
        elif name:
            self.say(f"Selected {name}, not the {t.name}: something else was under the click", remember=False)
        else:
            self.say(f"Could not select the {t.name}", remember=False)

    # ------------------------------------------------------------ status keys
    def selected_name(self):
        return self._panel_name_hp()[0]

    def status_R(self):
        tb = self.world.top_bar()
        parts = []
        if tb.get("gold"):
            parts.append(f"{tb['gold']} gold")
        if tb.get("lumber"):
            parts.append(f"{tb['lumber']} lumber")
        if tb.get("food"):
            parts.append(f"food {self.board_line(tb['food'])}")
        if tb.get("upkeep"):
            parts.append(tb["upkeep"])
        self.say(", ".join(parts) if parts else "No resources read")

    def status_S(self):
        texts = self.world.panel_texts()
        line = self.selection_line()
        name = self.selected_name()
        if texts:
            rest = [(t[0], t[1], t[2].strip()) for t in texts
                    if t[2].strip() != name and not re.match(r"\s*\d+\s*/\s*\d+\s*$", t[2])]
            if not line and all(x[2].isdigit() for x in rest):
                rest = []                 # only badges (a group's panel): not one unit's details
            # Each label ("Damage:") with its value: under it, or beside it on its line. A
            # hero's panel has two columns (Damage, Armor; Strength, Agility, Intelligence).
            labels = [x for x in rest if x[2].endswith(":")]
            vals = [x for x in rest if not x[2].endswith(":")]
            used, pairs = set(), []
            for lab in labels:
                best = None
                for i, v in enumerate(vals):
                    if i in used:
                        continue
                    dy = v[0] - lab[0]            # -top: larger is lower on the screen
                    under = abs(v[1] - lab[1]) < 0.02 and 0 < dy < 0.03
                    beside = abs(dy) < 0.006 and 0 < v[1] - lab[1] < 0.08
                    if (under or beside) and (best is None or abs(dy) < best[0]):
                        best = (abs(dy), i)
                if best:
                    used.add(best[1])
                    pairs.append((lab, vals[best[1]][2]))
            pairs.sort(key=lambda p: (round(p[0][1] / 0.04), p[0][0]))   # column by column
            parts = [v[2] for i, v in enumerate(vals) if i not in used and not v[2].isdigit()]
            parts += [f"{lab[2]} {val}" for lab, val in pairs]
            out = ", ".join(([line] if line else []) + parts)
            if out:
                self.say(out)
                return
        self.say(self._group_line() or "Nothing selected")

    def _group_line(self):
        """Several units selected (the panel shows their pictures, no name): what the mod
        selected, if the panel is still that; else that a group is selected."""
        known = self.sel_known
        if known and len(known[0]) > 1 and known[1] == self._panel_sig():
            kinds = {}
            for t in known[0]:
                kinds[t.name] = kinds.get(t.name, 0) + 1
            return f"{len(known[0])} selected: " + ", ".join(
                f"{n} {k}" for k, n in sorted(kinds.items(), key=lambda e: -e[1]))
        # The panel of a group shows the first unit's health ("407 / 700") but no name.
        words = [t[2] for t in self.world.panel_texts()
                 if not re.match(r"\s*\d+\s*(/\s*\d+\s*)?$", W.strip_colours(t[2]))]   # health, badges
        if words or self.selected_name():
            return ""
        # No name on the panel, yet buttons on the card: a group (the panel shows pictures).
        return "Several units selected" if self._letters() else ""

    def _counts(self, pred):
        counts = {}
        for t in self.world.snapshot():
            if pred(t):
                counts[t.name] = counts.get(t.name, 0) + 1
        return ", ".join(f"{n} {k}" for k, n in sorted(counts.items(), key=lambda kv: -kv[1]))

    def status_U(self):
        s = self._counts(lambda t: t.owner == self.me and t.kind in (W.KIND_GROUND, W.KIND_AIR, 1))
        self.say(f"Your units: {s}" if s else "No units")

    def status_B(self):
        s = self._counts(lambda t: t.owner == self.me and t.kind == W.KIND_BUILDING)
        self.say(f"Your buildings: {s}" if s else "No buildings")

    def status_E(self):
        self._remember_enemy_buildings(self.world.snapshot())
        seen = self._counts(lambda t: self.is_enemy(t.owner) and t.seen
                            and t.kind in (W.KIND_GROUND, W.KIND_AIR, 1))
        known = {}
        for t in self.enemy_buildings.values():
            known[t.name] = known.get(t.name, 0) + 1
        parts = []
        if seen:
            parts.append(f"Enemies in sight: {seen}")
        if known:
            parts.append("enemy buildings seen: " + ", ".join(f"{n} {k}" for k, n in known.items()))
        self.say(". ".join(parts) if parts else "No enemies seen")

    def status_O(self):
        if not self.pick:
            self.say("Nothing picked", remember=False)
            return
        if self.pick.kind == W.KIND_OBJECTIVE:
            self.say_objective(self.pick)
            return
        if self.pick.kind == W.KIND_TREE:
            # Trees belong to no one: what the scanner said of them (how many, who gathers).
            line = next((e[0] for e in (self.items or []) if e[1] is self.pick and e[0]), "")
            self.say(line or f"{self.pick.name}, {self.where(self.pick.x, self.pick.y)}")
            return
        t = self.fog_view(self.pick)
        fog = "" if t.owner == self.me or t.seen or t.is_mine or t.kind == W.KIND_TREE \
            else f", {self.fog_word(t)}"
        self.say(f"{t.name}, {self.owner_word(t.owner)}, {self.where(t.x, t.y)}{fog}")

    def status_K(self):
        cam = self.world.camera()
        if not cam:
            self.say("Camera not found")
            return
        self.say(f"Camera {self.where(cam[0][0], cam[0][1])}")

    # ------------------------------------------------------------ Ctrl+F keys (as in DoW and CoH3 Access)
    def _top(self):
        tb = self.world.top_bar()
        return {k: W.strip_colours(v).strip() for k, v in tb.items()}

    def fkey_F2(self, shift):
        """Gold, lumber and food. Shift: with upkeep and what it does."""
        tb = self._top()
        food = re.sub(r"\s*/\s*", " of ", tb.get("food", "?"))
        res = f"{tb.get('gold', '?')} gold, {tb.get('lumber', '?')} lumber, food {food}"
        pop = tb.get("upkeep", "")
        if shift:
            self.say(f"{res}, {pop}. Upkeep takes part of the gold your workers bring in: "
                     "none up to 50 food, 30 percent up to 80, 60 percent above")
        else:
            self.say(res)

    def _single(self):
        """The panel shows one unit's details (a group shows only its portraits)."""
        return any(W.strip_colours(t).strip() in ("Damage:", "Armor:", "Status:")
                   or re.match(r"\s*(?:Level|Poziom)\s+\d+:?\s", W.strip_colours(t), re.I)
                   for _, r, t in self.world.texts_now() if 0.0 < r[0] < 0.135 and 0.2 < r[1] < 0.75)

    def _shift_add(self, u, got=(), others=()):
        """Adds a unit of yours to the selection, Shift already held. A tight box around its
        feet: with Shift a box only adds, never takes a unit out. When one of your other
        units (a worker) stands in that box, a click on its body instead, if no unit already
        selected stands where the click lands (with Shift a click on a selected unit takes
        it out)."""
        f = self.project(u.x, u.y, u.z)
        body = self.project(u.x, u.y, u.z + 40)
        if not f or not body or gamewin.owner_at(*body)[0] != self.pid:
            return False
        b = 0.008 * self._screen()[3]

        def near(pt, ts, r):
            for o in ts:
                q = self.project(o.x, o.y, o.z)
                if q and abs(q[0] - pt[0]) < r and abs(q[1] - pt[1]) < r:
                    return True
            return False
        for size in (b, 0.5 * b):
            if not near(f, others, size + 2):
                mouse.box(f[0] - size, f[1] - size, f[0] + size, f[1] + size)
                return True
        if near(body, got, 2.5 * b) or near(body, others, 2.5 * b):
            log(f"ARMY {u.name} at {u.x:.0f},{u.y:.0f} stands too close to others to click")
            return False
        mouse.tap(*body)
        return True

    def _panel_sig(self):
        """What the unit panel shows now, without numbers that change (health, mana)."""
        out = []
        for _, r, t in self.world.texts_now():
            # The panel only (not a game message just above it, such as "Game Saved").
            if 0.0 < r[0] < 0.135 and 0.2 < r[1] < 0.62 and r[3] > r[1]:
                t = W.strip_colours(t).strip()
                if t and not re.match(r"[\d\s/:.-]*$", t):
                    out.append((round(r[0], 2), round(r[1], 2), t))
        return tuple(sorted(out))

    def _note_selection(self, units):
        """The mod selected these: remembered while the panel stays the same."""
        time.sleep(0.08)
        self.sel_known = ([u for u in units if u is not None], self._panel_sig())

    def _describe(self, units):
        """"Thrall, Far Seer, 5 Grunt, mostly at B1": heroes by name, the others counted."""
        heroes = [self.named(t) for t in units if t.tid[:1].isupper()]
        kinds = {}
        for t in units:
            if not t.tid[:1].isupper():
                kinds[t.name] = kinds.get(t.name, 0) + 1
        parts = heroes + [f"{n} {k}" if n > 1 or len(units) > 1 else k
                          for k, n in sorted(kinds.items(), key=lambda e: -e[1])]
        cx = sorted(t.x for t in units)[len(units) // 2]
        cy = sorted(t.y for t in units)[len(units) // 2]
        where = self.where(cx, cy)
        text = ", ".join(parts)
        return f"{text}, {'mostly ' if len(units) > 1 else ''}{where}" if where else text

    def group_key(self, n, ctrl):
        """Ctrl+number made a control group (the game's key): what went in and where.
        The number alone called one back: the same, when the mod knows what is in it."""
        time.sleep(0.12)                      # the game first
        if ctrl:
            known = self.sel_known
            units = None
            if known and known[0] and known[1] == self._panel_sig():
                units = [u for u in (self.world.reread(t) for t in known[0])
                         if u is not None and u.owner == self.me and u.in_play]
            if units:
                self.groups[n] = [u.addr for u in units]
                text = f"Group {n}: {self._describe(units)}"
            else:
                name = self.selected_name()
                if not name:
                    return
                mine = {t.name for t in self.world.snapshot() if t.owner == self.me} | set(self.hero_names.values())
                if name not in mine:
                    return                    # the game refuses a group of what isn't yours
                self.groups[n] = None
                p = self.pick
                place = self.where(p.x, p.y) if p is not None and name in (p.name, self.hero_names.get(p.addr)) else ""
                text = f"Group {n}: {name}" + (f", {place}" if place else "")
            log(f"GROUP set {text}")
            self.say(text, remember=False)
            return
        addrs = self.groups.get(n)
        if not addrs:
            # Not known to the mod (made before it started, or of one unit): what the game
            # selected now.
            last = getattr(self, "_group_said", (None, 0.0))
            self._group_said = (n, time.time())
            if last[0] == n and time.time() - last[1] < 0.6:
                return
            text = ""
            end = time.time() + 0.5
            while not text and time.time() < end:       # the panel is redrawn over a frame or two
                time.sleep(0.05)
                text = self.selected_name() or self._group_line()
            if text:
                self.say(f"Group {n}: {text}", remember=False)
            else:
                log(f"GROUP {n} called: nothing to say from the panel")
            return
        last = getattr(self, "_group_said", (None, 0.0))
        self._group_said = (n, time.time())
        if last[0] == n and time.time() - last[1] < 0.6:
            return                            # a double tap (the game's camera jump): said once
        alive = {t.addr: t for t in self.world.snapshot() if t.owner == self.me}
        units = [alive[a] for a in addrs if a in alive]
        if not units:
            self.say(f"Group {n}: none left", remember=False)
            return
        self.sel_known = (units, self._panel_sig())
        self.say(f"Group {n}: {self._describe(units)}", remember=False)

    def fkey_F3(self, shift):
        """Selects all your army (not workers), so Ctrl and a number makes it a group.
        Shift: only says what it is and where."""
        if shift:
            self.status_C()
            return
        if self._army_busy:
            return
        self._army_busy = True
        threading.Thread(target=self._select_army_safe, name="army", daemon=True).start()

    def _select_army_safe(self):
        try:
            self.select_army()
        except Exception as e:
            log(f"ARMY failed: {e!r}")
            self.say("Could not select the army", remember=False)
        finally:
            self._army_busy = False
            self.recentre()

    def select_army(self):
        army = [t for t in self.world.snapshot() if t.owner == self.me and not t.hidden
                and t.kind in (W.KIND_GROUND, W.KIND_AIR, 1) and t.tid not in WORKERS]
        if not army:
            self.say("No army", remember=False)
            return
        if not gamewin.in_front():
            self.say("The game is not in front", remember=False)
            return
        if self.targeting is not None:
            self.say(f"Choosing a target for {self.targeting}: Escape cancels it first", remember=False)
            return
        # Ctrl still held would make the game's click "all of this kind on the screen".
        t0 = time.time()
        while time.time() - t0 < 1.5 and any(gamewin.user32.GetAsyncKeyState(k) & 0x8000
                                             for k in (0x10, 0x11, 0x12)):
            time.sleep(0.02)
        self._clear_target_mode()
        cam = self.world.camera()
        start = (cam[0][0], cam[0][1]) if cam else None
        ox, oy = start or self.main
        chosen = sorted(army, key=lambda t: t.dist(ox, oy))[:SELECT_MAX]
        with self.mouse_hold():
            got, moved = self._army_pass(chosen, first=True)
            if len(got) > 1 and self._single_soon():
                # The game kept one: the others once more, added with Shift.
                log(f"ARMY the game kept one unit only: {got[0].name}; adding the others again")
                more, moved2 = self._army_pass([t for t in chosen if t.addr != got[0].addr], first=False)
                moved = moved or moved2
            if moved and start:
                self.camera_to(*start)         # the camera back where you had it
        if self.cutscene:
            self.say("Stopped: a cutscene started", remember=False)
            return
        if not got:
            self.say("Could not select the army", remember=False)
            return
        if len(got) > 1 and self._single_soon():
            log(f"ARMY the game kept one unit only: {got[0].name}")
            self.sel_known = ([got[0]], self._panel_sig())
            self.say(f"Only {self.named(got[0])} is selected: the game did not take the others",
                     remember=False)
            return
        kinds = {}
        for t in got:
            kinds[t.name] = kinds.get(t.name, 0) + 1
        parts = ", ".join(f"{n} {k}" for k, n in sorted(kinds.items(), key=lambda e: -e[1]))
        missed = min(len(army), SELECT_MAX) - len(got)
        if len(army) > SELECT_MAX:
            parts += f". The game selects {SELECT_MAX} at most: the {SELECT_MAX} nearest the camera"
        log(f"ARMY selected {len(got)} of {len(army)} in {time.time() - t0:.2f} s: {parts}")
        self._note_selection(got)
        self.say(f"Army selected, {len(got)}: {parts}" + (f". {missed} could not be reached" if missed else "")
                 + ". Control and a number makes a group", remember=False)

    def _single_soon(self):
        """The panel shows one unit, after the moment it takes to change."""
        for _ in range(6):
            if not self._single():
                return False
            time.sleep(0.04)
        return True

    def _army_on_view(self, u):
        """On the game's view near the middle (toward the edges the worked-out place drifts
        enough to miss), not behind its interface or another window."""
        f = self.project(u.x, u.y, u.z)
        body = self.project(u.x, u.y, u.z + 40)
        return bool(f and body and self._on_view(*f, u.x, u.y) and self._central(*body)
                    and gamewin.owner_at(*body)[0] == self.pid)

    def _army_pass(self, left, first, avoid=None):
        """Selects the units a screenful at a time: one drag box around all of them on the
        screen (split where a worker stands in it). first: the first box replaces the
        selection, checked on the panel; after it, boxes add with Shift held.
        (units selected, whether the camera moved)."""
        left = list(left)
        names = {t.name for t in left} | {self.hero_names.get(t.addr) for t in left}
        got, moved, tries = [], False, 0
        while left:
            if self.cutscene or not gamewin.in_front():
                log("ARMY stopped: a cutscene started" if self.cutscene else "ARMY stopped: the game went to the back")
                break
            cam = self.world.camera()
            if cam and moved:
                # The nearest unit left to where the camera is now: the shortest way round.
                cx0, cy0 = cam[0][0], cam[0][1]
                left.sort(key=lambda o: o.dist(cx0, cy0))
            t = self.world.reread(left[0]) or left[0]
            if not self._army_on_view(t):
                # The middle of the units near it: more of them on one screen.
                near = [t] + [u for u in (self.world.reread(o) or o for o in left[1:])
                              if abs(u.x - t.x) < 700 and abs(u.y - t.y) < 450]
                # The middle of their spread (not their average): the most on one screen.
                cx = (min(u.x for u in near) + max(u.x for u in near)) / 2
                cy = (min(u.y for u in near) + max(u.y for u in near)) / 2
                if self.camera_to(cx, cy, near=120) is None:
                    break
                moved = True
                time.sleep(0.03)               # the view settles before the places are read
                tries += 1
            here = []
            for o in list(left):
                u = self.world.reread(o)
                if u is None or u.tid != o.tid or not u.in_play:
                    left = [x for x in left if x.addr != o.addr]     # died or went away
                elif self._army_on_view(u):
                    here.append(u)
            if not here:
                if tries < 3:
                    # The camera right over it this time.
                    if self.camera_to(t.x, t.y, near=60) is None:
                        break
                    moved = True
                    time.sleep(0.03)
                    tries += 1
                    continue
                f = self.project(t.x, t.y, t.z + 40)
                log(f"ARMY could not reach {t.name} at {t.x:.0f},{t.y:.0f} (screen {f})")
                left = [x for x in left if x.addr != t.addr]
                tries = 0
                continue
            tries = 0
            if avoid is not None:
                others = avoid()
            else:
                others = [o for o in self.world.snapshot() if o.owner == self.me and not o.hidden
                          and o.kind in (W.KIND_GROUND, W.KIND_AIR, 1) and o.tid in WORKERS]
            if first:
                # One unit alone first, no Shift: it replaces the selection (checked on the
                # panel by name). The group boxes after it only add.
                one = self._army_boxes([here[0]], others)
                ok = False
                inside = [here[0]]
                if one and one[0][0] is not None:
                    rect = one[0][0]
                    # The roomy box may hold more of the army: all of them are taken.
                    for u in here[1:]:
                        f = self.project(u.x, u.y, u.z)
                        if f and rect[0] <= f[0] <= rect[2] and rect[1] <= f[1] <= rect[3]:
                            inside.append(u)
                    before = self._panel_sig()
                    self._do_box(rect)
                    end = time.time() + 0.3
                    while time.time() < end:
                        time.sleep(0.01)
                        if self._single():
                            # A hero shows its own name ("Jubei"), its kind under it.
                            if self.selected_name() in names or self._panel_class() in names:
                                ok = True
                                inside = [here[0]] if len(inside) > 1 else inside
                                break
                        elif len(inside) > 1 and self._panel_sig() != before:
                            ok = True             # a group of them on the panel
                            break
                if not ok:
                    log(f"ARMY the first box took {self.selected_name()!r}; a click on {here[0].name}")
                    if not self.select_unit(here[0], box_first=False):
                        left = [x for x in left if x.addr != here[0].addr]
                        continue
                    inside = [here[0]]
                got += inside
                first = False
                taken = {u.addr for u in inside}
                here = [u for u in here if u.addr not in taken]
                left = [x for x in left if x.addr not in taken]
                if not here:
                    continue
            plan = self._army_boxes(here, others)
            done = set(a for _, us in plan for a in (u.addr for u in us))
            if plan:
                self._shift_held()
                try:
                    for rect, us in plan:
                        if rect is None:
                            if self._shift_add(us[0], got, others):
                                got.append(us[0])
                        else:
                            self._do_box(rect)
                            got += us
                finally:
                    keys.up(0x10)
            left = [x for x in left if x.addr not in done]
        return got, moved

    def _shift_held(self):
        """Shift down, and the game sees it before the next click."""
        keys.down(0x10)
        for _ in range(5):
            time.sleep(0.02)
            if gamewin.user32.GetAsyncKeyState(0x10) & 0x8000:
                break
        time.sleep(0.02)

    def _do_box(self, rect):
        # Your own Control or Alt held would change what the game's box takes.
        t0 = time.time()
        while time.time() - t0 < 1.0 and any(gamewin.user32.GetAsyncKeyState(k) & 0x8000
                                             for k in (0x11, 0x12)):
            time.sleep(0.02)
        x0, y0, x1, y1 = rect
        mouse.box(x0, y0, x1, y1)

    def _army_boxes(self, here, others):
        """[(rect, units)] drag boxes that take all of here and none of others (workers): the
        whole group in one box, split in two where a worker stands in it; a unit alone with a
        worker at its feet: (None, [unit]) for a click on its body."""
        b = 0.008 * self._screen()[3]
        feet = [(u, self.project(u.x, u.y, u.z)) for u in here]
        feet = [(u, f) for u, f in feet if f]
        wk = [q for q in (self.project(o.x, o.y, o.z) for o in others) if q]

        def rect_of(group, m):
            # Taller above the feet: a unit's body stands above its place on the ground.
            xs = [f[0] for _, f in group]
            ys = [f[1] for _, f in group]
            return min(xs) - m, min(ys) - 2 * m, max(xs) + m, max(ys) + m

        def clear(r):
            return not any(r[0] - 2 <= q[0] <= r[2] + 2 and r[1] - 2 <= q[1] <= r[3] + 2 for q in wk)

        def plan(group, depth):
            if not group:
                return []
            # Roomy first (the worked-out place can be off by a few dozen pixels); tighter
            # only where a worker stands near.
            for m in (3 * b, 1.5 * b, b, 0.5 * b):
                r = rect_of(group, m)
                if clear(r):
                    return [(r, [u for u, _ in group])]
            if len(group) == 1 or depth > 4:
                return [(None, [u]) for u, _ in group]
            r = rect_of(group, 0)
            axis = 0 if r[2] - r[0] >= r[3] - r[1] else 1
            group = sorted(group, key=lambda e: e[1][axis])
            half = len(group) // 2
            return plan(group[:half], depth + 1) + plan(group[half:], depth + 1)
        return plan(feet, 0)

    def fkey_F4(self, shift):
        tb = self._top()
        self.say(f"Food {self.board_line(tb.get('food', '?'))}, {tb.get('upkeep', '')}".rstrip(", "))

    def fkey_F5(self, shift):
        """The last game message again; again: the one before. Shift: forward."""
        if not self.messages:
            self.say("No messages", remember=False)
            return
        if time.time() - self.f5_at > 4:
            self.f5_index = len(self.messages)
        self.f5_at = time.time()
        self.f5_index += 1 if shift else -1
        self.f5_index = max(0, min(len(self.messages) - 1, self.f5_index))
        m = self.messages[self.f5_index].rstrip(" .")
        self.say(f"{m}, {self.f5_index + 1} of {len(self.messages)}", remember=False)

    def fkey_F6(self, shift):
        """Information on the scanner's pick, or on the selection."""
        t = self.pick
        if t is not None and t.kind == W.KIND_OBJECTIVE:
            self.say_objective(t)
            return
        if t is not None and t.kind == W.KIND_TREE:
            self.status_O()                   # trees: the pick's line (how many, who gathers)
            return
        if t is not None:
            t = self.fog_view(t)
            who = self.owner_word(t.owner)
            seen = "in sight" if t.seen or t.owner == self.me else self.fog_word(t)
            parts = [t.name, who, seen, self.where(t.x, t.y)]
            # The selection's panel when it is this one (by name: another of the same name
            # may be the one selected, which its health then tells apart).
            line = self.selection_line() \
                if t.owner == self.me and self.sel_name in (t.name, self.hero_names.get(t.addr)) else ""
            hp = self.health_of(t)
            if hp:
                most = round(hp[1])
                words = f"health {min(math.ceil(hp[0] - 1e-3), most)} of {most}"
                if line and "health " in line and words not in line:
                    line = ""             # another of its name is selected
                if words not in line:
                    parts.insert(1, words)
            elif not line and t.addr and (t.seen or t.owner == self.me) \
                    and t.kind in (W.KIND_GROUND, W.KIND_AIR, W.KIND_BUILDING, 1):
                parts.insert(1, "health not read: select it to hear the panel's")
            if line:
                parts.append(line)
            self.say(", ".join(p for p in parts if p))
        else:
            self.status_S()

    def fkey_F7(self, shift):
        """The campaign's objectives, short: the open ones (Shift: all)."""
        qs = self.campaign.objectives()
        if not shift:
            qs = [q for q in qs if not (q.done or q.failed)]
        board = [self.board_line(t) for t in self.board]
        if not qs:
            self.say(". ".join(board) if board else
                     "No objectives yet" if self.campaign.active or self.campaign.map
                     else "No objectives: not a campaign map")
            return
        self.say(". ".join(board + [self.campaign.line(q) for q in qs]))

    def fkey_F8(self, shift):
        self.status_I()

    def idle_count(self):
        """The count on the game's idle worker button: 0 when the button is not shown."""
        for _, r, t in self.world.texts_now():
            if r[1] < 0.06 and 0.16 < r[0] < 0.2 and t.strip().isdigit():
                return int(t.strip())
        return 0

    def status_I(self):
        """Idle workers: the count the game shows on its idle worker button."""
        n = self.idle_count() or ""
        self.say(f"{n} idle workers. Gather with the nearest idle worker on a gold mine or trees "
                 "sends one" if n else "No idle workers")

    def status_C(self):
        """Your army: how many of each kind and where most of them are."""
        army = [t for t in self.world.snapshot() if t.owner == self.me
                and t.kind in (W.KIND_GROUND, W.KIND_AIR, 1) and t.tid not in WORKERS]
        if not army:
            self.say("No army")
            return
        kinds = {}
        for t in army:
            kinds[t.name] = kinds.get(t.name, 0) + 1
        cx = sorted(t.x for t in army)[len(army) // 2]
        cy = sorted(t.y for t in army)[len(army) // 2]
        parts = ", ".join(f"{n} {k}" for k, n in sorted(kinds.items(), key=lambda e: -e[1]))
        self.say(f"Army {len(army)}: {parts}. Mostly {self.where(cx, cy)}")

    def status_M(self):
        if not self.messages:
            self.say("No messages")
            return
        self.say(" ".join(m if m[-1:] in ".!?" else m + "." for m in reversed(self.messages[-5:]) if m))

    def status_J(self):
        speech.speak(self.last or "Nothing said yet")
