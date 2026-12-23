"""The map's own ground, from its map file: cliffs, ramps, water and where units can walk.

war3map.w3e holds the terrain: a grid of tile corners (one every 128 world units), each
with its height, water level, cliff layer and flags (ramp, water, map edge).
war3map.wpm holds the pathing grid the game starts from: one byte per 32 x 32 square of the
whole map (0x02 not walkable, 0x04 not flyable, 0x08 not buildable, 0x40 not water).
Buildings, trees and units are not in either: the match adds those.

The map file comes from the game's data (a campaign map, by its catalog key; one of the
game's own skirmish maps) or from your Maps folder. Nothing here reads the game's memory.
"""
import struct
from collections import deque

import mpq
from log import log

TILE = 128.0
CELL = 32.0
NOT_WALK, NOT_FLY, NOT_BUILD, NOT_WATER = 0x02, 0x04, 0x08, 0x40


class Terrain:
    def __init__(self, w3e, wpm):
        self.ok = False
        self.grid = None
        if wpm and wpm[:4] == b"MP3W":
            _, gw, gh = struct.unpack_from("<3i", wpm, 4)
            if len(wpm) >= 16 + gw * gh:
                self.grid, self.gw, self.gh = wpm[16:16 + gw * gh], gw, gh
        self.corners = None
        if w3e and w3e[:4] == b"W3E!":
            self._read_w3e(w3e)
        self.ok = self.corners is not None and self.grid is not None

    def _read_w3e(self, d):
        ver = struct.unpack_from("<i", d, 4)[0]
        i = 13                                # "W3E!", version, tileset, custom tilesets flag
        n = struct.unpack_from("<i", d, i)[0]
        i += 4 + 4 * n                        # ground tilesets
        n = struct.unpack_from("<i", d, i)[0]
        i += 4 + 4 * n                        # cliff tilesets
        w, h = struct.unpack_from("<2i", d, i)
        x0, y0 = struct.unpack_from("<2f", d, i + 8)
        i += 16
        size = 8 if ver >= 12 else 7          # Reforged's version 12 has two bytes of flags
        if len(d) < i + w * h * size:
            log(f"TERRAIN w3e too short (version {ver}, {w} x {h})")
            return
        self.w, self.h, self.x0, self.y0 = w, h, x0, y0
        layer, ramp, water = bytearray(w * h), bytearray(w * h), bytearray(w * h)
        height = [0.0] * (w * h)
        for k in range(w * h):
            g, wl = struct.unpack_from("<HH", d, i)
            if size == 8:
                flags = struct.unpack_from("<H", d, i + 4)[0]
                is_ramp, is_water = flags & 0x40, flags & 0x100
                misc = d[i + 7]
            else:
                flags = d[i + 4]
                is_ramp, is_water = flags & 0x10, flags & 0x40
                misc = d[i + 6]
            lay = misc & 0x0F
            layer[k] = lay
            ramp[k] = 1 if is_ramp else 0
            ground = (g - 0x2000) / 4.0 + (lay - 2) * TILE
            height[k] = ground
            if is_water and ((wl & 0x3FFF) - 0x2000) / 4.0 - 89.6 > ground:
                water[k] = 1
            i += size
        self.layer, self.ramp, self.water, self.height = layer, ramp, water, height
        self.corners = w * h

    # ------------------------------------------------------------ queries
    def _corner(self, x, y):
        cx = int(round((x - self.x0) / TILE))
        cy = int(round((y - self.y0) / TILE))
        if 0 <= cx < self.w and 0 <= cy < self.h:
            return cy * self.w + cx
        return None

    def layer_at(self, x, y):
        k = self._corner(x, y)
        return self.layer[k] if k is not None else None

    def walkable(self, x, y):
        cx, cy = int((x - self.x0) // CELL), int((y - self.y0) // CELL)
        if not (0 <= cx < self.gw and 0 <= cy < self.gh):
            return False
        return not self.grid[cy * self.gw + cx] & NOT_WALK

    def nearest_walkable(self, x, y, most=600, avoid=None):
        """The middle of the walkable 32-unit square nearest (x, y), within most; else None.
        avoid(x, y): True for a spot blocked by something the map's grid does not hold
        (trees)."""
        cx, cy = int((x - self.x0) // CELL), int((y - self.y0) // CELL)
        reach = int(most // CELL)
        for r in range(reach + 1):
            best = None
            for dy in range(-r, r + 1):
                for dx in range(-r, r + 1):
                    if max(abs(dx), abs(dy)) != r:
                        continue
                    gx, gy = cx + dx, cy + dy
                    if 0 <= gx < self.gw and 0 <= gy < self.gh and not self.grid[gy * self.gw + gx] & NOT_WALK \
                            and not (avoid and avoid(self.x0 + (gx + 0.5) * CELL, self.y0 + (gy + 0.5) * CELL)):
                        d = dx * dx + dy * dy
                        if best is None or d < best[0]:
                            best = (d, gx, gy)
            if best:
                return self.x0 + (best[1] + 0.5) * CELL, self.y0 + (best[2] + 0.5) * CELL
        return None

    TREE_CELLS = (-2, -1, 0, 1)    # a tree blocks the 4 x 4 cells (128 units) around it

    def reach(self, x, y, trees=(), blocks=()):
        """The cells a walker at (x, y) can get to over walkable ground, the trees
        (x, y) blocking theirs, and blocks (x, y, radius: a gate, rocks) the round about
        them: a bytearray of gw * gh (1: in reach), or None."""
        if self.grid is None:
            return None
        gw, gh = self.gw, self.gh
        free = bytearray(0 if b & NOT_WALK else 1 for b in self.grid)
        for tx, ty in trees:
            cx, cy = int((tx - self.x0) // CELL), int((ty - self.y0) // CELL)
            for dy in self.TREE_CELLS:
                for dx in self.TREE_CELLS:
                    gx, gy = cx + dx, cy + dy
                    if 0 <= gx < gw and 0 <= gy < gh:
                        free[gy * gw + gx] = 0
        for bx, by, br in blocks:
            cx, cy = int((bx - self.x0) // CELL), int((by - self.y0) // CELL)
            n = int(br // CELL) + 1
            for gy in range(max(0, cy - n), min(gh, cy + n + 1)):
                for gx in range(max(0, cx - n), min(gw, cx + n + 1)):
                    if ((gx - cx) ** 2 + (gy - cy) ** 2) * CELL * CELL <= br * br:
                        free[gy * gw + gx] = 0
        sx, sy = int((x - self.x0) // CELL), int((y - self.y0) // CELL)
        if not (0 <= sx < gw and 0 <= sy < gh):
            return None
        start = sy * gw + sx
        free[start] = 1               # where the walker stands is open, whatever is drawn
        seen = bytearray(gw * gh)
        seen[start] = 1
        q = deque([start])
        while q:
            i = q.popleft()
            cx = i % gw
            for j in ((i - 1) if cx > 0 else -1, (i + 1) if cx < gw - 1 else -1,
                      i - gw, i + gw):
                if 0 <= j < gw * gh and free[j] and not seen[j]:
                    seen[j] = 1
                    q.append(j)
        return seen

    def has(self, seen, x, y):
        """True when (x, y) is in reach (reach())."""
        cx, cy = int((x - self.x0) // CELL), int((y - self.y0) // CELL)
        return 0 <= cx < self.gw and 0 <= cy < self.gh and bool(seen[cy * self.gw + cx])

    def any_in(self, seen, left, bottom, right, top):
        """True when some of the rectangle is in reach (reach())."""
        gx0, gy0 = max(0, int((left - self.x0) // CELL)), max(0, int((bottom - self.y0) // CELL))
        gx1, gy1 = min(self.gw, int((right - self.x0) // CELL)), min(self.gh, int((top - self.y0) // CELL))
        gw = self.gw
        return any(any(seen[gy * gw + gx0:gy * gw + gx1]) for gy in range(gy0, gy1))

    def nearest_in(self, seen, x, y, most=4000):
        """The middle of the cell in reach (reach()) nearest (x, y), within most; else None."""
        cx, cy = int((x - self.x0) // CELL), int((y - self.y0) // CELL)
        best = None
        for r in range(int(most // CELL) + 1):
            if best and r * r > best[0]:
                break                     # no ring further out holds a nearer cell
            for dy in range(-r, r + 1):
                for dx in ((-r, r) if abs(dy) != r else range(-r, r + 1)):
                    gx, gy = cx + dx, cy + dy
                    if 0 <= gx < self.gw and 0 <= gy < self.gh and seen[gy * self.gw + gx]:
                        d = dx * dx + dy * dy
                        if best is None or d < best[0]:
                            best = (d, gx, gy)
        if best:
            return self.x0 + (best[1] + 0.5) * CELL, self.y0 + (best[2] + 0.5) * CELL
        return None

    def area(self, left, bottom, right, top):
        """What the ground of a rectangle is: {walk, water, deep: fractions of its 32-unit
        squares; layers: {cliff layer: corners}; ramp: corners on a ramp; layer: the most
        common layer}."""
        out = {"walk": 0.0, "water": 0.0, "deep": 0.0, "layers": {}, "ramp": 0, "layer": None}
        if self.grid is not None:
            gx0, gy0 = max(0, int((left - self.x0) // CELL)), max(0, int((bottom - self.y0) // CELL))
            gx1, gy1 = min(self.gw, int((right - self.x0) // CELL)), min(self.gh, int((top - self.y0) // CELL))
            n = walk = water = deep = 0
            g, gw = self.grid, self.gw
            for gy in range(gy0, gy1):
                row = gy * gw
                for gx in range(gx0, gx1):
                    f = g[row + gx]
                    n += 1
                    wet = not f & NOT_WATER
                    if not f & NOT_WALK:
                        walk += 1
                        if wet:
                            water += 1
                    elif wet:
                        deep += 1
            if n:
                out["walk"], out["water"], out["deep"] = walk / n, water / n, deep / n
        if self.corners is not None:
            cx0 = max(0, int(round((left - self.x0) / TILE)))
            cy0 = max(0, int(round((bottom - self.y0) / TILE)))
            cx1 = min(self.w - 1, int(round((right - self.x0) / TILE)))
            cy1 = min(self.h - 1, int(round((top - self.y0) / TILE)))
            layers, ramp = {}, 0
            for cy in range(cy0, cy1 + 1):
                row = cy * self.w
                for cx in range(cx0, cx1 + 1):
                    k = row + cx
                    layers[self.layer[k]] = layers.get(self.layer[k], 0) + 1
                    ramp += self.ramp[k]
            out["layers"], out["ramp"] = layers, ramp
            if layers:
                out["layer"] = max(layers, key=lambda v: (layers[v], v))
        return out


def from_archive(data):
    """A Terrain from a map archive's bytes, or None."""
    try:
        a = mpq.MPQ(data)
        t = Terrain(a.read("war3map.w3e"), a.read("war3map.wpm"))
        return t if t.ok else None
    except Exception as e:
        log(f"TERRAIN not read: {e!r}")
        return None


def from_casc(casc, key):
    """A Terrain from one of the game's own maps, by its key ("archive:offset", as the
    campaign catalog and the maps index name it)."""
    try:
        archive, offset = (int(v) for v in key.split(":"))
        f = casc._file(archive)
        f.seek(offset + 0x10)
        size, = struct.unpack("<I", f.read(4))     # the blob's size, its header included
        return from_archive(casc.read(archive, offset, size))
    except Exception as e:
        log(f"TERRAIN map {key} not read: {e!r}")
        return None


def from_file(path):
    try:
        with open(path, "rb") as f:
            return from_archive(f.read())
    except OSError as e:
        log(f"TERRAIN {path} not read: {e!r}")
        return None
