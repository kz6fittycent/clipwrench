"""Follows something through a clip so that it can stay hidden.

Plain template matching on a small gray copy of the video. It copes with a hand-held camera and slow
changes of size, and it says so when it is no longer sure.
"""

import subprocess
from dataclasses import dataclass
from fractions import Fraction
from pathlib import Path
from typing import Any

import numpy as np

from clipwrench.core.render_plan import seek_and_rate
from clipwrench.core.timeline import Blur, Clip, Format, Media

WIDTH = 480
SURE, LOST = 0.7, 0.45
Gray = np.ndarray[Any, np.dtype[np.float32]]


@dataclass(frozen=True)
class Path2D:
    left: np.ndarray[Any, Any]  # share of the width, per frame
    top: np.ndarray[Any, Any]
    size: tuple[float, float]
    lost: list[tuple[int, int]]  # frame ranges


def _match(area: Gray, template: Gray) -> tuple[float, int, int]:
    """Normalized correlation of a template with every place in an area: best score, y, x."""
    h, w = template.shape
    if area.shape[0] < h or area.shape[1] < w:
        return -1.0, 0, 0
    t = template - template.mean()
    norm = float(np.sqrt((t**2).sum())) + 1e-6
    shape = (area.shape[0] + h, area.shape[1] + w)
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


def _decode(source: Path, clip: Clip, media: Media, fmt: Format) -> np.ndarray[Any, Any]:
    wide, tall = media.size
    height = max(round(WIDTH * tall / wide / 2) * 2, 2)
    full = clip.model_copy(update={"lead": 0, "tail": 0})
    seek, filters = seek_and_rate(full, fmt, 0)
    chain = ",".join([*filters, f"scale={WIDTH}:{height}:flags=area", "format=gray"])
    done = subprocess.run(  # noqa: S603
        ["ffmpeg", "-nostdin", "-v", "error", *seek, "-i", str(source), "-map", "0:v:0",  # noqa: S607
         "-frames:v", str(full.frames), "-vf", chain, "-f", "rawvideo", "-"],
        stdin=subprocess.DEVNULL, capture_output=True, check=True,
    )  # fmt: skip
    return np.frombuffer(done.stdout, np.uint8).reshape(-1, height, WIDTH)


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
    picture = video.astype(np.float32) if count < 200 else video
    first = np.asarray(picture[start], np.float32)[py:qy, px:qx]
    centers = np.zeros((count, 2))
    scales, scores = np.ones(count), np.ones(count)
    centers[start] = ((px + qx) / 2, (py + qy) / 2)
    reach = max(round(width * 0.07), 12)
    for direction in (1, -1):
        cx, cy = centers[start]
        vx = vy = 0.0
        scale, recent = 1.0, first
        frame = start + direction
        while 0 <= frame < count:
            now = np.asarray(picture[frame], np.float32)
            best = (-1.0, cx, cy, scale)
            for change in (1.0, 0.97, 1.03):
                for template, base in ((recent, 1.0), (first, scale)):
                    if template is recent and change != 1.0:
                        continue
                    t = _resized(template, base * change)
                    th, tw = t.shape
                    ax = max(round(cx + vx - tw / 2) - reach, 0)
                    ay = max(round(cy + vy - th / 2) - reach, 0)
                    area = now[ay : ay + th + 2 * reach, ax : ax + tw + 2 * reach]
                    score, my, mx = _match(area, t)
                    if score > best[0]:
                        best = (score, ax + mx + tw / 2, ay + my + th / 2, scale * change)
            scores[frame] = best[0]
            if best[0] >= LOST:
                vx, vy = 0.5 * vx + 0.5 * (best[1] - cx), 0.5 * vy + 0.5 * (best[2] - cy)
                _, cx, cy, scale = best
                scale = min(max(scale, 0.3), 4.0)
                if best[0] > SURE:
                    th, tw = recent.shape
                    ax, ay = round(cx - tw / 2), round(cy - th / 2)
                    if ax >= 0 and ay >= 0 and ax + tw <= width and ay + th <= height:
                        recent = now[ay : ay + th, ax : ax + tw]
            else:
                vx = vy = 0.0
            centers[frame], scales[frame] = (cx, cy), scale
            frame += direction
    off = (bx + bw / 2 - (px + qx) / 2, by + bh / 2 - (py + qy) / 2)
    largest = float(np.percentile(scales, 98))
    size = (min(bw * largest * 1.25 / width, 1.0), min(bh * largest * 1.25 / height, 1.0))
    left = (centers[:, 0] + off[0] * scales) / width - size[0] / 2
    top = (centers[:, 1] + off[1] * scales) / height - size[1] / 2
    bad = np.flatnonzero(np.diff(np.concatenate([[0], (scores < LOST).astype(np.int8), [0]])))
    lost = [(int(a), int(b)) for a, b in zip(bad[::2], bad[1::2], strict=True)]
    return Path2D(left, top, size, lost)


def blur_track(source: Path, clip: Clip, media: Media, fmt: Format, blur: Blur,
               commands: Path, number: int) -> dict[str, Any]:  # fmt: skip
    """Write where the box goes, for ffmpeg, and return its size and any doubts."""
    wide, tall = media.size

    def even(value: float, limit: int) -> int:
        return int(min(max(value, 0), limit)) // 2 * 2

    if not blur.follow:
        w, h = max(even(blur.w * wide, wide), 8), max(even(blur.h * tall, tall), 8)
        x, y = even(blur.x * wide, wide - w), even(blur.y * tall, tall - h)
        return {"box": [x, y, w, h], "moves": False, "lost": []}
    video = _decode(source, clip, media, fmt)
    start = min(int((blur.at - clip.start_in) / clip.rate), len(video) - 1)
    found = follow(video, start, (blur.x, blur.y, blur.w, blur.h))
    w, h = max(even(found.size[0] * wide, wide), 8), max(even(found.size[1] * tall, tall), 8)
    lines, last = [], None
    places = []
    for frame in range(len(video)):
        x = even(found.left[frame] * wide, wide - w)
        y = even(found.top[frame] * tall, tall - h)
        places.append((x, y))
        if (x, y) != last:
            at = float(max(Fraction(frame) - Fraction(1, 2), Fraction(0)) / fmt.rate)
            lines.append(f"{at:.6f} crop@b{number} x {x}, crop@b{number} y {y}, "
                         f"overlay@b{number} x {x}, overlay@b{number} y {y};")  # fmt: skip
            last = (x, y)
    commands.write_text("\n".join(lines) + "\n")
    x, y = places[0]
    return {"box": [x, y, w, h], "moves": True, "lost": found.lost}
