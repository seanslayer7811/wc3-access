"""Enter menus in a match, as in DoW Access: the selected unit's command card as a list.

The command card is the 4 x 3 grid of buttons at the bottom right. Its buttons are read by
resting the mouse on each cell and reading the game's tooltip from memory: name, hotkey,
cost lines and description, exactly as the game writes them. A cell counts as a button when
the tooltip changes for it, or when the tooltip names the hotkey letter drawn on the cell.
Using an entry clicks its cell. When the card then shows only Cancel, the game waits for a
target: the scanner's pick (Enter) or a building spot (Ctrl+Down / Up, then Enter).
"""
import json
import math
import re
import threading
import time
from contextlib import contextmanager

import keys
import gamewin
import mouse
import speech
from campaign import build_time as campaign_time
import world as W
from log import log
import paths
from cursor import ORDER_CELLS

CARDS_FILE = "cards.json"


def _in_lines(hits):
    """[(rect, text)] top to bottom, and left to right on one line: the costs (gold, lumber,
    food) sit side by side with tops a hair apart ("160" and "40")."""
    rows = []
    for e in sorted(hits, key=lambda e: -e[0][2]):
        if rows and abs(rows[-1][0][0][2] - e[0][2]) < 0.005:
            rows[-1].append(e)
        else:
            rows.append([e])
    return [e for row in rows for e in sorted(row, key=lambda e: e[0][1])]
# The buttons every unit has on the same cells: named before a tooltip is read.
COMMON_BUTTONS = {((0, 0), "M"): "Move", ((1, 0), "S"): "Stop", ((2, 0), "H"): "Hold Position",
                  ((3, 0), "A"): "Attack", ((0, 1), "P"): "Patrol", ((3, 2), "ESC"): "Cancel"}

CELL_X0, CELL_DX = 0.636, 0.0435      # cell centres on the 0.8 x 0.6 interface
CELL_Y0, CELL_DY = 0.113, 0.044
LEARN = ("learn ", "naucz si\u0119 ", "nauka ")     # a hero skill's button (English, Polish)
REQUIRES = ("requires", "wymagania")     # the requirements line (English, Polish)
LEVEL_TAG = re.compile(r"\s*[-\u2013]?\s*\[(?:Level|poziom) (\d+)\]\.?", re.I)
LEVEL_OFF = lambda t: re.sub(r"\s*[-\u2013]?\s*\[(?:Level|poziom) (?:\d+|%d)\]\.?", "", t or "",
                              flags=re.I).strip().lower()
HOTKEY = re.compile(r"\(\|[cC][0-9a-fA-F]{8}(.+?)\|[rR]\)")
VK_ESCAPE, VK_RETURN = 0x1B, 0x0D


def tooltip_zone(r):
    bottom, left, top, right = r
    return 0.49 < left < 0.62 and 0.13 < bottom < 0.5 and right <= 0.81


def letter_cell(r):
    bottom, left = r[0], r[1]
    if not (0.6 < left < 0.78 and 0.02 < bottom < 0.135 and r[2] - r[0] < 0.015):
        return None
    c = round((left - 0.622) / CELL_DX)
    rr = round((0.120 - bottom) / CELL_DY)
    if 0 <= c < 4 and 0 <= rr < 3:
        return c, rr
    return None



def _dashes(text):
    """A tooltip's dashes said as words: "Level 1 - Reveals" -> "Level 1: Reveals",
    "11 - 12 damage" -> "11 to 12 damage", any other " - " a comma."""
    text = re.sub(r"(Level \d+)\s*-\s*", r"\1: ", text)
    text = re.sub(r"(\d)\s*-\s*(\d)", r"\1 to \2", text)
    return text.replace(" - ", ", ")


class CardMenu:
    """Mixed into Match: uses self.world, self._screen(), self.say(), self.pick, ..."""

    def card_init(self):
        self.menu_items = None       # the open menu's entries, or None
        self.menu_index = 0
        self.menu_title = ""
        self.menu_sub = False        # the open card is a sub-card the game left Escape for
        self.sub_parent = None       # the entry that opened that sub-card
        self.menu_actions = None     # for a menu of the mod's own orders: what each entry does
        self.targeting = None        # the button that waits for a target
        self.use_outcome = {}        # (card, button) -> "same": it kept the card (train, research)
        self.spots = []
        self.spot_note = ""          # said with the first spot: where the spots are
        self.spot_index = -1
        self.card_lock = threading.RLock()   # held while the mouse rests on the card's cells
        self.card_abort = False
        self.card_cache = {}         # (selection name, sub-card) -> entries read before
        self.button_at = {}          # (cell, hotkey letter) -> an entry read on any card
        self._load_cards()
        self.tip_fonts = set()       # font strings that have shown tooltips
        self.tip_wait = 0.12         # how long an empty cell is watched
        self.tip_slowest = 0.0
        # Unit types whose buttons the game's data named wrong (a custom map's own units):
        # their menus come from the game's tooltips in memory. With several, the whole match.
        self.data_off = set()
        self.data_off_all = False
        self._read_lettered = False  # the last card read had hotkey letters
        self.menu_token = 0          # changes when a menu opens or closes
        self.menu_reading = False
        self.gather_sent = {}        # worker addr -> when the mod sent it to gather
        self.menu_shop = None        # the shop whose card is open
        self.menu_building = None    # your building whose card is open (its queue first)
        self.queues = {}             # building addr -> {"items": [...], "end": when the first is done}
        self.queue_lock = threading.RLock()  # the click, news and key threads all change it
        self.queue_pending = {}      # building addr -> when a Train / Research click was made

    @contextmanager
    def mouse_hold(self):
        """The mouse for a click: a card read in the background stops first."""
        self.card_abort = True
        with self.card_lock:
            self.card_abort = False
            yield

    # ------------------------------------------------------------ geometry
    def cell_point(self, c, r):
        left, top, w, h, u, x0 = self._screen()
        return x0 + (CELL_X0 + CELL_DX * c) * u, top + h - (CELL_Y0 - CELL_DY * r) * u

    def _tooltip(self):
        hits = [(a, r, t) for a, r, t in self.world.texts_now() if tooltip_zone(r)]
        self.tip_fonts.update(a for a, _, _ in hits)
        lines = _in_lines([(r, t) for _, r, t in hits])
        return [W.strip_colours(t) if i else t for i, (_, t) in enumerate(lines)]

    def _tip_title(self):
        """The tooltip's first line, from the fonts that showed tooltips before (fast)."""
        if not self.tip_fonts:
            t = self._tooltip()
            return t[0] if t else ""
        lines = [(r, t) for _, r, t in self.world.texts_of(self.tip_fonts) if tooltip_zone(r)]
        if not lines:
            return ""
        return max(lines, key=lambda e: (e[0][2], -e[0][1]))[1]

    def _letter_cells(self):
        """The cells that hold a button now: the game draws its hotkey letter on each."""
        out = set()
        for _, r, t in self.world.texts_now():
            cell = letter_cell(r)
            if cell and t.strip():
                out.add(cell)
        return out

    def _letters(self):
        """{cell: the hotkey letter the game draws on it} for the card now."""
        out = {}
        for _, r, t in self.world.texts_now():
            cell = letter_cell(r)
            t = W.strip_colours(t).strip()
            if cell and t and not t.isdigit():   # a number is a level or charge badge
                out[cell] = t.upper()
        return out

    def _on_card(self, e):
        """True when the game's card shows this entry's button now (its hotkey letter is on
        its cell); None when the entry has no letter to check by."""
        (c, r), _, hk, _ = e
        if not hk or len(hk) != 1:
            return None
        return self._letters().get((c, r)) == hk.upper()

    def _tooltip_for(self, letter):
        """The tooltip whose title has this hotkey letter: the game keeps old tooltips' texts
        in hidden frames, and one of them can sit above the one shown now."""
        hits = [(r, t) for _, r, t in self.world.texts_now() if tooltip_zone(r)]
        lines = [t for _, t in _in_lines(hits)]
        for i, t in enumerate(lines):
            m = HOTKEY.search(t)
            if m and W.strip_colours(m.group(1)).strip().upper() == letter:
                return [t] + [W.strip_colours(x) for x in lines[i + 1:]]
        return None

    def _hover_letter(self, c, r, letter, wait):
        """Rests the mouse on a cell until the tooltip of its button (its hotkey letter)
        shows: (title line, all lines), or None."""
        mouse.move(*self.cell_point(c, r))
        t0 = time.time()
        while time.time() - t0 < wait:
            time.sleep(0.01)
            tip = self._tooltip_for(letter)
            if tip:
                time.sleep(0.012)
                again = self._tooltip_for(letter)
                if again == tip:
                    return tip
        return None

    def _hover(self, c, r, last, wait=None, scan=True, letter=""):
        if letter and len(letter) == 1:
            tip = self._hover_letter(c, r, letter, wait or self.tip_wait)
            if tip:
                return tip
        return self._hover_any(c, r, last, wait, scan)

    def _hover_any(self, c, r, last, wait=None, scan=True):
        """Rests the mouse on a cell: (title line, all lines) of a new tooltip, or None.
        wait: how long to watch for it (a tooltip after an empty cell comes late: the game
        waits a moment before it shows one); scan: then look through all texts once."""
        mouse.move(*self.cell_point(c, r))
        t0 = time.time()
        wait = self.tip_wait if wait is None else wait
        while time.time() - t0 < wait:
            time.sleep(0.006)
            first = self._tip_title()
            if first and first != last:
                took = time.time() - t0
                if took > self.tip_slowest and wait == self.tip_wait:
                    self.tip_slowest = took
                    self.tip_wait = max(0.06, min(0.12, 2.5 * took))
                # The game fills the tooltip over a frame or two: take it when two reads agree
                # and its first line is a title, not a cost number.
                tip = self._tooltip()
                for _ in range(8):
                    time.sleep(0.012)
                    again = self._tooltip()
                    if again == tip and tip and not W.strip_colours(tip[0]).strip().isdigit():
                        break
                    tip = again
                else:
                    return None
                return tip if tip[0] != last else None
        if not scan:
            return None
        # Nothing in the texts that showed tooltips before (a new match makes new ones):
        # one look through all texts, which also learns the new ones.
        tip = self._tooltip()
        if tip and tip[0] != last and not W.strip_colours(tip[0]).strip().isdigit():
            time.sleep(0.012)
            again = self._tooltip()
            if again == tip:
                return tip
        return None

    def _entry(self, c, r, tip):
        m = HOTKEY.search(tip[0])
        hk = m.group(1) if m else ""
        title = W.strip_colours(HOTKEY.sub("", tip[0])).strip()
        return (c, r), title, hk, tip[1:]

    def untitled(self, items):
        """The entries read without their title line (no hotkey in it) on a card with hotkey
        letters: the game drew the title with a text the mod has not found yet, and the
        first line read was the description."""
        if not self._read_lettered:
            return []
        return [e for e in items if e[0] is not None and not e[2]]

    def read_card(self, on_entry=None, covered=False):
        """covered: the game's data already named every lettered button (the menu is
        complete without the tooltips; they only check it)."""
        items, whole = self._read_card(on_entry)
        missing = whole and items and 2 * len(self.untitled(items)) >= len(items)
        if (not items and whole) or missing:
            # In a new or restarted match the game can draw its tooltips with new text
            # objects in memory the mod has not searched yet. First a quick text-only
            # search (about a second); then, only if that finds nothing and the menu needs
            # the tooltips, all memory (a few seconds of hard work: online it slowed the
            # game). Online (Battle.net) it can find the descriptions but not the names.
            what = "names missing" if missing else "nothing read"
            if self.card_abort:
                return items, False
            if self.world.refresh_text_areas():
                log(f"CARD {what}: new text areas found, reading again")
            elif covered:
                log(f"CARD {what}: the game's data names every button; no memory search")
                return items, False
            else:
                log(f"CARD {what}: searching memory for the tooltip texts, then reading again")
                done = self.world.last_full
                self.world.want_full_now = True
                t0 = time.time()
                while self.world.last_full == done and time.time() - t0 < 15 and not self.card_abort:
                    time.sleep(0.1)
            if self.card_abort:
                return items, False
            self.tip_fonts = set()
            wait = self.tip_wait
            self.tip_wait = 0.35
            first_items = items
            try:
                items, whole = self._read_card(on_entry)
            finally:
                self.tip_wait = wait
            if missing and not items:
                items, whole = first_items, False
        return items, whole

    def _read_card(self, on_entry=None):
        """[(cell, title, hotkey, lines)] of the buttons on the card now, and whether all
        cells were read (a click stops it). Each cell is hovered; a button shows its tooltip
        at once, an empty cell shows none."""
        t0 = time.time()
        out = []
        last = ""
        whole = True
        if not self._screen():
            log("CARD the game's window is minimized or hidden")
            return out, False
        # The cells with a hotkey letter hold buttons: each is watched until its tooltip
        # shows (late after an empty cell). The others get a quick look, in case a button
        # has no letter.
        letter_of = self._letters()
        letters = set(letter_of)
        self._read_lettered = bool(letters)
        # With letters, only the buttons are visited, one after another: the game shows a
        # tooltip at once when the mouse comes from another button (only the first waits).
        cells = ([(c, r) for r in range(3) for c in range(4) if (c, r) in letters] if letters
                 else [(c, r) for r in range(3) for c in range(4)])
        with self.card_lock:
            self.card_abort = False
            for c, r in cells:
                if self.card_abort:
                    whole = False
                    break
                if letters:
                    tip = self._hover(c, r, last, wait=0.8 if not out else max(0.25, self.tip_wait),
                                      letter=letter_of.get((c, r), ""))
                else:
                    tip = self._hover(c, r, last)
                if not tip:
                    continue
                last = tip[0]
                out.append(self._entry(c, r, tip))
                if on_entry:
                    on_entry(out[-1])
            self._park_mouse()
        log(f"CARD {1000 * (time.time() - t0):.0f} ms{'' if whole else ' (stopped)'}"
            f" {len(letters)} lettered: " +
            "; ".join(f"{c}{r} {t} [{k}]" for (c, r), t, k, _ in out))
        return out, whole

    def probe(self, c, r):
        """The title of the button on one cell, or "" (about 50 ms)."""
        with self.card_lock:
            self._park_mouse()
            time.sleep(0.02)
            tip = self._hover(c, r, "")
            self._park_mouse()
        return self._entry(c, r, tip)[1] if tip else ""

    # ------------------------------------------------------------ reading a card into the menu
    def show_card(self, key, title, sub, shop=None):
        """Opens the menu on the card now drawn. A card read before is said at once and read
        again behind; a new one is said from its first button while the rest is read."""
        self.menu_token += 1
        token = self.menu_token
        self.menu_shop = shop             # a shop's card: each button says if you can buy it
        self.menu_sub = sub
        self.menu_title = title
        self.menu_actions = None
        self.menu_index = 0
        cached = self.card_cache.get(key)
        lets = self._settled_letters()
        base = None
        # The game's own data names every button at once (buttons.py): by the selected
        # unit's type, the cell and the hotkey letter drawn on it.
        named, fill, check, guess = self._from_data(key, lets, shop)
        guessed = False
        lettered = {tuple(c) for c, k in lets.items() if len(k) == 1}
        covered = bool(lettered) and lettered <= {tuple(c) for c in named}
        if lets and (not cached or not self._card_fits(cached, lets)):
            # Not read yet, or the card changed (a new unit to train): its buttons at once
            # from their hotkey letters, the game's data and what was read before; the read
            # adds the rest. A card that changed under a button (Battle Stations, Stand Down)
            # is still that unit's: its own buttons read before name the ones it shares.
            base = self._from_letters(lets, (cached or []) + (self.card_cache.get((key[0], "")) or []),
                                      named)
            if cached:
                log(f"CARD {key[0]} changed since it was read: letters {sorted(lets.values())}")
            cached = None
        elif not lets and not cached and fill:
            base = []                     # no letters found at all: the data's buttons alone
        elif not lets and not cached and guess:
            # No letters found yet (the first menu of a match: the game drew them where the
            # mod had not searched): the buttons this unit most likely has, from the data, at
            # once. The read behind replaces them with the card as the game shows it.
            base = [guess[c] for c in sorted(guess, key=lambda c: (c[1], c[0]))]
            guessed = True
        if fill:
            # Buttons the data says this card always has, whose letters were not found
            # (online the game made some after the mod's last memory search).
            if base is not None:
                base = self._with_fill(base, fill)
            elif cached:
                cached = self._with_fill(cached, fill)
        qe = self.queue_entry() if not sub and shop is None else None
        pre = [qe] if qe else []
        log(f"CARD open {key[0]}/{key[1]}: {len(lets)} letters, kept {len(cached or [])}, "
            f"from letters {len(base or [])}, from data {len(named)} named + {len(fill)} unlettered"
            + (f", {len(guess)} likely (no letters yet)" if guessed else ""))
        if cached and lets and not any(k == "ESC" for k in lets.values()):
            # Kept with Cancel (read while the building worked): not on the card now.
            cached = [e for e in cached if (e[2] or "").upper() != "ESC"] or cached
        if cached or base:
            self.menu_items = pre + list(cached or base)
            self.say(f"{title}. {self.menu_line()}" if title else self.menu_line(), remember=False)
        elif pre:
            self.menu_items = list(pre)
            self.say(f"{title}. {self.menu_line()}" if title else self.menu_line(), remember=False)
        else:
            self.menu_items = []
            self.say(f"{title}" if title else "Menu", remember=False)
        self.menu_reading = True

        def first(e):
            self._learn_button(e, key[0])
            if cached or token != self.menu_token or self.menu_items is None:
                return
            if base:
                # The read names a button shown from its letter: in its place.
                for i, x in enumerate(self.menu_items):
                    if x[0] is not None and tuple(x[0]) == tuple(e[0]):
                        e = self._keep_name(e, x)
                        self.menu_items[i] = e
                        if i == self.menu_index and x[1] != e[1]:
                            # The one you are on was only "Button, key P": its name now.
                            speech.speak(self.menu_line(), interrupt=False)
                        break
                else:
                    self.menu_items.append(e)
                return
            self.menu_items.append(e)
            if len(self.menu_items) == 1:
                speech.speak(self.menu_line(), interrupt=False)

        def work():
            try:
                items, whole = self.read_card(first, covered)
            except Exception as e:
                import traceback
                log(f"CARD read failed: {e!r} {traceback.format_exc()}")
                items, whole = [], False
                if token == self.menu_token and self.menu_items is not None and not self.menu_items:
                    self.menu_items = None
                    self.say("Could not read the buttons; press Enter again", remember=False)
            finally:
                self.menu_reading = False
            if check and items:
                self._check_data(check, items)
            if whole and items and self.untitled(items):
                # Names still missing: shown with the names known from the hotkey letters,
                # and not kept (a later read, after the next memory search, names them).
                log(f"CARD {len(self.untitled(items))} names missing; not kept")
                shown = {tuple(x[0]): x for x in (base or []) if x[0] is not None}
                items = [self._keep_name(e, shown.get(tuple(e[0]))) for e in items]
                whole = False
                if token == self.menu_token and self.menu_items is not None:
                    have = {tuple(x[0]) for x in self.menu_items if x[0] is not None}
                    self.menu_items = self._with_fill(
                        list(self.menu_items), {tuple(e[0]): e for e in items if tuple(e[0]) not in have})
                    self.menu_index = min(self.menu_index, len(self.menu_items) - 1)
            if whole and items:
                self.card_cache[key] = items
                self._save_cards()
                if token == self.menu_token:
                    self.menu_read_token = token   # the menu's texts are as the game shows now
            if token != self.menu_token or self.menu_items is None:
                return
            if not items and whole and guessed:
                log("CARD no tooltips read; the data's likely buttons stay")
            elif not items and whole:
                self.menu_items = None
                self.say("No commands. Select one of your units first", remember=False)
            elif not items and not self.menu_items:
                # Stopped before a button was read (the game went to the background, or a
                # click took the mouse): never leave the menu waiting for buttons.
                self.menu_items = None
                self.say("Could not read the buttons; press Enter again", remember=False)
            elif (cached or pre or base) and whole:
                old_e = self.menu_items[self.menu_index] if self.menu_items else None
                cur = old_e[1] if old_e else ""
                try:
                    was = self.entry_text(old_e) if old_e and old_e[0] is not None else None
                except Exception:
                    was = None
                new = [e for e in self.menu_items[:1] if e[0] is None] + self._with_fill(items, fill)
                self.menu_items = new
                self.menu_index = next((i for i, e in enumerate(new) if e[1] == cur),
                                       min(self.menu_index, len(new) - 1))
                now_e = new[self.menu_index] if new else None
                if was is not None and now_e is not None and now_e[0] is not None and (
                        cached or LEVEL_OFF(now_e[1]) != LEVEL_OFF(cur)):
                    # A kept card that changed, or a name the data did not know (a skill's
                    # level, the next weapons upgrade): said again. The data's description
                    # worded a little differently from the tooltip is not news.
                    try:
                        if self.entry_text(now_e) != was:
                            # Read before, different now ("Cannot buy" then a hero came near):
                            # the button you are on again, as it is.
                            speech.speak(self.menu_line(), interrupt=False)
                    except Exception:
                        pass
        threading.Thread(target=work, name="card", daemon=True).start()

    @staticmethod
    def _keep_name(e, x):
        """A button read without its title (its first line is the description): the name and
        key from x (the entry shown from its hotkey letter), the read lines after it."""
        if e[2] or x is None or not x[2]:
            return e
        if x[3]:
            return x                      # named from the game's data: its costs and description
        return tuple(e[0]), x[1], x[2], [e[1]] + list(e[3])

    def _settled_letters(self, most=0.3):
        """The card's hotkey letters once the game has drawn all of it (a new card comes in
        over a frame or two: read too soon, it shows only its first buttons)."""
        lets = self._letters()
        t0 = time.time()
        while time.time() - t0 < most:
            time.sleep(0.03)
            again = self._letters()
            if again == lets:
                break
            lets = again
        return lets

    def _card_fits(self, entries, lets):
        """The entries read before are the card now: the same hotkey letters on the same
        cells."""
        had = {tuple(e[0]): (e[2] or "").upper() for e in entries if e[0] is not None}
        lettered = {c: k for c, k in had.items() if len(k) == 1}
        # Cancel (Escape, bottom right) comes and goes while the building works: not a
        # different card.
        return lettered == {c: k for c, k in lets.items() if len(k) == 1}

    def _card_kind(self, key):
        sub = (key[1] or "").lower()
        if sub == "build list" or sub.startswith(("build", "create")):
            return "build"
        if "hero abilit" in sub or sub.startswith("learn"):
            return "learn"
        return ""

    def _sel_tid(self, name):
        """The type id ("opeo") of the unit whose card is open, by the name the panel shows."""
        for t in (self.menu_shop, self.menu_building):
            if t is not None and t.name == name:
                return t.tid.decode("latin1")
        known = self.sel_known
        for t in (known[0] if known else []):
            if name in (t.name, self.hero_names.get(t.addr)):
                return t.tid.decode("latin1")
        book = self.campaign.book
        tid = book.tid_for(name) if book else None
        if tid:
            return tid
        for t in self.world.snapshot():
            if t.owner == self.me and name in (t.name, self.hero_names.get(t.addr)):
                return t.tid.decode("latin1")
        return None

    def _from_data(self, key, lets, shop):
        """({cell: entry} the game's data names for the lettered cells, {cell: entry} of the
        buttons it says the card always has, on cells with no letter found)."""
        book = self.campaign.book
        if not book or self.data_off_all:
            return {}, {}, None, {}
        try:
            tid = self._sel_tid(key[0])
            if not tid or tid in self.data_off:
                return {}, {}, None, {}
            kind = self._card_kind(key)
            oids = {}
            named = book.name_card(tid, kind, lets, oids)
            fill = {}
            if kind == "build":           # a build list always shows every building
                fill = {c: e for c, e in book.whole_card(tid, kind).items() if c not in lets}
                # A cell with a letter for something else is not free.
                fill = {c: (c,) + tuple(e[1:]) for c, e in fill.items()}
            guess = {}
            if not lets and kind == "" and shop is None and not key[1]:
                building = self.menu_building is not None or bool(
                    self.sel_known and len(self.sel_known[0]) == 1
                    and self.sel_known[0][0].kind == W.KIND_BUILDING)
                guess = book.likely_card(tid, building)
            return named, fill, (tid, oids), guess
        except Exception as e:
            log(f"CARD data names failed: {e!r}")
            return {}, {}, None, {}

    def _check_data(self, check, items):
        """The game's own tooltips against the names the data gave: a name the data does not
        know for that button means the map changed the unit (a custom game). That unit's
        menus then come from memory; after a few such units, the whole match's do."""
        tid, oids = check
        book = self.campaign.book
        if not book or tid in self.data_off:
            return
        for e in items:
            oid = oids.get(tuple(e[0])) if e[0] is not None else None
            if not oid or not e[2]:
                continue                  # not named by the data, or read without its title
            if LEVEL_OFF(e[1]) in book.titles(oid):
                continue
            self.data_off.add(tid)
            log(f"CARD the game's data named {tid} wrong at {tuple(e[0])}: {oid} is not "
                f"{e[1]!r}; its menus come from the game's tooltips now")
            if len(self.data_off) >= 3 and not self.data_off_all:
                self.data_off_all = True
                log("CARD the game's data is off for this map (its own units): every menu "
                    "comes from the game's tooltips in memory for this match")
            return

    @staticmethod
    def _with_fill(entries, fill):
        """entries and the fill's buttons on cells they do not hold, in card order (a queue
        line first)."""
        if not fill:
            return list(entries)
        head = [e for e in entries if e[0] is None]
        rest = [e for e in entries if e[0] is not None]
        have = {tuple(e[0]) for e in rest}
        rest += [e for c, e in fill.items() if c not in have]
        rest.sort(key=lambda e: (e[0][1], e[0][0]))
        return head + rest

    def _from_letters(self, lets, cached, named=None):
        """Entries for the card now from its hotkey letters: a button read before on that
        cell with that letter (this card's), else the one the game's data names there, else
        any card's, else the common ones (Move, Stop...), else "Button" with its key."""
        old = {(tuple(e[0]), (e[2] or "").upper()): e for e in cached or [] if e[0] is not None}
        out = []
        for r in range(3):
            for c in range(4):
                k = lets.get((c, r))
                if not k:
                    continue
                e = old.get(((c, r), k))
                if e is None and named:
                    e = named.get((c, r))
                if e is None:
                    seen = self.button_at.get(((c, r), k))
                    # Another card's button only when several cards have it there (Build,
                    # Move): a guess from one other card could name the wrong thing.
                    e = seen[0] if seen and len(seen[1]) >= 2 else None
                if e is None:
                    name = COMMON_BUTTONS.get(((c, r), k), "Button")
                    e = ((c, r), name, k, [])
                out.append(((c, r),) + tuple(e[1:]))
        return out

    def _learn_button(self, e, card):
        if e and e[0] is not None and e[2] and len(e[2]) == 1:
            k = (tuple(e[0]), e[2].upper())
            old = self.button_at.get(k)
            cards = old[1] if old and old[0][1] == e[1] else set()
            cards.add(card)
            self.button_at[k] = (e, cards)

    def _load_cards(self):
        try:
            with open(paths.data(CARDS_FILE), encoding="utf-8") as f:
                d = json.load(f)
            for k, entries in d.get("cards", {}).items():
                name, _, sub = k.partition("\x1f")
                if entries and 2 * sum(1 for e in entries if not e[2]) >= len(entries):
                    continue      # read without the names (descriptions as names): read again
                self.card_cache[(name, sub)] = [(tuple(e[0]), e[1], e[2], list(e[3])) for e in entries]
            for (name, _), entries in self.card_cache.items():
                for e in entries:
                    self._learn_button(e, name)
        except (OSError, ValueError, TypeError, IndexError):
            pass

    def _save_cards(self):
        try:
            d = {"cards": {f"{n}\x1f{s}": [[list(e[0]), e[1], e[2], list(e[3])] for e in v
                                            if e[0] is not None]
                           for (n, s), v in self.card_cache.items()}}
            tmp = paths.data(CARDS_FILE + ".tmp")
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump(d, f)
            import os
            os.replace(tmp, paths.data(CARDS_FILE))
        except OSError as e:
            log(f"CARD could not save the cards: {e!r}")

    def _park_mouse(self):
        left, top, w, h = self._screen()[:4]
        mouse.move(left + w / 2, top + h * 0.3)

    # ------------------------------------------------------------ the menu
    def entry_text(self, e):
        _, title, hk, lines = e
        if lines == [self.QUEUE_MARK]:
            return self.queue_line()
        if lines == [self.QUEUE_MARK + "head"]:
            b = self.menu_building
            q = self.queues.get(b.addr) if b is not None else None
            return self._head_text(q) if q and q["items"] else "Done"
        nums = [l.strip() for l in lines if l.strip().isdigit()]
        words = [_dashes(" ".join(l.split())) for l in lines if l.strip() and not l.strip().isdigit()]
        said = re.sub(r"\s*[-\u2013]?\s*\[(?:Level|poziom) (\d+)\]\.?", r", level \1", title, flags=re.I)
        if nums and self._is_spell(title):
            # A unit's own ability (Wind Walk): its number is the mana it takes.
            s = f"{said}, {nums[0]} mana" + (f", key {hk}" if hk else "")
            return s + ("".join(". " + w for w in words))
        cost = self.short_cost(self._costs(title, nums))
        s = said + (f", {cost}" if cost else "") + (f", key {hk}" if hk else "")
        if title.lower().startswith(LEARN):
            s += ". " + self.learn_state(e)
            words = [w for w in words if not w.lower().startswith(REQUIRES)]
        elif self.menu_shop is not None:
            s += ". " + self.buy_state(e)
            words = [w for w in words if not w.lower().startswith(REQUIRES + ("-",))
                     and "coming soon" not in w.lower() and "out of stock" not in w.lower()]
            return s + ("".join(". " + w.rstrip(".") for w in words))
        else:
            state = self.use_state(e)
            if state:
                s += ". " + state
                words = [w for w in words if not w.lower().startswith(REQUIRES + ("- ",))]
        return s + ("".join(". " + w for w in words))

    COST_VERBS = ("build ", "train ", "research ", "upgrade ", "summon ", "revive ", "hire ",
                  "purchase ", "learn ", "buy ", "sell ") + LEARN

    def _is_spell(self, title):
        """A button on a unit's card (not a building's, not a shop's) that makes or buys
        nothing: an ability, whose number is mana."""
        return self.menu_building is None and self.menu_shop is None and not self.menu_sub \
            and not title.lower().startswith(self.COST_VERBS)

    # ------------------------------------------------------------ shops
    SHOP_RANGE = 450             # how near a unit of yours must stand to buy (533 was too far)

    @staticmethod
    def short_cost(cost):
        """"90g, 1 food", "260g 70l": gold and lumber short, food after them."""
        gl = " ".join(f"{cost[k]}{k[0]}" for k in ("gold", "lumber") if cost.get(k))
        food = f"{cost['food']} food" if cost.get("food") else ""
        return ", ".join(p for p in (gl, food) if p)

    @staticmethod
    def _costs(title, nums):
        """{"gold": n, "lumber": n, "food": n} from a tooltip's numbers (gold, lumber, food,
        in that order; the game leaves out a cost of nothing)."""
        n = [int(x) for x in nums]
        if not n:
            return {}
        unit = title.lower().startswith(("hire", "summon", "train", "revive"))
        if len(n) == 1 and unit and n[0] <= 10:
            return {"food": n[0]}             # a free hero (your first one): only its food
        out = {"gold": n[0]}
        if len(n) >= 3:
            out["lumber"], out["food"] = n[1], n[2]
        elif len(n) == 2:
            out["food" if unit and n[1] <= 10 else "lumber"] = n[1]
        return out

    def _have(self):
        """Gold, lumber, food used and food cap now, from the top bar."""
        tb = {k: W.strip_colours(v) for k, v in self.world.top_bar().items()}
        num = lambda v: int(re.sub(r"\D", "", v) or 0)
        food = re.match(r"\s*(\d+)\s*/\s*(\d+)", tb.get("food", ""))
        return (num(tb.get("gold", "")), num(tb.get("lumber", "")),
                int(food.group(1)) if food else 0, int(food.group(2)) if food else 999)

    @staticmethod
    def _req_parts(text):
        """"- An Altar - Tier 2" -> ["an Altar", "Tier 2"]."""
        out = []
        for p in re.split(r"(?:^|\s)-\s+", text.strip()):
            p = " ".join(p.split()).strip(" -.")
            if p:
                out.append(re.sub(r"^(An|A|The) ", lambda m: m.group(1).lower() + " ", p))
        return out

    def learn_state(self, e):
        """A hero skill: "Can learn", or why not (no skill points, hero level needed)."""
        _, title, _, lines = e
        hero = self.my_hero_selected()
        info = W.hero_info(self.world.p, hero) if hero else None
        need = 0
        for l in (W.strip_colours(x) for x in lines):
            m = re.search(r"(?:hero\s+level|poziom\s+bohatera)\s*:?\s*(\d+)", l, re.I)
            if m and l.lower().lstrip("- ").startswith(REQUIRES + ("hero", "poziom")):
                need = max(need, int(m.group(1)))
        why = []
        if info and need and info[0] < need:
            why.append(f"needs hero level {need}, the hero is {info[0]}")
        elif not info and need:
            why.append(f"needs hero level {need}")
        if info and info[1] <= 0:
            why.append("no skill points")
        if why:
            return "Cannot learn: " + ", ".join(why)
        if info:
            return f"Can learn, {info[1]} skill point{'s' if info[1] != 1 else ''}"
        return "Can learn"

    def _cost_why(self, title, lines):
        """Why it can't be done now by costs and requirements: [reason], empty when it can."""
        why = []
        text = [W.strip_colours(l).strip() for l in lines]
        needs = []
        in_req = False
        for l in text:
            if l.lower().startswith(REQUIRES):
                in_req = True
                needs += self._req_parts(l.split(":", 1)[-1])
                continue
            if in_req and l.startswith("-"):
                needs += self._req_parts(l)
                continue
            in_req = False
        if needs:
            why.append("needs " + " and ".join(needs))
        cost = self._costs(title, [l for l in text if l.isdigit()])
        gold, lumber, used, cap = self._have()
        if cost.get("gold", 0) > gold:
            why.append(f"needs {cost['gold'] - gold} more gold")
        if cost.get("lumber", 0) > lumber:
            why.append(f"needs {cost['lumber'] - lumber} more lumber")
        if cost.get("food", 0) and used + cost["food"] > cap:
            why.append("not enough food")
        return why

    def use_state(self, e):
        """A button of yours that costs: "Can do", or why not; "" when it costs nothing."""
        _, title, _, lines = e
        text = [W.strip_colours(l).strip() for l in lines]
        if not any(l.isdigit() for l in text) and not any(l.lower().startswith(REQUIRES) for l in text):
            return ""
        why = self._cost_why(title, lines)
        return "Can do" if not why else "Cannot yet: " + ", ".join(why)

    def buy_state(self, e):
        """"can buy", or why not: costs, requirements, stock, who stands near the shop."""
        _, title, _, lines = e
        why = []
        text = [W.strip_colours(l).strip() for l in lines]
        needs = []
        in_req = False
        for l in text:
            if l.lower().startswith(REQUIRES):
                in_req = True
                needs += self._req_parts(l.split(":", 1)[-1])
                continue
            if in_req and l.startswith("-"):
                needs += self._req_parts(l)
                continue
            in_req = False
            if "coming soon" in l.lower() or "out of stock" in l.lower():
                why.append("not in stock yet")
        if not lines:
            return ""                         # not read yet: nothing to tell
        item = not title.lower().startswith(("hire", "summon", "revive", "reveal"))
        # The game's own "Nearby Patron": no one of yours close enough (it shows no price then).
        patron = any("patron" in n.lower() for n in needs)
        needs = [n for n in needs if "patron" not in n.lower()]
        if needs:
            why.append("needs " + " and ".join(needs))
        cost = self._costs(title, [l for l in text if l.isdigit()])
        gold, lumber, used, cap = self._have()
        if cost.get("gold", 0) > gold:
            why.append(f"needs {cost['gold'] - gold} more gold")
        if cost.get("lumber", 0) > lumber:
            why.append(f"needs {cost['lumber'] - lumber} more lumber")
        if cost.get("food", 0) and used + cost["food"] > cap:
            why.append("not enough food")
        if patron:
            why.append(f"no {'hero' if item else 'unit'} of yours beside the shop; "
                       "select one and press ] on the shop, the price shows once it is there")
            return "Cannot buy: " + ", ".join(why)
        shop = self.menu_shop
        near = [t for t in self.world.snapshot()
                if t.owner == self.me and t.kind != W.KIND_BUILDING
                and t.dist(shop.x, shop.y) < self.SHOP_RANGE]
        if item and not any(t.tid[:1].isupper() for t in near):
            why.append("no hero of yours near the shop")
        elif not near:
            why.append("no unit of yours near the shop")
        return "Can buy" if not why else "Cannot buy: " + ", ".join(why)

    def open_menu(self):
        if not self._screen():
            return
        p = self.pick
        if p is not None and p.kind == W.KIND_OBJECTIVE:
            if p.tid in (b"strt", b"gone", b"home"):
                self.say({b"strt": "A start position", b"gone": "Its gold mine collapsed",
                          b"home": "Your main, no gold mine"}[p.tid] +
                         ", no building to use: End moves the camera there", remember=False)
                return
            self.say_objective(p)
            return
        if p is not None and p.owner == W.NEUTRAL_PASSIVE and p.kind == W.KIND_BUILDING and not p.is_mine \
                and self.is_shop(p):
            self.open_shop_menu()
            return
        if p is not None and (p.owner != self.me or p.kind in (W.KIND_ITEM, W.KIND_TREE)):
            self.open_pick_menu()
            return
        if self.pick is not None and self.pick.owner == self.me and self.pick.kind != W.KIND_ITEM:
            if not gamewin.in_front():
                self.say("The game is not in front", remember=False)
                return
            # Selected and checked by name: a plain click can land on a building next to it.
            # Already selected (the panel shows it): no click at all.
            known = self.sel_known
            already = (known and len(known[0]) == 1 and known[0][0].addr == self.pick.addr
                       and known[1] == self._panel_sig())
            if not already and not self.select_unit(self.pick, box_first=self.pick.kind != W.KIND_BUILDING):
                why = ("the mod is still finding the camera; try again in a moment"
                       if not self.world.camera() else "try again")
                self.say(f"Could not select the {self.pick.name}; {why}", remember=False)
                return
        name = self.selected_name()
        u = getattr(self, "unverified", None)
        if not name and u and self.pick is not None and u[0] == self.pick.addr and time.time() - u[2] < 30:
            # Selected a moment ago, but the panel's texts are not known yet (searched for in
            # the background): the menu is the pick's.
            name = u[1]
        if not name:
            self.say("No commands. Select one of your units first", remember=False)
            return
        b = self.pick
        if b is None or b.owner != self.me or b.name != name:
            # The menu is the selected building's, not the pick's: that building (the one
            # the mod selected, else the only one of yours with that name).
            known = self.sel_known
            mine = [t for t in self.world.snapshot() if t.owner == self.me
                    and t.kind == W.KIND_BUILDING and t.name == name]
            sel = [t for t in (known[0] if known and len(known[0]) == 1 else [])
                   if t.kind == W.KIND_BUILDING and t.name == name]
            b = sel[0] if sel else mine[0] if len(mine) == 1 else None
        self.menu_building = (b if b is not None and b.owner == self.me and b.kind == W.KIND_BUILDING
                              and b.name == name else None)
        if self.menu_building is not None:
            self.queue_sync(b.addr)
        self.show_card((name, ""), f"{name} menu", sub=False)

    SHOP_WORDS = ("merchant", "tavern", "laboratory", "mercenary", "market", "shipyard",
                  "roost", "shop", "vendor", "trader", "emporium", "goblin", "vault", "bazaar")

    def is_shop(self, t):
        """A neutral building that sells or hires (a Gnoll Hut, a Fountain, a Waygate don't)."""
        n = t.name.lower()
        return any(w in n for w in self.SHOP_WORDS)

    def open_shop_menu(self):
        """A shop, the tavern, a goblin laboratory, a mercenary camp: selected with a click and
        its buttons read like your own building's (what it sells, its heroes, their costs).
        Enter buys or hires; the game wants one of your units (an item: a hero) near it."""
        t = self.pick
        if not self.fog_view(t).seen:
            # In the fog the game can't select it: no camera move, no click.
            self.say(f"The {t.name} is in the fog; send a unit there to see its goods", remember=False)
            self.open_pick_menu(quiet=False)
            return
        if not self.click_pick(right=False, quiet=True):
            return
        name, ok = "", False
        for _ in range(10):
            time.sleep(0.03)
            ok, _said = self.panel_is(t)
            name = self.selected_name()
            if ok:
                break
        if not ok and not name and self.world.refresh_text_areas():
            for _ in range(10):
                time.sleep(0.03)
                ok, _said = self.panel_is(t)
                name = self.selected_name()
                if ok:
                    break
        if not ok:
            log(f"SHOP {t.name}: the panel says {name!r}")
            why = ("it is in the fog; send a unit there to see its goods" if not t.seen
                   else "try again")
            self.say(f"Could not select the {t.name}, {why}", remember=False)
            self.open_pick_menu(quiet=False)
            return
        self.show_card((name, ""), f"{name}", sub=False, shop=t)

    def open_pick_menu(self, index=0, quiet=False):
        """Enter on something not yours: orders for what you have selected, given there."""
        t = self.pick
        self.menu_shop = None             # not a shop's card
        self.menu_building = None
        acts = []
        if t.kind == W.KIND_TREE or t.is_mine:
            acts.append(("Gather with the nearest idle worker", self.gather_idle))
            acts.append(("Gather with all idle workers", lambda: self.gather_idle(every=True)))
            smart = "Gather with your selection (right click)"
        elif t.kind == W.KIND_OBSTACLE:
            # A gate or rocks: the attack order on it (a right click only walks there).
            acts.append((f"Attack the {t.name.lower()}, key A",
                         lambda: self.pick_order(ord("A"), "Attack")))
            smart = "Right click: move there"
        elif t.kind == W.KIND_ITEM:
            smart = "Pick it up (right click)"
        elif t.owner == W.NEUTRAL_PASSIVE:
            smart = "Right click: move there, or use it"
        else:
            smart = "Attack it (right click)"
        acts += [(smart, self.pick_right_click),
                 ("Attack move there, key A", lambda: self.pick_order(ord("A"), "Attack")),
                 ("Move there, key M", lambda: self.pick_order(ord("M"), "Move")),
                 ("Patrol there, key P", lambda: self.pick_order(ord("P"), "Patrol")),
                 ("Camera there", self.camera_to_pick)]
        self.menu_token += 1
        self.menu_actions = [a for _, a in acts]
        self.menu_items = [(None, title, "", []) for title, _ in acts]
        self.menu_index = min(index, len(acts) - 1)
        self.menu_sub = False
        if not quiet:
            self.say(f"{t.name}: {self.menu_line()}", remember=False)

    def _gather_workers(self, target, things):
        """(idle workers that can gather at the target, or None and what to say)."""
        from match import GATHERERS
        gold = target.kind != W.KIND_TREE
        cant = b"ugho" if gold else b"uaco"      # ghouls take only lumber, acolytes only gold
        now = time.time()
        idle = [t for t in things if t.owner == self.me and t.tid in GATHERERS and not t.busy
                and t.tid != cant and now - self.gather_sent.get(t.addr, 0) > 5]
        if not idle:
            return None, "No idle workers"
        if gold:
            # Wisps mine only an Entangled Gold Mine, Acolytes only a Haunted one, and no
            # one mines a mine another player has built on.
            cover = [t for t in things if t.tid in (b"egol", b"ugol") and t.dist(target.x, target.y) < 200]
            if any(t.owner != self.me for t in cover):
                return None, "Another player has built on this gold mine"
            have = {t.tid for t in cover}
            need = {b"ewsp": b"egol", b"uaco": b"ugol"}
            usable = [t for t in idle if need.get(t.tid) is None or need[t.tid] in have]
            if not usable:
                kind = idle[0].tid
                return None, ("Entangle this gold mine first: Tree of Life, Entangle Gold Mine" if kind == b"ewsp"
                              else "Haunt this gold mine first: an Acolyte builds a Haunted Gold Mine on it"
                              if kind == b"uaco" else "No idle worker can mine here")
            idle = usable
        return sorted(idle, key=lambda t: t.dist(target.x, target.y)), ""

    def _workers_state(self):
        from match import GATHERERS
        return {t.addr: (t.busy, t.order) for t in self.world.snapshot()
                if t.owner == self.me and t.tid in GATHERERS}

    def _who_took(self, before, idle):
        """The previously idle workers that took the last order, and busy ones re-ordered."""
        for _ in range(12):
            time.sleep(0.04)
            now = self._workers_state()
            took = [a for a in idle if now.get(a, (False,))[0]]
            moved = [a for a, st in now.items() if a not in idle and a in before
                     and st[0] and st != before[a]]
            if took or moved:
                return took, moved
        return [], []

    def _right_click_target(self, target):
        keep = self.pick
        self.pick = target
        try:
            return self.click_pick(right=True, quiet=True)
        finally:
            self.pick = keep

    def _send_worker(self, w, target, idle):
        """One more idle worker to the target: the nearest one selected with a click (a
        tight drag box when a building takes the click), right click on the target. Who
        took the order is read back; when no idle worker did, the game's own idle worker
        key (F8, one idle worker) is used once. Returns the workers that went."""
        from match import GATHERERS
        crowd = any(t.addr != w.addr and t.owner == self.me and t.tid in GATHERERS
                    and t.dist(w.x, w.y) < 90 for t in self.world.snapshot())
        if crowd and w.tid != b"ugho":
            took = self._send_by_idle_key(w, target, idle)
            if took:
                return took
        before = self._workers_state()
        if self.select_unit(w, box_first=False):
            if not self._right_click_target(target):
                return []
            took, moved = self._who_took(before, idle)
            if moved:
                log(f"GATHER a busy worker took the order: {[hex(a) for a in moved]}")
            if took:
                return took
        if w.tid == b"ugho" or crowd:
            return []                         # ghouls are not on the idle worker button
        return self._send_by_idle_key(w, target, idle)

    def _idle_button(self):
        """The screen point of the game's idle worker button (above the minimap; it shows
        while a worker idles, with their count), or None."""
        sc = self._screen()
        if not sc:
            return None
        left, top, w, h, u, x0 = sc
        for _, r, t in self.world.texts_now():
            if r[1] < 0.06 and 0.16 < r[0] < 0.2 and t.strip().isdigit():
                return x0 + (r[1] + r[3]) / 2 * u, top + h - (r[0] + r[2]) / 2 * u
        return None

    def _send_by_idle_key(self, w, target, idle):
        """The game's idle worker button: it selects exactly one idle worker."""
        before = self._workers_state()
        p = self._idle_button()
        if not p or not self.tap(*p):
            return []
        log(f"CLICK idle worker button at {p[0]:.0f},{p[1]:.0f}")
        time.sleep(0.12)
        if not self.panel_is(w)[0]:
            log(f"GATHER the idle button selected {self.selected_name()!r}, not a {w.name}")
            return []
        if not self._right_click_target(target):
            return []
        took, moved = self._who_took(before, idle)
        log(f"GATHER with the idle button: took {[hex(a) for a in took]}, busy moved {[hex(a) for a in moved]}")
        return took

    def _gather_all(self, target):
        """Every idle worker at once: drag boxes around them (as for the army: none around a
        busy worker or another unit), then one right click on the target. The workers that
        went, or [] (then they go one by one)."""
        idle, _ = self._gather_workers(target, self.world.snapshot())
        if not idle or len(idle) < 2:
            return []
        addrs = {t.addr for t in idle}

        def avoid():
            return [o for o in self.world.snapshot() if o.owner == self.me and not o.hidden
                    and o.kind in (W.KIND_GROUND, W.KIND_AIR, 1) and o.addr not in addrs]
        before = self._workers_state()
        with self.mouse_hold():
            got, _ = self._army_pass(idle, first=True, avoid=avoid)
        if not got:
            return []
        if not self._right_click_target(target):
            return []
        took, _ = self._who_took(before, addrs)
        if took and len(took) < len(addrs):
            time.sleep(0.1)                   # the rest turn busy a moment later
            now = self._workers_state()
            took = [a for a in addrs if now.get(a, (False,))[0]]
        for a in took:
            self.gather_sent[a] = time.time()
        log(f"GATHER all at once: {len(took)} of {len(addrs)} went")
        return took

    def gather_idle(self, every=False):
        """One more idle worker to the picked gold mine or trees, the nearest first; every:
        all of them, one by one. The menu stays open, so Enter again adds the next."""
        target = self.pick
        if target is None:
            self.say("Nothing picked", remember=False)
            return
        index = self.menu_index
        what = "gold" if target.kind != W.KIND_TREE else "lumber"
        went = []
        why = ""
        if every:
            went = self._gather_all(target)
        for _ in range(12):
            idle, why = self._gather_workers(target, self.world.snapshot())
            if not idle:
                break
            took = self._send_worker(idle[0], target, {t.addr for t in idle})
            if not took:
                why = ("The mod is still finding the camera; try again in a moment"
                       if not self.world.camera() else
                       f"Could not select an idle {idle[0].name}; no order given")
                break
            for a in took:
                self.gather_sent[a] = time.time()
            went += took
            log(f"GATHER {len(took)} went to {target.name} {target.x:.0f},{target.y:.0f}")
            if not every:
                break
        if went:
            left, _ = self._gather_workers(target, self.world.snapshot())
            n = len(left or [])
            names = {t.addr: t.name for t in self.world.snapshot()}
            who = names.get(went[0], "Worker") if len(went) == 1 else f"{len(went)} workers"
            self.say(f"{who} {'gathers' if len(went) == 1 else 'gather'} {what}, "
                     f"{self.where(target.x, target.y)}. {n if n else 'No'} idle "
                     f"{'worker' if n == 1 else 'workers'} left", remember=False)
        else:
            self.say(why or "No idle workers", remember=False)
        self.pick = target
        self.open_pick_menu(index=index, quiet=True)

    def _order_at_pick(self, vk, title):
        # The camera to the pick first: a minimap click once the game waits for a target
        # would be the order itself, at the ground there.
        t = self.pick
        if t is not None and (t.is_mine or t.kind in (W.KIND_TREE, W.KIND_ITEM) or (
                t.owner == W.NEUTRAL_PASSIVE and t.kind == W.KIND_BUILDING)):
            # Something that can't be attacked (a gold mine, trees, a shop): the order on
            # the ground beside it, on your side ("Attack" on the mine itself is refused:
            # "That target is invulnerable").
            d = math.hypot(self.main[0] - t.x, self.main[1] - t.y) or 1.0
            step = 320 if t.kind != W.KIND_ITEM else 120
            gx, gy = t.x + (self.main[0] - t.x) / d * step, t.y + (self.main[1] - t.y) / d * step
            if self.camera_to(gx, gy, near=120) is None:
                return
            self._own_key_at = time.time()
            keys.press(vk)
            time.sleep(0.05)
            self.targeting = title
            try:
                if self.click_ground(gx, gy, False, quiet=True):
                    self.say(f"{title}: beside the {t.name}, {self.where(t.x, t.y)}", remember=False)
            finally:
                self.targeting = None
            return
        if t is not None and (t.kind != W.KIND_OBJECTIVE or t.busy):
            if t.kind != W.KIND_OBJECTIVE:
                t = self.fog_view(t)
            if self.camera_to(t.x, t.y, near=120) is None:
                return
        self._own_key_at = time.time()   # the game's "Select Target" is not said then
        keys.press(vk)                   # the game's order key, then a click on the pick
        time.sleep(0.05)
        self.targeting = title
        try:
            self.click_pick(right=False)
        finally:
            self.targeting = None

    def build_key(self):
        """\\: an idle worker is selected (the game's own idle worker key) and its build list
        opens; with no idle worker, says so."""
        things = self.world.snapshot()
        from match import WORKERS
        workers = [t for t in things if t.owner == self.me and t.tid in WORKERS]
        if not workers:
            self.say("No workers", remember=False)
            return
        idle_n = self.idle_count()
        idle = [t for t in workers if not t.busy and not t.hidden]
        if not idle_n:
            self.say("No idle workers", remember=False)
            return
        # The game's idle worker button (where its count is drawn), else its key (F8): it
        # selects one, no click on the map.
        names = {t.name for t in workers}
        before = self.selected_name()
        name = ""
        for how in ("button", "F8"):
            if how == "button":
                p = self._idle_button()
                if not p or not self.tap(*p):
                    continue
            else:
                keys.press(0x77)
            for _ in range(12):
                time.sleep(0.03)
                name = self.selected_name()
                if name in names and self._single():
                    break
            if name in names:
                break
            log(f"BUILD idle worker {how} gave {name!r} (was {before!r}), {idle_n} idle")
        if name not in names:
            self.say("Could not select an idle worker", remember=False)
            return
        w = min(idle or workers, key=lambda t: t.dist(*self.main))
        w = next((t for t in idle if t.name == name), w)
        self.sel_name = name
        # The build button, without reading the whole card: the card read before, else the
        # button with the hotkey letter B (Build), else a read.
        cached = self.card_cache.get((w.name, ""))
        build = next((e for e in cached or [] if e[1].lower().startswith(("build", "create"))), None)
        if build is None:
            letters = self._letters()
            cell = next((c for c, l in letters.items() if l == "B"), None)
            if cell is not None:
                build = (cell, "Build", "B", [])
        if build is None:
            items = self.read_card()[0]
            build = next((e for e in items if e[1].lower().startswith(("build", "create"))), None)
        if not build:
            self.say(f"{w.name} has no build list", remember=False)
            return
        before = self._letters()
        if not self.tap(*self.cell_point(*build[0])):
            return
        log(f"CARD build list of {w.name} at cell {build[0]}")
        self.menu_items = []
        self.menu_title = w.name
        self.menu_actions = None
        self.sub_parent = build
        for _ in range(15):               # the game draws the build card: its letters change
            time.sleep(0.02)
            now = self._letters()
            if now and now != before:
                break
        self.show_card((w.name, "build list"), "Build list", sub=True)

    def menu_line(self):
        e = self.menu_items[self.menu_index]
        return f"{self.entry_text(e)}, {self.menu_index + 1} of {len(self.menu_items)}"

    def menu_key(self, vk, ctrl, shift):
        """Keys while a menu is open. True when used."""
        n = len(self.menu_items)
        if n == 0 and vk != VK_ESCAPE:
            self.say("Reading the buttons", remember=False)
            return True
        if vk in (0x26, 0x28):          # Up, Down
            self.menu_index = (self.menu_index + (1 if vk == 0x28 else -1)) % n
        elif vk == 0x24:
            self.menu_index = 0
        elif vk == 0x23:
            self.menu_index = n - 1
        elif vk == VK_ESCAPE:
            if self.menu_sub:
                keys.press(VK_ESCAPE)     # back out of the game's sub-card (Build Structure)
            self.menu_items = None
            self.menu_token += 1
            self.card_abort = True           # stop a read behind the menu
            self.say("Menu closed", remember=False)
            return True
        elif vk == VK_RETURN:
            if self.menu_actions:
                act = self.menu_actions[self.menu_index]
                self.menu_items = None
                self.menu_token += 1
                self.menu_actions = None
                act()
                return True
            self.use_entry(self.menu_items[self.menu_index])
            return True
        else:
            return False
        self.say(self.menu_line(), remember=False)
        return True

    def use_entry(self, e):
        """Clicks the entry's cell; then one other cell is looked at to tell what happened:
        the same card (trained, researched), a sub-card (Build Structure) or target mode."""
        if e[0] is None:
            self.open_queue_menu()
            return
        (c, r), title, hk, _ = e
        if self.menu_shop is not None:
            self._buy(e)
            return
        before = list(self.menu_items or [])
        if self.menu_sub and self._on_card(e) is False:
            # The game went back to the main card (a click, a new selection): the sub-card
            # first, else the click lands on another button.
            parent = self.sub_parent
            log(f"CARD sub-card gone ({self._letters()}); opening {parent[1] if parent else '?'} again")
            if parent is None or not self.tap(*self.cell_point(*parent[0])):
                self.say(f"{title} is not on the card now. Press Escape and open the menu again",
                         remember=False)
                return
            for _ in range(10):
                time.sleep(0.03)
                if self._on_card(e):
                    break
            else:
                self.say(f"{title} is not on the card now. Press Escape and open the menu again",
                         remember=False)
                return
        # A button still locked (it needs a building or a tier first): the game does nothing
        # with a click on it, so it is not pressed.
        locked = [w for w in self._cost_why(title, e[3]) if w.startswith("needs ") and " more " not in w] \
            if any(W.strip_colours(l).strip().lower().startswith(REQUIRES) for l in e[3]) else []
        # Only from this menu's own read (a card kept from before can be out of date).
        if locked and not title.lower().startswith(LEARN) \
                and getattr(self, "menu_read_token", None) == self.menu_token:
            self.say(f"{title}: cannot yet, {', '.join(locked)}", remember=False)
            return
        learn = title.lower().startswith(LEARN)
        hero = self.my_hero_selected() if learn else None
        info0 = W.hero_info(self.world.p, hero) if hero else None
        lets0 = self._letters()
        clicked = time.time()
        self._own_key_at = clicked
        if not self.tap(*self.cell_point(c, r)):
            return
        log(f"CARD use {title} at cell {c},{r}")
        b = self.menu_building
        if b is not None and not self.menu_sub and self._work_kind(title):
            self.queue_pending[b.addr] = clicked
            threading.Thread(target=self._queued, args=(b, title, clicked), name="queue",
                             daemon=True).start()
        if learn and info0:
            self._learned(e, hero, info0)
            return
        self.say(title, remember=False)
        key = (self.menu_title, title)
        if self.use_outcome.get(key) == "same":
            return                        # it kept the card before (train, research): no look
        if len(lets0) >= 2:
            # What the click did, by the hotkey letters on the buttons (no mouse rest): the
            # same letters: the same card; only Cancel left: the game waits for a target; new
            # letters: a sub-card.
            now = lets0
            t0 = time.time()
            while time.time() - t0 < 0.35:
                time.sleep(0.02)
                now = self._letters()
                if now != lets0:
                    time.sleep(0.03)          # a card is drawn over a frame or two
                    again = self._letters()
                    if again == now:
                        break
                    now = again
            real = {cl: l for cl, l in now.items() if cl != (3, 2)}
            new = {cl: l for cl, l in real.items() if lets0.get(cl) != l}
            log(f"CARD after {title}: letters {sorted(lets0.values())} -> {sorted(now.values())}")
            if real and not new:
                if now == lets0 and not title.lower().startswith(("upgrade to", "build", "cancel")):
                    self.use_outcome[key] = "same"
                return                        # the same card: trained, queued or researched
            if not real:
                if title.lower().startswith(("upgrade to", "research")):
                    return                    # the card shows only Cancel while it works
                self._wait_target(title, order=self._order_cell(c, r))
                return
            self.sub_parent = e
            self.show_card((self.menu_title.replace(" menu", ""), title), "", sub=True)
            return
        time.sleep(0.05)
        others = [x for x in before if x[0] != (c, r) and not x[1].lower().startswith("cancel")]
        probe = others[0] if others else None
        now = self.probe(*probe[0]) if probe else ""
        if probe and now == probe[1]:
            if not title.lower().startswith(("upgrade to", "build", "cancel")):
                self.use_outcome[key] = "same"
            return                        # the same card: trained, queued or researched
        if not now and self.probe(3, 2).lower().startswith("cancel"):
            self._wait_target(title, order=self._order_cell(c, r))   # only Cancel left: it waits for a target
            return
        # A different card: a sub-menu such as Build Structure.
        self.sub_parent = e
        self.show_card((self.menu_title.replace(" menu", ""), title), "", sub=True)

    # ------------------------------------------------------------ queues
    def _work_kind(self, title):
        """"unit", "research", "upgrade" (a building's next tier) for a button that queues
        work in a building, else ""."""
        t = title.lower()
        if t.startswith(("train ", "summon ")):
            return "unit"
        if t.startswith("revive "):
            return "revive"
        if t.startswith("research "):
            return "research"
        if t.startswith("upgrade to "):
            hit = (self.campaign.build_times or {}).get("tips", {}).get(
                re.sub(r"\s*[-\u2013]?\s*\[(?:Level|poziom) \d+\]\.?", "", t, flags=re.I).strip())
            return "upgrade" if hit and hit[0] in self.campaign.build_times.get("unit", {}) else "research"
        return ""

    @staticmethod
    def _work_name(title):
        t = re.sub(r"\s*[-\u2013]?\s*\[(?:Level|poziom) (\d+)\]\.?", r", level \1", title, flags=re.I)
        if t.lower().startswith("revive "):
            t = re.sub(r"^(.+?)\s+-\s+(.+)$", r"\2 the \1", t[7:].strip())   # "Jubei the Blademaster"
        return re.sub(r"^(train|summon|revive|research|upgrade to)\s+", "", t, flags=re.I).strip()

    def panel_work(self, texts=None):
        """("Training", seconds left) from the unit panel ("Training (4s)"), or None."""
        for _, r, t in (self.world.texts_now() if texts is None else texts):
            if 0.065 < r[0] < 0.1 and 0.3 < r[1] < 0.5:
                m = re.match(r"\s*([A-Za-z][A-Za-z ]*?)\s*\((?:(\d+)m\s*)?(\d+)s\)\s*$",
                             W.strip_colours(t))
                if m:
                    return m.group(1), int(m.group(2) or 0) * 60 + int(m.group(3))
        return None

    def _queued(self, b, title, clicked):
        """After a click on Train, Research or Upgrade: queued, unless the game said why
        not (not enough gold, food, the queue full) at once."""
        try:
            time.sleep(0.35)
            why = [m for t, m in list(getattr(self, "message_times", [])) if t >= clicked - 0.05
                   and re.search(r"not enough|queue|food|requires|cannot|can.t|unable|full|build more|continue unit production", m, re.I)]
            if why:
                log(f"QUEUE {title} not queued: {why[-1]}")
                return
            kind = self._work_kind(title)
            total = campaign_time(self.campaign.build_times, title)
            with self.queue_lock:
                q = self.queues.setdefault(b.addr, {"items": [], "end": None, "name": b.name})
                item = {"title": title, "name": self._work_name(title), "kind": kind,
                        "total": total, "id": self._qid(), "at": time.time()}
                if len(q["items"]) == 1 and not q["items"][0]["title"] \
                        and q["items"][0].get("at", 0) >= clicked - 0.05:
                    # The panel showed this very click before it was known: it is this one.
                    q["items"][0].update(title=title, name=item["name"], kind=kind,
                                         total=total or q["items"][0]["total"])
                elif len(q["items"]) < 7:             # a building queues 7 at most
                    q["items"].append(item)
                q["added"] = time.time()
                if len(q["items"]) == 1:
                    q["end"] = q["end"] or (time.time() + total if total else None)
                    q["started"] = clicked
                log(f"QUEUE {b.name}: {[i['name'] for i in q['items']]}")
            # The building's menu is open without its queue (it was idle): the queue at the
            # top now, the place you are on kept.
            items = self.menu_items
            if items is not None and self.menu_building is b and not self.menu_sub \
                    and self.menu_shop is None and not any(e[0] is None for e in items):
                qe = self.queue_entry()
                if qe:
                    self.menu_items = [qe] + list(items)
                    self.menu_index += 1
        finally:
            if self.queue_pending.get(b.addr) == clicked:
                del self.queue_pending[b.addr]
        self.queue_sync(b.addr)

    def _guess_work(self, building, left, label):
        """What a building works on that the mod did not queue (the game's own keys): the
        one button on its card that takes at least this long, else unknown. (name, kind,
        total) or (label, "", 0)."""
        cached = self.card_cache.get((building, "")) or []
        cands = []
        for e in cached:
            title = e[1] if e[0] is not None else ""
            kind = self._work_kind(title) if title else ""
            if not kind:
                continue
            if label.lower().startswith("train") != (kind in ("unit", "revive")):
                continue
            total = campaign_time(self.campaign.build_times, title)
            if total and total + 1 >= left:
                cands.append((self._work_name(title), kind, total))
        just = [c for c in cands if abs(c[2] - left) <= 1.5]
        if len({c[2] for c in just}) == 1 and len({c[0] for c in just}) == 1:
            return just[0]                    # seen as it started: its full time
        if len({c[2] for c in cands}) == 1:
            names = {c[0] for c in cands}
            return (cands[0][0] if len(names) == 1 else label.lower()), cands[0][1], cands[0][2]
        return label.lower(), "unit" if label.lower().startswith("train") else "", 0

    def queue_sync(self, addr, texts=None, name=None):
        """The panel shows the selected building's work ("Training (12s)"): the first item's
        time from it. When that time jumps back up, the first item is done and the next one
        has started (the ready news may have said so already)."""
        if name is None:
            name = self.selected_name()
        work = self.panel_work(texts)
        with self.queue_lock:
            self._queue_sync(addr, name, work, texts)

    def _queue_sync(self, addr, name, work, texts):
        q = self.queues.get(addr)
        if q and name != q["name"]:
            return
        now = time.time()
        if (q is None or not q["items"]) and now - self.queue_pending.get(addr, 0) < 1.0:
            return                            # a click is being checked: it adds the item
        if work is None:
            if q and q["items"] and texts is not None and now - q.get("added", 0) > 1.0:
                # Selected and idle: what is left in the model is done (or was cancelled).
                # Only work the panel showed is said done: a click the game ignored (a button
                # still locked) never started.
                while q["items"]:
                    first = q["items"][0]
                    if not first.get("seen"):
                        log(f"QUEUE {first['name']} at the {name}: never shown working, dropped")
                    self._queue_done(addr, quiet=first["kind"] != "research"
                                     or (q["end"] or 0) > now + 3 or not first.get("seen"))
                    q = self.queues.get(addr)
                    if not q:
                        break
            return
        left = work[1]
        if q is None or not q["items"]:
            nm, kind, total = self._guess_work(name, left, work[0])
            q = self.queues.setdefault(addr, {"items": [], "end": None, "name": name})
            q["items"] = [{"title": "", "name": nm, "kind": kind, "total": total, "id": self._qid(),
                           "at": now}]
            q["started"] = now
            q.pop("last_left", None)
        head = q["items"][0]
        last, last_id = q.get("last_left"), q.get("last_id")
        if last is not None and last_id == head["id"] and left > last + 1.5:
            # The time went back up: the first one is done, the next one shows now.
            self._queue_done(addr, quiet=head["kind"] != "research")
            q = self.queues.get(addr)
            if not q or not q["items"]:
                nm, kind, total = self._guess_work(name, left, work[0])
                q = self.queues.setdefault(addr, {"items": [], "end": None, "name": name})
                q["items"] = [{"title": "", "name": nm, "kind": kind, "total": total,
                               "id": self._qid(), "at": now}]
                q["started"] = now
            head = q["items"][0]
        head["seen"] = True                   # the panel shows it working
        if head["total"] and left > head["total"] + 2:
            head["total"] = 0                 # not what the model thought: no percent for it
        q["end"] = now + left
        q["last_left"], q["last_id"] = left, head["id"]

    def _qid(self):
        self._qn = getattr(self, "_qn", 0) + 1
        return self._qn

    def _queue_done(self, addr, quiet=False):
        """The first item is done: research is said here (units are said ready by the news,
        a building's upgrade by its new name); the next one starts."""
        with self.queue_lock:
            self._queue_done_locked(addr, quiet)

    def _queue_done_locked(self, addr, quiet):
        q = self.queues.get(addr)
        if not q or not q["items"]:
            return
        it = q["items"].pop(0)
        q["started"] = time.time()
        if not quiet:
            if it["kind"] == "research":
                speech.speak(f"{it['name']} researched", interrupt=False)
                log(f"NEWS {it['name']} researched")
            elif it["kind"] == "revive":
                nm = re.sub(r"^(.+?)\s+-\s+(.+)$", r"\2 the \1", it["name"])  # (older names)
                speech.speak(f"{nm} revived", interrupt=False)
                log(f"NEWS {nm} revived")
        if q["items"]:
            nxt = q["items"][0]["total"]
            q["end"] = time.time() + nxt if nxt else None
        else:
            self.queues.pop(addr, None)

    def queue_tick(self, things, ready=(), upgraded=()):
        """Four times a second with the news: units ready and buildings upgraded take their
        item off its queue; research is done when its time is up."""
        with self.queue_lock:
            self._queue_tick(things, ready, upgraded)

    def _queue_tick(self, things, ready, upgraded):
        alive = {t.addr: t for t in things}
        now = time.time()
        for t in ready:
            best = None
            for a, q in list(self.queues.items()):
                b = alive.get(a)
                if b is not None and q["items"] and q["items"][0]["kind"] in ("unit", "", "revive") \
                        and q["items"][0]["name"].lower() in (t.name.lower(), "training",
                                                              self.hero_names.get(t.addr, "").lower()):
                    if best is None or t.dist(b.x, b.y) < t.dist(alive[best].x, alive[best].y):
                        best = a
            if best is not None:
                self._queue_done(best, quiet=True)
        for a in upgraded:
            q = self.queues.get(a)
            if q and q["items"] and q["items"][0]["kind"] == "upgrade":
                self._queue_done(a, quiet=True)
                if a in self.queues:
                    self.queues[a]["name"] = alive[a].name if a in alive else self.queues[a]["name"]
        for a in list(self.queues):
            q = self.queues[a]
            if a not in alive:
                self.queues.pop(a, None)              # the building is gone
                continue
            if not q["items"]:
                self.queues.pop(a, None)
                continue
            it = q["items"][0]
            if q["end"] is None:
                if now - q.get("started", now) > 120:
                    self._queue_done(a, quiet=True)   # no time known and no word of it
                continue
            if now < q["end"]:
                continue
            if it["kind"] in ("research", "revive"):
                self._queue_done(a)
            elif now > q["end"] + 8:
                self._queue_done(a, quiet=True)   # no word of it: cancelled or held up

    def _head_text(self, q):
        """"Footman, 40 percent, 12 seconds left": the first item, how far it is."""
        it = q["items"][0]
        head = it["name"] or "working"
        if q["end"] is not None:
            now = time.time()
            left = max(0, round(q["end"] - now))
            if it["total"]:
                pct = max(0, min(99, round(100 * (1 - (q["end"] - now) / it["total"]))))
                head += f", {pct} percent"
            head += f", {left} second{'s' if left != 1 else ''} left"
        return head

    def queue_text(self, addr):
        """"Footman, 40 percent, 12 seconds left. Then 2 Rifleman, Defend", or ""."""
        q = self.queues.get(addr)
        if not q or not q["items"]:
            return ""
        head = self._head_text(q)
        rest = {}
        for x in q["items"][1:]:
            rest[x["name"]] = rest.get(x["name"], 0) + 1
        if rest:
            head += ". Then " + ", ".join(f"{n} {k}" if n > 1 else k for k, n in rest.items())
        return head

    def queue_count_text(self, addr):
        """For the scanner's line: "3 in queue: Footman, 40 percent", or ""."""
        q = self.queues.get(addr)
        if not q or not q["items"]:
            return ""
        it = q["items"][0]
        head = it["name"] or "working"
        if q["end"] is not None and it["total"]:
            pct = max(0, min(99, round(100 * (1 - (q["end"] - time.time()) / it["total"]))))
            head += f", {pct} percent"
        return f"{len(q['items'])} in queue: {head}"

    QUEUE_MARK = "\x00queue"

    def queue_entry(self):
        b = self.menu_building
        if b is None or not self.queue_text(b.addr):
            return None
        return (None, "Queue", "", [self.QUEUE_MARK])

    def queue_line(self):
        """The queue entry as it is now (it changes while the menu is open)."""
        b = self.menu_building
        q = self.queues.get(b.addr) if b is not None else None
        if not q or not q["items"]:
            return "Queue: empty"
        n = len(q["items"])
        return f"Queue, {n} {'thing' if n == 1 else 'things'}: {self.queue_text(b.addr)}"

    def open_queue_menu(self):
        """The building's queue: each item with how far it is; the last one can be cancelled
        (the game's Escape cancels the last queued)."""
        b = self.menu_building
        q = self.queues.get(b.addr) if b is not None else None
        if not q or not q["items"]:
            self.say("The queue is empty", remember=False)
            return
        acts, titles = [], []
        for i, it in enumerate(q["items"]):
            titles.append("" if i == 0 else f"{it['name']}, waiting")
            acts.append(lambda: self.open_queue_menu())
        titles.append(f"Cancel the last one, {q['items'][-1]['name']}, key Escape")
        acts.append(self._queue_cancel_last)
        self.menu_token += 1
        self.menu_actions = acts
        self.menu_items = [(None, t, "", [self.QUEUE_MARK + "head"] if i == 0 else [])
                           for i, t in enumerate(titles)]
        self.menu_index = 0
        self.menu_sub = False
        self.say(f"Queue of the {b.name}: {self.menu_line()}", remember=False)

    def _queue_cancel_last(self):
        b = self.menu_building
        q = self.queues.get(b.addr) if b is not None else None
        if not q or not q["items"]:
            self.say("The queue is empty", remember=False)
            return
        if self.selected_name() != q["name"]:
            self.say(f"The {q['name']} is not selected now; open its menu again", remember=False)
            return
        keys.press(VK_ESCAPE)
        with self.queue_lock:
            if not q["items"]:
                return
            it = q["items"].pop()
            if not q["items"]:
                self.queues.pop(b.addr, None)
        log(f"QUEUE cancelled {it['name']} at the {b.name}")
        n = len(q["items"])
        self.say(f"Cancelled {it['name']}. " + (f"{n} in the queue" if n else "The queue is empty"),
                 remember=False)
        if n:
            self.open_queue_menu_quiet()

    def game_escape(self):
        """Escape went to the game (no menu of the mod's open): with your building selected
        the game cancels the last thing in its queue; the mod's queue follows."""
        if self.menu_items is not None or self.targeting is not None:
            return
        known = self.sel_known
        if not (known and len(known[0]) == 1 and known[0][0].kind == W.KIND_BUILDING
                and known[0][0].owner == self.me):
            return
        b = known[0][0]
        if self.selected_name() != b.name:
            return
        with self.queue_lock:
            q = self.queues.get(b.addr)
            if not q or not q["items"]:
                return
            it = q["items"].pop()
            if not q["items"]:
                self.queues.pop(b.addr, None)
        n = len(q["items"])
        log(f"QUEUE the game's Escape cancelled {it['name']} at the {b.name}")
        speech.speak(f"Cancelled {it['name']}" + (f", {n} in the queue" if n else ""), interrupt=False)

    def open_queue_menu_quiet(self):
        b = self.menu_building
        q = self.queues.get(b.addr) if b is not None else None
        if not q or not q["items"]:
            self.menu_items = None
            return
        titles = [""] + \
                 [f"{it['name']}, waiting" for it in q["items"][1:]] + \
                 [f"Cancel the last one, {q['items'][-1]['name']}, key Escape"]
        self.menu_token += 1
        self.menu_actions = [self.open_queue_menu] * (len(titles) - 1) + [self._queue_cancel_last]
        self.menu_items = [(None, t, "", [self.QUEUE_MARK + "head"] if i == 0 else [])
                           for i, t in enumerate(titles)]
        self.menu_index = len(titles) - 1
        self.menu_sub = False

    def _order_cell(self, c, r):
        """Move, Attack or Patrol: their cells on a unit's own card."""
        return (c, r) in ORDER_CELLS and not self.menu_sub and self.menu_building is None

    def _wait_target(self, title, order=False):
        """The game waits for a target (a building's place, a spell's target). order: a
        Move, Attack or Patrol button, whose walk is followed till it is done."""
        self.menu_items = None
        self.menu_token += 1
        self.targeting = LEVEL_TAG.sub("", title or "").strip() or title
        self.target_order = order
        self.make_spots()
        building = self.targeting.lower().startswith("build") or (
            self.menu_sub and not order and not self._is_spell(self.targeting))
        speech.speak("Pick a target: the arrows move the cursor, the scanner picks a thing, "
                     "Enter gives it there. "
                     + ("Control Down for a building spot. " if building else "")
                     + "Escape cancels.", interrupt=False)

    def _learned(self, e, hero, info0):
        """After a hero skill's click: learned (a skill point went) or not, and why."""
        name = re.sub(r"^(?:learn|naucz si\u0119|nauka)\s+", "",
                      re.sub(r"\s*[-\u2013]?\s*\[(?:Level|poziom) (\d+)\]\.?", r", level \1", e[1], flags=re.I),
                      flags=re.I)
        for _ in range(15):
            time.sleep(0.04)
            info = W.hero_info(self.world.p, hero)
            if info and info[1] < info0[1]:
                left = info[1]
                log(f"LEARN {name}, {left} points left")
                if left:
                    # The skills card stays up: read it again (the skill's next level).
                    self.say(f"Learned {name}. {left} skill point{'s' if left != 1 else ''} left",
                             remember=False)
                    self.menu_items = None
                    self.menu_token += 1
                else:
                    self.menu_items = None       # the game closes the skills card
                    self.menu_token += 1
                    self.say(f"Learned {name}. No skill points left", remember=False)
                return
        state = self.learn_state(e)
        log(f"LEARN {name} not taken: {state}")
        self.say(f"Not learned. {state}" if not state.startswith("Can") else f"{name}: nothing happened",
                 remember=False)

    def _buy(self, e):
        """A shop's button: clicked, then told by the gold and lumber whether it was bought."""
        (c, r), title, _, _ = e
        state = self.buy_state(e)
        g0, l0, _, _ = self._have()
        if not self.tap(*self.cell_point(c, r)):
            return
        log(f"SHOP use {title} at cell {c},{r} ({state})")
        for _ in range(12):
            time.sleep(0.05)
            g1, l1, _, _ = self._have()
            if (g1, l1) != (g0, l0):
                spent = ", ".join(f"{a} {k}" for k, a in (("gold", g0 - g1), ("lumber", l0 - l1)) if a > 0)
                self.say(f"Bought {title.split(' ', 1)[-1] if title.lower().startswith(('purchase', 'hire', 'summon')) else title}"
                         + (f", {spent}" if spent else ""), remember=False)
                return
        self.say(f"Not bought. {state}" if state != "Can buy" else f"{title}: nothing happened", remember=False)

    # ------------------------------------------------------------ targets
    LUMBER_DROPS = ("lumber mill", "war mill", "graveyard")

    SMALL_BUILDINGS = ("burrow", "farm", "ziggurat", "moon well", "tower", "shrine", "boneyard")
    BIG_BUILDINGS = ("great hall", "town hall", "necropolis", "tree of life", "fortress",
                     "keep", "castle", "stronghold", "halls of the dead", "black citadel")

    def _footprint(self):
        """The building being placed, in 32-unit squares a side (a little generous: a spot
        that fits a bigger one fits it too)."""
        name = (self.targeting or "").lower()
        if any(b in name for b in self.BIG_BUILDINGS):
            return 16
        if any(b in name for b in self.SMALL_BUILDINGS):
            return 8
        return 12

    def _fits(self, x, y):
        """The building fits the map's own ground there (not a cliff, water, a doodad or
        ground the map keeps unbuildable). Without the map's grid: True (spacing only)."""
        ok = self.world.buildable(x, y, self._footprint())
        return ok is not False

    def make_spots(self):
        """Building spots around the pick (or your main): free of buildings, gold mines and
        the trees you know. A lumber building's spots are by the trees: the ones your
        workers cut first, nearest them first."""
        things = self.world.snapshot()
        blockers = [(t.x, t.y, 380) for t in things if t.kind == W.KIND_BUILDING or t.is_mine]
        trees = self.world.known_trees(self.explored_at)
        blockers += [(x, y, 200) for x, y in trees]
        self.spot_note = ""
        if (self.targeting or "").lower().endswith(self.LUMBER_DROPS):
            if self._lumber_spots(blockers, trees):
                return
        p = self.pick
        mx, my = (p.x, p.y) if p is not None and p.kind == W.KIND_BUILDING and p.owner == self.me else self.main
        self.spot_from = (mx, my)
        spots = []
        for radius in (500, 650, 800, 950, 1100, 1300, 1500, 1750, 2000):
            for k in range(20):
                a = 2 * math.pi * (k + 0.5 * (radius // 150 % 2)) / 20
                x, y = mx + radius * math.cos(a), my + radius * math.sin(a)
                if all(math.hypot(bx - x, by - y) > r for bx, by, r in blockers) and self._fits(x, y) \
                        and all(math.hypot(x - ox, y - oy) > 220 for ox, oy in spots):
                    spots.append((x, y))
        spots = spots[:40]
        if self.world.pathing is None:
            log("SPOTS without the map's pathing grid: spacing only")
        self.spots = spots
        self.spot_index = -1

    def _lumber_spots(self, blockers, trees):
        """Spots for a lumber mill, war mill or graveyard next to the trees being cut (else
        the picked trees, else the trees nearest your main). True when there are some."""
        sites = [(g[2], g[3]) for g in self.gathering.values() if g[0] == "tree"]
        note = "by the trees your workers cut"
        p = self.pick
        if not sites and p is not None and p.kind == W.KIND_TREE:
            sites, note = [(p.x, p.y)], "by the picked trees"
        if not sites and trees:
            mx, my = self.main
            near = sorted(trees, key=lambda t: math.hypot(t[0] - mx, t[1] - my))[:1]
            sites, note = near, "by the trees nearest your main"
        if not sites:
            return False
        cands = []
        seen_cells = set()
        for sx, sy in sites:
            k = (int(sx // 256), int(sy // 256))
            if k in seen_cells:
                continue                   # several workers at the same trees
            seen_cells.add(k)
            for radius in (300, 400, 500, 650, 800):
                for i in range(16):
                    a = 2 * math.pi * i / 16
                    x, y = sx + radius * math.cos(a), sy + radius * math.sin(a)
                    # A mill is 4 by 4 cells: well clear of every tree, not only of its trunk.
                    if all(math.hypot(bx - x, by - y) > r for bx, by, r in blockers) and self._fits(x, y) and \
                            all(math.hypot(tx - x, ty - y) > 300 for tx, ty in trees
                                if abs(tx - x) < 400 and abs(ty - y) < 400):
                        d = min(math.hypot(x - tx, y - ty) for tx, ty in sites)
                        cands.append((d, x, y))
        cands.sort()
        spots = []
        for _, x, y in cands:
            if all(math.hypot(x - ox, y - oy) > 200 for ox, oy in spots):
                spots.append((x, y))
        if not spots:
            return False
        self.spots = spots[:24]
        self.spot_index = -1
        self.spot_from = sites[0]
        self.spot_note = note
        return True

    def target_key(self, vk, ctrl, shift):
        if vk == VK_ESCAPE:
            keys.press(VK_ESCAPE)
            self.targeting = None
            self.say("Cancelled", remember=False)
            return True
        if ctrl and vk in (0x26, 0x28):
            self.cur_on_pick = False
            if not self.spots:
                self.say("No free spot near your main", remember=False)
                return True
            self.spot_index = (self.spot_index + (1 if vk == 0x28 else -1)) % len(self.spots)
            x, y = self.spots[self.spot_index]
            sq = self.square_of(x, y) if self.grid() else None
            if sq:
                self.cur = sq                 # the cursor goes along (an arrow leaves the spot)
            note = f", {self.spot_note}" if self.spot_note and self.spot_index == 0 else ""
            self.say(f"Spot {self.spot_index + 1} of {len(self.spots)}, {self.where(x, y)}{note}", remember=False)
            return True
        if vk == VK_RETURN:
            if self.spot_index >= 0:
                if not self._place(shift):
                    return True               # the game still waits for a spot
            elif self.cur is not None and not self.on_target() and self.grid():
                units = self.ordered_units()
                x, y = self.cursor_point()
                name = self.square_name(*self.cursor_square())
                if self.click_ground(x, y, shift, quiet=True) is False:
                    return True               # not clicked: the game still waits
                self.say(f"{self.targeting} at {name}", remember=False)
                if getattr(self, "target_order", False) and not shift:
                    self.track_order(units, x, y, name, self.targeting)
            elif self.pick is not None:
                units = self.ordered_units() if getattr(self, "target_order", False) and not shift else []
                p = self.pick
                if p.kind != W.KIND_OBJECTIVE:
                    p = self.fog_view(p)
                elif not p.busy:
                    units = []                # an objective with no place known
                title = self.targeting
                if self.click_pick(right=False) and units:
                    self.track_order(units, p.x, p.y, self._place_name(p.x, p.y, p.name), title,
                                     self.breaks_words(p, title))
            else:
                self.say("Nothing picked", remember=False)
                return True
            self.targeting = None
            self.spot_index = -1
            return True
        return False

    def _place(self, shift):
        """Enter on a building spot: the click, then the game's answer. "Unable to build
        there" (a slope, a doodad, the map's own blocking): the next spots are tried, up to
        five. False while the game still waits for a spot."""
        building = (self.targeting or "").lower().startswith("build")
        for attempt in range(5 if building else 1):
            x, y = self.spots[self.spot_index]
            t0 = time.time()
            if self.click_ground(x, y, shift, quiet=building) is False:
                return False                  # not clicked: the game still waits for a spot
            if not building:
                return True
            # Placed: the worker's own buttons are back on the card (a refused spot leaves
            # the game waiting, with only Cancel). Shift keeps the building for the next.
            taken = None if shift else (lambda: len(set(self._letters()) - {(3, 2)}) >= 2)
            why = self._refused(t0, taken=taken)
            if not why:
                self.say(f"{self.targeting} placed" + (
                    f", {self.where(x, y)}: the game refused {attempt} spot{'s' if attempt > 1 else ''} before"
                    if attempt else ""), remember=False)
                return True
            if "build" not in why.lower():
                self.say(f"Not placed: {why}. Escape cancels", remember=False)
                return False
            log(f"PLACE spot {self.spot_index + 1} refused: {why}")
            self.spots.pop(self.spot_index)
            if not self.spots:
                break
            self.spot_index %= len(self.spots)
        self.spot_index = -1 if not self.spots else self.spot_index
        self.say(f"Could not place the {self.targeting.split(' ', 1)[-1]} at those spots. "
                 "Control Down for another spot, Escape cancels", remember=False)
        return False

    def _refused(self, t0, wait=0.6, taken=None):
        """The game's message refusing an order given at t0 ("Unable to build there.",
        "Not enough gold."), or "" when none came. taken: a check that the game took the
        order (its card back): then no more waiting."""
        words = ("unable", "can't", "cannot", "not enough", "must ", "too close", "blocked")
        end = t0 + wait
        while time.time() < end:
            time.sleep(0.03)
            for at, msg in reversed(self.message_times):
                if at < t0:
                    break
                if any(w in msg.lower() for w in words):
                    return msg.rstrip(".")
            if taken is not None and time.time() - t0 > 0.12 and taken():
                return ""
        if taken is not None and not taken():
            return "the game did not take the spot"
        return ""

    def click_ground(self, x, y, shift, quiet=False):
        p = self.project(x, y, self.ground_z(x, y))
        if not p or not self._on_view(*p, x, y):
            if self.camera_to(x, y) is None:
                return
            p = self.project(x, y, self.ground_z(x, y))
        if not p or not self._on_view(*p, x, y):
            self.say("Can't reach that spot on the screen", remember=False)
            return False
        if not self.tap(*p):
            return False
        log(f"CLICK ground {x:.0f},{y:.0f} at {p[0]:.0f},{p[1]:.0f}")
        if not quiet:
            self.say(f"{self.targeting or 'Order'} given", remember=False)
        return True
