"""Render a timeline revision: cached pieces, then one join, checked at every step."""

import json
import os
import shutil
import subprocess
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from clipwrench.core import captions, crossfade, encoders, render_plan, strips, titles
from clipwrench.core.crossfade import Blend
from clipwrench.core.encoders import Encoder
from clipwrench.core.errors import UserError
from clipwrench.core.probe import fingerprint
from clipwrench.core.project import Project, write_atomic
from clipwrench.core.render_plan import Piece, Prepared
from clipwrench.core.renders import Preset, remember, resized, shrunk
from clipwrench.core.timeline import Timeline
from clipwrench.core.titles import Drawn
from clipwrench.worker.mix import measure, raw_input
from clipwrench.worker.process import FfmpegError, run_ffmpeg

SAMPLE_BYTES = 8  # stereo, 32-bit float


@dataclass
class _Context:
    cache: Path
    log: Path
    progress: Callable[[float], None]
    made: int = 0
    reused: int = 0
    warnings: list[str] = field(default_factory=list)
    begin: int = 0  # where the rendered part starts on the timeline


def packet_times(path: Path) -> tuple[list[int], int]:
    """Every video packet's time in clock ticks, sorted, and the clock's rate."""
    done = subprocess.run(  # noqa: S603
        ["ffprobe", "-v", "error", "-select_streams", "v:0", "-show_entries",  # noqa: S607
         "packet=pts:stream=time_base", "-of", "json", "-i", str(path.absolute())],
        capture_output=True, text=True, stdin=subprocess.DEVNULL, check=True,
    )  # fmt: skip
    data = json.loads(done.stdout)
    clock = int(data["streams"][0]["time_base"].partition("/")[2])
    return sorted(int(p["pts"]) for p in data.get("packets", [])), clock


def _finish(part: Path, final: Path) -> None:
    """A file under its final name is always complete, even after a power cut."""
    with part.open("rb") as file:
        os.fsync(file.fileno())
    part.replace(final)


def _damage_warning(piece: Piece) -> str:
    """ffmpeg hides corrupt video by freezing the picture, and still reports success."""
    return (f"{piece.where}: parts of the source could not be decoded, so the picture may freeze "
            "or break up here. Look at this clip, and use another take if it does.")  # fmt: skip


def _make_video(piece: Piece, ctx: _Context, done_frames: int, total: int) -> None:
    final = ctx.cache / piece.file
    damaged = final.with_suffix(".damaged")  # remembered, so a reused piece still warns
    if final.exists():
        ctx.reused += 1
        if damaged.exists():
            ctx.warnings.append(_damage_warning(piece))
        return
    part = final.with_name(f"part-{piece.file}")

    def on_frame(frame: int) -> None:
        ctx.progress((done_frames + min(frame, piece.frames)) / total)

    if run_ffmpeg((*piece.args, part.name), ctx.log, ctx.cache, on_frame):
        damaged.touch()
        ctx.warnings.append(_damage_warning(piece))
    count = len(packet_times(part)[0])
    if count != piece.frames:
        part.unlink()
        raise UserError(
            f"the source gave {count} frames where {piece.frames} were needed.",
            "Trim the clip a little earlier, or check that the file is complete.",
            piece.where, str(ctx.log),
        )  # fmt: skip
    _finish(part, final)
    ctx.made += 1


def _make_audio(piece: Piece, ctx: _Context) -> None:
    final = ctx.cache / piece.file
    if final.exists():
        return
    part = final.with_name(f"part-{piece.file}")
    size = piece.samples * SAMPLE_BYTES
    if piece.args:
        try:
            run_ffmpeg((*piece.args, part.name), ctx.log, ctx.cache)
        except FfmpegError as exc:
            raise UserError(f"its sound can't be read ({exc.reason}).", "Try re-saving the file.",
                            piece.where, str(ctx.log)) from exc  # fmt: skip
    else:
        with part.open("wb") as file:
            file.truncate(size)
    if part.stat().st_size != size:
        got = part.stat().st_size // SAMPLE_BYTES
        raise UserError(f"its sound has {got} samples instead of {piece.samples}.",
                        "This is a bug in the renderer; please report it.",
                        piece.where, str(ctx.log))  # fmt: skip
    _finish(part, final)


def _sources(project: Project, timeline: Timeline) -> dict[str, Path]:
    used = {c.media for c in timeline.video} | {m.media for m in timeline.music}
    used |= {timeline.before.media} if timeline.before else set()
    paths: dict[str, Path] = {}
    for media_id in used:
        media = timeline.media[media_id]
        path = project.media_path(media.path)
        if fingerprint(path) != media.fingerprint:
            raise UserError(f"{media.path} has changed since it was added.",
                            "Add it again and check the clips that use it.")  # fmt: skip
        paths[media_id] = path
    return paths


def _check_space(project: Project, timeline: Timeline) -> None:
    need, free = render_plan.estimate_bytes(timeline), shutil.disk_usage(project.folder).free
    if free < need + (1 << 30):
        raise UserError(
            f"This render needs about {need / 1e9:.1f} GB and only {free / 1e9:.1f} GB is free.",
            "Free some space (at least 1 GB more than the estimate) and start it again.",
        )


def _write_captions(timeline: Timeline, index: int, said: list[captions.Shown], ctx: _Context
                    ) -> tuple[str, int, int] | None:  # fmt: skip
    strip = strips.strip(timeline, index, said, ctx.begin)
    if strip is None:
        return None
    for name, shown in strip.pictures.items():
        if not (ctx.cache / name).exists():
            part = ctx.cache / f"part-{name}"
            part.write_bytes(strips.picture(shown, strip.band))
            part.replace(ctx.cache / name)
    (ctx.cache / strip.name).write_text(strip.text)
    return strip.name, strip.band.x, strip.band.y


def _prepare(timeline: Timeline, index: int, source: Path, said: list[captions.Shown],
             ctx: _Context) -> Prepared:  # fmt: skip
    """Measure camera shake and follow blurred things. Both are kept for next time."""
    clip = timeline.video[index]
    shake = ""
    if clip.stabilize:
        shake, command = render_plan.detect_shake(timeline, index, source)
        if not (ctx.cache / shake).exists():
            run_ffmpeg(command, ctx.log, ctx.cache)
            _finish(ctx.cache / f"part-{shake}", ctx.cache / shake)
    for number, blur in enumerate(clip.blur):
        name = render_plan.track_key(timeline, index, number)
        saved = ctx.cache / f"{name}.json"
        if not saved.exists():
            from clipwrench.worker.track import blur_track

            commands = ctx.cache / f"{name}.cmd"
            media = timeline.media[clip.media]
            made = blur_track(source, clip, media, timeline.format, blur, commands, number)
            write_atomic(saved, json.dumps(made))
        for first, last in json.loads(saved.read_text())["lost"][:5]:
            a, b = (max(n - clip.lead, 0) for n in (first, last))
            at = ctx.begin + timeline.starts()[index]
            if first - clip.lead < clip.frames and last > clip.lead:
                ctx.warnings.append(
                    f"Clip {clip.id}: the blur could not see what it follows in "
                    f"timeline frames {at + a} to {at + min(b, clip.frames)}. It is out of the "
                    "picture, or uncovered. Look with view_frames, and add a blur_region with "
                    "follow off, or another box, where it shows."
                )
    return Prepared(shake, tuple(render_plan.known_tracks(timeline, index, ctx.cache)),
                    _write_captions(timeline, index, said, ctx))  # fmt: skip


def _render_with(encoder: Encoder, timeline: Timeline, sources: dict[str, Path],
                 pictures: dict[str, Drawn], prepared: list[Prepared],
                 ctx: _Context) -> list[Piece]:  # fmt: skip
    version = encoders.ffmpeg_version()
    pieces, done = [], 0
    for index, clip in enumerate(timeline.video):
        piece = render_plan.video_piece(timeline, index, sources, encoder, version, pictures,
                                        prepared[index])  # fmt: skip
        try:
            _make_video(piece, ctx, done, timeline.frames)
        except FfmpegError as exc:
            exc.add_note(piece.where)
            raise
        pieces.append(piece)
        done += clip.frames
        ctx.progress(done / timeline.frames)
    return pieces


def _join_sound(path: Path, total: int, placed: list[tuple[Path, int]]) -> None:
    """Lay the clips' sound in a row. Where one goes on under the next, the two add up."""
    import numpy as np

    with path.open("wb") as file:
        file.truncate(total * SAMPLE_BYTES)
    if not total:
        return
    row = np.memmap(path, np.float32, "r+", shape=(total, 2))
    for piece, at in placed:
        if not piece.stat().st_size:
            continue
        sound = np.memmap(piece, np.float32, "r").reshape(-1, 2)
        first, last = max(-at, 0), min(len(sound), total - at)
        for a in range(first, last, 1 << 20):
            b = min(a + (1 << 20), last)
            row[at + a : at + b] += sound[a:b]
    row.flush()


def _make_mix(timeline: Timeline, sources: dict[str, Path], blends: dict[int, Blend],
              ctx: _Context) -> dict[str, Any]:  # fmt: skip
    """All sound of the timeline, at its final levels, in part-mix.f32."""
    from clipwrench.worker import mix

    cache, rate, fmt = ctx.cache, timeline.format.audio_rate, timeline.format
    none = Blend()
    speech = [render_plan.clip_audio(timeline, i, sources[c.media], blends.get(i, none).rise,
                                     blends.get(i + 1, none).after)
              for i, c in enumerate(timeline.video)]  # fmt: skip
    places = [fmt.sample_at(start) for start in timeline.starts()]
    if timeline.before and (after := blends.get(0, none).after) > timeline.video[0].lead:
        speech.append(render_plan.earlier_audio(timeline, sources[timeline.before.media], after))
        places.append(-fmt.sample_at(timeline.video[0].lead))
    music = [render_plan.music_audio(timeline, m, sources[m.media]) for m in timeline.music]
    for piece in (*speech, *music):
        _make_audio(piece, ctx)
    joined = cache / "part-speech.f32"
    _join_sound(joined, fmt.sample_at(timeline.frames),
                [(cache / p.file, at) for p, at in zip(speech, places, strict=True)])  # fmt: skip

    def loudness(path: Path) -> float | None:
        if timeline.loudness is None or path.stat().st_size < rate * SAMPLE_BYTES // 2:
            return None
        return mix.measure(mix.raw_input(path, rate), ctx.log, cache)["integrated_lufs"]

    voice = loudness(joined)
    tracks = [mix.Track(m, cache / p.file, loudness(cache / p.file))
              for m, p in zip(timeline.music, music, strict=True)]  # fmt: skip
    return mix.mix(joined, voice, tracks, timeline.format, timeline.loudness,
                   cache / "part-mix.f32")  # fmt: skip


def _drive(timeline: Timeline, mixed: Path, expected: float | None, ctx: _Context) -> float:
    """Taming peaks costs loudness. Find the gain that gives it back, by measuring."""
    drive = 0.0
    if expected is None:
        return drive
    rate = timeline.format.audio_rate
    for _ in range(3):
        chain = render_plan.limiter(timeline, drive, -1.5)
        got = measure(raw_input(mixed, rate), ctx.log, ctx.cache, chain)["integrated_lufs"]
        if got is None or expected - got < 0.3 or drive > 4:
            break
        drive += (expected - got) * 1.3
    return drive


def verify(path: Path, timeline: Timeline) -> dict[str, Any]:
    """Trust the file, not the exit code."""
    fmt = timeline.format
    times, clock = packet_times(path)
    tick = clock / fmt.rate
    if times != [round(i * tick) for i in range(timeline.frames)]:
        raise UserError(
            f"The finished file has {len(times)} frames, not an even {timeline.frames}.",
            "This is a bug in the renderer; please report it.",
        )
    probe = subprocess.run(  # noqa: S603
        ["ffprobe", "-v", "error", "-select_streams", "a:0", "-show_entries",  # noqa: S607
         "stream=duration", "-of", "csv=p=0", "-i", str(path.absolute())],
        capture_output=True, text=True, stdin=subprocess.DEVNULL, check=True,
    )  # fmt: skip
    video_s, audio_s = float(timeline.frames / fmt.rate), float(probe.stdout.strip())
    if abs(video_s - audio_s) > float(1 / fmt.rate):
        raise UserError(f"The sound lasts {audio_s:.3f} s and the picture {video_s:.3f} s.",
                        "This is a bug in the renderer; please report it.")  # fmt: skip
    return {"frames": len(times), "video_seconds": video_s, "audio_seconds": audio_s}


def render(project: Project, revision: int, output_name: str, log: Path,
           progress: Callable[[float], None], preview: bool = False,
           span: tuple[int, int] | None = None, preset: Preset = "source",
           ) -> dict[str, Any]:  # fmt: skip
    timeline = resized(project.revision(revision), preset)
    said = captions.on_screen(project, timeline)
    unheard = captions.unheard(project, timeline) if timeline.captions else []
    if span:
        timeline = timeline.slice(*span)
    if preview:
        timeline = shrunk(timeline)
    if not timeline.video:
        raise UserError("The timeline has no clips.", "Insert at least one clip first.")
    if problems := timeline.problems():
        raise UserError(" ".join(problems), "Fix the timeline and render again.")
    if missing := encoders.missing_filters(render_plan.REQUIRED_FILTERS):
        raise UserError(f"This ffmpeg lacks: {', '.join(missing)}.",
                        "Use the ffmpeg that comes with the snap.")  # fmt: skip
    sources = _sources(project, timeline)
    _check_space(project, timeline)
    cache = project.work / "cache"
    cache.mkdir(parents=True, exist_ok=True)
    project.output.mkdir(exist_ok=True)
    for stale in cache.glob("part-*"):
        stale.unlink()
    ctx = _Context(cache, log, lambda share: progress(share * 0.95),
                   begin=span[0] if span else 0)  # fmt: skip

    fmt = timeline.format
    pictures = {t.id: titles.draw(t, fmt.width, fmt.height) for t in timeline.titles}
    for picture in pictures.values():
        (cache / picture.name).write_bytes(picture.png)
    prepared = [
        _prepare(timeline, i, sources[c.media], said, ctx) for i, c in enumerate(timeline.video)
    ]
    if unheard:
        ctx.warnings.append(f"No captions for {', '.join(unheard[:5])}: not transcribed.")
    blends, unknown = crossfade.blends(project, timeline)
    for index in unknown:
        ctx.warnings.append(f"{timeline.describe(index)}: the sound cuts over at once in this "
                            "dissolve, because a clip was not transcribed.")  # fmt: skip
    doubts = list(ctx.warnings)

    failed: dict[str, str] = {}
    while True:
        encoder, _ = encoders.choose_encoder(frozenset(failed), timeline.format.hdr is not None)
        if encoder is None:
            where, reason = next(reversed(failed.items()), ("", "no video encoder works here"))
            raise UserError(f"Every encoder failed; the last said: {reason}.",
                            "If other files render, this one is probably damaged.",
                            where, str(log))  # fmt: skip
        try:
            pieces = _render_with(encoder, timeline, sources, pictures, prepared, ctx)
            break
        except FfmpegError as exc:
            # All pieces must come from one encoder to join, so begin again with the next.
            failed[encoder.name] = f"{exc.reason} ({'; '.join(exc.__notes__)})"
            ctx.made = ctx.reused = 0
            ctx.warnings[:] = doubts

    balance = _make_mix(timeline, sources, blends, ctx)
    list_file, mixed = cache / "part-join.txt", cache / "part-mix.f32"
    list_file.write_text(render_plan.concat_list(pieces, timeline.format))
    final = project.output / output_name
    final.parent.mkdir(exist_ok=True)
    part = final.with_name(f".{final.name}.part")
    limit, drive = -1.5, _drive(timeline, mixed, balance.pop("expected_lufs"), ctx)
    try:
        while True:
            command = render_plan.join_command(
                timeline, list_file.name, mixed.name, drive, limit)  # fmt: skip
            run_ffmpeg((*command, str(part.absolute())), log, cache)
            checked = verify(part, timeline)
            sound = measure(("-i", str(part.absolute())), log, cache)
            peak = sound["true_peak_dbtp"]
            if peak is None or peak <= -1.0 or limit < -6:
                break
            limit -= peak + 1.2  # coding the sound can push peaks up: go lower and check again
    except FfmpegError as exc:
        part.unlink(missing_ok=True)
        raise UserError(f"Joining the clips failed: {exc.reason}.", "Start the render again.",
                        log=str(log)) from exc  # fmt: skip
    finally:
        list_file.unlink(missing_ok=True)
        (cache / "part-speech.f32").unlink(missing_ok=True)
        mixed.unlink(missing_ok=True)
    _finish(part, final)
    levels = {**sound, **balance}
    remember(project, output_name, {"edit": project.id, "revision": revision, 
                                    "span": list(span) if span else None,
                                    "preview": preview, "preset": preset,
                                    "sound": levels})  # fmt: skip
    return {
        "output": str(final), "revision": revision, "encoder": encoder.name,
        "encoders_failed": failed, "pieces_rendered": ctx.made, "pieces_reused": ctx.reused,
        "warnings": ctx.warnings, "sound": levels,
        **checked,
    }  # fmt: skip
