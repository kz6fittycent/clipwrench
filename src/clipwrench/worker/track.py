"""Follows something through a clip so that it can stay hidden.

Template matching on a small gray copy of the video. Every position is judged against confirmed
pictures of the thing itself, never only against the frame before, so it can't slide onto something
else unnoticed. When the thing is gone it looks for it in the whole picture, and it reports every
frame in which it was not sure.
"""

import subprocess
from dataclasses import dataclass
from fractions import Fraction
from functools import lru_cache
from pathlib import Path
from typing import Any

import numpy as np

from clipwrench.core.render_plan import seek_and_rate
from clipwrench.core.timeline import Blur, Clip, Format, Media

WIDTH = 480
SAME, FOUND_AGAIN, LEARN = 0.6, 0.72, 0.8  # correlation with a confirmed picture
SMEARED = 0.6  # correlation with the frame before, good enough for a moment of motion blur
ROOM = 5  # pixels a match can move in when the thing lies against the border
COAST = 15  # frames to carry on in the same direction, for things leaving the picture
Gray = np.ndarray[Any, np.dtype[np.float32]]


@dataclass(frozen=True)
class Path2D:
    left: np.ndarray[Any, Any]  # share of the width, per frame
    top: np.ndarray[Any, Any]
    size: tuple[float, float]
    lost: list[tuple[int, int]]  # frame ranges


@lru_cache(maxsize=512)
def _quick_size(n: int) -> int:
    """The next length that a Fourier transform handles fast."""
    while True:
        rest = n
        for prime in (2, 3, 5):
            while rest % prime == 0:
                rest //= prime
        if rest == 1:
            return n
        n += 1


def _match(area: Gray, template: Gray) -> tuple[float, int, int]:
    """Normalized correlation of a template with every place in an area: best score, y, x."""
    h, w = template.shape
    if area.shape[0] < h or area.shape[1] < w:
        return -1.0, 0, 0
    t = template - template.mean()
    norm = float(np.sqrt((t**2).sum())) + 1e-6
    # Wrapping around only spoils places where the template would not fit anyway.
    shape = (_quick_size(area.shape[0]), _quick_size(area.shape[1]))
    product = np.fft.irfft2(np.fft.rfft2(area, shape) * np.conj(np.fft.rfft2(t, shape)), shape)
    rows, cols = area.shape[0] - h + 1, area.shape[1] - w + 1
    product = product[:rows, :cols]

    def sums(values: Gray) -> np.ndarray[Any, Any]:
        total = np.pad(values.astype(np.float64).cumsum(0).cumsum(1), ((1, 0), (1, 0)))
        return total[h:, w:] - total[:-h, w:] - total[h:, :-w] + total[:-h, :-w]

    spread = np.sqrt(np.maximum(sums(area**2) - sums(area) ** 2 / (h * w), 1e-3))
    score = product / (spread * norm)
    y, x = np.unravel_index(int(score.argmax()), score.shape)
    return float(score[y, x]), int(y), int(x)


def _resized(template: Gray, scale: float) -> Gray:
    h, w = (max(round(n * scale), 4) for n in template.shape)
    rows = np.minimum((np.arange(h) / scale).astype(int), template.shape[0] - 1)
    cols = np.minimum((np.arange(w) / scale).astype(int), template.shape[1] - 1)
    return np.asarray(template[rows][:, cols], np.float32)


def _decode(source: Path, clip: Clip, media: Media, fmt: Format, raw: Path) -> np.ndarray[Any, Any]:
    wide, tall = media.size
    height = max(round(WIDTH * tall / wide / 2) * 2, 2)
    full = clip.model_copy(update={"lead": 0, "tail": 0})
    seek, filters = seek_and_rate(full, fmt, 0)
    chain = ",".join([*filters, f"scale={WIDTH}:{height}:flags=area", "format=gray"])
    subprocess.run(  # noqa: S603
        ["ffmpeg", "-nostdin", "-y", "-v", "error",  # noqa: S607
         "-hwaccel", "auto", *seek, "-i", str(source), "-map", "0:v:0",
         "-frames:v", str(full.frames), "-vf", chain, "-f", "rawvideo", str(raw)],
        stdin=subprocess.DEVNULL, capture_output=True, check=True,
    )  # fmt: skip
    return np.memmap(raw, np.uint8, "r").reshape(-1, height, WIDTH)


def _peak(low: float, top: float, high: float) -> float:
    """Where a peak really lies between its neighbors, in parts of a pixel."""
    bend = low - 2 * top + high
    return 0.0 if bend >= 0 else float(np.clip(0.5 * (low - high) / bend, -0.5, 0.5))


@dataclass(frozen=True)
class Move:
    x: float
    y: float
    zoom: float = 1.0
    turn: float = 0.0  # radians


def _fit(spots: list[tuple[float, float]], moves: list[tuple[float, float]]) -> Move:
    """The shift, zoom and turn, seen from the place that the spots are measured from."""
    middle = Move(float(np.median([m[0] for m in moves])), float(np.median([m[1] for m in moves])))
    at, to = np.array(spots), np.array(moves)
    for _ in range(3):
        if len(at) < 6:
            return middle
        one, none = np.ones(len(at)), np.zeros(len(at))
        rows = np.concatenate([np.stack([one, none, at[:, 0], -at[:, 1]], 1),
                               np.stack([none, one, at[:, 1], at[:, 0]], 1)])  # fmt: skip
        x, y, a, b = np.linalg.lstsq(rows, to.T.ravel(), rcond=None)[0]
        off = np.hypot(x + a * at[:, 0] - b * at[:, 1] - to[:, 0],
                       y + b * at[:, 0] + a * at[:, 1] - to[:, 1])  # fmt: skip
        good = off < 1
        if good.all():
            if abs(a) > 0.1 or abs(b) > 0.1:
                return middle
            return Move(float(x), float(y), float(np.hypot(1 + a, b)), float(np.arctan2(b, 1 + a)))
        at, to = at[good], to[good]
    return middle


def camera_shift(before: Gray, now: Gray, place: tuple[float, float], reach: int) -> Move | None:
    """How the picture moved near a place, which may lie outside it. None if that is not clear.

    A camera that turns or comes closer moves each part differently, so a shift alone would run
    ahead of a thing that is leaving, and uncover it.

    Small steps add up over a long gap, so this measures parts of a pixel.
    """
    height, width = now.shape
    side = 48
    spots = [
        (x, y) for x in range(0, width - side + 1, side) for y in range(0, height - side, side)
    ]
    spots.sort(key=lambda s: (s[0] + side / 2 - place[0]) ** 2 + (s[1] + side / 2 - place[1]) ** 2)
    moves: list[tuple[float, float]] = []
    where: list[tuple[float, float]] = []
    for x, y in spots:
        patch = before[y : y + side, x : x + side]
        if patch.std() < 6:
            continue
        left, top = max(x - reach, 0), max(y - reach, 0)
        area = now[top : y + side + reach, left : x + side + reach]
        score, my, mx = _match(area, patch)
        if score < 0.75:
            continue

        def at(dy: int, dx: int, area: Gray = area, patch: Gray = patch,
               my: int = my, mx: int = mx) -> float:  # fmt: skip
            r, c = my + dy, mx + dx
            if r < 0 or c < 0 or r + side > area.shape[0] or c + side > area.shape[1]:
                return -1.0
            return float(np.corrcoef(area[r : r + side, c : c + side].ravel(), patch.ravel())[0, 1])

        moves.append((left + mx - x + _peak(at(0, -1), score, at(0, 1)),
                      top + my - y + _peak(at(-1, 0), score, at(1, 0))))  # fmt: skip
        where.append((x + side / 2 - place[0], y + side / 2 - place[1]))
        if len(moves) == 12:
            break
    if len(moves) < 3:
        return None
    return _fit(where, moves) if len(moves) >= 6 else _fit(where[:5], moves[:5])


class _Follower:
    """Knows what the thing looks like and where it was last seen."""

    def __init__(self, video: np.ndarray[Any, Any], first: Gray, reach: int) -> None:
        self.video, self.reach = video, reach
        self.known: list[tuple[Gray, float]] = [(first, 1.0)]  # pictures and their scale

    def frame(self, number: int) -> Gray:
        return np.asarray(self.video[number], np.float32)

    def search(self, now: Gray, center: tuple[float, float] | None, scale: float
               ) -> tuple[float, float, float, float]:  # fmt: skip
        """Best score, x, y and scale, near a place or anywhere."""
        best = (-1.0, 0.0, 0.0, scale)
        near = center is not None
        changes = (1.0, 0.97, 1.03) if near else (1.0, 0.8, 1.25)
        pictures = [self.known[0], *self.known[-2:]] if len(self.known) > 1 else self.known
        for change in changes:
            for picture, at_scale in pictures:
                template = _resized(picture, scale * change / at_scale)
                th, tw = template.shape
                left = top = up = side = 0
                area = now
                if center is not None:
                    shown = self.part(template.shape, center, now.shape, ROOM)
                    if shown is None:
                        continue
                    template, up, side = template[shown], shown[0].start, shown[1].start
                    left = max(round(center[0] - tw / 2) + side - self.reach, 0)
                    top = max(round(center[1] - th / 2) + up - self.reach, 0)
                    h, w = template.shape
                    area = now[top : top + h + 2 * self.reach, left : left + w + 2 * self.reach]
                score, y, x = _match(area, template)
                if score > best[0]:
                    best = (score, left + x - side + tw / 2, top + y - up + th / 2, scale * change)
        return best

    @staticmethod
    def part(shape: tuple[int, ...], center: tuple[float, float], picture: tuple[int, ...],
             room: int = 0) -> tuple[slice, slice] | None:  # fmt: skip
        """What to look for of a thing that is partly out of the picture, or about to be: a whole
        one could only be found lying against the border. None if too little is left."""
        slices = []
        for size, middle, limit in zip(shape, (center[1], center[0]), picture, strict=True):
            first = round(middle - size / 2)
            low = max(room - first, 0)
            high = min(limit - room - first, size)
            if high - low < max(0.4 * size, 6):
                return None
            slices.append(slice(low, high))
        return slices[0], slices[1]

    def cut(self, now: Gray, x: float, y: float, scale: float) -> Gray | None:
        h, w = (round(n * scale) for n in self.known[0][0].shape)
        left, top = round(x - w / 2), round(y - h / 2)
        if left < 0 or top < 0 or left + w > now.shape[1] or top + h > now.shape[0]:
            return None
        return np.array(now[top : top + h, left : left + w])

    def alike(self, now: Gray, x: float, y: float, scale: float) -> bool:
        """Correlation ignores brightness and contrast, so any light-dark edge looks like any
        other. A real match also resembles the very first picture in those."""
        original = _resized(self.known[0][0], scale)
        shown = self.part(original.shape, (x, y), now.shape)
        if shown is None:
            return False
        h, w = original.shape
        top, left = round(y - h / 2) + shown[0].start, round(x - w / 2) + shown[1].start
        original = original[shown]
        patch = now[top : top + original.shape[0], left : left + original.shape[1]]
        contrast = (float(patch.std()) + 2) / (float(original.std()) + 2)
        same = float(np.corrcoef(patch.ravel(), original.ravel())[0, 1])
        return (abs(float(patch.mean() - original.mean())) < 40 and 0.55 < contrast < 1.8
                and same > 0.45)  # fmt: skip

    def slipped(self, last: int, now: Gray, old: tuple[float, float], new: tuple[float, float],
                scale: float) -> bool:  # fmt: skip
        """Partly out of the picture, what is left may look the same everywhere, like a bumper.
        Then the match must also have moved the way the camera did."""
        h, w = (n * scale for n in self.known[0][0].shape)
        rows, cols = now.shape
        if (new[0] - w / 2 >= ROOM and new[0] + w / 2 <= cols - ROOM
                and new[1] - h / 2 >= ROOM and new[1] + h / 2 <= rows - ROOM):  # fmt: skip
            return False
        moved = camera_shift(self.frame(last), now, new, self.reach)
        return moved is not None and (
            abs(new[0] - old[0] - moved.x) > 2 or abs(new[1] - old[1] - moved.y) > 2
        )

    def walk(self, frames: range, place: tuple[float, float, float], look_everywhere: bool
             ) -> dict[int, tuple[float, float, float, bool, float]]:  # fmt: skip
        """Place, scale, certainty and turn for each frame, from a frame where it is known to be."""
        x, y, scale = place
        vx = vy = 0.0
        before = self.cut(self.frame(frames.start - frames.step), x, y, scale)
        smeared = missing = 0
        turn = 0.0
        found = {}
        for number in frames:
            now = self.frame(number)
            if not missing:
                score, nx, ny, ns = self.search(now, (x + vx, y + vy), scale)
                sure = score >= SAME and self.alike(now, nx, ny, ns)
                if sure and self.slipped(number - frames.step, now, (x, y), (nx, ny), ns):
                    sure, before = False, None
                if not sure and before is not None and smeared < 10:
                    # Motion blur: follow the frame before for a moment, but don't call it sure.
                    area_x = max(round(x + vx - before.shape[1] / 2) - self.reach, 0)
                    area_y = max(round(y + vy - before.shape[0] / 2) - self.reach, 0)
                    area = now[area_y : area_y + before.shape[0] + 2 * self.reach,
                               area_x : area_x + before.shape[1] + 2 * self.reach]  # fmt: skip
                    score, my, mx = _match(area, before)
                    # At the border a match can't move on, though the thing does.
                    inside = (0 < area_x + mx < now.shape[1] - before.shape[1]
                              and 0 < area_y + my < now.shape[0] - before.shape[0])  # fmt: skip
                    if score >= SMEARED and inside:
                        smeared += 1
                        nx, ny = (
                            area_x + mx + before.shape[1] / 2,
                            area_y + my + before.shape[0] / 2,
                        )
                        ns, sure = scale, False
                    else:
                        missing = 1
                elif not sure:
                    missing = 1
            if missing:
                sure = False
                if look_everywhere:
                    score, nx, ny, ns = self.search(now, None, scale)
                    sure = score >= FOUND_AGAIN and self.alike(now, nx, ny, ns)
                if sure:
                    missing, vx, vy, turn = 0, 0.0, 0.0, 0.0
                    x, y = nx, ny
                else:
                    # Out of sight: it moves with the camera, out of the picture and back in. At
                    # first it also keeps the speed it had of its own.
                    missing += 1
                    moved = camera_shift(self.frame(number - frames.step), now, (x, y), self.reach)
                    if moved is None:
                        moved = Move(vx, vy) if missing <= COAST else Move(0, 0)
                    x, y, turn = x + moved.x, y + moved.y, turn + moved.turn
                    scale = min(max(scale * moved.zoom, 0.3), 4.0)
                    found[number] = (x, y, scale, False, turn)
                    before = None
                    continue
            vx, vy = 0.5 * vx + 0.5 * (nx - x), 0.5 * vy + 0.5 * (ny - y)
            x, y, scale = nx, ny, min(max(ns, 0.3), 4.0)
            before = self.cut(now, x, y, scale)
            if sure:
                smeared = 0
                if SAME < score < LEARN + 0.05 and score >= LEARN - 0.1 and before is not None:
                    self.known = [*self.known[:1], *self.known[1:][-5:], (before, scale)]
            found[number] = (x, y, scale, sure, 0.0)
        return found


def _cover(middle: np.ndarray[Any, Any], around: np.ndarray[Any, Any], usual: float, limit: int,
           unsure: np.ndarray[Any, Any]) -> tuple[np.ndarray[Any, Any], float]:  # fmt: skip
    """Where one box of one size starts, so that it hides what is in the picture of the thing."""
    spare = np.where(unsure, 0.02 * limit, 0.0)
    low, high = middle - around / 2 - spare, middle + around / 2 + spare
    seen = np.clip(high, 0, limit) - np.clip(low, 0, limit)
    size = usual
    if unsure.any():
        size = min(max(usual, float(seen[unsure].max())), usual * 1.6)
    size = min(size, limit)
    start = middle - size / 2
    # Leaving the picture, only the edge that is still in it counts.
    start = np.where(unsure & (high > limit), np.minimum(start, low), start)
    start = np.where(unsure & (low < 0), np.maximum(start, high - size), start)
    return start, size


def follow(video: np.ndarray[Any, Any], start: int, box: tuple[float, float, float, float]
           ) -> Path2D:  # fmt: skip
    count, height, width = video.shape
    x, y, w, h = box
    bw, bh = max(round(w * width), 6), max(round(h * height), 6)
    bx, by = min(round(x * width), width - bw), min(round(y * height), height - bh)
    # A little of the surroundings makes small, plain things findable.
    pad = max(min(bw, bh) // 3, 3)
    px, py = max(bx - pad, 0), max(by - pad, 0)
    qx, qy = min(bx + bw + pad, width), min(by + bh + pad, height)
    first = np.asarray(video[start], np.float32)[py:qy, px:qx]
    follower = _Follower(video, first, max(round(width * 0.07), 12))
    origin = ((px + qx) / 2, (py + qy) / 2, 1.0)
    places = {start: (*origin, True, 0.0)}
    places |= follower.walk(range(start + 1, count), origin, True)
    places |= follower.walk(range(start - 1, -1, -1), origin, True)
    # Where it came back, go against time through half of the gap: that end knows it best.
    unknown = [n for n in range(count) if not places[n][3]]
    gaps: list[list[int]] = []
    for n in unknown:
        if gaps and gaps[-1][1] == n:
            gaps[-1][1] = n + 1
        else:
            gaps.append([n, n + 1])
    for a, b in gaps:
        middle = (a + b) // 2
        if a > start and b < count:
            back = follower.walk(range(b - 1, a - 1, -1), places[b][:3], False)
            places |= {n: v for n, v in back.items() if v[3] or n >= middle}
        elif b <= start and a > 0:
            back = follower.walk(range(a, b), places[a - 1][:3], False)
            places |= {n: v for n, v in back.items() if v[3] or n < middle}

    centers = np.array([places[n][:2] for n in range(count)])
    scales = np.array([places[n][2] for n in range(count)])
    unsure = np.array([not places[n][3] for n in range(count)])
    turns = np.array([places[n][4] for n in range(count)])
    off = (bx + bw / 2 - (px + qx) / 2, by + bh / 2 - (py + qy) / 2)
    largest = float(np.percentile(scales[~unsure], 98))
    cos, sin = np.cos(turns), np.sin(turns)
    at = (centers[:, 0] + (off[0] * cos - off[1] * sin) * scales,
          centers[:, 1] + (off[0] * sin + off[1] * cos) * scales)  # fmt: skip
    around = ((bw * abs(cos) + bh * abs(sin)) * scales * 1.25,
              (bw * abs(sin) + bh * abs(cos)) * scales * 1.25)  # fmt: skip
    left, box_w = _cover(at[0], around[0], bw * largest * 1.25, width, unsure)
    top, box_h = _cover(at[1], around[1], bh * largest * 1.25, height, unsure)
    size = (box_w / width, box_h / height)
    left, top = left / width, top / height
    edges = np.flatnonzero(np.diff(np.concatenate([[0], unsure.astype(np.int8), [0]])))
    lost: list[tuple[int, int]] = []
    for a, b in zip(edges[::2], edges[1::2], strict=True):
        if lost and a - lost[-1][1] < 10:
            lost[-1] = (lost[-1][0], int(b))
        else:
            lost.append((int(a), int(b)))
    return Path2D(left, top, size, lost)


def blur_track(source: Path, clip: Clip, media: Media, fmt: Format, blur: Blur,
               commands: Path, number: int) -> dict[str, Any]:  # fmt: skip
    """Write where the box goes, for ffmpeg, and return its size and any doubts."""
    wide, tall = media.size

    def even(value: float, limit: int) -> int:
        return int(min(max(value, 0), limit)) // 2 * 2

    full = clip.model_copy(update={"lead": 0, "tail": 0})
    count = full.frames

    def place(source_frame: int) -> int:
        return min(max(int((source_frame - clip.start_in) / clip.rate), 0), count - 1)

    first = 0 if blur.first is None else place(blur.first)
    end = count if blur.last is None else place(blur.last) + 1
    if blur.follow:
        # On disk, not in memory: five minutes are over 2 GB.
        raw = commands.with_name(f"part-{commands.stem}.gray")
        video = _decode(source, clip, media, fmt, raw)[first:end]
        raw.unlink()  # the open map keeps it until we are done
        start = min(max(place(blur.at) - first, 0), len(video) - 1)
        found = follow(video, start, (blur.x, blur.y, blur.w, blur.h))
    else:
        if (first, end) == (0, count):
            w, h = max(even(blur.w * wide, wide), 8), max(even(blur.h * tall, tall), 8)
            x, y = even(blur.x * wide, wide - w), even(blur.y * tall, tall - h)
            return {"box": [x, y, w, h], "moves": False, "lost": []}
        found = Path2D(np.full(end - first, blur.x), np.full(end - first, blur.y),
                       (blur.w, blur.h), [])  # fmt: skip
    w, h = max(even(found.size[0] * wide, wide), 8), max(even(found.size[1] * tall, tall), 8)
    lines, last = [], None
    for frame in range(count):
        # The box may leave the picture. What fills it must come from inside.
        x, y = -w, 0
        if 0 <= (n := frame - first) < len(found.left):
            x = int(min(max(found.left[n] * wide, -w), wide)) // 2 * 2
            y = int(min(max(found.top[n] * tall, -h), tall)) // 2 * 2
        if (x, y) != last:
            at = float(max(Fraction(frame) - Fraction(1, 2), Fraction(0)) / fmt.rate)
            inside = even(x, wide - w), even(y, tall - h)
            lines.append(f"{at:.6f} crop@b{number} x {inside[0]}, crop@b{number} y {inside[1]}, "
                         f"overlay@b{number} x {x}, overlay@b{number} y {y};")  # fmt: skip
            last = (x, y)
    commands.write_text("\n".join(lines) + "\n")
    x, y = even(found.left[0] * wide, wide - w), even(found.top[0] * tall, tall - h)
    lost = [(a + first, b + first) for a, b in found.lost]
    return {"box": [x, y, w, h], "moves": True, "lost": lost}
