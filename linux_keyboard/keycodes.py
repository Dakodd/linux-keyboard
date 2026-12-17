"""Linux evdev key codes (from <linux/input-event-codes.h>) and helpers.

Every key of an on-screen layout refers to a *physical* key position, exactly
like a hardware keyboard does. The compositor then translates the key code
with the active XKB layout. Characters that cannot be produced that way are
sent through the Unicode fallback of the backend.
"""

KEY = {
    "ESC": 1, "1": 2, "2": 3, "3": 4, "4": 5, "5": 6, "6": 7, "7": 8, "8": 9,
    "9": 10, "0": 11, "MINUS": 12, "EQUAL": 13, "BACKSPACE": 14, "TAB": 15,
    "Q": 16, "W": 17, "E": 18, "R": 19, "T": 20, "Y": 21, "U": 22, "I": 23,
    "O": 24, "P": 25, "LEFTBRACE": 26, "RIGHTBRACE": 27, "ENTER": 28,
    "LEFTCTRL": 29, "A": 30, "S": 31, "D": 32, "F": 33, "G": 34, "H": 35,
    "J": 36, "K": 37, "L": 38, "SEMICOLON": 39, "APOSTROPHE": 40, "GRAVE": 41,
    "LEFTSHIFT": 42, "BACKSLASH": 43, "Z": 44, "X": 45, "C": 46, "V": 47,
    "B": 48, "N": 49, "M": 50, "COMMA": 51, "DOT": 52, "SLASH": 53,
    "RIGHTSHIFT": 54, "KPASTERISK": 55, "LEFTALT": 56, "SPACE": 57,
    "CAPSLOCK": 58, "F1": 59, "F2": 60, "F3": 61, "F4": 62, "F5": 63,
    "F6": 64, "F7": 65, "F8": 66, "F9": 67, "F10": 68, "NUMLOCK": 69,
    "SCROLLLOCK": 70, "KP7": 71, "KP8": 72, "KP9": 73, "KPMINUS": 74,
    "KP4": 75, "KP5": 76, "KP6": 77, "KPPLUS": 78, "KP1": 79, "KP2": 80,
    "KP3": 81, "KP0": 82, "KPDOT": 83, "102ND": 86, "F11": 87, "F12": 88,
    "KPENTER": 96, "RIGHTCTRL": 97, "KPSLASH": 98, "SYSRQ": 99,
    "RIGHTALT": 100, "HOME": 102, "UP": 103, "PAGEUP": 104, "LEFT": 105,
    "RIGHT": 106, "END": 107, "DOWN": 108, "PAGEDOWN": 109, "INSERT": 110,
    "DELETE": 111, "MUTE": 113, "VOLUMEDOWN": 114, "VOLUMEUP": 115,
    "PAUSE": 119, "LEFTMETA": 125, "RIGHTMETA": 126, "COMPOSE": 127,
    "PLAYPAUSE": 164, "NEXTSONG": 163, "PREVIOUSSONG": 165,
    "BRIGHTNESSDOWN": 224, "BRIGHTNESSUP": 225, "PRINT": 210,
    "F13": 183, "F14": 184, "F15": 185, "F16": 186, "F17": 187, "F18": 188,
    "F19": 189, "F20": 190, "F21": 191, "F22": 192, "F23": 193, "F24": 194,
}

MODIFIER_CODES = {
    "shift": KEY["LEFTSHIFT"],
    "ctrl": KEY["LEFTCTRL"],
    "alt": KEY["LEFTALT"],
    "altgr": KEY["RIGHTALT"],
    "meta": KEY["LEFTMETA"],
}

# US (pc105) layout: character -> (key name, needs shift)
_US_UNSHIFTED = {
    "`": "GRAVE", "-": "MINUS", "=": "EQUAL", "[": "LEFTBRACE",
    "]": "RIGHTBRACE", "\\": "BACKSLASH", ";": "SEMICOLON", "'": "APOSTROPHE",
    ",": "COMMA", ".": "DOT", "/": "SLASH", " ": "SPACE", "\n": "ENTER",
    "\t": "TAB",
}
_US_SHIFTED = {
    "~": "GRAVE", "!": "1", "@": "2", "#": "3", "$": "4", "%": "5", "^": "6",
    "&": "7", "*": "8", "(": "9", ")": "0", "_": "MINUS", "+": "EQUAL",
    "{": "LEFTBRACE", "}": "RIGHTBRACE", "|": "BACKSLASH", ":": "SEMICOLON",
    '"': "APOSTROPHE", "<": "COMMA", ">": "DOT", "?": "SLASH",
}


def us_char_to_key(ch: str):
    """Return (evdev code, shift) for a character on the US layout, or None."""
    if len(ch) != 1:
        return None
    if "a" <= ch <= "z":
        return KEY[ch.upper()], False
    if "A" <= ch <= "Z":
        return KEY[ch], True
    if "0" <= ch <= "9":
        return KEY[ch], False
    if ch in _US_UNSHIFTED:
        return KEY[_US_UNSHIFTED[ch]], False
    if ch in _US_SHIFTED:
        return KEY[_US_SHIFTED[ch]], True
    return None


def code_of(name):
    """Resolve a key name ("ENTER", "KEY_ENTER", 28) to an evdev code."""
    if name is None:
        return None
    if isinstance(name, int):
        return name
    n = str(name).upper()
    if n.startswith("KEY_"):
        n = n[4:]
    return KEY.get(n)
