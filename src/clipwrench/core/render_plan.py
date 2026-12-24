"""Turns a timeline into ffmpeg commands. Pure: nothing here runs or touches the disk.

Video: one file per clip, conformed to the project rate, named by a hash of everything that
affects it, then joined without re-encoding. Sound: one raw PCM piece per clip, cut at exact
samples, so pieces join with no gap and the whole mix is encoded once.
"""

import hashlib
import json
from dataclasses import dataclass
from fractions import Fraction
from pathlib import Path

from clipwrench.core.encoders import Encoder
from clipwrench.core.timeline import Clip, Format, Music, Span, Timeline

CACHE_VERSION = 1
BASE = ("ffmpeg", "-hide_banner", "-nostdin", "-y", "-v", "error")
REQUIRED_FILTERS = ("fps", "setpts", "scale", "pad", "setsar", "tpad", "format", "aresample",
                    "aformat", "volume", "apad", "atrim", "afade", "adelay", "amix",
                    "alimiter")  # fmt: skip
EDGE_SAMPLES = 144  # 3 ms fade at each cut, so joins never click


@dataclass(frozen=True)
class Piece:
    """One cached file and the command that makes it."""

    file: str
    where: str
    args: tuple[str, ...]
    frames: int = 0  # video pieces
    samples: int = 0  # sound pieces


def _key(**inputs: object) -> str:
    text = json.dumps({"cache": CACHE_VERSION, **inputs}, sort_keys=True)
    return hashlib.sha256(text.encode()).hexdigest()[:32]


def _seconds(value: Fraction) -> str:
    return f"{float(value):.6f}"


def track_timescale(fmt: Format) -> int:
    """A container clock in which every frame lasts a whole number of ticks."""
    scale = fmt.rate.numerator
    while scale < 10_000:
        scale *= 2
    return scale


def video_piece(
    timeline: Timeline, index: int, source: Path, encoder: Encoder, ffmpeg_version: str
) -> Piece:
    clip, fmt = timeline.video[index], timeline.format
    media = timeline.media[clip.media]
    rate = f"{fmt.rate.numerator}/{fmt.rate.denominator}"
    seek: tuple[str, ...] = ()
    filters: list[str] = []
    if clip.start_in:
        # Seek half a frame early so rounding can never drop the first frame, then shift back.
        half = 1 / (2 * fmt.rate)
        seek = ("-ss", _seconds(clip.start_in / fmt.rate - half))
        filters.append(f"setpts=PTS-{_seconds(half)}/TB")
    size = f"{fmt.width}:{fmt.height}"
    filters += [
        f"fps=fps={rate}:start_time=0:round=near",
        f"scale={size}:force_original_aspect_ratio=decrease:flags=lanczos",
        f"pad={size}:-1:-1",
        "setsar=1",
        # At most two repeats: enough for a rounded end, too few to hide missing footage.
        "tpad=stop=2:stop_mode=clone",
        encoder.filter_suffix,
    ]
    gop = str(round(fmt.rate * 2))
    encode = ("-c:v", encoder.name, *encoder.quality_args, "-g", gop,
              *(("-tag:v", "hvc1") if encoder.codec == "hevc" else ()),
              "-color_primaries", "bt709", "-color_trc", "bt709", "-colorspace", "bt709",
              "-video_track_timescale", str(track_timescale(fmt)))  # fmt: skip
    decode = ("-hwaccel", "cuda") if encoder.name.endswith("_nvenc") else ()
    chain = ",".join(filters)
    key = _key(kind="video", source=media.fingerprint, seek=seek, frames=clip.frames,
               filters=chain, encode=encode, ffmpeg=ffmpeg_version)  # fmt: skip
    args = (*BASE, "-progress", "pipe:1", *encoder.global_args, *decode, *seek, "-i", str(source),
            "-map", "0:v:0", "-an", "-sn", "-dn", "-map_metadata", "-1", "-vf", chain,
            "-frames:v", str(clip.frames), *encode)  # fmt: skip
    return Piece(f"{key}.mp4", timeline.describe(index), args, frames=clip.frames)


def _audio_piece(
    timeline: Timeline, span: Span, start: int, source: Path, where: str, fades: tuple[int, int]
) -> Piece:
    fmt, media = timeline.format, timeline.media[span.media]
    samples = fmt.sample_at(start + span.frames) - fmt.sample_at(start)
    seek = ("-ss", _seconds(span.start_in / fmt.rate)) if span.start_in else ()
    fade_in, fade_out = fades
    chain = ",".join([
        f"aresample={fmt.audio_rate}:async=1:first_pts=0",
        "aformat=sample_fmts=flt:channel_layouts=stereo",
        f"apad=whole_len={samples}",
        f"atrim=end_sample={samples}",
        f"volume={span.gain_db}dB",
        f"afade=t=in:ss=0:ns={fade_in}",
        f"afade=t=out:ss={samples - fade_out}:ns={fade_out}",
    ])  # fmt: skip
    key = _key(kind="audio", source=media.fingerprint, seek=seek, filters=chain)
    args = (*BASE, *seek, "-i", str(source), "-map", "0:a:0", "-vn", "-sn", "-dn",
            "-af", chain, "-f", "f32le")  # fmt: skip
    # Without a sound track the worker writes silence: args is empty.
    return Piece(f"{key}.f32", where, args if media.has_audio else (), samples=samples)


def clip_audio(timeline: Timeline, index: int, source: Path) -> Piece:
    clip: Clip = timeline.video[index]
    edges = (EDGE_SAMPLES, EDGE_SAMPLES)
    where = timeline.describe(index)
    return _audio_piece(timeline, clip, timeline.starts()[index], source, where, edges)


def music_audio(timeline: Timeline, music: Music, source: Path) -> Piece:
    fmt = timeline.format
    fades = (max(fmt.sample_at(music.fade_in), EDGE_SAMPLES),
             max(fmt.sample_at(music.fade_out), EDGE_SAMPLES))  # fmt: skip
    where = f"Music {music.id} at {timeline.timecode(music.start)}"
    return _audio_piece(timeline, music, music.start, source, where, fades)


def concat_list(pieces: list[Piece], fmt: Format) -> str:
    """Names are our own hashes, relative to the cache folder, so nothing needs quoting."""
    lines = ["ffconcat version 1.0"]
    for piece in pieces:
        lines += [f"file {piece.file}", f"duration {_seconds(piece.frames / fmt.rate)}"]
    return "\n".join(lines) + "\n"


def join_command(
    timeline: Timeline, list_file: str, speech: str, music: list[tuple[Music, str]]
) -> tuple[str, ...]:
    fmt = timeline.format
    raw = ("-f", "f32le", "-ar", str(fmt.audio_rate), "-ac", "2", "-i")
    inputs: list[str] = ["-f", "concat", "-i", list_file, *raw, speech]
    graph, labels = [], "[1:a]"
    for number, (item, file) in enumerate(music, 2):
        inputs += [*raw, file]
        graph.append(f"[{number}:a]adelay=delays={fmt.sample_at(item.start)}S:all=1[m{number}]")
        labels += f"[m{number}]"
    if music:
        graph.append(f"{labels}amix=inputs={len(music) + 1}:normalize=0:duration=first[mix]")
    head = "[mix]" if music else "[1:a]"
    graph.append(f"{head}alimiter=limit=0.84:level=0:latency=1[out]")
    rate = f"{fmt.rate.numerator}/{fmt.rate.denominator}"
    # Put every frame exactly on the project's grid after joining.
    exact = f"round(({{0}})*TB*{rate})/({rate})/TB"
    setts = f"setts=pts='{exact.format('PTS')}':dts='{exact.format('DTS')}'"
    return (*BASE, *inputs, "-filter_complex", ";".join(graph), "-map", "0:v:0", "-map", "[out]",
            "-c:v", "copy", "-bsf:v", setts, "-video_track_timescale", str(track_timescale(fmt)),
            "-c:a", "aac", "-b:a", "320k", "-ar", str(fmt.audio_rate),
            "-movflags", "+faststart", "-f", "mp4")  # fmt: skip


def estimate_bytes(timeline: Timeline) -> int:
    """Room for cached pieces, raw sound and the finished file, on the generous side."""
    fmt = timeline.format
    seconds = timeline.frames / fmt.rate
    video = fmt.width * fmt.height * timeline.frames * 0.15 / 8
    return int(video * 2.2 + seconds * fmt.audio_rate * 8 * (2 + len(timeline.music)))
