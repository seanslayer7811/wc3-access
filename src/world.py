"""What a match holds, read from Warcraft III's memory (read-only), for game version
3.0.1.24371. Places in memory were found with the tools in tools\\ (notes in docs\\memory-notes.md).

Units, buildings, gold mines, items on the ground: objects whose first qword is the game's
pointer at exe+UNIT_VT. In them:
  +0x04c  0 when the local player sees it now; 0x8001 when it is hidden by the fog
  +0x050  type id (four letters, 'hpea'), +0x054 its name ("Peasant")
  +0x1a4  owner (player slot 0..23; 24 neutral hostile, 27 neutral passive)
  +0x1a8  flags, 0x800 when dead; +0x25c is 1 when dead. A hero that has fallen once has
          +0x25c 2 from then on, and flag 0x100 while it lies dead (gone when revived)
  tree +0x1e8: the ground height under it (float)
  +0x5c4  the current task's handle, -1 when idle (+0x5f8 its order target's handle)
  +0x82c  2 ground unit, 4 air unit, 8 building, -1 item
  +0x888  x, y, z (floats, world units)
Text on the screen (top bar, the selected unit's panel): font strings at exe+FONT_VT with the
text pointer at +0x118 and their place on the 0.8 x 0.6 interface at +0x88 (bottom, left, top,
right). A font string is drawn while its byte +0xe4 is 1 and its frame's (+0xd8) byte +0x101 is 1
(hidden frames keep their old text). The camera: objects at exe+CAM_VT with the eye at +0x78 and the target at +0xc0.
"""
import math
import ctypes
import struct
import threading
import time

import gamemem
import numpy as np
from log import log

UNIT_VT = 0x230da08
FONT_VT = 0x23216b0
CAM_VT = 0x232cd78
DEST_VT2 = 0x2339558          # destructables (trees, rocks): this pointer at +0x1b8
FLOAT_VT = 0x29a7da0          # frames of labels floating over the map
GLUE_VT = 0x231a690          # dialog texts (F10 menu, victory / defeat): text +0x4c8
RECT_VT = 0x28690b0          # the map's edges: bottom, left, top, right (floats) at +0x0c
# Health: not in the unit's object but in a small one of its own, which the unit names by a
# pair of ids (its +0x2a0, 8 bytes) that the health object holds at +0x20 after its vtable;
# its health now at -0x20 and its most at -0x10 (floats; the panel shows the health rounded
# up: 41.54 is "42 of 500"). Found among the searched memory like the units. The unit's other
# slots of the kind name other such objects (its mana at +0x7b0, speeds whose most is 2048);
# now and then, a unit from a saved game, +0x2a0 names one of those and its health is in
# another slot: taken only when its most is the most of the others of its kind.
LIFE_VT = 0x2315480
UNIT_LIFE = 0x2a0
UNIT_MANA = 0x7b0
# The game's clock: milliseconds of play since the map began (a global; it stops while the
# game is paused, its F10 menu open in a game against the computer). A saved game loaded
# goes on from the time it was saved.
GAME_TIME = 0x3023cf0
# The game's quest log (what F9 shows): a quest (CreateQuest) at exe+QUEST_VT, 0xd0 long:
# +0x58 flags (1 completed; 8 failed, as far as known; of 2, 4 and 0x10 one is required, one
# discovered and one enabled: a main quest told is 0x16, completed 0x17), +0x78 its title,
# +0x90 its description, +0xa8 its icon. An objective (QuestCreateItem) at exe+QITEM_VT:
# +0x58 1 when done, +0x60 its text. A text is a small object (exe+JSTR_VT) whose +0x10
# points to the string's node (exe+JSTR_NODE_VT), the characters (UTF-8) at the node's +0x38.
# An objective does not point to its quest: told by its text.
QUEST_VT = 0x277b7b8
QITEM_VT = 0x277b588
JSTR_VT = 0x230d3f0
JSTR_NODE_VT = 0x230d340

NEUTRAL_HOSTILE, NEUTRAL_PASSIVE = 24, 27
KIND_GROUND, KIND_AIR, KIND_BUILDING, KIND_ITEM = 2, 4, 8, 0xFFFFFFFF
KIND_TREE = 0x100               # the mod's own mark for trees (not in the game's data)
KIND_OBJECTIVE = 0x200          # the mod's own mark for a campaign quest (busy: it has a place)
KIND_OBSTACLE = 0x400           # the mod's own mark for a gate, rocks, a barricade (destructables)
OBSTACLE_WORDS = ("Gate", "Door", "Rock Chunks", "Cage", "Loba", "Barricade")
MINE_IDS = {b"ngol", b"egol", b"ugol", b"ngom"}
CRITTERS = {"Sheep", "Rabbit", "Raccoon", "Frog", "Pig", "Seal", "Penguin", "Hawk", "Skink",
            "Stag", "Deer", "Crab", "Fel Boar", "Fel Hound", "Snowy Owl", "Albatross", "Dune Worm",
            "Rat", "Water Rat", "Chicken"}


def _tid_ok(b):
    return len(b) == 4 and all(48 <= c <= 57 or 65 <= c <= 90 or 97 <= c <= 122 for c in b)


class Thing:
    __slots__ = ("addr", "tid", "name", "owner", "kind", "x", "y", "z", "seen", "busy", "order", "hidden")

    def __init__(self, addr, tid, name, owner, kind, x, y, z, seen, busy=False, order=-1, hidden=False):
        self.addr, self.tid, self.name, self.owner, self.kind = addr, tid, name, owner, kind
        self.x, self.y, self.z, self.seen, self.busy = x, y, z, seen, busy
        self.order = order
        self.hidden = hidden          # no model in the world (+0x40 is 0)

    @property
    def in_play(self):
        """On the map: not a unit the map keeps hidden for later (a campaign's units waiting
        for their scene). A worker inside a gold mine has no model either, but is at work."""
        return not self.hidden or self.busy

    @property
    def is_mine(self):
        # The neutral mine only: a Haunted or Entangled Gold Mine is a player's building
        # standing on it (and is listed with the buildings).
        return self.owner >= 24 and (self.tid in MINE_IDS or self.name.endswith("Gold Mine"))

    def dist(self, x, y):
        return math.hypot(self.x - x, self.y - y)


def parse(addr, d, base):
    """A Thing from an object's first 0x8a0 bytes, or None when it is not one."""
    if len(d) < 0x898 or struct.unpack_from("<Q", d, 0)[0] != base + UNIT_VT:
        return None
    tid = d[0x50:0x54][::-1]
    if not _tid_ok(tid):
        return None
    kind = struct.unpack_from("<I", d, 0x82c)[0]
    if kind not in (KIND_GROUND, KIND_AIR, KIND_BUILDING, KIND_ITEM, 1):
        return None
    x, y, z = struct.unpack_from("<fff", d, 0x888)
    if not (abs(x) < 30000 and abs(y) < 30000) or (x == 0 and y == 0) or x != x:
        return None
    name = d[0x54:0x150].split(b"\0", 1)[0].decode("utf-8", "replace")
    if len(name) < 2 or not name[0].isalpha() or not name.isprintable():
        return None                     # "t": a unit the game is still making, or not a thing
    owner = struct.unpack_from("<I", d, 0x1a4)[0]
    if owner > 27:
        return None
    if kind != KIND_ITEM:
        gone, flags = struct.unpack_from("<I", d, 0x25c)[0], struct.unpack_from("<I", d, 0x1a8)[0]
        if (gone == 1 and flags & 0x800) or (gone == 2 and flags & 0x100):
            return None                 # dead: a corpse or rubble; a fallen hero until revived
    seen = (struct.unpack_from("<I", d, 0x4c)[0] & 0x8000) == 0
    busy = struct.unpack_from("<I", d, 0x5c4)[0] != 0xFFFFFFFF      # has a task; -1 when idle
    order = struct.unpack_from("<I", d, 0x5f8)[0]                   # the order target's handle
    hidden = kind != KIND_ITEM and struct.unpack_from("<Q", d, 0x40)[0] == 0
    return Thing(addr, tid, name, owner, kind, x, y, z, seen, busy, order, hidden)


SIGHT_R = 1600                 # world units: the most a unit or building sees by day, about


class World:
    """Keeps the list of things up to date in the background; reads are cheap."""

    def __init__(self, proc):
        self.p = proc
        self.vt = struct.pack("<Q", proc.base + UNIT_VT)
        self.addrs = []              # object addresses found by the last search
        self.unit_regions = set()    # regions that held units
        self.things = []
        # Fallen heroes: {address: where it fell}. The game keeps a dead hero, unmarked,
        # where it fell until it is revived (at an altar: it moves).
        self.fallen = {}
        self.lock = threading.Lock()
        self.last_full = 0.0
        self.want_full = False       # search all memory again soon (8 s after the last at the earliest)
        self.want_full_now = False   # search all memory now (a menu read found no tooltip texts)
        self.ready = threading.Event()
        self.map_rect = None         # (left, bottom, right, top) of the whole map
        self.pathing = None          # (grid, width, height, left, bottom): the map's pathing
        # Fog: the game clears a unit's hidden bit (+0x4c) when you see it, but a unit you
        # have never seen has it clear too (the campaign's enemies far off in the black).
        # So a thing not yours counts as seen only within sight of your eyes as well.
        self.eye_owners = None       # players whose units and buildings see for you (set by the match)
        self._eye_grid = {}          # (x // SIGHT_R, y // SIGHT_R) -> [(x, y)] of those eyes
        self._fonts = {}             # role -> address of the font string
        self._fonts_at = 0.0
        self.camera_addr = 0
        self.hurry = True            # a match is loading: search at full speed (no pauses)
        self.cam_candidates = []     # camera-like objects of the last full search
        self.font_regions = set()
        self.glue_regions = set()
        self.trees = {}              # addr -> (type id, x, y)
        self.trees_seen = set()      # trees seen at least once
        self.dest_names = {}         # destructable type id -> name (from the game's data)
        self.key_at = 0.0            # when a key was last pressed (the search waits a moment)
        self.obstacles = {}          # addr -> (tid, name, x, y, z, health) of gates, rocks...
        self.obstacles_seen = set()  # those seen at least once
        self.life = {}               # a unit's ids (its +0x2a0) -> its health object (LIFE_VT)
        self.life_regions = set()    # the areas that held health objects
        self.life_most = {}          # type id -> the most health of that kind, as last read
        self.quest_objs = []         # the game's quests and their objectives (QUEST_VT,
        self.qitem_objs = []         # QITEM_VT), as the last full search found them

    # ------------------------------------------------------------ searching
    def _search(self, regions, extras=None):
        """Things in these regions. With extras (a dict), also the font strings and cameras.
        Read in 4 MB pieces with a short pause after each, matched with numpy (which lets the
        key thread run meanwhile)."""
        found = []
        want = [struct.unpack("<Q", self.vt)[0]]
        if extras is not None:
            fvt = self.p.base + FONT_VT
            cvt = self.p.base + CAM_VT
            gvt = self.p.base + GLUE_VT
            rvt = self.p.base + RECT_VT
            qvt = self.p.base + QUEST_VT
            ivt = self.p.base + QITEM_VT
            want += [fvt, cvt, gvt, rvt, qvt, ivt]
            extras.setdefault("fonts", [])
            extras.setdefault("cams", [])
            extras.setdefault("glue", [])
            extras.setdefault("rects", [])
            extras.setdefault("quests", [])
            extras.setdefault("qitems", [])
        lvt = self.p.base + LIFE_VT
        want.append(lvt)
        want = np.array(want, dtype=np.uint64)
        uvt = int(want[0])
        life = {}
        dvt = self.p.base + DEST_VT2
        dests = []
        CH = 4 << 20
        budget = 0
        for base, size in regions:
            hit = False
            for off in range(0, size, CH):
                n = min(CH, size - off)
                budget += n
                if budget >= CH and not self.hurry:
                    # Small reads with a pause between them, so the game is never held up.
                    # (Not while a match loads: no one plays yet, and every second counts.)
                    budget = 0
                    time.sleep(0.003)
                while time.time() - self.key_at < 0.12 and not self.hurry:
                    time.sleep(0.01)          # a key is being answered: it goes first
                data = self.p.read(base + off, n)
                if len(data) < 8:
                    continue
                arr = np.frombuffer(data, dtype="<u8", count=len(data) // 8)
                idx = np.flatnonzero(np.isin(arr, want))
                if not len(idx):
                    if not self.hurry:
                        time.sleep(0)
                    continue
                vals = arr[idx]
                for i, v in zip(idx.tolist(), vals.tolist()):
                    addr = base + off + i * 8
                    if v == lvt:
                        ids = data[i * 8 + 0x20:i * 8 + 0x28]
                        if len(ids) < 8:
                            ids = self.p.read(addr + 0x20, 8)
                        if len(ids) == 8 and ids != bytes(8):
                            life[ids] = addr
                            if (base, size) not in self.life_regions:
                                self.life_regions.add((base, size))
                        continue
                    if v == uvt:
                        d = data[i * 8:i * 8 + 0x8a0]
                        if len(d) < 0x8a0:
                            d = self.p.read(addr, 0x8a0)
                        t = parse(addr, d, self.p.base)
                        if t:
                            found.append(t)
                            hit = True
                        elif len(d) >= 0x260 and struct.unpack_from("<I", d, 0x25c)[0] == 2:
                            hit = True        # a fallen hero: its area is searched until revived
                        elif len(d) >= 0x1c0 and struct.unpack_from("<Q", d, 0x1b8)[0] == dvt:
                            if struct.unpack_from("<f", d, 0x1c0)[0] > 0:     # health: 0 when cut down
                                dests.append((addr, d[0x50:0x54][::-1],
                                              struct.unpack_from("<Q", d, 0x160)[0],
                                              (struct.unpack_from("<I", d, 0x4c)[0] & 0x8000) == 0))
                            hit = True
                    elif extras is not None:
                        extras["fonts" if v == fvt else "cams" if v == cvt else "rects" if v == rvt
                               else "quests" if v == qvt else "qitems" if v == ivt
                               else "glue"].append(addr)
                if not self.hurry:
                    time.sleep(0)
            if hit:
                self.unit_regions.add((base, size))
        self._update_trees(dests)
        self._found_life = life
        return found

    def _update_trees(self, dests):
        """Trees: destructables whose type has the tree letter T second (LTlt, ATtr, ...) and
        comes in numbers. Their place is read once; a tree seen once stays known, as the
        game keeps explored ground drawn under the fog."""
        if not dests:
            return
        counts = {}
        for _, tid, _, _ in dests:
            counts[tid] = counts.get(tid, 0) + 1
        trees = {}
        obstacles = {}
        names = self.dest_names
        for addr, tid, p160, seen in dests:
            name = names.get(tid.decode("latin1", "replace"), "")
            if name and any(w in name for w in OBSTACLE_WORDS):
                q = self.p.read(p160 + 0x1C, 8) if p160 > 0x10000 else b""
                hb = self.p.read(addr + 0x1C0, 4)
                if len(q) == 8 and len(hb) == 4:
                    x, y = struct.unpack("<2f", q)
                    zb = self.p.read(addr + 0x1E8, 4)
                    z = struct.unpack("<f", zb)[0] if len(zb) == 4 else 0.0
                    if abs(x) < 30000 and abs(y) < 30000:
                        obstacles[addr] = (tid, "Barricade" if name == "Loba" else name, x, y,
                                           z if abs(z) < 5000 else 0.0, struct.unpack("<f", hb)[0])
                        if self.eye_owners is not None and self.near_eye(x, y):
                            self.obstacles_seen.add(addr)
                continue
            if tid[1:2] != b"T" or counts[tid] < 20:
                continue
            old = self.trees.get(addr)
            if old and old[0] == tid:
                xy = old[1:]
            else:
                q = self.p.read(p160 + 0x1C, 8) if p160 > 0x10000 else b""
                if len(q) < 8:
                    continue
                xy = struct.unpack("<2f", q)
                if not (abs(xy[0]) < 30000 and abs(xy[1]) < 30000):
                    continue
                zb = self.p.read(addr + 0x1E8, 4)          # the ground's height under it
                z = struct.unpack("<f", zb)[0] if len(zb) == 4 else 0.0
                xy = (xy[0], xy[1], z if abs(z) < 5000 else 0.0)
            trees[addr] = (tid, xy[0], xy[1], xy[2])
            # Only once your eyes are known: before that the bit says nothing.
            if seen and self.eye_owners is not None and self.near_eye(xy[0], xy[1]):
                self.trees_seen.add(addr)
        with self.lock:
            self.trees = trees
            self.obstacles = obstacles

    def tree_z(self, x, y):
        """The ground height under the tree standing at (x, y), or 0."""
        with self.lock:
            for v in self.trees.values():
                if abs(v[1] - x) < 1 and abs(v[2] - y) < 1:
                    return v[3]
        return 0.0

    def known_obstacles(self, also=None):
        """Gates, rock chunks, barricades, cages you have seen (still standing), or that
        also(tid, x, y) lets through (explored ground, the map's own), with their health now:
        [(addr, tid, name, x, y, z, health)]."""
        with self.lock:
            obs = [(a,) + v for a, v in self.obstacles.items()
                   if a in self.obstacles_seen or (also and also(v[0], v[2], v[3]))]
        out = []
        for a, tid, name, x, y, z, _ in obs:
            hb = self.p.read(a + 0x1C0, 4)
            hp = struct.unpack("<f", hb)[0] if len(hb) == 4 else 0.0
            if hp > 0:
                out.append((a, tid, name, x, y, z, hp))
        return out

    def known_trees(self, explored=None):
        """[(x, y)] of the trees you have seen, or that stand on explored ground
        (explored(x, y) -> bool)."""
        with self.lock:
            return [(v[1], v[2]) for a, v in self.trees.items()
                    if a in self.trees_seen or (explored and explored(v[1], v[2]))]

    def full_search(self):
        t0 = time.time()
        regions = self.p.regions()
        self._all_regions = set(regions)
        self.unit_regions = set()
        extras = {}
        self.life_regions = set()
        found = self._search(regions, extras)
        with self.lock:
            self.things = found
        self.life = dict(self._found_life)
        self._find_fonts(extras["fonts"])
        fr = set()
        for a in extras["fonts"]:
            for base, size in regions:
                if base <= a < base + size:
                    fr.add((base, size))
                    break
        self.font_regions = fr
        gr = set()
        for a in extras["glue"]:
            for base, size in regions:
                if base <= a < base + size:
                    gr.add((base, size))
                    break
        self.glue_regions = gr
        self.cam_candidates = list(extras["cams"])
        self.quest_objs = list(extras["quests"])
        self.qitem_objs = list(extras["qitems"])
        if not self.camera_ok():
            self._find_camera(extras["cams"])
        self._find_map_rect(extras["rects"], found)
        self.last_full = time.time()
        self.ready.set()
        log(f"WORLD full search: {len(found)} things in {len(self.unit_regions)} areas, {time.time() - t0:.1f} s")

    def quick_search(self):
        t0 = time.time()
        regions = list(self.unit_regions)
        self._quick_n = getattr(self, "_quick_n", 0) + 1
        fresh = []
        if self._quick_n % 6 == 0 and getattr(self, "_all_regions", None):
            # Memory the game took since: new units can be there (searched once; one that
            # holds units joins the quick searches).
            now = set(self.p.regions())
            fresh = [r for r in now - self._all_regions if r not in self.unit_regions]
            self._all_regions = now
        if fresh:
            # New memory can also hold new texts: a tooltip's title or a hotkey letter the
            # game made after the last full search (online, the build list's names and half
            # its letters were missing until the next one). Those areas join the text areas.
            extras = {}
            found = self._search(regions + fresh, extras)
            self._add_text_regions(fresh, extras)
        elif self._quick_n % 8 == 0 and self.life_regions:
            # Now and then the areas of the health objects too: a unit made since has its
            # own (the full search every 30 seconds would find it later).
            found = self._search(regions + [r for r in self.life_regions if r not in self.unit_regions])
        else:
            found = self._search(regions)
        if self._found_life:
            self.life.update(self._found_life)
        seen = set()
        found = [t for t in found if not (t.addr in seen or seen.add(t.addr))]
        with self.lock:
            old = {t.addr for t in self.things}
            self.things = found
        new = [t for t in found if t.addr not in old]
        if self._quick_n % 60 == 1 or (new and self._quick_n < 400 and len(new) < 6):
            log(f"WORLD quick search {1000 * (time.time() - t0):.0f} ms, {len(found)} things"
                + (f", new: {', '.join(t.name for t in new[:5])}" if new else ""))

    def refresh_text_areas(self, most=2.5):
        """A text-only search of the memory not yet known to hold texts: the areas holding a
        font string or a dialog text join the text areas. Much quicker than a full search
        (no units parsed, about a second). For the unit panel and tooltips that the game
        draws for the first time after the last full search (the first selection of a
        match). Returns how many areas were added."""
        lock = self.__dict__.setdefault("_text_lock", threading.Lock())
        with lock:                            # one at a time (the background one may run)
            if time.time() - getattr(self, "_text_refresh_at", 0.0) < 3:
                return getattr(self, "_text_added", 0)    # just done: its result
            n = self._text_search(most)
            self._text_added = n
            self._text_refresh_at = time.time()
            return n

    def refresh_text_areas_soon(self, delay=0.0, every=10.0):
        """The same search in the background at low priority, so the texts the game drew
        lately (a new selection's panel, the command card's letters and tooltips) are known
        before a key needs them. Not more than once every `every` seconds."""
        if getattr(self, "_text_bg", False) or time.time() - getattr(self, "_text_bg_at", 0.0) < every:
            return
        self._text_bg = True
        self._text_bg_at = time.time()

        def run():
            try:
                k32 = ctypes.windll.kernel32
                k32.SetThreadPriority(k32.GetCurrentThread(), -2)    # THREAD_PRIORITY_LOWEST
                time.sleep(delay)
                self.refresh_text_areas(most=15)
            except Exception as e:
                log(f"WORLD background text search failed: {e!r}")
            finally:
                self._text_bg = False
        threading.Thread(target=run, name="texts", daemon=True).start()

    def _text_search(self, most):
        t0 = time.time()
        fvt = self.p.base + FONT_VT
        gvt = self.p.base + GLUE_VT
        fonts, glue = set(self.font_regions), set(self.glue_regions)
        add_f, add_g = set(), set()
        CH = 4 << 20
        for r in self.p.regions():
            if time.time() - t0 > most:
                break
            need_f, need_g = r not in fonts, r not in glue
            base, size = r
            for off in range(0, size, CH):
                if not (need_f or need_g):
                    break
                data = self.p.read(base + off, min(CH, size - off))
                if len(data) < 8:
                    continue
                arr = np.frombuffer(data, dtype="<u8", count=len(data) // 8)
                if need_f and (arr == fvt).any():
                    add_f.add(r)
                    need_f = False
                if need_g and (arr == gvt).any():
                    add_g.add(r)
                    need_g = False
        if add_f:
            self.font_regions = self.font_regions | add_f
        if add_g:
            self.glue_regions = self.glue_regions | add_g
        log(f"WORLD text search {1000 * (time.time() - t0):.0f} ms: {len(add_f)} new text areas, "
            f"{len(add_g)} new dialog areas")
        return len(add_f) + len(add_g)

    def forget_match(self):
        """A restarted match: the last one's things and camera are going away."""
        with self.lock:
            self.things = []
        self.camera_skip = (self.camera_addr, time.time())
        self.camera_addr = 0
        self.cam_candidates = []
        self.want_full = True

    def _add_text_regions(self, regions, extras):
        """The areas among these that hold font strings or dialog texts join the ones
        texts_now and dialog_now look through."""
        for key, attr in (("fonts", "font_regions"), ("glue", "glue_regions")):
            got = set()
            for a in extras.get(key, ()):
                for base, size in regions:
                    if base <= a < base + size:
                        got.add((base, size))
                        break
            new = got - getattr(self, attr)
            if new:
                setattr(self, attr, getattr(self, attr) | new)
                log(f"WORLD {len(new)} new {'text' if key == 'fonts' else 'dialog'} areas")

    def run(self, stop):
        """Background loop: quick searches of the known areas one after another (a new unit
        is in the lists within about a quarter second), a full search every 30 seconds (new
        areas). Runs at low priority so the game always comes first."""
        try:
            k32 = ctypes.windll.kernel32
            k32.SetThreadPriority(k32.GetCurrentThread(), -2)    # THREAD_PRIORITY_LOWEST
        except Exception:
            pass
        while not stop.is_set():
            try:
                since = time.time() - self.last_full
                if self.want_full_now or (self.hurry and since > (0.3 if not self.things else 1.0)
                                            and (not self.things or not self.cam_candidates)) or (since > 8 and (
                        since > 30 or not self.unit_regions or self.want_full
                        or (self.things and not self.camera_ok()))):
                    # (While a match loads and nothing is found yet: again at once, so the
                    # match is ready the moment the game is.)
                    self.want_full = self.want_full_now = False
                    self.full_search()
                else:
                    self.quick_search()
            except Exception as e:
                log(f"WORLD search failed: {e!r}")
            if stop.wait(0.1 if self.things or self.hurry else 0.5):
                break

    def health(self, t):
        """(health now, most) of a unit or building, or None when not known (its health
        object not found yet; items, trees and the mod's own marks have none)."""
        if not t.addr or t.kind not in (KIND_GROUND, KIND_AIR, KIND_BUILDING, 1):
            return None
        u = self.p.read(t.addr, 0x8a0)
        if len(u) < 0x8a0:
            return None
        hp = self._life_of(u[UNIT_LIFE:UNIT_LIFE + 8])
        if hp:
            self.life_most[t.tid] = hp[1]
            return hp
        most = self.life_most.get(t.tid)
        if most is None:
            return None
        for o in range(0x100, 0x8a0, 8):
            if o not in (UNIT_LIFE, UNIT_MANA):
                hp = self._life_of(u[o:o + 8])
                if hp and abs(hp[1] - most) < 0.5:
                    return hp
        return None

    def _life_of(self, ids):
        """(now, most) of the health-like object these ids name, when it looks like health."""
        a = self.life.get(ids) if ids != bytes(8) else None
        if a is None:
            return None
        d = self.p.read(a - 0x20, 0x48)
        if len(d) < 0x48 or struct.unpack_from("<Q", d, 0x20)[0] != self.p.base + LIFE_VT \
                or d[0x40:0x48] != ids:
            self.life.pop(ids, None)      # gone, its memory used again
            return None
        now, most = struct.unpack_from("<f", d, 0)[0], struct.unpack_from("<f", d, 0x10)[0]
        if d[3] & 0x80 or not (1 <= most < 1e6) or most == 2048 or not (0 <= now <= most * 1.01):
            return None                   # -0.0, no most or a speed's: not health
        return now, most

    def quest_log(self):
        """The game's own quest log, read from its quest objects (found by the last full
        search): ([(title, description, flags, ids)], [(objective text, done, ids)]). ids:
        the object's handle number (a newer object has a higher one)."""
        base = self.p.base
        quests, items = [], []
        for a in list(self.quest_objs):
            d = self.p.read(a, 0xc0)
            if len(d) < 0xc0 or struct.unpack_from("<Q", d, 0)[0] != base + QUEST_VT \
                    or struct.unpack_from("<Q", d, 0x20)[0] != base + UNIT_VT:
                continue
            title = self._jass_text(d, 0x78, 300)
            if title:
                quests.append((title, self._jass_text(d, 0x90, 2000) or "",
                               struct.unpack_from("<I", d, 0x58)[0], struct.unpack_from("<I", d, 0x18)[0]))
        for a in list(self.qitem_objs):
            d = self.p.read(a, 0x78)
            if len(d) < 0x78 or struct.unpack_from("<Q", d, 0)[0] != base + QITEM_VT \
                    or struct.unpack_from("<Q", d, 0x20)[0] != base + UNIT_VT:
                continue
            text = self._jass_text(d, 0x60, 600)
            if text:
                items.append((text, bool(struct.unpack_from("<I", d, 0x58)[0] & 1),
                              struct.unpack_from("<I", d, 0x18)[0]))
        return quests, items

    def _jass_text(self, d, o, most):
        """A text the object d holds at o (see JSTR_VT), or None."""
        if struct.unpack_from("<Q", d, o)[0] != self.p.base + JSTR_VT:
            return None
        node = struct.unpack_from("<Q", d, o + 0x10)[0]
        if not node:
            return ""
        n = self.p.read(node, 0x40)
        if len(n) < 0x40 or struct.unpack_from("<Q", n, 0)[0] != self.p.base + JSTR_NODE_VT:
            return None
        return self.p.cstr(struct.unpack_from("<Q", n, 0x38)[0], most)

    def game_ms(self):
        """The game's clock (GAME_TIME): milliseconds of play since the map began, or None."""
        d = self.p.read(self.p.base + GAME_TIME, 4)
        if len(d) < 4:
            return None
        ms = struct.unpack("<I", d)[0]
        return ms if ms < 48 * 3600 * 1000 else None

    def snapshot(self, hidden=False):
        """The things as they are now (positions and fog re-read); with hidden, also the
        units the map keeps out of play."""
        with self.lock:
            things = list(self.things)
        out = []
        for t in things:
            d = self.p.read(t.addr, 0x8a0)
            n = parse(t.addr, d, self.p.base)
            if n:
                out.append(n)
        if self.fallen:
            for t in out:
                at = self.fallen.get(t.addr)
                if at and math.hypot(t.x - at[0], t.y - at[1]) > 64:
                    self.fallen.pop(t.addr, None)          # revived: it stands elsewhere
            out_live = [t for t in out if t.addr not in self.fallen]
        else:
            out_live = out
        self._sight(out_live)
        if hidden:
            return out
        return [t for t in out_live if t.in_play]

    def _sight(self, things):
        """Learns where your eyes are, and takes "seen" from what none of them sees."""
        owners = self.eye_owners
        if owners is None:
            return
        grid = {}
        for t in things:
            if t.owner in owners and t.kind != KIND_ITEM and t.in_play:
                grid.setdefault((int(t.x // SIGHT_R), int(t.y // SIGHT_R)), []).append((t.x, t.y))
        self._eye_grid = grid
        for t in things:
            if t.seen and t.owner not in owners and not self.near_eye(t.x, t.y):
                t.seen = False

    def near_eye(self, x, y):
        """Within sight of one of your units or buildings (or of a player who shares sight)."""
        if self.eye_owners is None:
            return True
        cx, cy = int(x // SIGHT_R), int(y // SIGHT_R)
        r2 = SIGHT_R * SIGHT_R
        for dx in (-1, 0, 1):
            for dy in (-1, 0, 1):
                for ex, ey in self._eye_grid.get((cx + dx, cy + dy), ()):
                    if (ex - x) ** 2 + (ey - y) ** 2 < r2:
                        return True
        return False

    def reread(self, t):
        if not t.addr:
            return t
        n = parse(t.addr, self.p.read(t.addr, 0x8a0), self.p.base)
        if n is not None and n.seen and self.eye_owners is not None \
                and n.owner not in self.eye_owners and not self.near_eye(n.x, n.y):
            n.seen = False
        return n

    # ------------------------------------------------------------ who am I
    def local_player(self, things):
        """The player's slot: own things are always in sight, an enemy's seldom all of them.
        Of the slots whose things are all in sight, one with a hero (a campaign mission gives
        you yours; the units waiting for it can be more: Thrall and the grunts of the first
        Prologue mission), then the one with the most."""
        total, seen, heroes = {}, {}, set()
        for t in things:
            if t.owner < 24 and t.kind != KIND_ITEM:
                total[t.owner] = total.get(t.owner, 0) + 1
                if t.seen:
                    seen[t.owner] = seen.get(t.owner, 0) + 1
                if t.kind != KIND_BUILDING and t.tid[:1].isupper():
                    heroes.add(t.owner)
        whole = [o for o in total if seen.get(o, 0) == total[o]]
        if whole:
            return max(whole, key=lambda o: (o in heroes, total[o]))
        return max(seen, key=seen.get) if seen else None

    # ------------------------------------------------------------ screen text
    def _find_fonts(self, addrs=None):
        if addrs is None:
            addrs = self.p.find_all(struct.pack("<Q", self.p.base + FONT_VT), 8)
        fonts = []
        for a in addrs:
            r = struct.unpack("<4f", self.p.read(a + 0x88, 16))
            fonts.append((a, r))
        self._fonts_all = fonts
        top = {}
        for a, r in fonts:
            # The top bar: gold, lumber, food, upkeep, left to right at the top right.
            if abs(r[0] - 0.580) < 0.01:
                for role, left in (("gold", 0.478), ("lumber", 0.564), ("food", 0.651), ("upkeep", 0.724)):
                    if abs(r[1] - left) < 0.01:
                        top[role] = a
        if len(top) > len(self._fonts) or len(top) == 4:
            if sorted(top) != sorted(self._fonts):
                log(f"FONTS {len(fonts)} strings, top bar {sorted(top)}")
            self._fonts = top
        self._fonts_at = time.time()

    def shown(self, addr):
        """True while this font string is drawn: its own flag +0xe4 and its frame's +0x101."""
        own = self.p.read(addr + 0xE4, 1)
        if not own or own[0] != 1:
            return False
        frame = self.p.u64(addr + 0xD8)
        if not frame or frame < 0x10000:
            return False
        if self.p.u64(frame) == self.p.base + FLOAT_VT:
            return False                  # a label floating over the map ("1/5" over a gold mine)
        b = self.p.read(frame + 0x101, 1)
        return bool(b) and b[0] == 1

    def texts_now(self):
        """Every text drawn now with its place, searched fresh in the areas that hold texts
        (about 10 ms): [(addr, (bottom, left, top, right), text)]."""
        vt = struct.pack("<Q", self.p.base + FONT_VT)
        out = []
        for a in self.p.find_all(vt, 8, list(self.font_regions)):
            d = self.p.read(a + 0x88, 0x98)
            if len(d) < 0x98:
                continue
            r = struct.unpack_from("<4f", d, 0)
            tp = struct.unpack_from("<Q", d, 0x90)[0]
            if not tp or tp < 0x10000:
                continue
            if not self.shown(a):
                continue
            t = self.p.cstr(tp, 400)
            if t.strip():
                out.append((a, r, t))
        return out

    def texts_of(self, addrs):
        """Like texts_now, but only these font strings: a few reads, well under a millisecond."""
        out = []
        for a in addrs:
            d = self.p.read(a + 0x88, 0x98)
            if len(d) < 0x98:
                continue
            tp = struct.unpack_from("<Q", d, 0x90)[0]
            if not tp or tp < 0x10000 or not self.shown(a):
                continue
            t = self.p.cstr(tp, 400)
            if t.strip():
                out.append((a, struct.unpack_from("<4f", d, 0), t))
        return out

    def dialog_now(self):
        """The texts of the game's own dialogs drawn now (F10 menu, Victory / Defeat), top
        to bottom: [(addr, (bottom, left, top, right), text)]. Shown while +0x150 bit 2 is
        clear; the place is at +0x1e0."""
        vt = struct.pack("<Q", self.p.base + GLUE_VT)
        out = []
        for a in self.p.find_all(vt, 8, list(self.glue_regions)):
            d = self.p.read(a + 0x150, 0x380)
            if len(d) < 0x380 or d[0] & 2:
                continue
            r = struct.unpack_from("<4f", d, 0x1e0 - 0x150)
            if not (0 < r[0] < 0.6 and 0 < r[1] < 0.8 and r[2] > r[0]):
                continue
            tp = struct.unpack_from("<Q", d, 0x4c8 - 0x150)[0]
            if not tp or tp < 0x10000:
                continue
            t = self.p.cstr(tp, 300)
            if t.strip():
                out.append((a, r, t))
        out.sort(key=lambda e: (-round(e[1][2], 3), e[1][1]))
        return out

    def text(self, addr):
        p = self.p.u64(addr + 0x118)
        if not p or p < 0x10000:
            return ""
        return strip_colours(self.p.cstr(p, 200))

    def top_bar(self):
        return {k: self.text(a) for k, a in self._fonts.items()}

    def panel_texts(self):
        """Texts of the selected unit's panel (bottom middle of the screen) drawn now,
        top to bottom: [(-top, left, text, addr)]."""
        out = []
        for a, r, t in self.texts_now():
            if 0.0 < r[0] < 0.16 and 0.2 < r[1] < 0.62 and r[3] > r[1]:
                out.append((-r[2], r[1], strip_colours(t), a))
        out.sort()
        return out

    # ------------------------------------------------------------ camera
    def camera_ok(self):
        a = self.camera_addr
        return bool(a) and self.p.u64(a) == self.p.base + CAM_VT

    def camera(self):
        """(target x, y, z), (eye x, y, z) of the game's camera, or None (found by the
        background search)."""
        a = self.camera_addr
        if a:
            d = self.p.read(a, 0x110)
            if len(d) == 0x110 and struct.unpack_from("<Q", d, 0)[0] == self.p.base + CAM_VT:
                return struct.unpack_from("<3f", d, 0xc0), struct.unpack_from("<3f", d, 0x78)
        return None

    def find_pathing(self):
        """The map's pathing grid as the game loaded it (war3map.wpm, kept in memory with its
        "MP3W" header): one byte per 32 x 32 square of the whole map. Bits: 0x02 not
        walkable, 0x08 not buildable, 0x40 not water. Buildings and trees are not in it.
        A search of all memory (seconds): run it in the background."""
        if not self.map_rect:
            return None
        left, bottom, right, top = self.map_rect
        want = (round((right - left) / 32), round((top - bottom) / 32))
        for base, size in self.p.regions():
            try:
                d = self.p.read(base, size)
            except Exception:
                continue
            i = d.find(b"MP3W\0\0\0\0") if d else -1
            while i >= 0:
                if i + 16 <= len(d):
                    w, h = struct.unpack_from("<ii", d, i + 8)
                    if (w, h) == want:
                        grid = d[i + 16:i + 16 + w * h]
                        if len(grid) < w * h:
                            grid = self.p.read(base + i + 16, w * h)
                        if grid and len(grid) == w * h:
                            self.pathing = (grid, w, h, left, bottom)
                            return self.pathing
                i = d.find(b"MP3W\0\0\0\0", i + 4)
        return None

    def buildable(self, x, y, cells):
        """True when a building of cells x cells (32-unit squares) fits at (x, y) on the
        map's own ground (walkable, buildable, not water), with a square of room around it
        for the game's snapping; None when the pathing grid is not known."""
        if not self.pathing:
            return None
        grid, w, h, left, bottom = self.pathing
        cx, cy = int((x - left) // 32), int((y - bottom) // 32)
        half = cells // 2 + 1
        for yy in range(cy - half, cy + half + 1):
            if not 0 <= yy < h:
                return False
            row = yy * w
            for xx in range(cx - half, cx + half + 1):
                if not 0 <= xx < w:
                    return False
                f = grid[row + xx]
                if f & 0x0A or not f & 0x40:
                    return False
        return True

    def _find_map_rect(self, addrs, things=()):
        """The whole map's edges (left, bottom, right, top), as the minimap shows them. A
        map played before may leave its own in memory: the one kept holds every unit and
        the camera, and is the most common, then the smallest."""
        count = {}
        for a in addrs:
            d = self.p.read(a + 0x0c, 16)
            if len(d) < 16:
                continue
            b, l, t, r = struct.unpack("<4f", d)
            if not (-40000 < l < r < 40000 and -40000 < b < t < 40000 and r - l >= 2048 and t - b >= 2048):
                continue
            count[(l, b, r, t)] = count.get((l, b, r, t), 0) + 1
        cam = self.camera()
        pts = [(th.x, th.y) for th in things if th.kind != KIND_ITEM]
        if cam:
            pts.append(cam[0][:2])
        ok = [m for m in count
              if all(m[0] - 256 <= x <= m[2] + 256 and m[1] - 256 <= y <= m[3] + 256 for x, y in pts)]
        if not ok:
            if pts and self.map_rect:
                log("MAP edges not found: the minimap is taken as 128 x 128 again")
                self.map_rect = None
            return
        best = min(ok, key=lambda m: (-count[m], (m[2] - m[0]) * (m[3] - m[1])))
        if best != self.map_rect:
            log(f"MAP edges x {best[0]:.0f} to {best[2]:.0f}, y {best[1]:.0f} to {best[3]:.0f}"
                f" ({len(count)} kinds)")
            self.pathing = None           # another map: its own grid
        self.map_rect = best

    def cinematic(self):
        """True while the game's camera is not the player's (a cutscene turns it from looking
        straight north); None when no camera is known at all."""
        a = self.camera_addr
        if a:
            d = self.p.read(a, 0x110)
            if len(d) == 0x110 and struct.unpack_from("<Q", d, 0)[0] == self.p.base + CAM_VT:
                t = struct.unpack_from("<3f", d, 0xc0)
                e = struct.unpack_from("<3f", d, 0x78)
                return not (abs(t[0] - e[0]) < 2 and e[2] > t[2] and t[1] > e[1])
        return None

    def recheck_camera(self):
        """No camera yet (a map's opening view looks at an angle): the last search's camera
        objects again, a few reads. True when the camera is known."""
        if self.camera_ok():
            return True
        if self.cam_candidates:
            self._find_camera(self.cam_candidates, quiet=True)
        return bool(self.camera_addr)

    def _find_camera(self, addrs, quiet=False):
        best = None
        skip, skip_at = getattr(self, "camera_skip", (0, 0.0))
        for a in addrs:
            if a == skip and time.time() - skip_at < 30:
                continue                      # the restarted match's old camera, still in memory
            d = self.p.read(a, 0x110)
            if len(d) < 0x110:
                continue                      # gone since the search
            t = struct.unpack_from("<3f", d, 0xc0)
            e = struct.unpack_from("<3f", d, 0x78)
            dist = struct.unpack_from("<f", d, 0x108)[0]
            real = math.dist(t, e)
            # The game camera: looks north from far away (400 and more: zoomed in too), eye
            # above the target, its distance field matching.
            if real > 400 and abs(real - dist) < 5 and abs(t[0] - e[0]) < 1 and e[2] > t[2] and t[1] > e[1]:
                best = a
                break
        self.camera_addr = best or 0
        if best or not quiet:
            log(f"CAMERA at {best:x}" if best else "CAMERA not found")


HERO_DATA = 0x730          # unit +0x730: the hero's data ("AHer" at +0x70)


def hero_level(xp):
    """Warcraft III's hero levels by experience: level 2 at 200, each next one 100 more
    than the step before (500, 900, 1400, ... 5400 for level 10)."""
    level, need, step = 1, 200, 200
    while xp >= need and level < 10:
        level += 1
        step += 100
        need += step
    return level


def hero_info(proc, t):
    """(level, unspent skill points, experience) of a hero, or None (not a hero, or not
    readable). In the hero data: experience (int) +0x100, unspent points +0x104, then the
    attributes (strength +0x108); seen changing as a Blademaster learned a skill and went
    up a level (2026-12-15). The game keeps no level number there: it follows from the
    experience."""
    if not t.tid[:1].isupper():
        return None
    try:
        a = proc.u64(t.addr + HERO_DATA)
        if not a or proc.read(a + 0x70, 4) != b"reHA":
            return None
        xp, points = proc.i32(a + 0x100), proc.i32(a + 0x104)
    except Exception:
        return None
    if not 0 <= xp < 1000000 or not 0 <= points <= 100:
        return None
    return hero_level(xp), points, xp


def strip_colours(s):
    """Remove the game's |cAARRGGBB ... |r colour codes."""
    out = []
    i = 0
    while i < len(s):
        if s[i] == "|" and i + 1 < len(s):
            c = s[i + 1].lower()
            if c == "c" and i + 10 <= len(s):
                i += 10
                continue
            if c == "r":
                i += 2
                continue
            if c == "n":
                out.append(" ")
                i += 2
                continue
        out.append(s[i])
        i += 1
    return "".join(out).strip()
