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
from clipwrench.core.timeline import Clip, Color, Format, Media, Music, Span, Timeline
from clipwrench.core.titles import LOOK, Drawn

CACHE_VERSION = 2
BASE = ("ffmpeg", "-hide_banner", "-nostdin", "-y", "-v", "error")
REQUIRED_FILTERS = ("fps", "setpts", "scale", "pad", "setsar", "tpad", "format", "aresample",
                    "aformat", "volume", "apad", "atrim", "afade", "adelay", "amix",
                    "alimiter", "overlay", "fade", "trim", "crop", "zscale", "tonemap",
                    "eq", "colortemperature", "boxblur", "sendcmd", "atempo",
                    "vidstabdetect", "vidstabtransform", "ebur128", "blackdetect",
                    "freezedetect")  # fmt: skip
_OVERLAY = {"yuv420p": "yuv420", "yuv420p10le": "yuv420p10"}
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


@dataclass(frozen=True)
class Prepared:
    """Files the worker made beforehand for one clip: names inside the cache folder."""

    transforms: str = ""  # vidstab
    tracks: tuple[tuple[str, int, int, int, int], ...] = ()  # commands file, then x, y, w, h
    captions: tuple[str, int, int] | None = None  # list of pictures, x, y


_NOTHING = Prepared()


def _enable(first: float, last: float) -> str:
    return f"enable='between(t,{first:.6f},{last:.6f})'"


def to_project_colors(media: Media, fmt: Format) -> list[str]:
    """Convert between SDR and HDR. Diffuse white sits at 203 nits (ITU-R BT.2408)."""
    if media.hdr == fmt.hdr:
        return []
    peak = "npl=203"
    if media.hdr and fmt.hdr is None:
        source = {"HLG": "arib-std-b67", "PQ": "smpte2084"}[media.hdr]
        return [f"zscale=tin={source}:min=bt2020nc:pin=bt2020:rin=tv:p=bt2020:t=linear:{peak}",
                "format=gbrpf32le", "zscale=p=bt709", "tonemap=mobius:param=0.7:desat=0:peak=5",
                "zscale=t=bt709:m=bt709:r=tv", "format=yuv420p"]  # fmt: skip
    target = {"HLG": "arib-std-b67", "PQ": "smpte2084"}[fmt.hdr or "HLG"]
    source = {"HLG": "arib-std-b67", "PQ": "smpte2084", None: "bt709"}[media.hdr]
    matrix, primaries = ("bt2020nc", "bt2020") if media.hdr else ("bt709", "bt709")
    return [f"zscale=tin={source}:min={matrix}:pin={primaries}:rin=tv"
            f":p=bt2020:t={target}:m=bt2020nc:r=tv:{peak}", "format=yuv420p10le"]  # fmt: skip


def _shape(clip: Clip, media: Media, fmt: Format) -> list[str]:
    """Conform the picture to the project, zooming in or filling the frame if asked."""
    size = f"{fmt.width}:{fmt.height}"
    zoom = clip.zoom
    if zoom is None:
        return [f"scale={size}:force_original_aspect_ratio=decrease:flags=lanczos",
                f"pad={size}:-1:-1"]  # fmt: skip
    wide, tall = media.size if all(media.size) else (fmt.width, fmt.height)
    if zoom.fill:
        fit = min(Fraction(wide, fmt.width), Fraction(tall, fmt.height))
        base_w, base_h = fmt.width * fit, fmt.height * fit
    else:
        base_w, base_h = Fraction(wide), Fraction(tall)
    w = max(int(base_w / Fraction(zoom.scale) / 2) * 2, 16)
    h = max(int(base_h / Fraction(zoom.scale) / 2) * 2, 16)
    x = min(max(round(wide * zoom.x - w / 2), 0), wide - w) // 2 * 2
    y = min(max(round(tall * zoom.y - h / 2), 0), tall - h) // 2 * 2
    if zoom.fill:
        # The crop has the frame's shape, but for a pixel of rounding that must not leave a bar.
        return [f"crop={w}:{h}:{x}:{y}", f"scale={size}:flags=lanczos"]
    return [f"crop={w}:{h}:{x}:{y}",
            f"scale={size}:force_original_aspect_ratio=decrease:flags=lanczos",
            f"pad={size}:-1:-1"]  # fmt: skip


def _color(color: Color) -> list[str]:
    found = [f"eq=brightness={color.brightness}:contrast={color.contrast}"
             f":saturation={color.saturation}"]  # fmt: skip
    if color.kelvin != 6500:
        found.append(f"colortemperature=temperature={color.kelvin}")
    return found


def seek_and_rate(clip: Clip, fmt: Format, first: int) -> tuple[tuple[str, ...], list[str]]:
    """Start at a frame of the clip, and give exactly the project's rate from there."""
    rate = f"{fmt.rate.numerator}/{fmt.rate.denominator}"
    seek: tuple[str, ...] = ()
    filters: list[str] = []
    at = (clip.start_in + first * clip.rate) / fmt.rate
    if at > 0:
        # Seek half a frame early so rounding can never drop the first frame, then shift back.
        half = min(1 / (2 * fmt.rate), at)
        seek = ("-ss", _seconds(at - half))
        filters.append(f"setpts=round(PTS-{_seconds(half)}/TB)")
    if clip.rate != 1:
        filters.append(f"setpts=PTS*{clip.rate.denominator}/{clip.rate.numerator}")
    filters.append(f"fps=fps={rate}:start_time=0:round=near")
    return seek, filters


def _blurred(graph: list[str], label: str, tracks: tuple[tuple[str, int, int, int, int], ...]
             ) -> str:  # fmt: skip
    for number, (file, x, y, w, h) in enumerate(tracks):
        moving = f"sendcmd=f={file}," if file else ""
        soft = max(min(w, h) // 6, 2)
        graph.append(f"[{label}]{moving}split[keep{number}][take{number}]")
        graph.append(f"[take{number}]crop@b{number}={w}:{h}:{x}:{y},"
                     f"boxblur=luma_radius={soft}:luma_power=3:chroma_radius={max(soft // 2, 1)}"
                     f":chroma_power=3[soft{number}]")  # fmt: skip
        graph.append(f"[keep{number}][soft{number}]overlay@b{number}={x}:{y}:format=auto"
                     f"[blurred{number}]")  # fmt: skip
        label = f"blurred{number}"
    return label


def picture_graph(
    timeline: Timeline,
    index: int,
    sources: dict[str, Path],
    pictures: dict[str, Drawn],
    prepared: Prepared = _NOTHING,
) -> tuple[list[str], str, str]:
    """Inputs, filter graph and output label for the visible part of one clip.

    Everything on screen goes through here, for renders, previews and stills alike. Inside, time
    zero is where the full clip begins, even when only a later part of it is wanted.
    """
    clip, fmt = timeline.video[index], timeline.format
    media = timeline.media[clip.media]
    rate = f"{fmt.rate.numerator}/{fmt.rate.denominator}"

    def seconds(frames: Fraction | int) -> float:
        return float(frames / fmt.rate)

    deep = "yuv420p10le" if fmt.hdr else "yuv420p"
    matrix = "bt2020" if fmt.hdr else "bt709"
    seek, filters = seek_and_rate(clip, fmt, clip.lead)
    inputs = [*seek, "-i", str(sources[clip.media])]
    if clip.lead:
        filters.append(f"setpts=round(PTS+{_seconds(clip.lead / fmt.rate)}/TB)")
    graph = [f"[0:v:0]{','.join(filters)}[timed]"]
    label = _blurred(graph, "timed", prepared.tracks)
    look = to_project_colors(media, fmt)
    if prepared.transforms:
        look.append(
            f"vidstabtransform=input={prepared.transforms}:smoothing=20:optzoom=1:crop=black"
        )
    look += [*_shape(clip, media, fmt), "setsar=1", *(_color(clip.color) if clip.color else []),
             f"format={deep}", "tpad=stop=2:stop_mode=clone"]  # fmt: skip
    graph.append(f"[{label}]{','.join(look)}[shaped]")
    label, number = "shaped", 1

    before = timeline.previous(index)
    left = clip.dissolve - clip.lead
    if before and left > 0:
        # The clip before carries on under the start of this one, or holds its last frame.
        old = timeline.media[before.media]
        spare = int((old.frames(fmt) - before.out) / before.rate)
        first = before.whole + clip.lead
        if spare < clip.dissolve:
            first = before.whole - 1
        seek, filters = seek_and_rate(before.model_copy(update={"lead": 0}), fmt, first)
        inputs += [*seek, "-i", str(sources[before.media])]
        if spare < clip.dissolve:
            filters += ["trim=end_frame=1", f"tpad=stop={left}:stop_mode=clone"]
        filters += [f"trim=end_frame={left}", *to_project_colors(old, fmt),
                    *_shape(before, old, fmt), "setsar=1",
                    *(_color(before.color) if before.color else []),
                    f"format={deep.replace('yuv', 'yuva')}",
                    f"setpts=round(PTS+{_seconds(clip.lead / fmt.rate)}/TB)",
                    f"fade=t=out:st=0:d={seconds(clip.dissolve):.6f}:alpha=1"]  # fmt: skip
        graph.append(f"[{number}:v:0]{','.join(filters)}[old]")
        graph.append(f"[{label}][old]overlay=0:0:eof_action=pass:format={_OVERLAY[deep]}[mixed]")
        label, number = "mixed", number + 1

    # White text in HDR is diffuse white, not the brightest white the format has.
    dim = {None: "", "HLG": "lutrgb=r=val*0.75:g=val*0.75:b=val*0.75,",
           "PQ": "lutrgb=r=val*0.58:g=val*0.58:b=val*0.58,"}[fmt.hdr]  # fmt: skip
    begins = timeline.starts()[index] - clip.lead
    for title in timeline.titles:
        first = title.start - title.lead - begins
        last = first + title.frames
        visible = max(first + title.lead, clip.lead), min(last - title.tail, clip.whole - clip.tail)
        if visible[0] >= visible[1]:
            continue
        drawn = pictures[title.id]
        inputs += ["-loop", "1", "-framerate", rate, "-i", drawn.name]
        fade = seconds(title.fade)
        fades = "" if not title.fade else (
            f"fade=t=in:st=0:d={fade:.6f}:alpha=1,"
            f"fade=t=out:st={seconds(title.frames) - fade:.6f}:d={fade:.6f}:alpha=1,")  # fmt: skip
        skip = max(clip.lead - first, 0)
        graph.append(
            f"[{number}:v:0]format=rgba,{dim}trim=start_frame={skip}:end_frame={title.frames},"
            f"{fades}scale=out_color_matrix={matrix}:out_range=tv,"
            f"format={deep.replace('yuv', 'yuva')},"
            f"setpts=round(PTS+({seconds(first):.6f})/TB)[title{number}]"
        )
        half = seconds(Fraction(1, 2))
        window = _enable(seconds(visible[0]) - half, seconds(visible[1]) - half)
        graph.append(f"[{label}][title{number}]overlay={drawn.x}:{drawn.y}:eof_action=pass"
                     f":format={_OVERLAY[deep]}:{window}[with{number}]")  # fmt: skip
        label, number = f"with{number}", number + 1

    if prepared.captions:
        name, x, y = prepared.captions
        inputs += ["-f", "concat", "-safe", "0", "-i", name]  # the list is ours
        graph.append(f"[{number}:v:0]fps=fps={rate}:start_time=0:round=near,format=rgba,{dim}"
                     f"scale=out_color_matrix={matrix}:out_range=tv,"
                     f"format={deep.replace('yuv', 'yuva')},"
                     f"setpts=round(PTS+{_seconds(clip.lead / fmt.rate)}/TB)[said]")  # fmt: skip
        graph.append(f"[{label}][said]overlay={x}:{y}:eof_action=repeat"
                     f":format={_OVERLAY[deep]}[captioned]")  # fmt: skip
        label = "captioned"

    ending: list[str] = []
    if clip.fade_in:
        ending.append(f"fade=t=in:st=0:d={seconds(clip.fade_in):.6f}")
    if clip.fade_out:
        start = seconds(clip.whole - clip.fade_out)
        ending.append(f"fade=t=out:st={start:.6f}:d={seconds(clip.fade_out):.6f}")
    if clip.lead:
        ending.append(f"setpts=round(PTS-{_seconds(clip.lead / fmt.rate)}/TB)")
    graph.append(f"[{label}]{','.join(ending or ['null'])}[out]")
    return inputs, ";".join(graph), "[out]"


def color_tags(fmt: Format) -> tuple[str, ...]:
    if fmt.hdr is None:
        return ("-color_primaries", "bt709", "-color_trc", "bt709", "-colorspace", "bt709",
                "-color_range", "tv")  # fmt: skip
    curve = {"HLG": "arib-std-b67", "PQ": "smpte2084"}[fmt.hdr]
    return ("-color_primaries", "bt2020", "-color_trc", curve, "-colorspace", "bt2020nc",
            "-color_range", "tv")  # fmt: skip


def video_piece(
    timeline: Timeline,
    index: int,
    sources: dict[str, Path],
    encoder: Encoder,
    ffmpeg_version: str,
    pictures: dict[str, Drawn],
    prepared: Prepared = _NOTHING,
) -> Piece:
    clip, fmt = timeline.video[index], timeline.format
    inputs, graph, label = picture_graph(timeline, index, sources, pictures, prepared)
    tags = color_tags(fmt)
    # Encoders take these from the frames, not from the options.
    named = (f"setparams=color_primaries={tags[1]}:color_trc={tags[3]}:colorspace={tags[5]}"
              ":range=tv")  # fmt: skip
    graph += f";{label}{named},{encoder.filter_suffix}[coded]"
    encode = ("-c:v", encoder.name, *encoder.quality_args, "-g", str(round(fmt.rate * 2)),
              *(("-tag:v", "hvc1") if encoder.codec == "hevc" else ()), *tags,
              "-video_track_timescale", str(track_timescale(fmt)))  # fmt: skip
    decode = ("-hwaccel", "cuda") if encoder.name.endswith("_nvenc") else ()
    # Paths may differ between runs; what counts is the content behind them.
    marks = {str(path): timeline.media[m].fingerprint for m, path in sources.items()}
    key = _key(kind="video", inputs=[marks.get(i, i) for i in inputs], frames=clip.frames,
               filters=graph, encode=encode, ffmpeg=ffmpeg_version, look=LOOK)  # fmt: skip
    args = (*BASE, "-progress", "pipe:1", *encoder.global_args, *decode, *inputs,
            "-filter_complex", graph, "-map", "[coded]", "-an", "-sn", "-dn",
            "-map_metadata", "-1", "-frames:v", str(clip.frames), *encode)  # fmt: skip
    return Piece(f"{key}.mp4", timeline.describe(index), args, frames=clip.frames)


def _audio_piece(
    timeline: Timeline, span: Span, start: int, source: Path, where: str,
    fades: tuple[int, int], begin: Fraction, speed: Fraction = Fraction(1), gain_db: float = 0.0,
    longer: int = 0, curves: tuple[str, str] = ("tri", "tri"),
) -> Piece:  # fmt: skip
    fmt, media = timeline.format, timeline.media[span.media]
    samples = fmt.sample_at(start + span.frames + longer) - fmt.sample_at(start)
    seek = ("-ss", _seconds(begin / fmt.rate)) if begin else ()
    fade_out = min(fades[1], samples)
    fade_in = min(fades[0], samples - fade_out)
    tempo, left = [], float(speed)
    while left != 1:  # each step stays in the range that sounds best
        step = min(max(left, 0.5), 2.0)
        tempo.append(f"atempo={step:.6f}")
        left = 1 if abs(left / step - 1) < 1e-6 else left / step
    chain = ",".join([
        f"aresample={fmt.audio_rate}:async=1:first_pts=0",
        "aformat=sample_fmts=flt:channel_layouts=stereo",
        *tempo,
        f"apad=whole_len={samples}",
        f"atrim=end_sample={samples}",
        f"volume={gain_db}dB",
        # ffmpeg refuses a fade of no length
        *([f"afade=t=in:ss=0:ns={fade_in}:curve={curves[0]}"] if fade_in else []),
        *([f"afade=t=out:ss={samples - fade_out}:ns={fade_out}:curve={curves[1]}"]
          if fade_out else []),
    ])  # fmt: skip
    key = _key(kind="audio", source=media.fingerprint, seek=seek, filters=chain)
    args = (*BASE, *seek, "-i", str(source), "-map", "0:a:0", "-vn", "-sn", "-dn",
            "-af", chain, "-f", "f32le")  # fmt: skip
    # Without a sound track the worker writes silence: args is empty.
    return Piece(f"{key}.f32", where, args if media.has_audio else (), samples=samples)


def clip_audio(
    timeline: Timeline, index: int, source: Path, rise: int = 0, longer: int = 0
) -> Piece:
    """The sound of a clip. In a dissolve it fades in over `rise` frames; when the next clip
    dissolves in, it goes on for `longer` frames after its end, fading out."""
    clip, fmt = timeline.video[index], timeline.format
    longer = 0 if clip.tail else longer
    fades = (max(fmt.sample_at(max(clip.sound_in - clip.lead, rise - clip.lead, 0)), EDGE_SAMPLES),
             max(fmt.sample_at(longer or max(clip.sound_out - clip.tail, 0)),
                 EDGE_SAMPLES))  # fmt: skip
    curves = ("qsin" if rise > clip.sound_in else "tri", "qsin" if longer else "tri")
    return _audio_piece(timeline, clip, timeline.starts()[index], source, timeline.describe(index),
                        fades, clip.start_in + clip.lead * clip.rate, clip.rate,
                        clip.gain_db, longer, curves)  # fmt: skip


def earlier_audio(timeline: Timeline, source: Path, after: int) -> Piece:
    """For a part that begins inside a dissolve: what is still heard of the clip before it."""
    clip, fmt = timeline.before, timeline.format
    assert clip is not None  # noqa: S101
    ended = clip.model_copy(update={"lead": clip.whole, "tail": 0})
    fade = max(fmt.sample_at(after), EDGE_SAMPLES)
    return _audio_piece(timeline, ended, 0, source, "The clip before", (0, fade),
                        clip.start_in + clip.whole * clip.rate, clip.rate, clip.gain_db,
                        after, ("tri", "qsin"))  # fmt: skip


def music_audio(timeline: Timeline, music: Music, source: Path) -> Piece:
    """At its own level: the mix decides how loud it gets."""
    fmt = timeline.format
    fades = (max(fmt.sample_at(music.fade_in), EDGE_SAMPLES),
             max(fmt.sample_at(music.fade_out), EDGE_SAMPLES))  # fmt: skip
    where = f"Music {music.id} at {timeline.timecode(music.start)}"
    return _audio_piece(timeline, music, music.start, source, where, fades,
                        Fraction(music.start_in))  # fmt: skip


def detect_shake(timeline: Timeline, index: int, source: Path) -> tuple[str, tuple[str, ...]]:
    """Name of the motion file for one clip, and the command that measures it."""
    clip, fmt = timeline.video[index], timeline.format
    seek, filters = seek_and_rate(clip, fmt, clip.lead)
    key = _key(kind="shake", source=timeline.media[clip.media].fingerprint, seek=seek,
               filters=filters, frames=clip.frames)  # fmt: skip
    name = f"{key}.trf"
    chain = ",".join([*filters, f"vidstabdetect=shakiness=6:accuracy=12:result=part-{name}"])
    return name, (*BASE, "-progress", "pipe:1", *seek, "-i", str(source), "-map", "0:v:0",
                  "-frames:v", str(clip.frames), "-vf", chain, "-f", "null", "-")  # fmt: skip


def known_tracks(
    timeline: Timeline, index: int, cache: Path
) -> list[tuple[str, int, int, int, int]]:
    """Blurs whose path a render has already worked out."""
    found = []
    for number in range(len(timeline.video[index].blur)):
        name = track_key(timeline, index, number)
        saved = cache / f"{name}.json"
        if saved.exists():
            track = json.loads(saved.read_text())
            x, y, w, h = track["box"]
            found.append((f"{name}.cmd" if track["moves"] else "", x, y, w, h))
    return found


def track_key(timeline: Timeline, index: int, number: int) -> str:
    clip = timeline.video[index]
    return _key(kind="track", method=7,
                source=timeline.media[clip.media].fingerprint, number=number,
                clip=[clip.start_in, clip.out, clip.speed], fps=timeline.format.fps,
                blur=clip.blur[number].model_dump())  # fmt: skip


def concat_list(pieces: list[Piece], fmt: Format) -> str:
    """Names are our own hashes, relative to the cache folder, so nothing needs quoting."""
    lines = ["ffconcat version 1.0"]
    for piece in pieces:
        lines += [f"file {piece.file}", f"duration {_seconds(piece.frames / fmt.rate)}"]
    return "\n".join(lines) + "\n"


def limiter(timeline: Timeline, drive_db: float, limit_db: float) -> str:
    rate = timeline.format.audio_rate
    # At four times the rate the limiter also sees the peaks between samples.
    return (f"volume={drive_db:.2f}dB,aresample={rate * 4},"
            f"alimiter=limit={10 ** (limit_db / 20):.5f}:level=0:latency=1:attack=3:release=60,"
            f"aresample={rate}")  # fmt: skip


def join_command(
    timeline: Timeline, list_file: str, mixed: str, drive_db: float, limit_db: float
) -> tuple[str, ...]:
    fmt = timeline.format
    raw = ("-f", "f32le", "-ar", str(fmt.audio_rate), "-ac", "2", "-i")
    rate = f"{fmt.rate.numerator}/{fmt.rate.denominator}"
    # Put every frame exactly on the project's grid after joining.
    exact = f"round(({{0}})*TB*{rate})/({rate})/TB"
    setts = f"setts=pts='{exact.format('PTS')}':dts='{exact.format('DTS')}'"
    return (*BASE, "-f", "concat", "-i", list_file, *raw, mixed, "-map", "0:v:0", "-map", "1:a:0",
            "-af", limiter(timeline, drive_db, limit_db), "-c:v", "copy", "-bsf:v", setts,
            "-video_track_timescale", str(track_timescale(fmt)),
            "-c:a", "aac", "-b:a", "320k", "-ar", str(fmt.audio_rate),
            "-movflags", "+faststart", "-f", "mp4")  # fmt: skip


def estimate_bytes(timeline: Timeline) -> int:
    """Room for cached pieces, raw sound and the finished file, on the generous side."""
    fmt = timeline.format
    seconds = timeline.frames / fmt.rate
    video = fmt.width * fmt.height * timeline.frames * 0.15 / 8
    return int(video * 2.2 + seconds * fmt.audio_rate * 8 * (2 + len(timeline.music)))
