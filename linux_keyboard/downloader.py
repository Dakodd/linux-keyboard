"""Automatic download of large word-frequency dictionaries.

Source (default): FrequencyWords by Hermit Dave — 50k most frequent words per
language from OpenSubtitles (code MIT, word lists CC-BY-SA-4.0). Lists are
downloaded to ~/.local/share/linux-keyboard/dicts/<lang>.txt as
"word count" lines, after filtering out numbers and fragments.
"""
from __future__ import annotations

import os
import re
import time

from PyQt6.QtCore import QObject, QUrl, pyqtSignal
from PyQt6.QtNetwork import QNetworkAccessManager, QNetworkReply, QNetworkRequest

from .config import data_home

DEFAULT_URL = "https://raw.githubusercontent.com/hermitdave/FrequencyWords/master/content/2018/{lang}/{lang}_50k.txt"
_WORD = re.compile(r"^[^\W\d_]+(?:['’-][^\W\d_]+)*$", re.UNICODE)
# one-letter words that are real words; other single letters are noise in subtitle lists
SINGLE = {"en": "ai", "ru": "явсиокуаж", "uk": "явзіоуйа", "de": "", "fr": "aày"}


def dict_dir():
    return data_home() / "dicts"


def dict_path(lang):
    return dict_dir() / f"{lang}.txt"


def clean_wordlist(text: str, lang: str, limit: int = 50000) -> list[tuple[str, int]]:
    """Parse 'word count' lines, keep real words only (lowercased, merged)."""
    counts: dict[str, int] = {}
    singles = SINGLE.get(lang, "")
    for line in text.splitlines():
        parts = line.split()
        if len(parts) != 2 or not parts[1].isdigit():
            continue
        w = parts[0].lower()
        if not _WORD.match(w):
            continue
        if len(w) == 1 and w not in singles:
            continue
        counts[w] = counts.get(w, 0) + int(parts[1])
    ranked = sorted(counts.items(), key=lambda kv: -kv[1])
    return ranked[:limit]


def offline() -> bool:
    return bool(os.environ.get("LINUX_KEYBOARD_OFFLINE"))


class DictionaryDownloader(QObject):
    finished = pyqtSignal(str, int)       # lang, number of words
    failed = pyqtSignal(str, str)

    def __init__(self, cfg, parent=None):
        super().__init__(parent)
        self.cfg = cfg
        self.net = QNetworkAccessManager(self)
        self.active: dict[str, QNetworkReply] = {}
        self.state: dict[str, str] = {}

    def status(self, lang) -> str:
        if lang in self.active:
            return "downloading…"
        p = dict_path(lang)
        if p.exists():
            n = sum(1 for _ in p.open(encoding="utf-8"))
            return f"{n} words (downloaded {time.strftime('%Y-%m-%d', time.localtime(p.stat().st_mtime))})"
        return self.state.get(lang, "built-in list only")

    def ensure(self, langs, force=False):
        """Download dictionaries for ``langs`` that are missing (or all, with force)."""
        if offline() or not (force or self.cfg.get("auto_download_dictionaries")):
            return
        for lang in langs:
            if lang in self.active or (dict_path(lang).exists() and not force):
                continue
            self.start(lang)

    def start(self, lang):
        url = (self.cfg.get("dictionary_url") or DEFAULT_URL).format(lang=lang)
        req = QNetworkRequest(QUrl(url))
        req.setAttribute(QNetworkRequest.Attribute.RedirectPolicyAttribute,
                         QNetworkRequest.RedirectPolicy.NoLessSafeRedirectPolicy)
        req.setTransferTimeout(60000)
        reply = self.net.get(req)
        self.active[lang] = reply
        reply.finished.connect(lambda: self._done(lang, reply))

    def _done(self, lang, reply):
        self.active.pop(lang, None)
        reply.deleteLater()
        if reply.error() != QNetworkReply.NetworkError.NoError:
            self.state[lang] = f"download failed: {reply.errorString()}"
            self.failed.emit(lang, reply.errorString())
            return
        text = bytes(reply.readAll()).decode("utf-8", "replace")
        words = clean_wordlist(text, lang, int(self.cfg.get("dictionary_max_words")))
        if len(words) < 100:
            self.state[lang] = "download failed: not a word list"
            self.failed.emit(lang, "not a word list")
            return
        dict_dir().mkdir(parents=True, exist_ok=True)
        tmp = dict_path(lang).with_suffix(".tmp")
        tmp.write_text("".join(f"{w} {c}\n" for w, c in words), encoding="utf-8")
        tmp.replace(dict_path(lang))
        self.state[lang] = "ok"
        self.finished.emit(lang, len(words))
