"""Gesture (swipe / flow) typing decoder.

Score of a dictionary word for a finger path = shape + timing + frequency:

* **shape**: the path and the word's ideal path (polyline through its key
  centres) are resampled to the same number of points; mean distance in key
  widths (SHARK2-style location channel);
* **timing (dwell)**: places where the finger *pauses* (and sharp turns) are
  "key points". They are aligned in order with the word's letters (dynamic
  programming); a pause that matches no letter of the word costs a lot, a long
  pause on a doubled letter ("hello") is a bonus. So "top" wins over "tip"
  when the finger rested on O, although both have the same straight path;
* **frequency** prior from the dictionary.

Points may be (x, y) or (x, y, t) with t in seconds; without times only the
shape and the turns are used.
"""
from __future__ import annotations

import math

SAMPLES = 40
DWELL_RADIUS = 0.35      # key widths: finger counts as resting inside this radius
DWELL_MIN = 0.09         # seconds of rest that make a key point
TURN_ANGLE = 55.0        # degrees: sharper turns are key points
W_DWELL = 0.45           # weight of the timing channel in the score
W_FREQ = 0.08


def _xy(p):
    return (p[0], p[1])


def _length(points):
    return sum(math.dist(_xy(points[i - 1]), _xy(points[i])) for i in range(1, len(points)))


def resample(points, n=SAMPLES):
    """Resample a polyline to ``n`` equidistant points (times are dropped)."""
    pts = [_xy(p) for p in points]
    if not pts:
        return []
    if len(pts) == 1:
        return [pts[0]] * n
    total = _length(pts)
    if total == 0:
        return [pts[0]] * n
    step = total / (n - 1)
    out = [pts[0]]
    acc = 0.0
    prev = pts[0]
    i = 1
    while i < len(pts) and len(out) < n:
        cur = pts[i]
        d = math.dist(prev, cur)
        if acc + d >= step and d > 0:
            t = (step - acc) / d
            new = (prev[0] + t * (cur[0] - prev[0]), prev[1] + t * (cur[1] - prev[1]))
            out.append(new)
            prev = new
            acc = 0.0
        else:
            acc += d
            prev = cur
            i += 1
    while len(out) < n:
        out.append(pts[-1])
    return out


class KeyPoint:
    __slots__ = ("x", "y", "weight", "duration", "kind")

    def __init__(self, x, y, weight, duration=0.0, kind="dwell"):
        self.x, self.y, self.weight, self.duration, self.kind = x, y, weight, duration, kind

    def __repr__(self):
        return f"KeyPoint({self.kind} {self.x:.0f},{self.y:.0f} w={self.weight:.2f} {self.duration * 1000:.0f}ms)"


class GestureDecoder:
    def __init__(self, key_centers: dict, key_width: float):
        """``key_centers``: lowercase letter -> (x, y); ``key_width`` in the same units."""
        self.keys = key_centers
        self.kw = max(1.0, key_width)
        self._templates: dict[str, tuple] = {}

    # -------------------------------------------------------------- basics --
    def nearest(self, point, radius=1.1):
        return {c for c, p in self.keys.items() if math.dist(p, _xy(point)) <= radius * self.kw}

    def nearest_key(self, point):
        return min(self.keys, key=lambda c: math.dist(self.keys[c], _xy(point))) if self.keys else ""

    def template(self, word):
        pts = []
        last = None
        for ch in word:
            if ch != last:
                pts.append(self.keys[ch])
            last = ch
        return pts

    def _template_data(self, word):
        data = self._templates.get(word)
        if data is None:
            tpl = self.template(word)
            data = (tpl, resample(tpl) if len(tpl) > 1 else None, _length(tpl))
            self._templates[word] = data
        return data

    def is_gesture(self, path) -> bool:
        return len(path) >= 2 and _length(path) > 0.8 * self.kw

    # ---------------------------------------------------------- key points --
    def key_points(self, path) -> list[KeyPoint]:
        """Pauses (with duration) and sharp turns inside the path, in order."""
        kps: list[KeyPoint] = []
        timed = len(path[0]) > 2
        n = len(path)
        if timed:
            i = 0
            r = DWELL_RADIUS * self.kw
            while i < n:
                j = i
                while j + 1 < n and math.dist(_xy(path[j + 1]), _xy(path[i])) <= r:
                    j += 1
                duration = path[j][2] - path[i][2]
                if duration >= DWELL_MIN and 0 < i and j < n - 1:
                    xs = [p[0] for p in path[i:j + 1]]
                    ys = [p[1] for p in path[i:j + 1]]
                    kps.append(KeyPoint(sum(xs) / len(xs), sum(ys) / len(ys),
                                        min(1.6, 0.6 + duration / 0.2), duration, "dwell"))
                i = j + 1
        # sharp turns on a coarse resampling of the path
        coarse = resample(path, max(3, int(_length(path) / (0.5 * self.kw)) + 1))
        for k in range(1, len(coarse) - 1):
            a, b, c = coarse[k - 1], coarse[k], coarse[k + 1]
            v1 = (b[0] - a[0], b[1] - a[1])
            v2 = (c[0] - b[0], c[1] - b[1])
            n1, n2 = math.hypot(*v1), math.hypot(*v2)
            if n1 == 0 or n2 == 0:
                continue
            cos = max(-1.0, min(1.0, (v1[0] * v2[0] + v1[1] * v2[1]) / (n1 * n2)))
            if math.degrees(math.acos(cos)) >= TURN_ANGLE:
                if all(math.dist((kp.x, kp.y), b) > 0.6 * self.kw for kp in kps):
                    kps.append(KeyPoint(b[0], b[1], 0.5, 0.0, "turn"))
        # keep them in path order
        def order(kp):
            return min(range(len(coarse)), key=lambda idx: math.dist(coarse[idx], (kp.x, kp.y)))
        kps.sort(key=order)
        return kps

    def dwell_cost(self, word, kps) -> float:
        """Align key points with the word's letters in order; returns the cost."""
        if not kps:
            return 0.0
        letters = [self.keys[ch] for ch in word]
        doubled = {i for i in range(1, len(word)) if word[i] == word[i - 1]}
        m = len(letters)
        INF = float("inf")
        # dp[j] = best cost with the last matched letter index j (key points processed so far)
        dp = [0.0] + [INF] * (m - 1)       # the path starts on letter 0
        for kp in kps:
            new = [INF] * m
            best_prefix = INF
            for j in range(m):
                best_prefix = min(best_prefix, dp[j])
                # match this key point with letter j (letters before j may be skipped)
                d = math.dist(letters[j], (kp.x, kp.y)) / self.kw
                cost = kp.weight * min(d, 2.0) ** 2
                if kp.kind == "dwell" and kp.duration > 0.25 and (j in doubled or j + 1 in doubled):
                    cost -= 0.3
                cand = best_prefix + cost
                # or the key point is noise (no letter): expensive for real pauses
                skip = dp[j] + kp.weight * 1.6
                new[j] = min(cand, skip)
            dp = new
        return min(dp)

    # -------------------------------------------------------------- decode --
    def decode(self, path, words, freq=lambda w: 0.0, limit=4, index=None):
        """Return up to ``limit`` best words for ``path`` (best first).

        ``index`` (optional): {(first, last): [words]} to avoid scanning every word.
        """
        if not self.is_gesture(path):
            return []
        start = self.nearest(path[0])
        end = self.nearest(path[-1])
        if index is not None:
            words = [w for f in start for e in end for w in index.get((f, e), ())]
        path_r = resample(path)
        path_len = _length(path)
        kps = self.key_points(path)
        scored = []
        for w in words:
            if len(w) < 2 or w[0] not in start or w[-1] not in end:
                continue
            lw = w.lower()
            if any(ch not in self.keys for ch in lw):
                continue
            tpl, tpl_r, tpl_len = self._template_data(lw)
            if tpl_r is None or abs(path_len - tpl_len) > 2.5 * self.kw + 0.35 * path_len:
                continue
            loc = sum(math.dist(a, b) for a, b in zip(path_r, tpl_r)) / SAMPLES / self.kw
            length_pen = abs(path_len - tpl_len) / self.kw * 0.04
            score = loc + length_pen + W_DWELL * self.dwell_cost(lw, kps) \
                - W_FREQ * math.log1p(max(0.0, freq(lw)))
            scored.append((score, lw))
        scored.sort()
        out = []
        for _, w in scored:
            if w not in out:
                out.append(w)
            if len(out) >= limit:
                break
        return out

    def letters(self, path) -> str:
        """Letters for an unknown word: start, pauses / turns, end."""
        pts = [_xy(path[0])] + [(kp.x, kp.y) for kp in self.key_points(path)] + [_xy(path[-1])]
        out = []
        for p in pts:
            ch = self.nearest_key(p)
            if ch and (not out or out[-1] != ch or self._long_pause_at(path, p)):
                out.append(ch)
        return "".join(out)

    def _long_pause_at(self, path, p):
        return any(kp.duration > 0.25 and math.dist((kp.x, kp.y), p) < 1 for kp in self.key_points(path))
