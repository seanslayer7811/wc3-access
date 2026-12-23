"""What a campaign map's script says about its objectives: what each trigger does to the quests,
branch by branch, and where each objective is done.

nodes(fn)      a function's quest changes as a small tree: plain steps, ["if", condition, then,
               else] and ["ret"]. Conditions the mod can follow are kept (is this objective
               completed, is that progress number below 3), the others are None: not known.
places()       where each objective is done: {objective: [[x, y, ref], ...]}, from
                 - the marker the game itself puts on the minimap for it (Reforged's maps:
                   CampaignMinimapIconLocBJ / UnitBJ), taken away when it is completed;
                 - the events and conditions of the triggers that complete it, through the
                   triggers and timers that run those: areas to enter, units to kill or meet,
                   groups and bases to wipe out, items to pick up, things to build.

A ref says what stands there:
    ""                          the place itself
    gg_unit_...                 a unit the map placed
    type:xxxx or type:xxxx:n    every unit of a kind (of player n)
    player:n                    player n's buildings
    area:x0:y0:x1:y1:n          player n's units in an area (n "*": anyone hostile)
    item:xxxx                   an item on the ground
    own:xxxx:n                  build or train n of these yourself
"""
import re

STR = r'"((?:[^"\\]|\\.)*)"'
NUM = r"(-?\d+(?:\.\d*)?)"
TOK = re.compile(r"""\s*(?:(?P<s>"(?:[^"\\]|\\.)*")|(?P<r>'[^']*')|(?P<n>\d+\.\d*|\.\d+|0x[0-9a-fA-F]+|\d+)
    |(?P<v>[A-Za-z_]\w*)|(?P<o><=|>=|==|!=|[-+*/()\[\],<>]))""", re.X)
LEVEL = {"or": 1, "and": 2, "==": 4, "!=": 4, "<": 5, ">": 5, "<=": 5, ">=": 5, "+": 6, "-": 6, "*": 7, "/": 7}
QUEST_ASKS = {"IsQuestItemCompleted": "idone", "IsQuestCompleted": "done", "IsQuestDiscovered": "disc",
              "IsQuestFailed": "fail"}
EXEC = re.compile(r"(?:TriggerExecute\w*|QueuedTriggerAddBJ|TriggerEvaluate)\(\s*(gg_trg_\w+)")
# A line _scan may learn something from (most say nothing: a quick look first).
TELLS = re.compile(r"Trigger|call Trig_|Timer|ForGroup|Create|Replace|AddItem|^set |GroupAdd|MinimapIcon")
CALL = re.compile(r"call (Trig_\w+)\(\s*\)")
# Triggers that only take up or skip over what others did: they say nothing of the place.
ASIDE = re.compile(r"cheat|debug|skip|cancel|_sync|syncdata|initialization|game_load|resume_game|^trig_escape_", re.I)
# What an objective asks, by its verb: in English, and as the Polish game writes it
# ("Zniszcz", "Wyszkol 5 siepaczy", "Uratuj Grommasza").
KILL = re.compile(r"\b(slay|kill|destroy|defeat|crush|eliminate|raze|burn|purge|silence|assassinate|slaughter|"
                  r"pacify|clear|close|disable|"
                  r"zabij|zniszcz|pokonaj|zlikwiduj|wybij|zgładź|pozbądź|rozbij|spal|oczyść|zamknij|ucisz|"
                  r"wyeliminuj|zrównaj|zmiażdż|wymorduj|unicestwij)\b", re.I)
GET = re.compile(r"\b(obtain|retrieve|recover|collect|claim|acquire|gather|get|pick|"
                 r"zdobądź|odzyskaj|zbierz|przejmij|zabierz|weź|podnieś|dostań|odbierz)\b", re.I)
BUILD = re.compile(r"^\W*(?:build|construct|train|entangle|haunt|research|upgrade|amass|establish|"
                   r"zbuduj|wybuduj|postaw|wyszkol|wytrenuj|nawiedź|oplącz|ulepsz|zgromadź|opracuj)\b", re.I)
RESCUE = re.compile(r"\b(rescue|free|save|release|uratuj|uwolnij|ocal|wyzwól|ratuj)\b", re.I)


def parse_expr(text):
    """A JASS expression as nested tuples, or None when it is not one."""
    toks, pos = [], 0
    text = text.strip()
    while pos < len(text):
        m = TOK.match(text, pos)
        if not m:
            return None
        toks.append((m.lastgroup, m.group(m.lastgroup)))
        pos = m.end()
    i = 0

    def peek():
        return toks[i] if i < len(toks) else (None, None)

    def atom():
        nonlocal i
        k, v = peek()
        i += 1
        if k == "n":
            return ("n", float(v) if "." in v else int(v, 0))
        if k in ("s", "r"):
            return (k, v[1:-1])
        if k == "o" and v == "(":
            e = expr(0)
            i += 1
            return e
        if k == "o" and v in "+-":
            return ("u", v, atom())
        if k == "v":
            if v == "not":
                return ("u", "not", expr(3))
            if v in ("true", "false"):
                return ("n", v == "true")
            if v == "function":
                f = peek()[1]
                i += 1
                return ("f", f)
            if peek()[1] in ("(", "["):
                end = ")" if peek()[1] == "(" else "]"
                i += 1
                args = []
                while peek()[1] not in (end, None):
                    args.append(expr(0))
                    if peek()[1] == ",":
                        i += 1
                i += 1
                return ("c" if end == ")" else "i", v, args)
            return ("v", v)
        raise ValueError(v)

    def expr(low):
        nonlocal i
        left = atom()
        while True:
            lv = LEVEL.get(peek()[1])
            if lv is None or lv <= low:
                return left
            op = peek()[1]
            i += 1
            left = ("b", op, left, expr(lv))
    try:
        return expr(0)
    except (ValueError, RecursionError):
        return None


def flat(nodes):
    """Every step of a tree, whatever its branch."""
    for n in nodes:
        if n[0] == "if":
            yield from flat(n[2])
            yield from flat(n[3])
        else:
            yield n


def find_paths(nodes, test, at=()):
    """Where the steps that pass a test are: (path, step), the path [index, branch, ...,
    index] (branch 2: then, 3: else)."""
    for i, n in enumerate(nodes):
        if n[0] == "if":
            yield from find_paths(n[2], test, at + (i, 2))
            yield from find_paths(n[3], test, at + (i, 3))
        elif test(n):
            yield list(at + (i,)), n


class Script:
    """One map's script: its functions as statement trees, made when asked for."""

    def __init__(self, script):
        self.text = script
        self.bodies = {m.group(1): m.group(2) for m in re.finditer(
            r"^function (\w+) takes [^\n]*\n(.*?)^endfunction", script, re.M | re.S)}
        self._trees, self._conds, self._reach = {}, {}, {}

    def tree(self, fn):
        """[("line", text) | ("if", [(condition text, statements)], else statements)]"""
        t = self._trees.get(fn)
        if t is None:
            lines = [x.strip() for x in self.bodies.get(fn, "").splitlines()]
            t = self._trees[fn] = self._block([x for x in lines if x and not x.startswith("//")], 0)[0]
        return t

    def _block(self, lines, i):
        out = []
        while i < len(lines):
            l = lines[i]
            w = re.match(r"\w*", l).group(0)
            if w == "if":
                arms, els = [], []
                cond = re.sub(r"\s*then\s*$", "", l[2:])
                body, i = self._block(lines, i + 1)
                arms.append((cond, body))
                while i < len(lines) and lines[i].startswith("else"):
                    if lines[i].startswith("elseif"):
                        cond = re.sub(r"\s*then\s*$", "", lines[i][6:])
                        body, i = self._block(lines, i + 1)
                        arms.append((cond, body))
                    else:
                        els, i = self._block(lines, i + 1)
                out.append(("if", arms, els))
                i += 1
            elif w == "loop":
                body, i = self._block(lines, i + 1)
                out += body                       # once through
                i += 1
            elif w in ("endif", "endloop", "else", "elseif"):
                return out, i
            else:
                out.append(("line", l))
                i += 1
        return out, i

    # ------------------------------------------------------------ conditions
    def cond(self, e, depth=0):
        """A condition as the mod can weigh it: True, False, None (not known), ["and", a, b],
        ["or", a, b], ["not", a], ["ite", c, a, b], ["q", what, variable], ["v", variable],
        ["c", operator, number, number]."""
        if e is None or depth > 8:
            return None
        k = e[0]
        if k == "n":
            return bool(e[1])
        if k == "v":
            return ["v", e[1]] if e[1].startswith("udg_") else None
        if k == "u" and e[1] == "not":
            return _not(self.cond(e[2], depth))
        if k == "c":
            name, args = e[1], e[2]
            if name in QUEST_ASKS and len(args) == 1 and args[0][0] == "v":
                return ["q", QUEST_ASKS[name], args[0][1]]
            if name in ("GetBooleanAnd", "GetBooleanOr") and len(args) == 2:
                return _join("and" if name.endswith("And") else "or", self.cond(args[0], depth), self.cond(args[1], depth))
            if name == "IsTriggerEnabled":
                return True if args and args[0][:2] == ("c", "GetTriggeringTrigger") else None
            if name.startswith("GetStored"):
                return self.num(e)
            if not args and name in self.bodies:
                if name not in self._conds:
                    self._conds[name] = None
                    self._conds[name] = self._fn_cond(self.tree(name), depth + 1)
                return self._conds[name]
            return None
        if k == "b":
            op, a, b = e[1:]
            if op in ("and", "or"):
                return _join(op, self.cond(a, depth), self.cond(b, depth))
            for x, y in ((a, b), (b, a)):
                if x[0] == "n" and isinstance(x[1], bool) and op in ("==", "!="):
                    c = self.cond(y, depth)
                    return c if x[1] == (op == "==") else _not(c)
            x, y = self.num(a), self.num(b)
            return ["c", op, x, y] if x is not None and y is not None else None
        return None

    def _fn_cond(self, stmts, depth):
        """What a condition function returns, as one condition."""
        for i, s in enumerate(stmts):
            if s[0] == "line":
                m = re.match(r"return\b\s*(.*)", s[1])
                if m:
                    return self.cond(parse_expr(m.group(1)), depth)
                continue
            rest = stmts[i + 1:]
            out = self._fn_cond(s[2] + rest, depth)
            for c, body in reversed(s[1]):
                out = _ite(self.cond(parse_expr(c), depth), self._fn_cond(body + rest, depth), out)
            return out
        return None

    def num(self, e):
        """A number or flag the mod can follow, else None."""
        if e is None:
            return None
        if e[0] == "n":
            return e[1]
        if e[0] == "v" and e[1].startswith("udg_"):
            return ["v", e[1]]
        if e[0] == "c" and e[1] in ("IMaxBJ", "IMinBJ"):
            a, b = self.num(e[2][0]), self.num(e[2][1])
            return None if a is None or b is None else ["max" if e[1] == "IMaxBJ" else "min", a, b]
        if e[0] == "c" and e[1].startswith(("GetStoredInteger", "GetStoredBoolean")):
            key = next((a[1] for a in e[2] if a[0] == "s"), None)
            return ["st", key] if key else None
        if e[0] == "b" and e[1] in "+-":
            a, b = self.num(e[2]), self.num(e[3])
            return None if a is None or b is None else [e[1], a, b]
        return None

    def reach(self, text):
        """The text and that of every condition function it calls."""
        names = set(re.findall(r"\b(Trig_\w+|\w*Func\d\w*)\b", text))
        if not names:
            return text
        key = frozenset(names)
        if key not in self._reach:
            seen, todo, out = set(), list(names), []
            while todo:
                f = todo.pop()
                if f in seen or f not in self.bodies or f.endswith("_Actions"):
                    continue
                seen.add(f)
                out.append(self.bodies[f])
                todo += re.findall(r"\b(Trig_\w+)\b", self.bodies[f])
            self._reach[key] = "\n".join(out)
        return text + "\n" + self._reach[key]

    def lines(self, fn):
        """[(line, [condition texts around it])] of a function."""
        out = []

        def walk(stmts, guards):
            for s in stmts:
                if s[0] == "line":
                    out.append((s[1], guards))
                else:
                    before = []
                    for c, body in s[1]:
                        walk(body, guards + [c])
                        before.append(c)
                    walk(s[2], guards + before)
        walk(self.tree(fn), [])
        return out


def _not(c):
    return None if c is None else (not c) if isinstance(c, bool) else c[1] if c[0] == "not" else ["not", c]


def _join(op, a, b):
    stop = op == "or"
    if a is stop or b is stop:
        return stop
    if isinstance(a, bool):
        return b
    if isinstance(b, bool):
        return a
    return None if a is None and b is None else [op, a, b]


def _ite(c, a, b):
    if isinstance(c, bool):
        return a if c else b
    if isinstance(a, bool) and isinstance(b, bool):
        return a if a == b else c if a else _not(c)
    if a is False:
        return _join("and", _not(c), b)
    if a is True:
        return _join("or", c, b)
    if b is False:
        return _join("and", c, a)
    if b is True:
        return _join("or", _not(c), a)
    return ["ite", c, a, b]


def cond_vars(c, out):
    """Adds the script variables a condition weighs."""
    if isinstance(c, list):
        if c[0] == "v":
            out.add(c[1])
        else:
            for x in c[1:]:
                cond_vars(x, out)


# ---------------------------------------------------------------- weighing (in a match)
def weigh(c, quest, env):
    """A condition's value now: True, False, or None when the mod cannot know.
    quest(what, variable): a quest's or objective's state; env: variables known, or None."""
    if c is None or isinstance(c, (bool, int, float)):
        return c
    k = c[0]
    if k == "not":
        v = weigh(c[1], quest, env)
        return None if v is None else not v
    if k in ("and", "or"):
        a, b = weigh(c[1], quest, env), weigh(c[2], quest, env)
        stop = k == "or"
        if (a is not None and bool(a) == stop) or (b is not None and bool(b) == stop):
            return stop
        return None if a is None or b is None else not stop
    if k == "ite":
        v = weigh(c[1], quest, env)
        a, b = weigh(c[2], quest, env), weigh(c[3], quest, env)
        return (a if a == b else None) if v is None else a if v else b
    if k == "q":
        return quest(c[1], c[2])
    if k == "v":
        if env is not None and c[1] in env:
            return env[c[1]]
        # The mission goes on: not lost, no test mode of the map's makers.
        return False if re.search(r"GameOver|Debug|Cheat|Cinematic_?Skipped", c[1]) else None
    if k == "st":
        return env.get("stored:" + c[1], 0) if env is not None else None
    a, b = weigh(c[-2], quest, env), weigh(c[-1], quest, env)
    if a is None or b is None:
        return None
    if k == "c":
        return {"<": a < b, "<=": a <= b, "==": a == b, "!=": a != b, ">": a > b, ">=": a >= b}.get(c[1])
    return {"+": a + b, "-": a - b, "max": max(a, b), "min": min(a, b)}.get(k)


def suppose(c, value, tell):
    """What a condition known to be true (or false) says about the quests: tell(what,
    variable, value) for each sure thing."""
    if not isinstance(c, list):
        return
    if c[0] == "not":
        suppose(c[1], not value, tell)
    elif c[0] == "q":
        tell(c[1], c[2], value)
    elif (c[0] == "and" and value) or (c[0] == "or" and not value):
        suppose(c[1], value, tell)
        suppose(c[2], value, tell)


# ---------------------------------------------------------------- where the objectives are
class Places:
    def __init__(self, sc, info, user):
        self.sc, self.info, self.user = sc, info, user
        self.rects = {m[0]: [float(x) for x in m[1:]] for m in re.findall(
            r"set (gg_rct_\w+)\s*=\s*Rect\(\s*" + r"\s*,\s*".join([NUM] * 4), sc.text)}
        self.dests = {v: [float(x), float(y)] for v, x, y in re.findall(
            r"set (gg_dest_\w+)\s*=\s*\w*Create\w*Destructable\w*\(\s*'\w{4}'\s*,\s*" + NUM + r"\s*,\s*" + NUM, sc.text)}
        self.items = {v: [t, float(x), float(y)] for v, t, x, y in re.findall(
            r"set (gg_item_\w+)\s*=\s*\w*CreateItem\w*\(\s*'(\w{4})'\s*,\s*" + NUM + r"\s*,\s*" + NUM, sc.text)}
        self.events, self.conds, self.trig_of = {}, {}, {}
        for trig, rest in re.findall(r"call TriggerRegister(\w+\([^\n]*)", sc.text) and re.findall(
                r"call TriggerRegister\w+\(\s*(gg_trg_\w+)\s*,([^\n]*)", sc.text):
            self.events.setdefault(trig, []).append(rest)
        for trig, fn in re.findall(r"TriggerAddCondition\(\s*(gg_trg_\w+)\s*,\s*Condition\(\s*function\s+(\w+)", sc.text):
            self.conds.setdefault(trig, []).append(fn)
        for trig, fn in info["triggers"].items():
            self.trig_of[fn] = trig
        self.vars = {}                 # udg_ variable -> [text that says what it holds]
        self.callers = {}              # function -> [(caller, [condition texts])]
        self.timers = {}               # timer variable -> [functions its end runs]
        self.enablers = {}
        self._items = {}
        self._sources = set()          # (x, y, ref) of what an item comes from
        self._made = None              # unit type -> [text of the calls that make one]
        self.setters = {}              # variable -> [(function that counts or marks it, conditions)]
        for trig, evs in self.events.items():
            for e in evs:
                m = re.match(r"\s*(udg_\w+)", e)
                if m and trig in info["triggers"]:
                    self.timers.setdefault(m.group(1), []).append(info["triggers"][trig])
        self.sites, self.icon_at, self.icon_off, self.icon_on = {}, {}, {}, {}
        for fn in sc.bodies:
            if not fn.startswith(("Trig_", "Init", "Create")) or re.search(r"Func\d+C$", fn):
                continue
            self._scan(fn)

    def _scan(self, fn):
        """One pass over a function: who it runs, what it keeps in variables, its icons."""
        made, icon, item = None, None, None
        trigs = self.info["triggers"]
        for line, guards in self.sc.lines(fn):
            if not TELLS.search(line):
                continue
            for t in EXEC.findall(line):
                if t in trigs:
                    self.callers.setdefault(trigs[t], []).append((fn, guards))
            for f in CALL.findall(line):
                self.callers.setdefault(f, []).append((fn, guards))
            m = re.search(r"EnableTrigger\(\s*(gg_trg_\w+)", line)
            if m and "Disable" not in line and m.group(1) in trigs:
                self.enablers.setdefault(trigs[m.group(1)], []).append((fn, guards))
            m = re.search(r"StartTimerBJ\(\s*(udg_\w+)", line)
            if m:
                for f in self.timers.get(m.group(1), ()):
                    self.callers.setdefault(f, []).append((fn, guards))
            m = re.search(r"ForGroup(?:BJ)?\(\s*(.*),\s*function\s+(\w+)", line)
            if m:
                self.callers.setdefault(m.group(2), []).append((fn, guards))
                for g in re.findall(r"GroupAdd\w+\(\s*GetEnumUnit\(\)\s*,\s*(udg_\w+)", self.sc.bodies.get(m.group(2), "")):
                    self.vars.setdefault(g, []).append(m.group(1))
            if re.search(r"Create(?:NUnitsAtLoc|Unit)\w*\(|ReplaceUnitBJ\(", line):
                made = line
            if re.search(r"Create\w*Item\w*\(|UnitAddItemByIdSwapped\(", line) and "Quest" not in line:
                item = line
            m = re.match(r"set (udg_\w+)\s*(?:\[[^=]*\])?\s*=\s*(.*)", line)
            if m:
                v, rhs = m.groups()
                if "GetLastCreatedUnit" in rhs or "GetLastReplacedUnit" in rhs:
                    rhs = made or ""
                elif "GetLastCreatedItem" in rhs:
                    rhs = item or ""
                elif "GetLastCreatedMinimapIcon" in rhs:
                    if icon:
                        self.icon_at.setdefault(v, []).append(icon)
                        self.icon_on.setdefault(fn, []).append(v)
                    continue
                if fn.startswith("Trig_") and (rhs == "true" or re.match(r"\(?\s*" + v + r"\s*[-+]", rhs)):
                    self.setters.setdefault(v, []).append((fn, guards))
                if rhs and rhs not in ("null", "true", "false") and not re.fullmatch(r"-?[\d.]+", rhs):
                    self.vars.setdefault(v, []).append(rhs)
            m = re.search(r"GroupAddUnitSimple\(\s*(.*)\s*,\s*(udg_\w+)(?:\[[^\]]*\])?\s*\)$", line)
            if m and "Enum" not in m.group(1):
                self.vars.setdefault(m.group(2), []).append(
                    (made or "") if "GetLastCreatedUnit" in m.group(1) else m.group(1))
            m = re.search(r"GroupAddGroup\(\s*(.*)\s*,\s*(udg_\w+)(?:\[[^\]]*\])?\s*\)$", line)
            if m:
                self.vars.setdefault(m.group(2), []).append(m.group(1))
            m = re.search(r"(?:Campaign|Create)MinimapIcon\w*\(\s*(.*)\)\s*$", line)
            if m and not line.startswith("set"):
                icon = m.group(1)
            for v in re.findall(r"DestroyMinimapIcon\(\s*(udg_\w+)", line):
                self.icon_off.setdefault(fn, []).append(v)

    # ------------------------------------------------------------ what a text names
    def refs(self, text, seen=None, kind=""):
        """[[x, y, ref]] a piece of script names (variables looked up)."""
        seen = seen or set()
        out = []
        text = text.replace("Player(PLAYER_NEUTRAL_AGGRESSIVE)", "Player(24)")
        taken = set()
        owner = re.search(r"GetOwningPlayer\(\s*\w+\(\s*\)\s*\)\s*==\s*Player\((\d+)\)", text)
        owner = owner.group(1) if owner else None
        for m in re.finditer(r"GetUnitsInRect(?:OfPlayer|Matching|All)\(\s*(gg_rct_\w+)(?:\s*,\s*Player\((\d+)\))?", text):
            r = self.rects.get(m.group(1))
            if r:
                taken.add(m.group(1))
                x0, y0, x1, y1 = (round(v) for v in r)
                n = m.group(2) or owner or "*"
                if n != str(self.user):
                    out.append([(x0 + x1) // 2, (y0 + y1) // 2, f"area:{x0}:{y0}:{x1}:{y1}:{n}"])
        for m in re.finditer(r"CountLivingPlayerUnitsOfTypeId\(\s*'(\w{4})'\s*,\s*Player\((\d+)\)|"
                             r"GetUnitsOfPlayerAndTypeId\(\s*Player\((\d+)\)\s*,\s*'(\w{4})'", text):
            t, n = (m.group(1), m.group(2)) if m.group(1) else (m.group(4), m.group(3))
            out += self._type(t, n)
        for n in re.findall(r"GetUnitsOfPlayer(?:All|Matching)?\(\s*Player\((\d+)\)", text) \
                + re.findall(r"GetPlayer(?:Structure|Unit)Count\w*\([^)]*Player\((\d+)\)", text) \
                + re.findall(r"Player\((\d+)\)\s*,\s*EVENT_PLAYER_UNIT_DEATH", text):
            if n != str(self.user) and int(n) < 24:
                out.append([0, 0, "player:" + n])
        for t in re.findall(r"GetUnitTypeId\([^=]*\)\s*==\s*'(\w{4})'", text):
            out += self._type(t)
        for t in re.findall(r"GetTrainedUnitType\(\)\s*==\s*'(\w{4})'", text):
            out.append([0, 0, "type:" + t])
        for t in re.findall(r"GetItemTypeId\([^=]*\)\s*==\s*'(\w{4})'", text) \
                + re.findall(r"HasItemOfTypeBJ\([^)]*'(\w{4})'", text):
            out += self._item(t)
        for m in re.finditer(r"Create(?:NUnitsAtLoc\w*|Unit\w*)\((.*)|ReplaceUnitBJ\((.*)", text):
            a = m.group(1) or m.group(2)
            t, n = re.search(r"'(\w{4})'", a), re.search(r"Player\((\d+)\)", a)
            if t and not (n and n.group(1) == str(self.user)):
                out += self._type(t.group(1), n and n.group(1))
            return out
        for m in re.finditer(r"CreateItem\w*\(\s*'(\w{4})'|AddItemByIdSwapped\(\s*'(\w{4})'", text):
            out += self._item(m.group(1) or m.group(2))
            return out
        for tok in re.findall(r"\b(gg_unit_\w+|gg_rct_\w+|gg_dest_\w+|gg_item_\w+|udg_\w+)\b", text):
            if tok in taken or tok in seen:
                continue
            if tok.startswith("gg_rct_"):
                r = self.rects.get(tok)
                if r:
                    out.append([round((r[0] + r[2]) / 2), round((r[1] + r[3]) / 2), ""])
            elif tok.startswith("gg_dest_"):
                d = self.dests.get(tok)
                if d:
                    out.append([round(d[0]), round(d[1]), ""])
            elif tok.startswith("gg_item_"):
                i = self.items.get(tok)
                if i:
                    out.append([round(i[1]), round(i[2]), "item:" + i[0]])
            elif tok.startswith("gg_unit_"):
                u = self.info["units"].get(tok)
                if u and not (len(u) > 3 and u[3] == self.user):
                    out.append([round(u[1]), round(u[2]), tok])
            elif tok in self.vars and len(seen) < 12:
                for t in self.vars[tok][:24]:
                    out += self.refs(self.sc.reach(t), seen | {tok})
        return out

    def _type(self, t, n=None):
        """Units of a kind (a player's). When the map starts with none of them: also the spots
        the script makes them at, told while there are none."""
        ref = f"type:{t}" + (f":{n}" if n else "")
        if self._made is None:
            self._made = {}
            for k, a in re.findall(r"call Create(?:NUnitsAtLoc\w*|Unit\w*)\([^'\n]*'(\w{4})'([^\n]*)", self.sc.text):
                self._made.setdefault(k, []).append(a)
        out = [[0, 0, ref]]
        if not any(u[0] == t for u in self.info["units"].values()):
            for a in self._made.get(t, ())[:12]:
                out += [[(r[0] + r[2]) // 2, (r[1] + r[3]) // 2, ref]
                        for r in map(self.rects.get, re.findall(r"gg_rct_\w+", a)) if r]
        return uniq(out)

    def _item(self, t):
        """Where items of a kind are: on the ground, with who carries them, or dropped by what
        is broken or killed."""
        if t in self._items:
            return self._items[t]
        out = self._items[t] = [[round(x), round(y), "item:" + t] for k, x, y in self.items.values() if k == t]
        if out:
            return out
        out.append([0, 0, "item:" + t])
        for fn in self.sc.bodies:
            if fn.endswith("_Actions") and ("'" + t + "'") in self.sc.bodies[fn]:
                for line, _ in self.sc.lines(fn):
                    m = re.search(r"(?:CreateItem\w*|UnitAddItemByIdSwapped|UnitAddItemById|AddItemToStock\w*)"
                                  r"\((.*'" + t + "'.*)", line)
                    if not m:
                        continue
                    if "GetDying" in m.group(1) or "GetTrigger" in m.group(1):
                        trig = self.trig_of.get(fn)
                        for e in self.events.get(trig, []) + [c + "()" for c in self.conds.get(trig, ())]:
                            out += self.refs(self.sc.reach(e))
                    else:
                        out += self.refs(m.group(1).replace("'" + t + "'", ""))
        out[:] = uniq(out)[:24]
        self._sources |= {tuple(r) for r in out[1:]}
        return out

    def icon(self, var):
        """Where the minimap marker kept in a variable stands."""
        return uniq([r for t in self.icon_at.get(var, ()) for r in self.refs(re.sub(r",\s*(?:bj_|\d).*", "", t))])

    # ------------------------------------------------------------ an objective
    def chain(self, fn, guards):
        """What must happen for a step of fn: {"icon": [...], "refs": [...]}, from its own
        conditions, its trigger's events and conditions, then those of what runs it."""
        icons, refs = [], []
        level, seen = [(fn, guards)], {fn}
        for depth in range(7):
            got = []
            for f, gs in level:
                icons += [r for v in self.icon_off.get(f, ()) for r in self.icon(v)]
                texts = list(gs)
                trig = self.trig_of.get(f)
                if trig:
                    texts += self.events.get(trig, [])
                    texts += [f"{c}()" for c in self.conds.get(trig, ())]
                for t in texts:
                    got += self.refs(self.sc.reach(t))
            refs += got
            if got:
                break
            up = []

            def climb(steps):
                for c, gs in steps:
                    if c not in seen and not ASIDE.search(c):
                        seen.add(c)
                        up.append((c, gs))
            for f, _ in level:
                climb(self.callers.get(f, ()))
            if not up:
                for f, _ in level:
                    climb(self.enablers.get(f, ()))
            if not up:
                # What it waits for: a count or a mark others set ("6 trained").
                for f, gs in level:
                    trig = self.trig_of.get(f)
                    texts = list(gs) + self.events.get(trig, []) + [f"{c}()" for c in self.conds.get(trig, ())]
                    for v in re.findall(r"\budg_\w+", self.sc.reach("\n".join(texts))):
                        climb(self.setters.get(v, ()))
            if not up:
                break
            level = up
        # The markers taken away a step or two further up (the scene after the last blow).
        for _ in range(2):
            if icons:
                break
            level = [(c, gs) for f, _ in level for c, gs in self.callers.get(f, ()) if c not in seen]
            seen.update(c for c, _ in level)
            icons += [r for f, _ in level for v in self.icon_off.get(f, ()) for r in self.icon(v)]
        return uniq(icons), uniq(refs)

    def choose(self, text, icons, refs):
        """The places that fit what the objective asks, best kind first."""
        if BUILD.match(text):
            n = re.search(r"\b(\d+)\b", text)
            own = [[0, 0, f"own:{r[2].split(':')[1]}:{n.group(1) if n else 1}"] for r in refs if r[2].startswith("type:")]
            if own:
                return own[:1]
            return icons
        fixed = [r for r in refs if r[2] == ""]
        units = [r for r in refs if r[2] and not r[2].startswith("item:")]
        items = [r for r in refs if r[2].startswith("item:")]
        if KILL.search(text):
            exact = [r for r in units if not r[2].startswith("player:")]
            return exact or units or icons or fixed or items
        if RESCUE.search(text) and units:
            return units
        if GET.search(text):
            return items + [r for r in refs if tuple(r) in self._sources] if items else icons or units or fixed
        return icons or fixed or units or items


def uniq(ps):
    seen, out = set(), []
    for p in ps:
        k = (p[0] // 64, p[1] // 64, p[2])
        if k not in seen:
            seen.add(k)
            out.append(p)
    return out
