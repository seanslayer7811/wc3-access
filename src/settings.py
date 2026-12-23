"""Accessibility settings (Ctrl+F1), kept in data\\settings.json.

  Up / Down      the settings (Home / End: first / last)
  Left / Right   change the value (Shift: in bigger steps); Enter also changes the voice
  Escape, Ctrl+F1  close

Voice: the screen reader or the mod's own Windows voice (used anyway without a screen
reader). Speech rate and volume work with both voices for NVDA (speech.py sends NVDA the
text as SSML; 50 percent rate and 100 percent volume are NVDA as you set it). Another
screen reader (JAWS) keeps its own rate and volume: the menu says so.
"""
import json
import threading

import paths
from log import log

FILE = paths.data("settings.json")
DEFAULTS = {"voice": "reader", "rate": 50, "volume": 100, "cursor_sounds": 60}

VK_RETURN, VK_ESCAPE = 0x0D, 0x1B
VK_END, VK_HOME, VK_LEFT, VK_UP, VK_RIGHT, VK_DOWN = 0x23, 0x24, 0x25, 0x26, 0x27, 0x28
VK_F1 = 0x70
MIN_VOLUME = 10        # quieter and the menu itself could not be heard to turn it up
MENU_KEYS = (VK_RETURN, VK_ESCAPE, VK_END, VK_HOME, VK_LEFT, VK_UP, VK_RIGHT, VK_DOWN)

values = dict(DEFAULTS)
_lock = threading.Lock()


def load():
    try:
        with open(FILE, encoding="utf-8") as f:
            saved = json.load(f)
        for k, v in saved.items():
            if k in DEFAULTS and type(v) is type(DEFAULTS[k]):
                values[k] = v
    except FileNotFoundError:
        pass
    except Exception as e:
        log(f"settings not read: {e!r}")
    values["rate"] = max(0, min(100, values["rate"]))
    values["volume"] = max(MIN_VOLUME, min(100, values["volume"]))
    values["cursor_sounds"] = max(0, min(100, values["cursor_sounds"]))
    if values["voice"] not in ("reader", "windows"):
        values["voice"] = "reader"


def save():
    with _lock:
        try:
            with open(FILE, "w", encoding="utf-8") as f:
                json.dump(values, f, indent=1)
        except OSError as e:
            log(f"settings not saved: {e!r}")


load()


class Menu:
    """The settings menu. Opened and run on the key worker thread; wants() runs on the hook."""

    def __init__(self):
        self.open = False
        self.index = 0
        # (key, name): each entry's text comes from _value()
        self.items = [("voice", "Voice"), ("rate", "Speech rate"), ("volume", "Speech volume"),
                      ("cursor_sounds", "Map cursor sounds")]

    def wants(self, vk, ctrl, shift, alt):
        if alt:
            return False
        if vk == VK_F1 and ctrl and not shift:
            return True
        return self.open and not ctrl and vk in MENU_KEYS

    def _value(self, key):
        v = values[key]
        if key == "voice":
            return "screen reader" if v == "reader" else "Windows voice"
        if key == "cursor_sounds" and not v:
            return "off"
        return f"{v} percent"

    def _note(self, key):
        """Rate and volume do nothing with a screen reader other than NVDA: say so."""
        import speech
        if key in ("rate", "volume") and speech.using_reader() and not speech.reader_takes_settings():
            return ", for the Windows voice only"
        return ""

    def line(self, with_place=True):
        key, name = self.items[self.index]
        text = f"{name}, {self._value(key)}{self._note(key)}"
        if with_place:
            text += f", {self.index + 1} of {len(self.items)}"
        return text

    def key(self, vk, ctrl, shift):
        import speech
        if vk == VK_F1 and ctrl:
            if self.open:
                self.close()
            else:
                self.open = True
                speech.speak("Accessibility settings. " + self.line())
                log("SETTINGS open")
            return
        n = len(self.items)
        if vk in (VK_UP, VK_DOWN):
            self.index = (self.index + (1 if vk == VK_DOWN else -1)) % n
        elif vk == VK_HOME:
            self.index = 0
        elif vk == VK_END:
            self.index = n - 1
        elif vk == VK_ESCAPE:
            self.close()
            return
        elif vk in (VK_LEFT, VK_RIGHT, VK_RETURN):
            self.change(1 if vk != VK_LEFT else -1, shift)
            speech.speak(self.line(with_place=False))
            return
        speech.speak(self.line())

    def change(self, step, big):
        import speech
        key = self.items[self.index][0]
        if key == "voice":
            values["voice"] = "windows" if values["voice"] == "reader" else "reader"
        else:
            old = values[key]
            low = MIN_VOLUME if key == "volume" else 0
            values[key] = max(low, min(100, old + step * (20 if big else 5)))
            if values[key] == old:
                return
        if key == "cursor_sounds":
            import tones
            tones.step(0.5, 0.0, "low", "yours", values[key])     # how loud it is now
            save()
            log(f"SETTINGS {key} = {values[key]}")
            return
        speech.apply()
        save()
        log(f"SETTINGS {key} = {values[key]}")

    def close(self):
        import speech
        self.open = False
        speech.speak("Menu closed")
        log("SETTINGS closed")
