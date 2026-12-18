"""Word suggestions: prefix completion + simple correction, with learning."""
from __future__ import annotations

import json
import math
from pathlib import Path

from .config import data_home

DICT_DIR = Path(__file__).resolve().parent / "data" / "dict"


def _edits1(word: str, alphabet: str):
    splits = [(word[:i], word[i:]) for i in range(len(word) + 1)]
    deletes = [a + b[1:] for a, b in splits if b]
    transposes = [a + b[1] + b[0] + b[2:] for a, b in splits if len(b) > 1]
    replaces = [a + c + b[1:] for a, b in splits if b for c in alphabet]
    inserts = [a + c + b for a, b in splits for c in alphabet]
    return set(deletes + transposes + replaces + inserts)


class Dictionary:
    def __init__(self, lang: str, user_dir: Path | None = None, base_dir: Path | None = None,
                 downloaded: Path | None = None):
        self.lang = lang
        self.words: dict[str, float] = {}
        self.user: dict[str, int] = {}
        self.user_path = (user_dir or data_home()) / f"userdict-{lang}.json"
        base = (base_dir or DICT_DIR) / f"{lang}.txt"
        if base.exists():
            tokens = base.read_text(encoding="utf-8").split()
            n = len(tokens)
            for i, w in enumerate(tokens):
                self.words.setdefault(w.lower(), float(n - i) / n * 10)
        # large downloaded frequency list (see downloader.py): "word count" per line
        big = downloaded if downloaded is not None else data_home() / "dicts" / f"{lang}.txt"
        self.downloaded = 0
        if big.exists():
            rows = []
            for line in big.read_text(encoding="utf-8").splitlines():
                parts = line.split()
                if len(parts) == 2 and parts[1].isdigit():
                    rows.append((parts[0], int(parts[1])))
            if rows:
                top = math.log(max(c for _, c in rows) + 1)
                for w, c in rows:
                    sc = 10.0 * math.log(c + 1) / top
                    if sc > self.words.get(w, 0.0):
                        self.words[w] = sc
                self.downloaded = len(rows)
        try:
            self.user = {k: int(v) for k, v in json.loads(self.user_path.read_text(encoding="utf-8")).items()}
        except (FileNotFoundError, ValueError):
            self.user = {}
        self.alphabet = "".join(sorted({c for w in list(self.words) + list(self.user) for c in w if c.isalpha()}))
        self._all = None
        self._index = None

    def score(self, word: str) -> float:
        w = word.lower()
        return self.words.get(w, 0.0) + 3.0 * self.user.get(w, 0)

    def known(self, word: str) -> bool:
        w = word.lower()
        return w in self.words or w in self.user

    def all_words(self) -> list[str]:
        if self._all is None:
            self._all = list(set(self.words) | set(self.user))
        return self._all

    def index(self) -> dict:
        """(first letter, last letter) -> words; used by the gesture decoder."""
        if self._index is None:
            idx: dict = {}
            for w in self.all_words():
                if len(w) > 1:
                    idx.setdefault((w[0], w[-1]), []).append(w)
            self._index = idx
        return self._index

    def suggest(self, prefix: str, limit: int = 3) -> list[str]:
        if not prefix:
            return []
        p = prefix.lower()
        cands = {w for w in list(self.words) + list(self.user) if w.startswith(p) and w != p}
        ranked = sorted(cands, key=lambda w: (-self.score(w), len(w), w))[:limit]
        if len(ranked) < limit and len(p) >= 3 and not self.known(p):
            fixes = [w for w in _edits1(p, self.alphabet) if self.known(w) and w not in ranked]
            ranked += sorted(fixes, key=lambda w: -self.score(w))[: limit - len(ranked)]
        return [_match_case(prefix, w) for w in ranked]

    def correction(self, word: str):
        """Best correction for a finished unknown word (edit distance 1), or None."""
        if len(word) < 3 or self.known(word) or not word.isalpha():
            return None
        fixes = [w for w in _edits1(word.lower(), self.alphabet) if self.known(w)]
        if not fixes:
            return None
        best = max(fixes, key=self.score)
        return _match_case(word, best)

    def learn(self, word: str, save: bool = True):
        w = word.lower().strip("'-")
        if len(w) < 2 or not any(c.isalpha() for c in w) or any(c.isdigit() for c in w):
            return
        if w not in self.user and w not in self.words:
            self._all = None
            self._index = None
        self.user[w] = self.user.get(w, 0) + 1
        for c in w:
            if c.isalpha() and c not in self.alphabet:
                self.alphabet += c
        if save:
            self.save()

    def forget(self, word: str):
        self.user.pop(word.lower(), None)
        self.save()

    def save(self):
        self.user_path.parent.mkdir(parents=True, exist_ok=True)
        self.user_path.write_text(json.dumps(self.user, ensure_ascii=False), encoding="utf-8")


def _match_case(template: str, word: str) -> str:
    if template.isupper() and len(template) > 1:
        return word.upper()
    if template[:1].isupper():
        return word[:1].upper() + word[1:]
    return word
