"""Every map's edges and border, so a minimap click lands where it should on any map.

The minimap shows a map's playable area: the whole map less its border (the dark edge no
unit enters), centred, its longer side filling the square. The whole map is in memory
(world.map_rect); the border is not, but each map file says it: war3map.w3e (the terrain)
gives the whole map's place, war3map.w3i the border's width on each side in tiles of 128.
The map being played is the one whose terrain matches world.map_rect. Maps of the same size
and place mostly share a border; when they do not, a campaign map is known exactly (its
catalog key, campaign.py), and in a skirmish the map whose camera limits are in the game's
memory most often is taken (the minimap's learned fit in match.py corrects the rest).

Read from the game's own maps (its data files) and your Maps folder (Documents\\Warcraft
III\\Maps, downloads included), cached in data\\maps.json.
"""
import ctypes
import json
import os
import struct
import time

import mpq
import paths
from log import log

CACHE = "maps.json"
VERSION = 3                # 3: your own maps keep their file's path (the map cursor reads its ground)
TILE = 128.0
# The editor's default border, for a map not found: left, right, bottom, top in tiles.
DEFAULT_MARGINS = (6, 6, 4, 8)


def _cstr(d, i):
    j = d.index(b"\0", i)
    return d[i:j].decode("utf-8", "replace"), j + 1


def read_w3i(d):
    """(name, camera limits left bottom right top, margins left right bottom top) from
    war3map.w3i."""
    ver = struct.unpack_from("<i", d, 0)[0]
    i = 12 if ver < 28 else 28            # version, saves, editor (+ the game's version, 4 ints)
    name, i = _cstr(d, i)
    for _ in range(3):                    # author, description, suggested players
        _, i = _cstr(d, i)
    c = struct.unpack_from("<8f", d, i)   # camera bounds: 4 corners
    cam = (min(c[0::2]), min(c[1::2]), max(c[0::2]), max(c[1::2]))
    i += 32
    return name, cam, tuple(struct.unpack_from("<4i", d, i))


def read_w3e(d):
    """The whole map (left, bottom, right, top) from war3map.w3e."""
    if d[:4] != b"W3E!":
        return None
    i = 13                                # "W3E!", version, tileset, custom tilesets flag
    n = struct.unpack_from("<i", d, i)[0]
    i += 4 + 4 * n                        # ground tilesets
    n = struct.unpack_from("<i", d, i)[0]
    i += 4 + 4 * n                        # cliff tilesets
    w, h = struct.unpack_from("<2i", d, i)
    x, y = struct.unpack_from("<2f", d, i + 8)
    return (x, y, x + TILE * (w - 1), y + TILE * (h - 1))


def _resolve(name, wts):
    """TRIGSTR_004 -> the map's name from war3map.wts."""
    if not name.startswith("TRIGSTR_") or not wts:
        return name
    n = name[8:].lstrip("0") or "0"
    t = wts.decode("utf-8", "replace").replace("\r\n", "\n")
    k = t.find(f"STRING {n}\n")
    if k < 0:
        return name
    a, b = t.find("{", k), t.find("}", k)
    return t[a + 1:b].strip() if 0 <= a < b else name


def entry(archive, key=None):
    """{full, margins, cam, name[, key]} of one map archive, or None."""
    try:
        a = mpq.MPQ(archive)
        i, e = a.read("war3map.w3i"), a.read("war3map.w3e")
        if not i or not e:
            return None
        full = read_w3e(e)
        name, cam, margins = read_w3i(i)
        if not full or not all(0 <= m < 200 for m in margins):
            return None
        e = {"full": [round(v) for v in full], "margins": list(margins),
             "cam": [round(v) for v in cam], "name": _resolve(name, a.read("war3map.wts"))}
        if key:
            e["key"] = key                # as the campaign catalog names the map
        return e
    except Exception:
        return None


def documents():
    buf = ctypes.create_unicode_buffer(260)
    if ctypes.windll.shell32.SHGetFolderPathW(None, 5, None, 0, buf) == 0 and buf.value:
        return buf.value
    return os.path.join(os.path.expanduser("~"), "Documents")


def map_files():
    root = os.path.join(documents(), "Warcraft III", "Maps")
    out = []
    for d, _, files in os.walk(root):
        for f in files:
            if f.lower().endswith((".w3x", ".w3m")):
                out.append(os.path.join(d, f))
    return out


def _local_stamp(files):
    return "|".join(f"{os.path.getsize(f)}:{int(os.path.getmtime(f))}" for f in sorted(files))


def load(game, casc_class):
    """[{full, margins, name}], from the cache or built now (about a minute the first time;
    the game's own maps are read again only after a patch, your Maps folder when it changes)."""
    path = paths.data(CACHE)
    try:
        with open(path, encoding="utf-8") as f:
            cached = json.load(f)
        if cached.get("version") != VERSION:
            cached = {}
    except (OSError, ValueError):
        cached = {}
    t0 = time.time()
    c = casc_class(game) if game else None
    stamp = c.stamp() if c else ""
    game_maps = cached.get("game") if cached.get("stamp") == stamp else None
    if game_maps is None:
        game_maps = []
        if c:
            n = 0
            for archive, offset, length in c.entries():
                n += 1
                if n % 200 == 0:
                    time.sleep(0.01)          # leave the disk and the other threads room
                try:
                    if c.head(archive, offset, length)[:4] != b"MPQ\x1a":
                        continue
                    e = entry(c.read(archive, offset, length), f"{archive}:{offset}")
                except Exception:
                    continue
                if e and e not in game_maps:
                    game_maps.append(e)
    files = map_files()
    lstamp = _local_stamp(files)
    local = cached.get("local") if cached.get("local_stamp") == lstamp else None
    if local is None:
        local = []
        for f in files:
            try:
                with open(f, "rb") as fh:
                    e = entry(fh.read())
            except OSError:
                continue
            if e:
                e["path"] = f
            if e and e not in local:
                local.append(e)
    if game_maps is not cached.get("game") or local is not cached.get("local"):
        log(f"MAPS {len(game_maps)} of the game's maps, {len(local)} of yours, {time.time() - t0:.0f} s")
        try:
            with open(path, "w", encoding="utf-8") as f:
                json.dump({"version": VERSION, "stamp": stamp, "game": game_maps,
                           "local_stamp": lstamp, "local": local}, f)
        except OSError as e:
            log(f"MAPS cache not written: {e!r}")
    return game_maps + local


def candidates(index, rect, key=None):
    """The borders the map with edges rect (left, bottom, right, top) may have, most likely
    first: [(margins, map names, their camera limits)]. Only the map's own when key (a
    campaign catalog key) names it."""
    full = [round(v) for v in rect]
    found = [e for e in index or [] if e["full"] == full]
    own = [e for e in found if key and e.get("key") == key]
    if own:
        found = own
    groups = {}
    for e in found:
        g = groups.setdefault(tuple(e["margins"]), [[], []])
        if e["name"] not in g[0]:
            g[0].append(e["name"])
        if e["cam"] not in g[1]:
            g[1].append(e["cam"])
    out = [(m, sorted(g[0]), g[1]) for m, g in groups.items()]
    out.sort(key=lambda c: -len(c[1]))
    return out


def playable(rect, margins):
    """The playable area (left, bottom, right, top): the whole map less its border."""
    l, b, r, t = rect
    ml, mr, mb, mt = margins
    return (l + TILE * ml, b + TILE * mb, r - TILE * mr, t - TILE * mt)
