"""The map cursor: the map as a grid of squares, walked with the arrows (as in BlindCraft).

Squares are 512 world units a side (4 by 4 of the game's tiles), over the map's playable
area. They are named as in SoundRTS: letters west to east, numbers south to north, so a1 is
the south-west corner. Each step plays a tone (tones.py) and says the square: what of yours,
your allies', the enemy's and the creeps' is there, gold mines, shops, items, trees, and its
ground when that changes (high or low ground, a ramp, cliffs, water, blocked).

Only what a sighted player could know is said: a square no unit of yours has seen yet is
"unexplored", with nothing about its ground; others' units only while you see them; enemy
buildings where you last saw them.

Orders go to the cursor: M move, A attack, P patrol (Shift queues), ] the right click,
[ the left click, End the camera. When the scanner picks something the cursor goes to it,
and the orders go to the thing itself until the arrows move the cursor away.
"""
import math
import struct
import threading
import time

import keys
import settings
import terrain
import tones
import world as W
from log import log

SQUARE = 512.0
VK_LEFT, VK_UP, VK_RIGHT, VK_DOWN = 0x25, 0x26, 0x27, 0x28
ARROWS = {VK_LEFT: (-1, 0), VK_RIGHT: (1, 0), VK_UP: (0, 1), VK_DOWN: (0, -1)}
VK_BACK = 0x08
VK_OEM_2 = 0xBF                     # / (below the right Shift on a US layout)

# The cells of the order buttons on every unit's card (the game's default layout).
ORDER_CELLS = {(0, 0): "Move", (3, 0): "Attack", (0, 1): "Patrol"}


def column_name(c):
    s = ""
    c += 1
    while c:
        c, r = divmod(c - 1, 26)
        s = "abcdefghijklmnopqrstuvwxyz"[r] + s
    return s


class MapCursor:
    """Mixed into Match: uses self.world, self.campaign, self.main, self.say(), ..."""

    def cursor_init(self):
        self.cur = None              # (column, row) of the cursor's square
        self.cur_on_pick = False     # the cursor stands on the scanner's pick
        self.cur_ground = None       # the ground words said last (said again only when they change)
        self._terrain = None
        self._terrain_key = None
        self._terrain_busy = False

    # ------------------------------------------------------------ the grid
    def play_area(self):
        """(left, bottom, right, top) of the map's playable area, or None."""
        m = self.world.map_rect
        if not m:
            return None
        want = (m, self.campaign.map_key, self.campaign.maps is not None)
        if self._play is None or self._play_for != want:
            self._play_for = want
            self._play = self._playable(m)
        return self._play

    def grid(self):
        p = self.play_area()
        if not p:
            return None
        cols = max(1, int((p[2] - p[0]) // SQUARE))
        rows = max(1, int((p[3] - p[1]) // SQUARE))
        return p[0], p[1], cols, rows

    def square_of(self, x, y):
        g = self.grid()
        if not g:
            return None
        left, bottom, cols, rows = g
        return (max(0, min(cols - 1, int((x - left) // SQUARE))),
                max(0, min(rows - 1, int((y - bottom) // SQUARE))))

    def square_rect(self, c, r):
        left, bottom, _, _ = self.grid()
        x0, y0 = left + c * SQUARE, bottom + r * SQUARE
        return x0, y0, x0 + SQUARE, y0 + SQUARE

    def square_name(self, c, r):
        return f"{column_name(c)}{r + 1}"

    # ------------------------------------------------------------ the map file's ground
    def terrain(self):
        """The map's ground (terrain.py), read once per map; None until known."""
        key = self._terrain_wanted()
        if key is None:
            return None
        if key != self._terrain_key:
            self._terrain_key = key
            self._terrain = None
            self._load_terrain(key)
        t = self._terrain
        if t is not None and self.world.pathing is None and self.world.map_rect:
            # The building spots use the same grid: no search of the game's memory for it.
            m = self.world.map_rect
            if abs(m[0] - t.x0) < 1 and abs(m[1] - t.y0) < 1:
                self.world.pathing = (t.grid, t.gw, t.gh, t.x0, t.y0)
        return t

    def _terrain_wanted(self):
        """Which map file: ("casc", key) for one of the game's maps, ("file", path) for one
        of yours; None while not known."""
        if self.in_campaign():
            return ("casc", self.campaign.map_key) if self.campaign.map_key else None
        m = self.world.map_rect
        idx = self.campaign.maps
        if not m or not idx:
            return None
        full = [round(v) for v in m]
        found = [e for e in idx if e["full"] == full]
        names = getattr(self, "_border_names", None)
        if len(found) > 1 and names:
            found = [e for e in found if e["name"] in names] or found
        if not found:
            return None
        e = found[0]
        if len(found) > 1:
            log(f"TERRAIN {len(found)} maps share these edges; the cursor takes {e['name']}")
        if e.get("key"):
            return ("casc", e["key"])
        if e.get("path"):
            return ("file", e["path"])
        return None

    def _load_terrain(self, key):
        def run():
            import campaign
            t0 = time.time()
            if key[0] == "casc":
                game = campaign.game_dir(self.pid)
                t = terrain.from_casc(campaign.Casc(game), key[1]) if game else None
            else:
                t = terrain.from_file(key[1])
            if self._terrain_key == key:
                self._terrain = t
            log(f"TERRAIN {key[1]}: {'read' if t else 'not read'}, {time.time() - t0:.2f} s")
        run()

    # ------------------------------------------------------------ where the cursor is
    def cursor_square(self):
        """The cursor's square; it starts on what you have selected, else your main."""
        if self.cur is None:
            p = self._selection_place() or self.main
            self.cur = self.square_of(*p)
        return self.cur

    def _selection_place(self):
        known = getattr(self, "sel_known", None)
        if known and known[0]:
            t = self.world.reread(known[0][0]) or known[0][0]
            return t.x, t.y
        hero = self.my_hero_selected()
        if hero is not None:
            return hero.x, hero.y
        return None

    def cursor_follow_pick(self):
        """The scanner picked something: the cursor goes to it."""
        p = self.pick
        if p is None or not self.grid():
            return
        t = p if p.kind == W.KIND_OBJECTIVE else self.fog_view(p)
        sq = self.square_of(t.x, t.y)
        if sq:
            self.cur = sq
            self.cur_on_pick = True

    # ------------------------------------------------------------ keys
    def cursor_wants(self, vk, ctrl, shift, alt):
        if alt:
            return False
        if vk in ARROWS:
            return True
        if vk == VK_BACK and not ctrl:
            return True
        return vk == VK_OEM_2 and not ctrl

    def cursor_key(self, vk, ctrl, shift):
        if vk == VK_BACK:
            if shift:
                self.cur = self.square_of(*self.main)
                self.cur_on_pick = False
                self.cursor_say(prefix="Your main. ")
                return
            p = self._selection_place()
            if p is None:
                self.say("Nothing of yours selected", remember=False)
                return
            self.cur = self.square_of(*p)
            self.cur_on_pick = False
            self.cursor_say(prefix=f"{self.selected_name() or 'Selection'}. ")
            return
        if vk == VK_OEM_2:
            self.cursor_say(full=True)
            return
        dx, dy = ARROWS[vk]
        g = self.grid()
        if not g:
            self.say("The map is not known yet", remember=False)
            return
        c, r = self.cursor_square()
        cols, rows = g[2], g[3]
        if ctrl:
            # The next square with something on it, that way (the map's edge else).
            n = max(cols, rows)
            for k in range(1, n):
                nc, nr = c + dx * k, r + dy * k
                if not (0 <= nc < cols and 0 <= nr < rows):
                    break
                if self._square_things(nc, nr, quick=True):
                    c, r = nc, nr
                    break
            else:
                pass
            if (c, r) == self.cur:
                self.say("Nothing more that way", remember=False)
                return
        else:
            k = 5 if shift else 1
            c = max(0, min(cols - 1, c + dx * k))
            r = max(0, min(rows - 1, r + dy * k))
            if (c, r) == self.cur:
                self.cursor_say(prefix="Edge. ", step=False)
                return
        self.cur = (c, r)
        self.cur_on_pick = False
        self.spot_index = -1              # waiting for a target: Enter gives it at the cursor
        self.cursor_say()

    # ------------------------------------------------------------ what a square holds
    def _explored_square(self, c, r):
        x0, y0, x1, y1 = self.square_rect(c, r)
        step = 128.0
        y = y0 + 64
        while y < y1:
            x = x0 + 64
            while x < x1:
                if self.explored_at(x, y):
                    return True
                x += step
            y += step
        return False

    def _square_things(self, c, r, quick=False):
        """{group: [things]} on the square, by the fog's rules; quick: True / False only."""
        x0, y0, x1, y1 = self.square_rect(c, r)
        things = self.world.snapshot()
        mines = None
        out = {}

        def add(group, t):
            out.setdefault(group, []).append(t)

        for t in things:
            if not (x0 <= t.x < x1 and y0 <= t.y < y1) or t.kind == W.KIND_TREE:
                continue
            if t.owner == self.me:
                add("yours", t)
            elif t.is_mine:
                if mines is None:
                    mines = {m.addr for m in self._known_mines(things)}
                if t.addr in mines:
                    add("mines", t)
            elif not t.seen and not (t.owner >= 24 and t.kind == W.KIND_BUILDING
                                     and (t.addr in self.neutral_seen or not self.in_campaign())):
                continue
            elif t.kind == W.KIND_ITEM:
                add("items", t)
            elif t.owner == W.NEUTRAL_HOSTILE:
                add("creeps", t)
            elif t.owner >= 24:
                if t.kind == W.KIND_BUILDING:
                    add("neutral", t)
            elif self.is_enemy(t.owner):
                add("enemies", t)
            else:
                add("allies", t)
            if quick and out:
                return True
        for a, b in list(self.enemy_buildings.items()):
            if x0 <= b.x < x1 and y0 <= b.y < y1 and not any(e.addr == a for e in out.get("enemies", ())):
                add("last seen", b)
        if quick:
            return bool(out)
        return out

    def _names(self, group):
        from match import plural
        counts = {}
        for t in group:
            n = (self.hero_names.get(t.addr) if t.addr else None) or t.name
            counts[n] = counts.get(n, 0) + 1
        return ", ".join(n if k == 1 else f"{k} {plural(n)}" for n, k in counts.items())

    def _trees_on(self, c, r):
        x0, y0, x1, y1 = self.square_rect(c, r)
        n = 0
        idx = self._tree_cells()
        for gx in range(int(x0 // 256), int(math.ceil(x1 / 256))):
            for gy in range(int(y0 // 256), int(math.ceil(y1 / 256))):
                for x, y in idx.get((gx, gy), ()):
                    if x0 <= x < x1 and y0 <= y < y1:
                        n += 1
        return n

    def _ground(self, c, r):
        """(words, kind for the tone) for the square's ground."""
        t = self.terrain()
        if t is None:
            return "", "low"
        a = t.area(*self.square_rect(c, r))
        words = []
        kind = "low"
        main = t.layer_at(*self.main)
        layers = a["layers"]
        if a["deep"] > 0.5:
            words.append("deep water")
            kind = "blocked"
        elif a["walk"] < 0.3:
            words.append("no way through")
            kind = "blocked"
        else:
            if a["layer"] is not None and main is not None:
                if a["layer"] > main:
                    words.append("high ground")
                    kind = "high"
                elif a["layer"] < main:
                    words.append("low ground")
            if a["ramp"]:
                words.append("ramp")
            elif len([v for v, n in layers.items() if n >= 3]) > 1:
                words.append("cliff edge")
            if a["water"] > 0.3:
                words.append("shallow water")
            elif a["deep"] > 0.15:
                words.append("water by it")
            if a["walk"] < 0.65:
                words.append("partly blocked")
        return ", ".join(words), kind

    def describe(self, c, r, full=False):
        """(text, ground kind, chime) for the square."""
        name = self.square_name(c, r)
        explored = self._explored_square(c, r) or (self.campaign.mask_off if self.in_campaign() else False)
        groups = self._square_things(c, r)
        parts = []
        for key, word in (("yours", "yours"), ("allies", "allies"), ("enemies", "enemies"),
                          ("last seen", "enemies last seen"), ("creeps", "creeps"),
                          ("neutral", ""), ("mines", ""), ("items", "items")):
            g = groups.get(key)
            if g:
                parts.append(f"{word}: {self._names(g)}" if word else self._names(g))
        chime = ("enemy" if groups.get("enemies") or groups.get("creeps") else
                 "yours" if groups.get("yours") else
                 "ally" if groups.get("allies") else
                 "resource" if groups.get("mines") else None)
        try:
            path = self._square_path(c, r)
        except Exception as e:
            log(f"CURSOR reach check failed: {e!r}")
            path = ""
        if not explored and not groups:
            self.cur_ground = None
            where = f". {self._cursor_where(c, r)}" if full else ""
            return f"{name}, unexplored{', ' + path if path else ''}{where}", "unknown", None
        if path:
            parts.append(path)
        ground, kind = self._ground(c, r) if explored else ("", "unknown")
        trees = self._trees_on(c, r) if explored else 0
        if trees:
            parts.append(f"{trees} tree{'s' if trees != 1 else ''}")
        said_ground = ground and (full or ground != self.cur_ground)
        self.cur_ground = ground
        if said_ground:
            parts.append(ground)
        if not explored:
            parts.append("unexplored")
        text = name + (", " + "; ".join(parts) if parts else "")
        if full:
            text += f". {self._cursor_where(c, r)}"
        return text, kind, chime

    def _walkers(self):
        """Your selected units that walk (the hero the panel shows, else the units the mod
        selected); none when one of them flies or sails."""
        units = self.ordered_units()
        if not units or any(u.kind != W.KIND_GROUND for u in units):
            return []
        return units

    # How far round a gate, a door, rocks or a barricade the way is shut while it stands
    # (world units; a gate fills the gap it is built in: Departures' gates need 288 to shut
    # their gaps, and the nearest ground then is where the game stops a unit sent past).
    BLOCK_RADIUS = (("Gate", 320), ("Door", 320), ("Rock Chunks", 160), ("Barricade", 160))

    def _blockers(self, u=None):
        """The gates, doors, rocks and barricades standing now: [(addr, name, x, y, radius)].
        Not one u stands at (attacking it: the way is open on its side)."""
        out = []
        for a, tid, name, x, y, z, hp in self.world.known_obstacles(lambda *_: True):
            r = self.block_radius(name)
            if r and not (u is not None and math.hypot(u.x - x, u.y - y) < r + 48):
                out.append((a, name, x, y, r))
        return out

    def _reach_of(self, u, blocked=True):
        """The ground u can walk to (Terrain.reach), the gates and rocks still standing
        shutting their ways (blocked=False: as if they were broken). Kept while u stays
        inside it, no tree falls and no gate breaks: whoever stands in that ground reaches
        all of it, so a walk does not call for a new search."""
        t = self.terrain()
        if t is None or not self.grid():
            return None
        trees = list(self.world.trees.values())
        blocks = self._blockers(u) if blocked else []
        key = (len(trees), tuple(sorted(b[0] for b in blocks)))
        cache = self.__dict__.setdefault("_reach_caches", {})
        c = cache.get(blocked)
        if c and c[0] is t and c[1] == key and t.has(c[2], u.x, u.y):
            return c[2]
        seen = t.reach(u.x, u.y, [(v[1], v[2]) for v in trees], [(b[2], b[3], b[4]) for b in blocks])
        if seen is not None:
            cache[blocked] = (t, key, seen)
        return seen

    def _blocker_on_way(self, u, x, y, seen, rect=None):
        """The gate (or rocks) that shuts u's way to (x, y), or to the rect (left, bottom,
        right, top): the way is open with it broken, and it stands at the edge of the ground
        u reaches now (of several, the one most on the way). (addr, name, x, y, radius)."""
        t = self.terrain()
        open_ = self._reach_of(u, blocked=False)
        if open_ is None or seen is None:
            return None
        if rect:
            if not t.any_in(open_, *rect):
                return None
        else:
            near = t.nearest_in(open_, x, y)
            if not near or math.hypot(near[0] - x, near[1] - y) > 160:
                return None
        best = None
        for b in self._blockers(u):
            e = b[4] + 64
            if not t.any_in(seen, b[2] - e, b[3] - e, b[2] + e, b[3] + e):
                continue
            d = math.hypot(u.x - b[2], u.y - b[3]) + math.hypot(x - b[2], y - b[3])
            if best is None or d < best[0]:
                best = (d, b)
        return best[1] if best else None

    def _blocker_words(self, b):
        sq = self.square_of(b[2], b[3])
        return f"{b[1]}{' at ' + self.square_name(*sq) if sq else ''}"

    def block_radius(self, name):
        """How far round the gate (rocks, a barricade) of that name the way is shut; 0 for
        one that shuts nothing (a cage)."""
        return next((v for k, v in self.BLOCK_RADIUS if k in name), 0)

    def behind_words(self, x, y, e=200):
        """"behind the Gate at s4" when your selected walkers can't get within e of (x, y),
        only because a gate (rocks, a barricade) still stands in the way; "" when they can,
        when there is no way at all, or when not known (nothing of yours selected)."""
        units = self._walkers()
        t = self.terrain()
        if not units or t is None:
            return ""
        u = units[0]
        seen = self._reach_of(u)
        if seen is None:
            return ""
        rect = (x - e, y - e, x + e, y + e)
        if t.any_in(seen, *rect):
            return ""
        b = self._blocker_on_way(u, x, y, seen, rect)
        return f"behind the {self._blocker_words(b)}" if b else ""

    def obstacle_at(self, x, y):
        """The address of the gate (rocks) standing at (x, y), or None."""
        for a, tid, name, ox, oy, z, hp in self.world.known_obstacles(lambda *_: True):
            if abs(ox - x) < 8 and abs(oy - y) < 8:
                return a
        return None

    def obstacle_health(self, a):
        """Its health now, read from it (not from the last search, which may miss it); 0
        when broken."""
        if not a:
            return 0.0
        b = self.world.p.read(a + 0x1C0, 4)
        return struct.unpack("<f", b)[0] if len(b) == 4 else 0.0

    def _square_path(self, c, r):
        """"no path" when your selected walkers have no way onto the square; "behind the
        Gate at s4" when only a gate (rocks, a barricade) still standing shuts it; "" else."""
        if self._square_in_reach(c, r) is not False:
            return ""
        units = self._walkers()
        if units:
            x0, y0, x1, y1 = self.square_rect(c, r)
            b = self._blocker_on_way(units[0], (x0 + x1) / 2, (y0 + y1) / 2,
                                     self._reach_of(units[0]), (x0, y0, x1, y1))
            if b:
                return f"behind the {self._blocker_words(b)}"
        return "no path"

    def _square_in_reach(self, c, r):
        """False when your selected walkers have no way onto the square (a wood, a cliff
        top, an island); True when they have; None when not known (nothing of yours
        selected, a flyer among them, the map's ground not read)."""
        units = self._walkers()
        if not units:
            return None
        u = units[0]
        seen = self._reach_of(u)
        if seen is None:
            return None
        x0, y0, x1, y1 = self.square_rect(c, r)
        return self.terrain().any_in(seen, x0, y0, x1, y1)

    def _cursor_where(self, c, r):
        x0, y0, x1, y1 = self.square_rect(c, r)
        x, y = (x0 + x1) / 2, (y0 + y1) / 2
        mc, mr = self.square_of(*self.main)
        d = max(abs(c - mc), abs(r - mr))
        if d == 0:
            return "Your main's square"
        from match import compass
        return f"{d} square{'s' if d != 1 else ''} {compass(x - self.main[0], y - self.main[1])} of your main, {self.where(x, y)}"

    def cursor_say(self, prefix="", full=False, step=True):
        g = self.grid()
        if not g:
            self.say("The map is not known yet", remember=False)
            return
        c, r = self.cursor_square()
        text, kind, chime = self.describe(c, r, full=full)
        if step:
            vol = settings.values.get("cursor_sounds", 60)
            try:
                tones.step(r / max(1, g[3] - 1), 2 * c / max(1, g[2] - 1) - 1, kind, chime, vol)
            except Exception as e:
                log(f"TONE failed: {e!r}")
        self.say(prefix + text, remember=False)

    # ------------------------------------------------------------ orders at the cursor
    def cursor_point(self):
        """The ground the orders go to: the walkable spot nearest the square's middle."""
        c, r = self.cursor_square()
        x0, y0, x1, y1 = self.square_rect(c, r)
        x, y = (x0 + x1) / 2, (y0 + y1) / 2
        t = self.terrain()
        if t is not None:
            # Clear of the trees too (the map's grid has no trees): in a wood, its edge.
            idx = self._tree_cells()

            def treed(px, py):
                k = (int(px // 256), int(py // 256))
                return any(abs(tx - px) < self.TREE_CLEAR and abs(ty - py) < self.TREE_CLEAR
                           for gx in (k[0] - 1, k[0], k[0] + 1) for gy in (k[1] - 1, k[1], k[1] + 1)
                           for tx, ty in idx.get((gx, gy), ()))
            p = t.nearest_walkable(x, y, most=360, avoid=treed) or t.nearest_walkable(x, y, most=360)
            if p:
                return p
        return x, y

    TREE_CLEAR = 96                  # world units: a spot this near a tree is in the wood

    def on_target(self):
        """True when orders go to the scanner's pick (the cursor stands on it)."""
        return self.cur_on_pick and self.pick is not None

    def foreign_selection(self):
        """The name of what the game has selected when it is not yours (a neutral hut, an
        enemy, an ally's unit: Home or [ on the scanner's pick selects it), else "".
        Orders then would go nowhere."""
        if self.ordered_units():
            return ""
        name = self.selected_name()
        if not name:
            return ""
        things = self.world.snapshot()
        if any(t.owner == self.me and name in (t.name, self.hero_names.get(t.addr)) for t in things):
            return ""
        return name if any(t.name == name for t in things) else ""

    def orders_blocked(self):
        """True (and said why) when the selection is not yours: no order is given."""
        name = self.foreign_selection()
        if not name:
            return False
        log(f"ORDER not given: {name} is selected, not yours")
        self.say(f"{name} is selected, not your units: no order given. "
                 "F1 selects your hero, Home on your unit in the scanner selects it", remember=False)
        return True

    def order_at_cursor(self, vk, title, shift):
        """M, A, P: the order to the pick (the cursor on it) or to the cursor's square."""
        if self.orders_blocked():
            return
        units = self.ordered_units()
        if self.on_target():
            p = self.fog_view(self.pick) if self.pick.kind != W.KIND_OBJECTIVE else self.pick
            self._order_at_pick(vk, title)
            self.track_order(units, p.x, p.y, self._place_name(p.x, p.y, p.name), title)
            return
        self._own_key_at = time.time()   # the game's "Select Target" is not said then
        if not self.grid():
            keys.press(vk)
            return
        x, y = self.cursor_point()
        name = self.square_name(*self.cursor_square())
        if self.camera_to(x, y, near=160) is None:
            return
        keys.press(vk)                   # the game's order key, then a click on the ground
        time.sleep(0.05)
        self.targeting = title
        try:
            if self.click_ground(x, y, shift, quiet=True):
                who = self._who(units)
                self.say(f"{who + ': ' if who else ''}{title} to {name}" + (", queued" if shift else ""),
                         remember=False)
                if not shift:
                    self.track_order(units, x, y, name, title)
        finally:
            self.targeting = None

    def pick_order(self, vk, title):
        """An order key on the scanner's pick (its Enter menu), followed till it is done."""
        if self.orders_blocked():
            return
        units = self.ordered_units()
        p = self.pick
        if p is None:
            self.say("Nothing picked", remember=False)
            return
        p = self.fog_view(p) if p.kind != W.KIND_OBJECTIVE else p
        breaks = self.breaks_words(p, title)
        self._order_at_pick(vk, title)
        if breaks and units:
            behind = self.behind_words(p.x, p.y, self.block_radius(p.name) + 64)
            if behind:
                # Sent all the same (the units walk as near as they get): said now, not
                # only when they stop.
                self.say_news(f"The {breaks} is {behind}: break that one first")
        self.track_order(units, p.x, p.y, self._place_name(p.x, p.y, p.name), title, breaks)

    def breaks_words(self, p, title):
        """"Gate at s4" for an attack on a gate (rocks, a barricade): its breaking is told."""
        if p is None or p.kind != W.KIND_OBSTACLE or not (title or "").lower().startswith("attack"):
            return None
        sq = self.square_of(p.x, p.y) if self.grid() else None
        return f"{p.name}{' at ' + self.square_name(*sq) if sq else ''}"

    def pick_right_click(self):
        """] on the scanner's pick: the game's right click on it, followed."""
        if self.orders_blocked():
            return
        units = self.ordered_units()
        p = self.pick
        if p is not None:
            p = self.fog_view(p) if p.kind != W.KIND_OBJECTIVE else p
        if self.click_pick(right=True) and p is not None:
            self.track_order(units, p.x, p.y, self._place_name(p.x, p.y, p.name), "Right click")

    # ------------------------------------------------------------ following an order
    ARRIVED = 420                    # world units: this near the target counts as there

    def ordered_units(self):
        """Your units the next order goes to, as far as the mod knows: the ones it selected
        (while the panel still shows them), else your hero the panel shows."""
        known = getattr(self, "sel_known", None)
        if known and known[0] and known[1] == self._panel_sig():
            units = [u for u in known[0] if u.owner == self.me and u.kind != W.KIND_BUILDING]
            if units:
                return units
        hero = self.my_hero_selected()
        if hero is not None:
            return [hero]
        name = self.selected_name()
        if name:
            mine = [t for t in self.world.snapshot() if t.owner == self.me and t.name == name
                    and t.kind != W.KIND_BUILDING]
            if len(mine) == 1:
                return mine
        return []

    def _who(self, units):
        if not units:
            return ""
        if len(units) == 1:
            u = units[0]
            return self.hero_names.get(u.addr) or u.name
        return self._names(units)

    def _place_name(self, x, y, thing=""):
        sq = self.square_of(x, y) if self.grid() else None
        where = self.square_name(*sq) if sq else self.where(x, y)
        return f"the {thing}, {where}" if thing else where

    def track_order(self, units, x, y, place, title, breaks=None):
        """Says when the ordered units get there, or stop short of it. breaks: the words
        for a gate (rocks) they are sent to attack ("Gate at s4"): followed till it breaks,
        or they stop hitting it."""
        if not units:
            return
        self._order_token = getattr(self, "_order_token", 0) + 1
        token = self._order_token
        who = self._who(units)
        log(f"ORDER {title} {who} to {place} ({x:.0f},{y:.0f})")

        def run():
            started = time.time()
            moving_seen = False
            still_since = None
            fighting = False
            last = {}
            gate = self.obstacle_at(x, y) if breaks else None
            hp0 = self.obstacle_health(gate)
            hitting = False
            while time.time() - started < (600 if breaks else 180):
                time.sleep(0.25)
                if token != self._order_token or not self.active:
                    log(f"ORDER {title} no longer followed ({'another order' if self.active else 'match over'})")
                    return
                now = [self.world.reread(u) for u in units]
                now = [u for u in now if u is not None and u.owner == self.me and u.in_play]
                if not now:
                    log(f"ORDER {title}: the units are gone")
                    return                         # dead, or no longer yours
                near = [u for u in now if math.hypot(u.x - x, u.y - y) <= self.ARRIVED]
                moved = any(math.hypot(u.x - last.get(u.addr, (u.x, u.y))[0],
                                       u.y - last.get(u.addr, (u.x, u.y))[1]) > 8 for u in now)
                last = {u.addr: (u.x, u.y) for u in now}
                if moved:
                    moving_seen = True
                    still_since = None
                elif still_since is None:
                    still_since = time.time()
                busy = any(u.busy for u in now)
                if gate:
                    hp = self.obstacle_health(gate)
                    if hp <= 0:
                        self.say_news(f"The {breaks} is broken")
                        return
                    if not hitting and (hp < hp0 - 0.5 or (near and busy and not moved)):
                        hitting = True
                        self.say_news(f"{self._who(now)} attacking the {breaks}, {hp:.0f} health")
                        continue
                    if hitting:
                        if not busy and still_since and time.time() - still_since > 2:
                            self.say_news(f"{self._who(now)} stopped attacking the {breaks}, "
                                          f"{hp:.0f} health left")
                            return
                        continue
                if len(near) == len(now) and (not busy or not moved) and time.time() - started > 0.5:
                    self.say_news(f"{self._who(now)} arrived at {place}")
                    return
                if still_since and time.time() - still_since > (1.2 if not busy else 4.0) \
                        and (moving_seen or time.time() - started > 3):
                    far = min(now, key=lambda u: math.hypot(u.x - x, u.y - y))
                    d = math.hypot(far.x - x, far.y - y)
                    squares = max(1, round(d / SQUARE))
                    if busy and title.lower().startswith(("attack", "right")):
                        if not fighting:
                            fighting = True
                            self.say_news(f"{self._who(now)} fighting, {squares} square{'s' if squares != 1 else ''} from {place}")
                        still_since = None
                        continue
                    why = ""
                    try:
                        why = self._why_short(far, x, y)
                    except Exception as e:
                        log(f"ORDER reach check failed: {e!r}")
                    self.say_news(f"{self._who(now)} stopped {squares} square{'s' if squares != 1 else ''} "
                                  f"short of {place}{why}")
                    return
        def guarded():
            try:
                run()
            except Exception as e:
                log(f"ORDER following failed: {e!r}")
        threading.Thread(target=guarded, name="order", daemon=True).start()

    def _why_short(self, u, x, y):
        """Why a unit stopped short of (x, y): no way there over the ground and through the
        trees, with the nearest square in reach; "" when there is a way (other units in the
        way, an order of the game's)."""
        if u.kind != W.KIND_GROUND:
            return ""
        seen = self._reach_of(u)
        if seen is None:
            return ""
        t = self.terrain()
        near = t.nearest_in(seen, x, y)
        if near and math.hypot(near[0] - x, near[1] - y) <= 160:
            return ""                     # a way there: something else stopped it
        b = self._blocker_on_way(u, x, y, seen)
        if b:
            return f": the {self._blocker_words(b)} is in the way. Attack it to break it"
        if not near:
            return ": no way there"
        sq = self.square_of(*near)
        here = self.square_of(u.x, u.y)
        if not sq or sq == here:
            where = f"{self.square_name(*here)}, where it stands," if here else "where it stands"
            return f": no way there, {where} is as near as it gets"
        return f": no way there. Nearest square in reach: {self.square_name(*sq)}"

    def say_news(self, text):
        import speech
        speech.speak(text, interrupt=False)
        log(f"NEWS {text}")

    def click_cursor(self, right):
        """[ and ] at the cursor's square: a left click (select what stands there) or the
        right click (the default order: move, attack, gather)."""
        if right and self.orders_blocked():
            return
        x, y = self.cursor_point()
        name = self.square_name(*self.cursor_square())
        units = self.ordered_units() if right else []
        if self.camera_to(x, y, near=160) is None:
            return
        p = self.project(x, y, self.ground_z(x, y))
        if not p or not self._on_view(*p, x, y):
            self.say("Can't reach that square on the screen", remember=False)
            return
        if not self.tap(*p, right=right):
            return
        log(f"CLICK {'right' if right else 'left'} at cursor {name} {x:.0f},{y:.0f}")
        who = self._who(units)
        self.say(f"{who + ': ' if who else ''}{'Right click' if right else 'Click'} on {name}", remember=False)
        if right:
            self.track_order(units, x, y, name, "Right click")

    def camera_to_cursor(self):
        x0, y0, x1, y1 = self.square_rect(*self.cursor_square())
        name = self.square_name(*self.cursor_square())
        self.say(f"Camera on {name}", remember=False)
        if self.camera_go((x0 + x1) / 2, (y0 + y1) / 2) is None:
            self.say("The camera did not move: something covers the minimap", remember=False)
            return
        self.recentre()

    # ------------------------------------------------------------ the game's letter keys
    def letter_wants(self, vk, ctrl, shift, alt):
        return 0x41 <= vk <= 0x5A and not ctrl and not alt

    def game_letter(self, vk, shift):
        """A letter key for the game: the mod presses it, then follows what the card does.
        M, A, P on a unit's card: the order at the cursor. A button that opens a card of its
        own (Hero Abilities, Build Structure): that card is read as a menu. One that waits
        for a target (a spell): the target is the cursor, Enter gives it."""
        ch = chr(vk)
        lets0 = self._letters()
        cell = next((c for c, l in lets0.items() if l == ch), None)
        if cell in ORDER_CELLS and len(lets0) >= 3:
            self.order_at_cursor(vk, ORDER_CELLS[cell], shift)
            return
        if cell is None and ch in "MAP" and self.orders_blocked():
            return                        # a hut or an enemy selected: its card has no orders
        self._own_key_at = time.time()
        keys.press(vk)
        if cell is None or len(lets0) < 2:
            return
        name = self.selected_name()
        entry = next((e for e in self.card_cache.get((name, ""), []) or []
                      if e[0] == cell and (e[2] or "").upper() == ch), None)
        title = entry[1] if entry else ""
        now = lets0
        t0 = time.time()
        while time.time() - t0 < 0.4:
            time.sleep(0.02)
            now = self._letters()
            if now != lets0:
                time.sleep(0.03)
                again = self._letters()
                if again == now:
                    break
                now = again
        if now == lets0:
            return                        # the same card: the game did it (trained, cast)
        real = {cl: l for cl, l in now.items() if cl != (3, 2)}
        new = {cl: l for cl, l in real.items() if lets0.get(cl) != l}
        log(f"LETTER {ch} on {name}: letters {sorted(lets0.values())} -> {sorted(now.values())}")
        if not real:
            self._wait_target(title or f"Key {ch}")
            return
        if new:
            self.menu_items = []
            self.menu_title = name
            self.menu_actions = None
            self.menu_shop = None
            self.menu_building = None
            self.sub_parent = entry or (cell, title or ch, ch, [])
            self.show_card((name, title or ch), title or "", sub=True)
