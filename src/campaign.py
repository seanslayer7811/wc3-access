"""The campaign: quests, objectives and dialogue, from the game's own map files.

Warcraft III keeps its campaign maps in its CASC archive (Data\\data) as MPQ
archives. Each map's script (war3map.j) and string table (war3map.wts) say:
  - its quests: CreateQuestBJ(type, title, description, icon) and
    CreateQuestItemBJ(quest, objective), kept in udg_ variables;
  - what each trigger does to them: QuestSetDiscoveredBJ, QuestSetCompletedBJ,
    QuestSetFailedBJ, QuestItemSetCompletedBJ, QuestItemSetDescriptionBJ, and the
    message it shows: QuestMessageBJ(force, kind, "MAIN QUEST|n Title|n - objective");
  - where it pings the minimap: PingMinimapLocForForce(force, GetRectCenter(gg_rct_X))
    with the rects from CreateRegions and preplaced units from CreateAllUnits;
  - its dialogue: SetDialogueSpeakerNameKey / SetDialogueTextKey on each sound.

The catalog of all maps is built once from the player's own install (about a
minute, at low priority) and kept in the mod's data folder; no game text is
shipped with the mod. In a match the map is told by its preplaced neutral
buildings and units; then each quest message the game shows is matched to the
trigger that showed it, and that trigger's changes are applied: the scanner's
Objectives category is the game's quest log, as far as the game has told it.
"""
import ctypes
import json
import math
import os
import re
import struct
import threading
import time
import zlib
from collections import Counter

import mpq
import paths
from log import log
from questfix import FIXES
from questscript import ASIDE, BUILD, KILL, Places, Script, cond_vars, find_paths, flat, parse_expr, suppose, uniq, weigh

CACHE_VERSION = 11
CACHE = "campaign-catalog.json"


# ------------------------------------------------------------ CASC (see tools/casc.py)
class Casc:
    def __init__(self, game):
        self.dir = os.path.join(game, "Data", "data")
        self._handles = {}

    def idx_files(self):
        newest = {}
        for name in os.listdir(self.dir):
            if name.endswith(".idx") and len(name) == 14:
                bucket, version = int(name[:2], 16), int(name[2:10], 16)
                if bucket not in newest or version > newest[bucket][0]:
                    newest[bucket] = (version, name)
        return [os.path.join(self.dir, n) for _, n in sorted(newest.values())]

    def stamp(self):
        """Changes when the game is patched."""
        return "|".join(f"{os.path.basename(p)}:{os.path.getsize(p)}" for p in self.idx_files())

    def entries(self):
        seen = set()
        for path in self.idx_files():
            with open(path, "rb") as f:
                raw = f.read()
            size, = struct.unpack_from("<I", raw, 0x20)
            pos, end = 0x28, min(len(raw), 0x28 + size)
            while pos + 18 <= end:
                key = raw[pos:pos + 9]
                hi, lo = struct.unpack_from(">BI", raw, pos + 9)
                length, = struct.unpack_from("<I", raw, pos + 14)
                pos += 18
                packed = (hi << 32) | lo
                if key in seen or length == 0:
                    continue
                seen.add(key)
                yield packed >> 30, packed & 0x3FFFFFFF, length

    def _file(self, archive):
        f = self._handles.get(archive)
        if f is None:
            f = self._handles[archive] = open(os.path.join(self.dir, f"data.{archive:03d}"), "rb")
        return f

    @staticmethod
    def _chunk(chunk):
        if chunk[:1] == b"N":
            return chunk[1:]
        if chunk[:1] == b"Z":
            return zlib.decompress(chunk[1:])
        raise ValueError("chunk mode")

    def head(self, archive, offset, length):
        """The first 8 bytes of a blob (its first chunk is read)."""
        f = self._file(archive)
        f.seek(offset + 0x1E)
        blte = f.read(min(length - 0x1E, 0x4000))
        if blte[:4] != b"BLTE":
            return b""
        hsize, = struct.unpack_from(">I", blte, 4)
        if hsize == 0:
            comp, pos = min(len(blte) - 8, 0x4000), 8
            if blte[8:9] == b"Z":
                return zlib.decompressobj().decompress(blte[9:], 8)
            return blte[9:17]
        count = int.from_bytes(blte[9:12], "big")
        if 12 + count * 24 > len(blte):
            f.seek(offset + 0x1E)
            blte = f.read(12 + count * 24 + 0x4000)
        comp, = struct.unpack_from(">I", blte, 12)
        chunk = blte[hsize:hsize + min(comp, 0x4000)]
        if chunk[:1] == b"Z":
            return zlib.decompressobj().decompress(chunk[1:], 8)
        return chunk[1:9]

    def read(self, archive, offset, length):
        f = self._file(archive)
        f.seek(offset + 0x1E)
        blte = f.read(length - 0x1E)
        hsize, = struct.unpack_from(">I", blte, 4)
        if hsize == 0:
            return self._chunk(blte[8:])
        count = int.from_bytes(blte[9:12], "big")
        out, pos = [], hsize
        for n in range(count):
            comp, = struct.unpack_from(">I", blte, 12 + n * 24)
            out.append(self._chunk(blte[pos:pos + comp]))
            pos += comp
        return b"".join(out)


def game_dir(pid):
    """Warcraft III's folder, from the running game's path."""
    try:
        k32 = ctypes.windll.kernel32
        h = k32.OpenProcess(0x1000, False, pid)          # PROCESS_QUERY_LIMITED_INFORMATION
        buf = ctypes.create_unicode_buffer(1024)
        size = ctypes.c_ulong(1024)
        ok = k32.QueryFullProcessImageNameW(h, 0, buf, ctypes.byref(size))
        k32.CloseHandle(h)
        d = os.path.dirname(buf.value) if ok else ""
        for _ in range(4):
            if d and os.path.isdir(os.path.join(d, "Data", "data")):
                return d
            d = os.path.dirname(d)
    except Exception:
        pass
    d = r"C:\Program Files (x86)\Warcraft III"
    return d if os.path.isdir(os.path.join(d, "Data", "data")) else None


def text_language(game):
    """The game's text language, from the tags in its .build.info ("plPL text?"): "enUS"
    when not known."""
    try:
        with open(os.path.join(game, ".build.info"), encoding="utf-8", errors="replace") as f:
            m = re.search(r"\b([a-z]{2}[A-Z]{2}) text\?", f.read())
        return m.group(1) if m else "enUS"
    except Exception:
        return "enUS"


# ------------------------------------------------------------ text
COLOUR = re.compile(r"\|c[0-9a-fA-F]{8}|\|r", re.I)


MARKUP = re.compile(r'\[/?"[^"\]]*"[^\]]*\]')     # Reforged facial animation: ["Happy" type=quad ...]


# The quest messages' headers and marks of a localized game, as the English ones the
# parsing below knows (Polish: "ZADANIE G\u0141\u00d3WNE" is "MAIN QUEST"). Longest first.
LOCAL_HEADERS = [
    ("ZADANIE G\u0141\u00d3WNE \u2013 AKTUALIZACJA", "MAIN QUEST UPDATE"),
    ("ZADANIE G\u0141\u00d3WNE ZAKO\u0143CZONE SUKCESEM", "MAIN QUEST COMPLETED"),
    ("ZADANIE G\u0141\u00d3WNE ZAKO\u0143CZONE NIEPOWODZENIEM", "MAIN QUEST FAILED"),
    ("ZADANIE G\u0141\u00d3WNE ZAKO\u0143CZONE", "MAIN QUEST COMPLETED"),
    ("ZADANIE G\u0141\u00d3WNE WYKONANE", "MAIN QUEST COMPLETED"),
    ("ZADANIE G\u0141\u00d3WNE", "MAIN QUEST"),
    ("ZADANIE DODATKOWE \u2013 AKTUALIZACJA", "OPTIONAL QUEST UPDATE"),
    ("ZADANIE DODATKOWE ZAKO\u0143CZONE SUKCESEM", "OPTIONAL QUEST COMPLETED"),
    ("ZADANIE DODATKOWE ZAKO\u0143CZONE NIEPOWODZENIEM", "OPTIONAL QUEST FAILED"),
    ("ODKRYTO ZADANIE DODATKOWE", "OPTIONAL QUEST DISCOVERED"),
    ("ZADANIE DODATKOWE", "OPTIONAL QUEST"),
    ("ZADANIE OBOWI\u0104ZKOWE ZAKO\u0143CZONE SUKCESEM", "REQUIRED QUEST COMPLETED"),
    ("ZADANIE WYKONANE", "QUEST COMPLETED"),
    ("MISJA ZAKO\u0143CZONA NIEPOWODZENIEM", "MISSION FAILED"),
    ("ODKRYTO SEKRET", "SECRET FOUND"),
]
LOCAL_MARKS = [(re.compile(r"\((?:zadanie )?wykonane\)", re.I), "(Completed)"),
               (re.compile(r"^(\s*)[\u2013\u2014](?=\s)", re.M), r"\1-")]


def _english_marks(t):
    if "ZADANIE" in t or "MISJA" in t or "ODKRYTO" in t:
        for local, english in LOCAL_HEADERS:
            if local in t:
                t = t.replace(local, english)
    if "\u2013" in t or "\u2014" in t or "wykonane" in t.lower():
        for rx, english in LOCAL_MARKS:
            t = rx.sub(english, t)
    return t


def plain(t):
    t = MARKUP.sub("", t)
    return _english_marks(COLOUR.sub("", t.replace("|n", "\n").replace("|N", "\n")).replace("\r", ""))


def norm(t):
    """For matching what the game draws with what the script says."""
    return " ".join(plain(t).lower().split())


# ------------------------------------------------------------ one map's script
STR = r'"((?:[^"\\]|\\.)*)"'
NUM = r"(-?\d+(?:\.\d*)?)"
COLOR_IDS = ["RED", "BLUE", "CYAN", "PURPLE", "YELLOW", "ORANGE", "GREEN", "PINK", "LIGHT_GRAY",
             "LIGHT_BLUE", "AQUA", "BROWN"]
COLOR_WORDS = [("light blue", 9), ("dark green", 10), ("red", 0), ("blue", 1), ("teal", 2),
               ("purple", 3), ("yellow", 4), ("orange", 5), ("green", 6), ("pink", 7),
               ("gray", 8), ("grey", 8), ("brown", 11)]
# Objectives that are a standing condition, not a place to go: "Arthas must survive",
# "The timer must not reach 0:00", "Survive for 30 minutes". Polish: "Arthas musi przeżyć",
# "Przetrwaj przez 20 minut", "Nie dopuść...", "Zegar nie może dojść do 0:00".
STANDING = re.compile(r"\bmust (?:survive|not)\b|\bsurvive\b|\btimer\b|\bbefore time\b"
                      r"|\bmust be (?:kept|alive)\b|\bno more than\b|\bhide from\b|\bavoid\b|\bdo not\b|\bdelay\b|\bmagic attacks\b"
                      r"|\bprzeżyć\b|\bprzetrwa|^\W*nie\b|\bnie (?:może|mogą|dopuść|pozwól)\b|\bzegar\b"
                      r"|\bukryj się\b|\bunikaj\b|\bopóźnij\b|\bmusi być chroniony", re.I)
FUNC = re.compile(r"^function (\w+) takes [^\n]*\n(.*?)^endfunction", re.M | re.S)


def _wts(text):
    return {int(n): s for n, s in re.findall(
        r"STRING (\d+)\s*(?://[^\n]*\n\s*)?\{\r?\n(.*?)\r?\n\}", text, re.S)}


# bj_ALLIANCE_ states: (passive: won't attack you, shares vision, allied)
ALLIANCE_STATES = {
    "UNALLIED": (False, False, False), "UNALLIED_VISION": (False, True, False),
    "ALLIED": (True, False, True), "ALLIED_VISION": (True, True, True),
    "ALLIED_UNITS": (True, True, True), "ALLIED_ADVUNITS": (True, True, True),
    "NEUTRAL": (True, False, False), "NEUTRAL_VISION": (True, True, False),
}
PLAYER_CONSTS = {"PLAYER_NEUTRAL_AGGRESSIVE": 24, "PLAYER_NEUTRAL_PASSIVE": 27,
                 "bj_PLAYER_NEUTRAL_VICTIM": 25, "bj_PLAYER_NEUTRAL_EXTRA": 26}
PLAYER = r"((?:Converted)?Player\(\s*\w+\s*\))"


def _player(expr):
    """The slot of Player(n) / ConvertedPlayer(n) / Player(PLAYER_NEUTRAL_...), else None."""
    m = re.match(r"(Converted)?Player\(\s*(\w+)\s*\)", expr)
    if not m:
        return None
    v = m.group(2)
    n = int(v) if v.isdigit() else PLAYER_CONSTS.get(v)
    if n is None:
        return None
    return n - 1 if m.group(1) else n


def _alliance(line):
    """["ally", a, b, passive, vision, allied] (None: unchanged) for an alliance call."""
    m = re.search(r"SetPlayerAllianceStateBJ\(\s*" + PLAYER + r"\s*,\s*" + PLAYER + r"\s*,\s*bj_ALLIANCE_(\w+)", line)
    if m:
        st = ALLIANCE_STATES.get(m.group(3))
        a, b = _player(m.group(1)), _player(m.group(2))
        if st and a is not None and b is not None:
            return ["ally", a, b, *st]
        return None
    m = re.search(r"SetPlayerAllianceState(Ally|Vision)BJ\(\s*" + PLAYER + r"\s*,\s*" + PLAYER + r"\s*,\s*(true|false)", line)
    if m:
        a, b, on = _player(m.group(2)), _player(m.group(3)), m.group(4) == "true"
        if a is None or b is None:
            return None
        return ["ally", a, b, on, None, on] if m.group(1) == "Ally" else ["ally", a, b, None, on, None]
    m = re.search(r"SetPlayerAlliance(?:BJ)?\(\s*" + PLAYER + r"\s*,\s*(ALLIANCE_PASSIVE|ALLIANCE_SHARED_VISION)\s*,\s*(true|false)\s*,\s*" + PLAYER, line)
    if not m:
        m2 = re.search(r"SetPlayerAlliance\(\s*" + PLAYER + r"\s*,\s*" + PLAYER + r"\s*,\s*(ALLIANCE_PASSIVE|ALLIANCE_SHARED_VISION)\s*,\s*(true|false)", line)
        if not m2:
            return None
        a, b, what, on = _player(m2.group(1)), _player(m2.group(2)), m2.group(3), m2.group(4) == "true"
    else:
        a, what, on, b = _player(m.group(1)), m.group(2), m.group(3) == "true", _player(m.group(4))
    if a is None or b is None:
        return None
    return ["ally", a, b, on, None, None] if what == "ALLIANCE_PASSIVE" else ["ally", a, b, None, on, None]


def _player_vars(script):
    """The map's player variables (udg_P_Dwarves) as the player each one holds: many maps
    set their alliances and conditions through them. Only those set to one player."""
    names = set(re.findall(r"^\s*player\s+(udg_\w+)\b", script, re.M))
    held = {}
    for v, expr in re.findall(r"set\s+(udg_\w+)\s*=\s*((?:Converted)?Player\(\s*\w+\s*\))", script):
        if v in names:
            held.setdefault(v, set()).add(re.sub(r"\s+", "", expr))
    return {v: e.pop() for v, e in held.items() if len(e) == 1}


# A line of a script that may be a step for the quests (most are not: a quick look first).
STEPS = re.compile(r"Quest|^set |PingMinimap|Alliance|Fog|Transmission|PlayDialogue|TriggerExecute|QueuedTrigger|"
                   r"call Trig_|^return\b|TriggerSleepAction|PolledWait")


def parse_map(script, wts_text, w3i):
    """One map's catalog entry (a dict, kept as JSON)."""
    wts = _wts(wts_text)
    pvars = _player_vars(script)
    if pvars:
        # Each player variable read as the player it holds (not where it is set).
        script = re.sub(r"\b(udg_\w+)\b(?!\s*(?:\[|=[^=]))",
                        lambda m: pvars.get(m.group(1), m.group(1)), script)

    def s(x):
        x = x.replace('\\"', '"').replace("\\\\", "\\")
        m = re.fullmatch(r"TRIGSTR_(\d+)", x)
        return wts.get(int(m.group(1)), "") if m else x

    name = ""
    m = re.search(rb"TRIGSTR_(\d+)", w3i[:80] if w3i else b"")
    if m:
        name = wts.get(int(m.group(1)), "")
    info = {"name": plain(name).strip(), "quests": {}, "funcs": {}, "triggers": {},
            "messages": [], "dialogue": {}, "dialogue_fn": {}, "rects": {}, "units": {},
            "placed": [], "users": [], "starts": [], "uvars": {}, "fnplaces": {}, "qplaces": {},
            "iplaces": {}, "dplaces": {}, "callers": {}, "marked": [], "colors": {}, "dests": []}
    # Destructables the script uses (a gate it checks, a cage it opens): [tid, x, y].
    uses = Counter(re.findall(r"\bgg_dest_\w+", script))
    for v, tid, x, y in re.findall(r"set (gg_dest_\w+)\s*=\s*\w*CreateDestructable\w*\(\s*'(\w{4})'\s*,\s*"
                                   + NUM + r"\s*,\s*" + NUM, script):
        if uses[v] > 2:
            info["dests"].append([tid, round(float(x)), round(float(y))])
    # Player colours, for "Destroy the green Undead base": colour -> players given it.
    for n, c in re.findall(r"SetPlayerColor\(\s*Player\((\d+)\)\s*,\s*ConvertPlayerColor\((\d+)\)", script):
        info["colors"].setdefault(c, []).append(int(n))
    for n, c in re.findall(r"SetPlayerColorBJ\(\s*Player\((\d+)\)\s*,\s*PLAYER_COLOR_(\w+)", script):
        if c in COLOR_IDS:
            info["colors"].setdefault(str(COLOR_IDS.index(c)), []).append(int(n))
    # The players' start positions (DefineStartLocation in the map's config): its bases.
    for n, x, y in re.findall(r"DefineStartLocation\(\s*(\d+)\s*,\s*" + NUM + r"\s*,\s*" + NUM, script):
        info["starts"].append([int(n), round(float(x)), round(float(y))])

    for r, a, b, c, d in re.findall(r"set (gg_rct_\w+)\s*=\s*Rect\(\s*" + NUM + r"\s*,\s*" + NUM
                                    + r"\s*,\s*" + NUM + r"\s*,\s*" + NUM, script):
        info["rects"][r] = [(float(a) + float(c)) / 2, (float(b) + float(d)) / 2]
    for fn, body in FUNC.findall(script):
        owner = re.search(r"player p\s*=\s*Player\((\w+)\)", body)
        owner = _player(f"Player({owner.group(1)})") if owner else None
        for u, who, tid, x, y in re.findall(
                r"set (gg_unit_\w+)\s*=\s*(?:Blz)?CreateUnit\w*\(\s*([^,]+?)\s*,\s*'(\w{4})'\s*,\s*"
                + NUM + r"\s*,\s*" + NUM, body):
            n = owner if who == "p" else _player(who)
            info["units"][u] = [tid, float(x), float(y)] + ([n] if n is not None else [])
    # Global unit variables set to a preplaced unit (set udg_Grom = gg_unit_Ogrh_0030): the
    # triggers name the unit through them.
    for v, u in re.findall(r"set (udg_\w+)\s*=\s*(gg_unit_\w+)", script):
        if u in info["units"]:
            info["uvars"].setdefault(v, u)
    for fn, body in FUNC.findall(script):
        if "Neutral" in fn and fn.startswith("Create"):
            for tid, x, y in re.findall(r"CreateUnit\w*\(\s*\w+\s*,\s*'(\w{4})'\s*,\s*" + NUM + r"\s*,\s*" + NUM, body):
                info["placed"].append([tid, round(float(x)), round(float(y))])
    info["users"] = sorted({int(n) for n in re.findall(
        r"SetPlayerController\(\s*Player\((\d+)\)\s*,\s*MAP_CONTROL_USER\s*\)", script)})
    for trig, fn in re.findall(r"TriggerAddAction\(\s*(gg_trg_\w+)\s*,\s*function\s+(\w+)\s*\)", script):
        info["triggers"][trig] = fn
    sounds = {}
    for snd, t in re.findall(r"SetDialogueSpeakerNameKey\(\s*(\w+)\s*,\s*" + STR, script):
        sounds.setdefault(snd, ["", ""])[0] = plain(s(t)).strip()
    for snd, t in re.findall(r"SetDialogueTextKey\(\s*(\w+)\s*,\s*" + STR, script):
        sounds.setdefault(snd, ["", ""])[1] = plain(s(t)).strip()
    for who, text in sounds.values():
        if text:
            info["dialogue"][norm(text)] = [who, text]
    for args in re.findall(r"TransmissionFrom\w*WithNameBJ\(([^\n]*)", script):
        strs = [plain(s(x)).strip() for x in re.findall(STR, args)]
        if len(strs) >= 2 and strs[1]:
            info["dialogue"][norm(strs[1])] = [strs[0], strs[1]]

    quests = info["quests"]
    sc = Script(script)
    made = []                          # every step so far (a quest's key changes when it is kept)
    qn = 0
    for fn in sc.bodies:
        cur_q = cur_i = None
        points = {}

        def step(line):
            """The step a line of the script is for the quests, or None."""
            nonlocal qn, cur_q, cur_i
            if not STEPS.search(line):
                return None
            if "Quest" not in line and not line.startswith("set "):
                return other(line)
            m = re.search(r"CreateQuestBJ\(\s*(\w+)\s*,\s*" + STR + r"\s*,\s*" + STR, line)
            if m:
                qn += 1
                cur_q = f"{fn}#{qn}"
                quests[cur_q] = {"title": plain(s(m.group(2))).strip(),
                                 "desc": plain(s(m.group(3))).strip(),
                                 "required": "_REQ_" in m.group(1), "items": {}, "order": qn}
                if m.group(1).endswith("_DISCOVERED") and not m.group(1).endswith("UNDISCOVERED"):
                    return ["disc", cur_q]
                return None
            m = re.match(r"set (\w+)\s*=\s*GetLastCreatedQuestBJ\(\)", line)
            if m and cur_q and cur_q in quests:
                quests[m.group(1)] = quests.pop(cur_q)
                for op in made:
                    if op[1:2] == [cur_q]:
                        op[1] = m.group(1)
                cur_q = m.group(1)
                return None
            m = re.search(r"CreateQuestItemBJ\(\s*([\w()]+)\s*,\s*" + STR, line)
            if m:
                q = m.group(1)
                if q.startswith("GetLastCreatedQuest"):     # made here, else by a function before
                    q = cur_q or next(reversed(quests), None)
                cur_i = f"{fn}#i{len(made)}#{q}"
                return ["item", q, cur_i, plain(s(m.group(2))).strip()]
            m = re.match(r"set (\w+)\s*=\s*GetLastCreatedQuestItemBJ\(\)", line)
            if m and cur_i:
                for op in made:
                    if op[0] == "item" and op[2] == cur_i:
                        op[2] = m.group(1)
                cur_i = m.group(1)
                return None
            m = re.search(r"Quest(Set|ItemSet)(Discovered|Completed|Failed)BJ\(\s*(\w+)\s*,\s*(true|false)", line)
            if m:
                kind = {"Discovered": "disc", "Completed": "done", "Failed": "fail"}[m.group(2)]
                if m.group(1) == "ItemSet":
                    kind = "idone" if m.group(4) == "true" else "iundone"
                elif m.group(4) == "false":
                    kind = "un" + kind
                return [kind, m.group(3)]
            m = re.search(r"QuestItemSetDescriptionBJ\(\s*(\w+)\s*,\s*" + STR, line)
            if m:
                return ["itext", m.group(1), plain(s(m.group(2))).strip()]
            m = re.search(r"QuestSetDescriptionBJ\(\s*(\w+)\s*,\s*" + STR, line)
            if m:
                return ["qtext", m.group(1), plain(s(m.group(2))).strip()]
            m = re.search(r"QuestSetEnabledBJ\(\s*(true|false)\s*,\s*(\w+)", line)
            if m:
                return ["show" if m.group(1) == "true" else "hide", m.group(2)]
            m = re.search(r"QuestMessageBJ\(\s*[^,]+,\s*(\w+)\s*,\s*" + STR, line)
            if m:
                return ["msg", m.group(1), s(m.group(2))]
            m = re.match(r"set (\w+)\s*=\s*(.*)$", line)
            if m:
                p = _point(m.group(2), info, points)
                if p:
                    points[m.group(1)] = p
                elif m.group(1).startswith("udg_"):
                    return ["set", m.group(1), sc.num(parse_expr(m.group(2)))]
                return None
            return other(line)

        def other(line):
            """The steps that name no quest."""
            m = re.search(r"PingMinimap\w*\(\s*[^,]+,\s*(.*)$", line)
            if m:
                arg = m.group(1)
                xy = re.match(NUM + r"\s*,\s*" + NUM, arg)
                p = [float(xy.group(1)), float(xy.group(2))] if xy else _point(arg, info, points)
                return ["ping", p[0], p[1], _unit_ref(arg, info) or ""] if p else None
            a = _alliance(line) if "Alliance" in line else None
            if a:
                return a
            if "FogMaskEnable" in line or "FogEnable" in line:
                m = re.search(r"(FogMaskEnable|FogEnable)(On|Off)\(|(FogMaskEnable|FogEnable)\(\s*(true|false)", line)
                if m:
                    which = m.group(1) or m.group(3)
                    on = m.group(2) == "On" if m.group(2) else m.group(4) == "true"
                    return ["fog", "mask" if which == "FogMaskEnable" else "fog", on]
                return None
            for snd in re.findall(r"gg_snd_\w+", line) if ("Transmission" in line or "PlayDialogue" in line) else ():
                said = sounds.get(snd)
                if said and said[1]:
                    info["dialogue_fn"][norm(said[1])] = fn
            m = re.search(r"(?:Conditional)?TriggerExecute\w*\(\s*(gg_trg_\w+)\s*\)|"
                          r"QueuedTriggerAddBJ\(\s*(gg_trg_\w+)", line)
            if m:
                return ["exec", m.group(1) or m.group(2)]
            m = re.match(r"call (Trig_\w+)\(\s*\)", line)
            if m:
                return ["call", m.group(1)]
            if re.match(r"return\b", line):
                return ["ret"]
            if re.search(r"call (?:TriggerSleepAction|PolledWait)\(", line):
                return ["wait"]
            return None

        def nodes(stmts):
            out = []
            for st in stmts:
                if st[0] == "line":
                    op = step(st[1])
                    if op:
                        made.append(op)
                        out.append(op)
                    continue
                arms = [(sc.cond(parse_expr(c)), nodes(body)) for c, body in st[1]]
                els = nodes(st[2])
                for c, body in reversed(arms):
                    els = [["if", c, body, els]]
                out += els
            # Two objectives made one after the other under one name: the name is the last one's.
            last = {}
            for op in out:
                if op[0] == "item":
                    if op[2] in last:
                        last[op[2]][2] += f"#first{len(made)}"
                    last[op[2]] = op
            return out
        if re.search(r"Func\d+C$", fn):
            continue                   # a condition's function
        tree = nodes(sc.tree(fn))
        if tree:
            info["funcs"][fn] = tree
    _prune(info["funcs"])
    for fn, tree in info["funcs"].items():
        for path, op in find_paths(tree, lambda n: n[0] == "msg"):
            info["messages"].append([norm(op[2]), fn, path])
            # Some show what is done only by its colour, grey (gone in what the game draws).
            grey = [norm(m).lstrip("- ") for m in re.findall(r"\|cff(?:666666|808080)\s*(-[^|\r\n]*)", op[2], re.I)]
            if grey:
                info.setdefault("grey", {})[norm(op[2])] = grey
    _places(sc, info)
    return info


def _prune(funcs):
    """Only what matters for the quests: no variables no condition weighs, no empty branches."""
    used = set()
    while True:
        n = len(used)

        def look(tree):
            some = False
            for x in tree:
                if x[0] == "if":
                    a, b = look(x[2]), look(x[3])
                    if a or b:
                        cond_vars(x[1], used)
                        some = True
                elif x[0] == "set":
                    if x[1] in used:
                        cond_vars(x[2], used)
                        some = True
                elif x[0] != "wait":
                    some = True
            return some
        for tree in funcs.values():
            look(tree)
        if len(used) == n:
            break

    def cut(tree):
        out = []
        for x in tree:
            if x[0] == "if":
                a, b = cut(x[2]), cut(x[3])
                if any(y[0] != "wait" for y in a + b):
                    out.append(["if", x[1], a, b])
            elif x[0] == "set" and x[1] not in used:
                continue
            elif x[0] == "wait" and out and out[-1] == x:
                continue
            else:
                out.append(x)
        return out
    for fn in list(funcs):
        tree = cut(funcs[fn])
        if any(x[0] not in ("ret", "wait") for x in flat(tree)):
            funcs[fn] = tree
        else:
            del funcs[fn]


def _unit_ref(expr, info):
    """The preplaced unit an expression names (gg_unit_..., or a udg_ variable set to one)."""
    for tok in re.findall(r"\b(gg_unit_\w+|udg_\w+)\b", expr):
        u = info["uvars"].get(tok, tok)
        if u in info["units"]:
            return u
    return None


def _places(sc, info):
    """Where each quest and objective is: see questscript.Places. Kept in the map's entry:
    iplaces {objective: places}, dplaces {quest: places}, and callers {function: [the one
    function that runs it, where in it]}."""
    user = info["users"][0] if len(info["users"]) == 1 else None
    pl = Places(sc, info, user)
    funcs = info["funcs"]
    text_of, quest_of, sites = {}, {}, {}
    for fn, tree in funcs.items():
        for op in flat(tree):
            if op[0] == "item":
                text_of[op[2]], quest_of[op[2]] = op[3], op[1]
    for k, q in info["quests"].items():
        text_of[k] = q["title"]
    for fn in sc.bodies:
        if ASIDE.search(fn):
            continue
        for line, guards in sc.lines(fn):
            m = re.search(r"Quest(?:Item)?SetCompletedBJ\(\s*(\w+)\s*,\s*true", line)
            if m:
                sites.setdefault(m.group(1), []).append((fn, guards))
    # An objective the script never marks done by itself: done with its quest.
    for k, q in quest_of.items():
        if k not in sites and q in sites:
            sites[k] = sites[q]
    count = {}

    def place(k, at):
        icons, refs = [], []
        for fn, guards in at:
            i, r = pl.chain(fn, guards)
            icons += i
            refs += r
        got = uniq(pl.choose(text_of[k], icons, refs))
        if got:
            info["iplaces" if k in quest_of else "dplaces"][k] = got[:24]
            if got == uniq(icons):
                info["marked"].append(k)
    for k, at in sites.items():
        for fn, _ in at:
            if k in quest_of:
                count.setdefault(fn, set()).add(k)
    for k, at in sites.items():
        if k not in text_of or STANDING.search(text_of[k]):
            continue
        # The trigger that completes it alone tells more than one that completes everything.
        least = min(len(count.get(fn, ())) for fn, _ in at)
        place(k, [a for a in at if len(count.get(a[0], ())) == least])
    # The markers the game puts up as it tells the quest, for objectives not placed above.
    for fn, tree in funcs.items():
        told = {op[1] for op in flat(tree) if op[0] == "disc"}
        if not told:
            continue
        near = [fn] + [c for c, _ in pl.callers.get(fn, ())]
        near += [f for f, cs in pl.callers.items() if any(c == fn for c, _ in cs)]
        icons = uniq([r for f in near for v in pl.icon_on.get(f, ()) for r in pl.icon(v)])
        if not icons:
            continue
        for q in told:
            if q not in info["dplaces"] and q in info["quests"]:
                info["dplaces"][q] = icons[:24]
            for k, of in quest_of.items():
                if of == q and k not in info["iplaces"] and not STANDING.search(text_of[k]) \
                        and not BUILD.match(text_of[k]):
                    info["iplaces"][k] = icons[:24]
                    info["marked"].append(k)
    for k, at in sites.items():                # else with everything else
        if k in text_of and not STANDING.search(text_of[k]) \
                and k not in info["iplaces"] and k not in info["dplaces"]:
            place(k, at)
    # The ones picked by hand.
    nth = {}
    for k, q in quest_of.items():
        nth.setdefault(q, []).append(k)
    for name, text, *also in FIXES:
        q, _, n = name.partition("#")
        k = nth[q][int(n) - 1] if n and len(nth.get(q, ())) >= int(n) else None if n else name
        if k not in text_of or not all(
                t in info["rects"] or t in info["units"] for t in re.findall(r"\bgg_(?:rct|unit)_\w+", " ".join([text] + also))):
            continue
        refs = [[0, 0, t] for t in text.split() if ":" in t]
        refs += pl.refs(" ".join(t for t in text.split() if ":" not in t))
        if refs:
            info["iplaces" if k in quest_of else "dplaces"][k] = refs
            info["marked"].append(k)
    # The places pinged with the quest's news.
    for fn, tree in funcs.items():
        pings = [[round(op[1]), round(op[2]), op[3]] for op in flat(tree) if op[0] == "ping"]
        if pings:
            info["fnplaces"][fn] = uniq(pings)
    # Functions only one other runs: what that one did for the quests holds too.
    for fn in funcs:
        cs = pl.callers.get(fn, ())
        if len(cs) == 1 and not pl.events.get(pl.trig_of.get(fn)) and cs[0][0] in funcs:
            trig = pl.trig_of.get(fn)
            path = next((p for p, _ in find_paths(
                funcs[cs[0][0]], lambda n: n == ["exec", trig] or n == ["call", fn])), None)
            if path is not None:
                info["callers"][fn] = [cs[0][0], path]


def link_versions(maps):
    """Most missions are in the game twice (the old look and the new one), by the same script
    names. Only the new one puts the objectives' markers on the minimap: the other takes its
    places from there, by the names of the areas and units."""
    by_name = {}
    for k, info in maps.items():
        by_name.setdefault(info["name"], []).append(info)
    for pair in by_name.values():
        for a in pair:
            for b in pair:
                if a is b:
                    continue
                names = {(round(x), round(y)): r for r, (x, y) in b["rects"].items()}
                for what in ("iplaces", "dplaces"):
                    for k, places in b[what].items():
                        if k in a["marked"] or (k in a[what] and k not in b["marked"]):
                            continue
                        got = []
                        for x, y, ref in places:
                            if ref.startswith("gg_unit_"):
                                u = a["units"].get(ref)
                                if u:
                                    got.append([round(u[1]), round(u[2]), ref])
                            elif ref:
                                got.append([x, y, ref])
                            elif names.get((x, y)) in a["rects"]:
                                got.append([round(v) for v in a["rects"][names[x, y]]] + [""])
                        if got:
                            a[what][k] = got
    for info in maps.values():
        info.pop("marked", None)
    return maps


def _point(expr, info, points):
    """[x, y] of a point expression, when the script fixes it."""
    expr = expr.strip()
    m = re.match(r"GetRectCenter\(\s*(gg_rct_\w+)\s*\)", expr)
    if m:
        return info["rects"].get(m.group(1))
    m = re.match(r"GetUnitLoc\(\s*(gg_unit_\w+|udg_\w+)\s*\)", expr)
    if m:
        u = info["uvars"].get(m.group(1), m.group(1))
        if u in info["units"]:
            return info["units"][u][1:]
    m = re.match(r"Location\(\s*" + NUM + r"\s*,\s*" + NUM, expr)
    if m:
        return [float(m.group(1)), float(m.group(2))]
    m = re.match(r"(\w+)\b", expr)
    if m and m.group(1) in points:
        return points[m.group(1)]
    return None


# ------------------------------------------------------------ the catalog
def build_catalog(game):
    """{map key: map info} of every map with quests in the install (about a minute). Its
    texts in the game's language (the map's _Locales string table), else English."""
    c = Casc(game)
    lang = text_language(game)
    local = f"_Locales\\{lang}.w3mod\\war3map.wts" if not lang.startswith("en") else None
    maps = {}
    n = 0
    for archive, offset, length in c.entries():
        n += 1
        if n % 500 == 0:
            time.sleep(0.01)          # leave the disk and the other threads room
        try:
            if c.head(archive, offset, length)[:4] != b"MPQ\x1a":
                continue
            a = mpq.MPQ(c.read(archive, offset, length))
            script = a.read("war3map.j")
            if not script or b"CreateQuest" not in script:
                continue
            wts = (a.read(local) if local else None) or a.read("war3map.wts") or b""
            info = parse_map(script.decode("utf-8", "replace"), wts.decode("utf-8", "replace"),
                             a.read("war3map.w3i"))
            maps[f"{archive}:{offset}"] = info
        except Exception:
            continue
    return link_versions(maps)


DEST_CACHE = "dest-names.json"


def _dest_name(key):
    """A readable name from the game's string key: WESTRING_DEST_GATE_HORIZONTAL -> Gate."""
    k = re.sub(r"^WESTRING_(?:DEST|DOOD)_", "", key)
    words = [w for w in k.split("_") if w and not w.isdigit()
             and w not in ("HORIZONTAL", "VERTICAL", "DIAGONAL", "SUMMER", "FALL", "WINTER")]
    return " ".join(w.capitalize() for w in words)


def load_dest_names(pid):
    """{type id: name} of the game's destructables (gates, rocks, walls, bridges), from its
    destructable skin data in the install; cached."""
    game = game_dir(pid)
    if not game:
        return {}
    c = Casc(game)
    stamp = c.stamp()
    path = paths.data(DEST_CACHE)
    try:
        with open(path, encoding="utf-8") as f:
            cached = json.load(f)
        if cached.get("stamp") == stamp and cached.get("names"):
            return cached["names"]
    except (OSError, ValueError):
        pass
    names = {}
    for archive, offset, length in c.entries():
        try:
            h = c.head(archive, offset, length)
            if h[:4] != b"\xef\xbb\xbf[":
                continue
            d = c.read(archive, offset, length).decode("utf-8", "replace")
        except Exception:
            continue
        if "skinType=destructable" not in d[:400]:
            continue
        for tid, body in re.findall(r"^\[(\w{4})\]\s*$(.*?)(?=^\[|\Z)", d, re.M | re.S):
            m = re.search(r"^Name=(\S+)", body, re.M)
            if m:
                names[tid] = _dest_name(m.group(1))
        break
    try:
        with open(path, "w", encoding="utf-8") as f:
            json.dump({"stamp": stamp, "names": names}, f)
    except OSError:
        pass
    log(f"CAMPAIGN {len(names)} destructable names")
    return names


TIMES_CACHE = "build-times.json"


def _slk(text):
    """An SLK table: [{column: value}] by its first row's names."""
    cells, y = {}, 0
    for line in text.splitlines():
        if not line.startswith("C;"):
            continue
        x, k = None, None
        for part in line.split(";")[1:]:
            if part[:1] == "X":
                x = int(part[1:])
            elif part[:1] == "Y":
                y = int(part[1:])
            elif part[:1] == "K":
                k = part[1:].strip('"')
        if x is not None and k is not None:
            cells.setdefault(y, {})[x] = k
    head = cells.pop(1, {})
    return [{head.get(x, x): v for x, v in row.items()} for _, row in sorted(cells.items())]


def load_build_times(pid):
    """What each button takes: {"tips": {button title, lower case: [type id, level]},
    "unit": {type id: seconds}, "upg": {type id: [seconds, more each level]}}, from the
    game's data (unit balance, upgrade data, the button strings); cached."""
    game = game_dir(pid)
    if not game:
        return {}
    c = Casc(game)
    stamp = c.stamp()
    path = paths.data(TIMES_CACHE)
    try:
        with open(path, encoding="utf-8") as f:
            cached = json.load(f)
        if cached.get("stamp") == stamp and cached.get("tips"):
            return cached
    except (OSError, ValueError):
        pass
    tips, unit, upg = {}, {}, {}
    best_u = best_g = 0
    for archive, offset, length in c.entries():
        try:
            h = c.head(archive, offset, length)
        except Exception:
            continue
        if h[:4] == b"ID;P":
            try:
                d = c.read(archive, offset, length).decode("latin1")
            except Exception:
                continue
            top = d[:3000]
            if '"bldtm"' in top and len(d) > best_u:
                best_u = len(d)
                unit = {}
                for r in _slk(d):
                    try:
                        unit[r["unitBalanceID"]] = float(r.get("bldtm", 0))
                    except (KeyError, ValueError):
                        pass
            elif '"timebase"' in top and len(d) > best_g:
                best_g = len(d)
                upg = {}
                for r in _slk(d):
                    try:
                        upg[r["upgradeid"]] = [float(r.get("timebase", 0)), float(r.get("timemod", 0) or 0)]
                    except (KeyError, ValueError):
                        pass
        elif h[:1] == b"[" or h[:3] == b"\xef\xbb\xbf":
            try:
                d = c.read(archive, offset, length).decode("utf-8", "replace")
            except Exception:
                continue
            if "Tip=" not in d:
                continue
            for tid, body in re.findall(r"^\[(\w{4})\]\s*$(.*?)(?=^\[|\Z)", d, re.M | re.S):
                m = re.search(r"^Tip=(.+)$", body, re.M)
                if m:
                    for lvl, tip in enumerate(re.split(r",(?=\S)", m.group(1).strip().strip('"')), 1):
                        tip = re.sub(r"\|c[0-9a-fA-F]{8}|\|r|\(\|c[0-9a-fA-F]{8}.\|r\)", "",
                                     tip.strip().strip('"')).strip().lower()
                        if tip:
                            tips.setdefault(tip, [tid, lvl])
    out = {"stamp": stamp, "tips": tips, "unit": unit, "upg": upg}
    try:
        with open(path, "w", encoding="utf-8") as f:
            json.dump(out, f)
    except OSError:
        pass
    log(f"CAMPAIGN build times: {len(tips)} buttons, {len(unit)} units, {len(upg)} upgrades")
    return out


def build_time(times, title):
    """Seconds the button's work takes (Train Footman: 20), or 0 when not known."""
    t = re.sub(r"\s*-?\s*\[Level \d+\]\.?", "", title).strip().lower()
    hit = (times or {}).get("tips", {}).get(t)
    if not hit:
        return 0
    tid, lvl = hit
    if tid in times.get("unit", {}):
        return times["unit"][tid]
    if tid in times.get("upg", {}):
        base, more = times["upg"][tid]
        return base + more * (lvl - 1)
    return 0


def load_catalog(pid):
    """The catalog from the cache, or built now (and cached)."""
    game = game_dir(pid)
    if not game:
        log("CAMPAIGN game folder not found")
        return {}
    stamp = Casc(game).stamp()
    path = paths.data(CACHE)
    try:
        with open(path, encoding="utf-8") as f:
            cached = json.load(f)
        if cached.get("version") == CACHE_VERSION and cached.get("stamp") == stamp \
                and cached.get("lang", "enUS") == text_language(game):
            return cached["maps"]
    except (OSError, ValueError):
        pass
    t0 = time.time()
    maps = build_catalog(game)
    log(f"CAMPAIGN catalog: {len(maps)} maps with quests, {time.time() - t0:.0f} s")
    try:
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w", encoding="utf-8") as f:
            json.dump({"version": CACHE_VERSION, "stamp": stamp, "lang": text_language(game),
                       "maps": maps}, f)
    except OSError as e:
        log(f"CAMPAIGN cache not written: {e!r}")
    return maps


# ------------------------------------------------------------ in a match
HEADERS = ("main quest", "optional quest", "mission failed", "secret found")


class Quest:
    __slots__ = ("key", "title", "desc", "required", "items", "known", "done", "failed",
                 "hidden", "x", "y", "order", "news", "places", "assumed")

    def __init__(self, key, title, desc="", required=True, order=0):
        self.key, self.title, self.desc, self.required = key, title, desc, required
        self.items = {}               # item key -> [text, done]
        self.known = self.done = self.failed = self.hidden = False
        self.x = self.y = None        # where the game last pinged for it
        self.order, self.news = order, 0.0
        self.places = []              # [x, y, ref] the trigger that last changed it points at
        self.assumed = False          # taken from the map file, not told by the game (assume_main)


class Campaign:
    """The current map's quests as the game has told them."""

    def __init__(self, pid):
        self.pid = pid
        self.catalog = None
        self._loading = False
        self.map = None               # the catalog entry of the map being played
        self.map_key = None
        self.placed_share = 0.0       # how many of its placed things stood where placed
        self.quests = {}              # key -> Quest
        self.pending = []             # quest messages seen before the map was known
        self._touched, self._pings = [], []
        self._shown = set()           # the script's messages shown so far
        self._speakers = None         # (map, its functions that show quest messages)
        self._env = None              # the script's variables, while the map's start is followed
        self.stored = {}              # the campaign's own saved progress (bonus campaign)
        self.alliance = {}            # (a, b) -> [passive, vision, allied]: how a treats b
        self.mask_off = False         # the map turned off the black mask
        self._dialogue_run = set()
        self.dest_names = {}          # destructable type id -> name (Gate, Rock Chunks)
        self.build_times = {}         # what each button takes (load_build_times)
        self.book = None              # every command card button, from the game's data (buttons.Book)
        self.maps = None              # every map's edges and border (mapindex.py), for the minimap
        self.loaded = threading.Event()   # the catalog is there (or failed)
        self.lock = threading.RLock()

    # ---------------------------------------------------------------- setup
    def start_loading(self):
        if self.catalog is not None or self._loading:
            return
        self._loading = True

        def work():
            try:
                k32 = ctypes.windll.kernel32
                k32.SetThreadPriority(k32.GetCurrentThread(), -2)
            except Exception:
                pass
            try:
                # The command card buttons first: the Enter menus name them from it (a
                # second or two the first time, then from the cache).
                import buttons
                game = game_dir(self.pid)
                obj = buttons.load(game, Casc) if game else {}
                if len(obj) > 200:
                    self.book = buttons.Book(obj)
                else:
                    # A patch that moved or changed the data files: the menus read the
                    # game's tooltips from memory instead, as before.
                    log(f"BUTTONS only {len(obj)} things found in the game's data: menus read from memory")
            except Exception as e:
                log(f"BUTTONS failed, menus read from memory: {e!r}")
            try:
                # Every map's border, for minimap clicks on any map (cached; a minute the
                # first time).
                import mapindex
                self.maps = mapindex.load(game_dir(self.pid), Casc)
            except Exception as e:
                log(f"MAPS failed, the minimap is fitted by clicking: {e!r}")
                self.maps = []
            try:
                cat = load_catalog(self.pid)
            except Exception as e:
                log(f"CAMPAIGN catalog failed: {e!r}")
                cat = {}
            try:
                self.dest_names = load_dest_names(self.pid)
            except Exception as e:
                log(f"CAMPAIGN destructable names failed: {e!r}")
            try:
                self.build_times = load_build_times(self.pid)
            except Exception as e:
                log(f"CAMPAIGN build times failed: {e!r}")
            self.catalog = cat
            self._loading = False
            self.loaded.set()
        threading.Thread(target=work, name="campaign", daemon=True).start()

    def reset(self):
        with self.lock:
            self.map = self.map_key = None
            self.quests = {}
            self.pending = []
            self.alliance = {}
            self.mask_off = False
            self._dialogue_run = set()

    @property
    def active(self):
        """In a campaign mission (or a map with quests): the Objectives category is shown."""
        return self.map is not None or bool(self.quests)

    def identify(self, things, neutral=(24, 25, 26, 27), prefer=None):
        """Tells the map by its preplaced neutral buildings and units. True when known."""
        if self.map is not None:
            return True
        if not self.catalog:
            return False
        here = {}
        for t in things:
            if t.owner in neutral:
                here.setdefault(t.tid.decode("latin1", "replace"), []).append((t.x, t.y))
        if sum(len(v) for v in here.values()) < 2:
            return False
        scores = {}
        for key, info in self.catalog.items():
            placed = info.get("placed") or []
            if len(placed) < 2:
                continue
            score = 0
            for tid, x, y in placed:
                spots = here.get(tid)
                if spots and any(abs(x - hx) < 48 and abs(y - hy) < 48 for hx, hy in spots):
                    score += 1
            if score:
                scores[key] = score
        if not scores:
            return False
        if prefer in scores:
            best = prefer                 # the map saved for this game, if it still fits
        else:
            best = max(scores, key=scores.get)
        name = self.catalog[best]["name"]
        other = max((v for k, v in scores.items() if self.catalog[k]["name"] != name), default=0)
        n = len(self.catalog[best]["placed"])
        # Critters wander and die over a long game; buildings stay. A clear lead is enough.
        need = 3 if prefer == best else max(3, int(0.25 * n))
        best_score = scores[best]
        if best_score < need or best_score < 1.5 * other:
            return False
        with self.lock:
            self.map_key, self.map = best, self.catalog[best]
            self.placed_share = best_score / max(1, n)
            log(f"CAMPAIGN map {self.map['name'] or best}: {best_score} of "
                f"{len(self.map['placed'])} placed things match")
            # Quests made at map start (some begin discovered), then the messages seen
            # before the map was known, now matched to their triggers.
            self._start_map()
            self.quests = {k: q for k, q in self.quests.items() if not k.startswith("msg:")}
            pending, self.pending = self.pending, []
            for q in pending:
                self.on_message(q)
        return True

    def user_slot(self):
        """The player's slot when the map has one user slot."""
        if self.map and len(self.map.get("users") or []) == 1:
            return self.map["users"][0]
        return None

    # ---------------------------------------------------------------- what the game says
    def dialogue(self, text):
        """(speaker, line) when the text is one of the map's dialogue lines."""
        if not self.map:
            return None
        n = norm(text)
        d = self.map["dialogue"].get(n)
        if d:
            fn = self.map.get("dialogue_fn", {}).get(n)
            if fn and fn not in self._dialogue_run:
                # The trigger that plays this line has run: its alliance and fog changes
                # (allies turning on you, a new ally) hold now.
                self._dialogue_run.add(fn)
                with self.lock:
                    self._env = None
                    self._run(fn, only=("ally", "fog"))
        return tuple(d) if d else None

    def is_quest_message(self, text):
        return norm(text).startswith(HEADERS)

    def _other_version(self, n):
        """Another version of this map (the game has two of most campaign maps, with some
        texts changed: "Rescue Hellscream" or "Rescue Grommash") whose script shows this
        message: switched to it, keeping what is known. True when switched."""
        name = self.map.get("name")
        for k, info in (self.catalog or {}).items():
            if k == self.map_key or info.get("name") != name:
                continue
            if any(m[0] == n for m in info["messages"]):
                log(f"CAMPAIGN map {name}: the game's texts are those of version {k}")
                self.map_key, self.map = k, info
                for key, q in self.quests.items():
                    qi = info["quests"].get(key)
                    if qi:
                        q.title, q.desc = qi["title"], qi["desc"] or q.desc
                return True
        return False

    def _find_message(self, n, loose=False):
        """The script's message of this text: (function, where in it), or None. When several
        show it, the one whose conditions fit the quests as they are, not shown yet first."""
        hits = [(f, p) for m, f, p in self.map["messages"]
                if m == n or (loose and len(n) > 20 and (m.startswith(n) or n.startswith(m)))]
        if len(hits) < 2:
            return hits[0] if hits else None

        def misfit(h):
            tree, p, bad = self.map["funcs"].get(h[0], []), h[1], 0
            for i in range(0, len(p) - 1, 2):
                v = weigh(tree[p[i]][1], self._state, None)
                bad += v is not None and bool(v) != (p[i + 1] == 2)
                tree = tree[p[i]][p[i + 1]]
            return bad, (h[0], tuple(p)) in self._shown
        return min(hits, key=misfit)

    def recover(self, texts):
        """Quest messages still held by the game's message lines (faded, oldest first), read
        when the mod starts in the middle of a mission: only those of this map."""
        with self.lock:
            if self.map is None:
                return 0
            n_ok = 0
            for text in texts:
                n = norm(text)
                if not n.startswith(HEADERS):
                    continue
                hit = self._find_message(n)
                if hit is None and self._other_version(n):
                    hit = self._find_message(n)
                if hit is not None:
                    self._apply(*hit, text=text)
                    n_ok += 1
            return n_ok

    # ---------------------------------------------------------------- kept over a restart
    def saved(self):
        return {k: {"t": q.title, "d": q.desc, "r": q.required, "o": q.order, "k": q.known,
                    "c": q.done, "f": q.failed, "h": q.hidden, "i": q.items, "p": q.places,
                    "x": q.x, "y": q.y, "a": q.assumed}
                for k, q in self.quests.items()}

    def restore(self, st):
        with self.lock:
            for k, v in st.items():
                q = self.quests.get(k) or Quest(k, v["t"], v["d"], v["r"], v["o"])
                q.known, q.done, q.failed, q.hidden = v["k"], v["c"], v["f"], v["h"]
                q.items = {ik: list(iv) for ik, iv in v["i"].items()}
                q.places, q.x, q.y = v["p"], v["x"], v["y"]
                q.assumed = v.get("a", False)
                self.quests[k] = q

    def from_game(self, quests, items):
        """The quest log as the game holds it (World.quest_log): this map's quests, found by
        their titles, told, done or failed as the game has them, and their objectives done
        or not, found by their texts (a number in them may have changed: "2 of 5"). What
        the game told before the mod could hear it (a saved game loaded) is then known.
        (found, [what changed]): found, how many of the map's quests the game's log holds."""
        def pattern(t):
            return re.sub(r"\d+", "#", norm(t))
        with self.lock:
            if self.map is None:
                return 0, []
            got = {}
            for title, desc, flags, ids in quests:
                k = norm(title)
                if k not in got or ids > got[k][2]:
                    got[k] = (flags, desc, ids)       # the newest, if one is there twice
            found, changed = 0, []
            for key, info in self.map["quests"].items():
                g = got.get(norm(info["title"]))
                if g is None:
                    continue
                found += 1
                flags = g[0]
                # Of the bits 2, 4 and 0x10 one says required, one discovered, one enabled
                # (which is which is not known): a quest is told (and shown) when the ones
                # it should have are all there. The script says whether it is required.
                known = bin(flags & 0x16).count("1") >= (3 if info.get("required") else 2)
                done, failed = bool(flags & 1), bool(flags & 8)
                q = self.quests.get(key)
                if q is None:
                    if not known:
                        continue
                    q = self._quest(key)
                if (q.known, q.done, q.failed) != (known, done, failed):
                    changed.append(f"{q.title}: {'told' if known else 'not told'}"
                                   f"{', done' if done else ''}{', failed' if failed else ''}")
                q.known, q.done, q.failed = known, done, failed
                q.assumed = False
                if g[1] and known:
                    q.desc = g[1]
            # The objectives, by their text: the map's own (as the script makes them and
            # changes their text), and the ones known now.
            where = {}
            for tree in (self.map.get("funcs") or {}).values():
                for op in flat(tree):
                    if op[0] == "item":
                        where.setdefault(pattern(op[3]), set()).add((op[1], op[2]))
            for q in self.quests.values():
                for ik, (t, _) in q.items.items():
                    where.setdefault(pattern(t), set()).add((q.key, ik))
            for tree in (self.map.get("funcs") or {}).values():
                for op in flat(tree):
                    if op[0] == "itext":
                        owners = {h for hs in where.values() for h in hs if h[1] == op[1]}
                        where.setdefault(pattern(op[2]), set()).update(owners)
            for text, done, ids in items:
                hits = where.get(pattern(text))
                if not hits or len({h[1] for h in hits}) != 1:
                    continue                  # not this map's, or two objectives read alike
                qk, ik = next(iter(hits))
                q = self.quests.get(qk)
                if q is None or not q.known:
                    continue
                cur = q.items.get(ik)
                if cur is None or cur[1] != done:
                    changed.append(f"{text}: {'done' if done else 'not done'}")
                q.items[ik] = [text, done]
            return found, changed

    def on_message(self, text):
        """A message the game showed; quest messages update the quests."""
        n = norm(text)
        if not n.startswith(HEADERS) and not n.startswith("-"):
            return
        with self.lock:
            if self.map is None and self.catalog:
                # Too few preplaced things to tell the map: the message tells it, when only
                # one map (in its two versions) shows this text.
                keys = [k for k, info in self.catalog.items() if any(m[0] == n for m in info["messages"])]
                if keys and len({self.catalog[k]["name"] for k in keys}) == 1:
                    self.map_key, self.map = keys[0], self.catalog[keys[0]]
                    log(f"CAMPAIGN map {self.map['name'] or keys[0]}: told by a quest message")
                    self._start_map()
                    self.quests = {k: q for k, q in self.quests.items() if not k.startswith("msg:")}
                    pending, self.pending = self.pending, []
                    for q in pending:
                        self.on_message(q)
            if self.map is None:
                self.pending.append(text)
                self._generic(text)
                return
            hit = self._find_message(n) or self._find_message(n, loose=True)
            if hit is None and self._other_version(n):
                hit = self._find_message(n)
            if hit is None:
                self._generic(text)
                return
            self._apply(*hit, text=text)

    def assume_main(self):
        """A saved game loaded, or the mod started late, and no quest is known: the game
        told them before the mod could hear it. The map's main quests are taken as given
        (a mission gives them as it opens), marked as assumed until the game tells more.
        How many."""
        with self.lock:
            if self.map is None or any(q.known or q.done or q.failed for q in self.quests.values()):
                return 0
            req = {k: info for k, info in self.map["quests"].items() if info.get("required")}
            # Only the ones the mission opens with: those the script tells together with its
            # first (in one function). One it tells later stays unknown until the game does
            # (Departures: build a base first; Grommash later, by a trigger of its own).
            disc = {}
            for fn, tree in (self.map.get("funcs") or {}).items():
                for op in flat(tree):
                    if op[0] == "disc" and op[1] in req:
                        disc.setdefault(op[1], set()).add(fn)
            first = min(req, key=lambda k: req[k].get("order", 0), default=None)
            n = 0
            for key in req:
                if disc.get(first) and disc.get(key) and not disc[key] & disc[first]:
                    continue
                q = self._quest(key)
                if q is not None and not q.hidden:
                    q.known = q.assumed = True
                    n += 1
            return n

    def _quest(self, key):
        q = self.quests.get(key)
        if q is None and self.map:
            info = self.map["quests"].get(key)
            if info is None:
                return None
            q = self.quests[key] = Quest(key, info["title"], info["desc"], info["required"], info["order"])
        return q

    def _start_map(self):
        """The map's teams (InitCustomTeams, from its setup) and its map-start triggers."""
        self.alliance = {}
        self._shown = set()
        self._touched, self._pings = [], []
        # The script's variables as the map's start leaves them: which triggers it runs and
        # what they do hangs on them (a chapter of the bonus campaign opens with the quests
        # of the chapters before, as far as you did them: self.stored).
        self._env = {"stored:" + k: v for k, v in (self.stored or {}).items()}
        for fn in ("InitGlobals", "InitCustomTeams", "RunInitializationTriggers"):
            self._run(fn)
        self._env = None
        self._places_told()

    def relation(self, p, me):
        """How player p stands to you: "ally", "neutral" (won't attack, not allied) or
        "enemy", by the map's alliances as far as the mod has followed them."""
        st = self.alliance.get((p, me))
        if not st or not st[0]:
            return "enemy"
        return "ally" if st[2] else "neutral"

    def shares_vision(self, p, me):
        st = self.alliance.get((p, me))
        return bool(st and st[1])

    def _apply(self, fn, path=None, text=""):
        """A message the script shows at this place of this function: the function's quest
        changes (and those of the triggers it runs) on the way there, and after it up to its
        next message. The places it pinged go to the quests it changed."""
        self._touched, self._pings = [], []
        self._env = None
        if path is not None:
            self._shown.add((fn, tuple(path)))
        way, top, seen = path, fn, {fn}
        steps = []
        while len(steps) < 6:              # what ran it, when only one function does
            c = self.map.get("callers", {}).get(top)
            if not c or c[0] in seen:
                break
            seen.add(c[0])
            steps.insert(0, c)
            top = c[0]
        for f, p in steps:
            self._run(f, way=p)
        self._run(fn, way=way)
        self._told(text)
        self._places_told()

    def _places_told(self):
        if self._pings:
            x, y = self._pings[-1][:2]
            places = uniq([[round(p[0]), round(p[1]), p[2]] for p in self._pings])
            for q in self._touched:
                q.x, q.y, q.places = x, y, places
        else:
            for q in self._touched:            # the places shown for an earlier step
                q.x = q.y = None
                q.places = []

    def _told(self, text):
        """What the message itself says: the quest by its title, and its lines, what is done:
        "- Find the Vault (Completed)", "- Close the Gates (2 of 4 Closed)"."""
        lines = [norm(l) for l in plain(text).split("\n") if l.strip()]
        if not lines:
            return
        head = lines[0]
        touched = list(dict.fromkeys(self._touched))
        named = [q for q in touched + list(self.quests.values()) if len(lines) > 1 and norm(q.title) == lines[1]]
        if not named and not touched and len(lines) > 1:     # "Kill Orc Heroes": Orc Heroes
            named = [self._quest(k) for k, q in (self.map or {"quests": {}})["quests"].items()
                     if len(q["title"]) > 5 and norm(q["title"]) in lines[1]][:1]
            for q in named:
                for op in (op for t in self.map["funcs"].values() for op in flat(t)
                           if op[0] == "item" and op[1] == q.key):
                    q.items.setdefault(op[2], [op[3], False])
        if named and "secret" not in head:
            q = next((q for q in named if not (q.done or q.failed)), named[0])
            if q not in touched:
                q.known = True
                q.assumed = False
                q.news = time.time()
                if "completed" in head:
                    q.done = True
                touched.append(q)
            if "failed" in head:               # some maps mark a failed quest "completed"
                q.failed, q.done = True, False

        def bare(t):
            return re.sub(r"\d+", "#", re.sub(r"\s*\([^()]*\)$", "", t))
        grey = ((self.map or {}).get("grey") or {}).get(norm(text), ())
        told = {re.sub(r"\s*\(completed\)$", "", l.lstrip("- ")) for l in lines[1:]}
        for l in lines[1:]:
            if not l.startswith("-"):
                continue
            l = l.lstrip("- ")
            done = l.endswith("(completed)")
            l = re.sub(r"\s*\(completed\)$", "", l)
            done = done or l in grey
            items = [it for q in touched for it in q.items.values()]
            same = [it for it in items if norm(it[0]) == l]
            for it in same:
                it[1] = done
            if same:
                # The same objective for another difficulty ("Rescue 24 Acolytes"): not this one.
                for q in touched:
                    for k, it in list(q.items.items()):
                        if same[0] in q.items.values() and it not in same and norm(it[0]) not in told \
                                and bare(norm(it[0])) == bare(l):
                            del q.items[k]
            if not same:
                near = [it for it in items if bare(norm(it[0])) == bare(l)]
                if len(near) == 1:             # the count moved on: as the message has it
                    whole = next((x for x in plain(text).split("\n") if norm(x).lstrip("- ").startswith(l)), "")
                    near[0][0] = re.sub(r"\s*\(completed\)$", "", whole.strip().lstrip("- ").strip(), flags=re.I)
                    near[0][1] = done

    def _state(self, what, var):
        """A quest's or objective's state, for the script's conditions."""
        if what == "idone":
            return any(var in q.items and q.items[var][1] for q in self.quests.values())
        q = self.quests.get(var)
        return bool(q and {"done": q.done, "disc": q.known, "fail": q.failed}[what])

    def _tell(self, what, var, value):
        """A condition of the script that must have held tells a quest's state."""
        if what == "idone":
            for q in self.quests.values():
                if var in q.items:
                    q.items[var][1] = value
            return
        q = self._quest(var)
        if q is not None:
            if what == "done":
                q.done = value
            elif what == "disc":
                q.known = value
            else:
                q.failed = value

    def _run(self, fn, seen=None, depth=0, only=None, way=None):
        """Follows a function's steps. way: the place in it that was reached for sure (its
        branches were taken, and it stops there for a caller, at the next message after it
        for the function that showed one)."""
        seen = set() if seen is None else seen
        if fn in seen or depth > 12:
            return
        seen.add(fn)
        self._block(self.map["funcs"].get(fn, []), seen, depth, only, way)

    def _block(self, tree, seen, depth, only, way):
        """True when the function returned (or the steps after belong to what comes later)."""
        waited = False
        at = way[0] if way else -1
        for i, op in enumerate(tree):
            kind = op[0]
            if kind == "if":
                if i == at and len(way) > 1:
                    suppose(op[1], way[1] == 2, self._tell)
                    if self._block(op[way[1]], seen, depth, only, way[2:]):
                        return True
                    continue
                if i < at and any(x[0] == "ret" for x in op[2]):
                    suppose(op[1], False, self._tell)
                    continue
                v = weigh(op[1], self._state, self._env)
                if v is None:
                    if op[3] and op[2] and only is None:
                        continue               # one or the other: not known which
                    v = bool(op[2])
                if self._block(op[2] if v else op[3], seen, depth, only, None):
                    return True
            elif kind == "ret":
                return True
            elif kind == "wait":
                waited = i > at
            elif i > at >= 0 and only is None and (kind == "msg" or waited and kind in ("exec", "call")):
                return True                    # told when the game comes to it
            elif kind in ("exec", "call"):
                if i == at:                    # the caller's step that runs the function
                    return True
                f = self.map["triggers"].get(op[1]) if kind == "exec" else op[1]
                # One that shows a message of its own is followed when the game shows that.
                if f and (only is not None or not self._speaks(f)):
                    self._run(f, seen, depth + 1, only)
            elif kind == "set":
                if self._env is not None:
                    self._env[op[1]] = weigh(op[2], self._state, self._env)
            elif only is None or kind in only:
                self._step(op)
        return False

    def _speaks(self, fn):
        """A function that shows a quest message itself."""
        if self._speakers is None or self._speakers[0] is not self.map:
            self._speakers = self.map, {m[1] for m in self.map["messages"]}
        return fn in self._speakers[1]

    def _step(self, op):
        kind, touched = op[0], self._touched
        if kind == "item":
            q = self._quest(op[1])
            if q is not None:
                q.items.setdefault(op[2], [op[3], False])
        elif kind in ("idone", "iundone", "itext"):
            for q in self.quests.values():
                if op[1] in q.items:
                    if kind == "itext":
                        q.items[op[1]][0] = op[2]
                    else:
                        q.items[op[1]][1] = kind == "idone"
                    touched.append(q)
                    break
        elif kind == "ping":
            self._pings.append((op[1], op[2], op[3] if len(op) > 3 else ""))
        elif kind == "ally":
            st = self.alliance.setdefault((op[1], op[2]), [False, False, False])
            for i, v in enumerate(op[3:6]):
                if v is not None:
                    st[i] = v
        elif kind == "fog":
            if op[1] == "mask":
                self.mask_off = not op[2]
        elif kind != "msg":
            q = self._quest(op[1])
            if q is None:
                return
            q.news = time.time()
            q.assumed = False
            touched.append(q)
            if kind == "disc":
                q.known = True
            elif kind == "undisc":
                q.known = False
            elif kind == "done":
                q.done, q.known = True, True
            elif kind == "undone":
                q.done = False
            elif kind == "fail":
                q.failed, q.known = True, True
            elif kind == "unfail":
                q.failed = False
            elif kind == "qtext":
                q.desc = op[2]
            elif kind == "hide":
                q.hidden = True
            elif kind == "show":
                q.hidden = False

    def _generic(self, text):
        """A quest message on a map not in the catalog: title and objectives from its lines."""
        lines = [l.strip() for l in plain(text).split("\n") if l.strip()]
        if len(lines) < 2:
            return
        head = lines[0].lower()
        if not head.startswith(("main quest", "optional quest")):
            return
        title = lines[1]
        key = "msg:" + title.lower()
        q = self.quests.get(key) or next(
            (q for q in self.quests.values() if q.title.lower() == title.lower()), None)
        if q is None:
            q = self.quests[key] = Quest(key, title, "", head.startswith("main"), len(self.quests))
        q.known = True
        q.news = time.time()
        if "completed" in head:
            q.done = True
        if "failed" in head:
            q.failed = True
        for l in lines[2:]:
            if l.startswith("-"):
                t = l.lstrip("- ").strip()
                done = t.lower().endswith("(completed)")
                t = re.sub(r"\s*\(completed\)$", "", t, flags=re.I)
                # The quest's own objective of that text when the map's script made it.
                key = next((k for k, v in q.items.items() if v[0].lower() == t.lower()), t.lower())
                q.items.setdefault(key, [t, False])[1] = done or q.items[key][1]

    # ---------------------------------------------------------------- for the scanner
    def goals(self, q):
        """What there is to do for a quest: [(objective key, its text)] of its open objectives,
        not the standing conditions ("must survive"); [(None, title)] for a quest without
        objectives of its own, or with all of them done but not the quest."""
        if q.done or q.failed:
            return []
        open_ = [(k, t) for k, (t, d) in q.items.items() if not d]
        todo = [(k, t) for k, t in open_ if not STANDING.search(t)]
        return todo if todo or open_ else [(None, q.title)]

    def place_lists(self, q, key):
        """Where one of its goals is, best first, as the map's script tells: where it is
        completed (see questscript), then the places the game showed with its last news. Each
        a list of [x, y, ref] (the refs: questscript's head)."""
        m = self.map or {}
        own = m.get("iplaces", {}).get(key) if key else m.get("dplaces", {}).get(q.key)
        if BUILD.match(q.items[key][0] if key in q.items else ""):
            return [own] if own else []        # not what the game showed of something else
        return [p for p in (own, q.places) if p]

    def color_players(self, text):
        """Players the objective names by colour ("the green Undead base")."""
        t = text.lower()
        for word, c in COLOR_WORDS:
            if re.search(r"\b" + word + r"\b", t):
                return (self.map or {}).get("colors", {}).get(str(c)) or [c]
        return []

    def unit_kind(self, ref):
        """(tid, x, y) of a preplaced unit, as the map placed it."""
        u = self.map.get("units", {}).get(ref) if self.map else None
        return tuple(u) if u else None

    def objectives(self):
        """Known quests: open main quests, open optional ones, then finished ones."""
        with self.lock:
            qs = [q for q in self.quests.values() if q.known and not q.hidden]
        qs.sort(key=lambda q: (q.done or q.failed, not q.required, q.order))
        return qs

    @staticmethod
    def state(q):
        return "failed" if q.failed else "completed" if q.done else ""

    def line(self, q, goal=None):
        """Short: "Main quest, Dying Wish: Deliver Mogrin's Report to Thrall" (goal: the
        objective to say, else the first open one; a list: those, one after another)."""
        kind = "Main quest" if q.required else "Optional quest"
        st = self.state(q)
        items = list(q.items.values())
        open_ = [t for t, done in items if not done]
        text = f"{kind}, {q.title}"
        if st:
            return f"{text}, {st}"
        if open_ and isinstance(goal, (list, tuple)) and goal:
            text += ": " + "; ".join(goal)
            if len(items) > 1:
                text += f", {len(items) - len(open_)} of {len(items)} done"
        elif open_:
            text += ": " + (goal if goal in open_ else open_[0])
            if len(items) > 1:
                text += f", {len(items) - len(open_)} of {len(items)} done"
        return text

    def details(self, q):
        """All of it: kind, state, each objective done or not, and the description."""
        parts = [self.line(q)]
        for t, done in q.items.values():
            parts.append(f"{t}, {'done' if done else 'not done'}")
        if q.desc:
            parts.append(q.desc)
        if q.assumed:
            parts.append("The game gave this quest before the mod started: taken from the map file, "
                         "what is done so far is not known")
        return ". ".join(parts)
