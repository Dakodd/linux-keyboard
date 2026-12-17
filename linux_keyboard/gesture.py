"""Gesture (swipe / flow) typing decoder.

The finger path over the letter keys is compared with the ideal path of every
dictionary word (the polyline through its key centres). Both are resampled
to the same number of points; the mean distance between them (in key widths)
plus a word frequency prior gives the score. Candidates are pre-filtered by
the keys near the start and the end of the path, as in SHARK2-style decoders.
"""
from __future__ import annotations

import math

SAMPLES = 40


def _length(points):
    return sum(math.dist(points[i - 1], points[i]) for i in range(1, len(points)))


def resample(points, n=SAMPLES):
    """Resample a polyline to ``n`` equidistant points."""
    if not points:
        return []
    if len(points) == 1:
        return [points[0]] * n
    total = _length(points)
    if total == 0:
        return [points[0]] * n
    step = total / (n - 1)
    out = [points[0]]
    acc = 0.0
    prev = points[0]
    i = 1
    while i < len(points) and len(out) < n:
        cur = points[i]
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
        out.append(points[-1])
    return out


class GestureDecoder:
    def __init__(self, key_centers: dict, key_width: float):
        """``key_centers``: lowercase letter -> (x, y); ``key_width`` in the same units."""
        self.keys = key_centers
        self.kw = max(1.0, key_width)

    def nearest(self, point, radius=1.1):
        return {c for c, p in self.keys.items() if math.dist(p, point) <= radius * self.kw}

    def template(self, word):
        pts = []
        last = None
        for ch in word:
            if ch != last:
                pts.append(self.keys[ch])
            last = ch
        return pts

    def is_gesture(self, path) -> bool:
        return len(path) >= 2 and _length(path) > 0.8 * self.kw

    def decode(self, path, words, freq=lambda w: 0.0, limit=4):
        """Return up to ``limit`` best words for ``path`` (best first)."""
        if not self.is_gesture(path):
            return []
        start = self.nearest(path[0])
        end = self.nearest(path[-1])
        path_r = resample(path)
        path_len = _length(path)
        scored = []
        for w in words:
            lw = w.lower()
            if len(lw) < 2 or lw[0] not in start or lw[-1] not in end:
                continue
            if any(ch not in self.keys for ch in lw):
                continue
            tpl = self.template(lw)
            if len(tpl) < 2:
                continue
            tpl_r = resample(tpl)
            loc = sum(math.dist(a, b) for a, b in zip(path_r, tpl_r)) / SAMPLES / self.kw
            length_pen = abs(path_len - _length(tpl)) / self.kw * 0.04
            score = loc + length_pen - 0.08 * math.log1p(max(0.0, freq(lw)))
            scored.append((score, lw))
        scored.sort()
        out = []
        for _, w in scored:
            if w not in out:
                out.append(w)
            if len(out) >= limit:
                break
        return out
