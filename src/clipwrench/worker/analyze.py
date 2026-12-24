"""The analysis jobs. Each writes one cached result and returns a short summary."""

import json
import re
from collections.abc import Callable, Iterable
from fractions import Fraction
from pathlib import Path
from typing import Any

from clipwrench.core.analysis import cache_file
from clipwrench.core.errors import UserError
from clipwrench.core.project import Project, write_atomic
from clipwrench.core.speech_models import WHISPER_ANY, WHISPER_EN, needed_for
from clipwrench.core.timeline import Media
from clipwrench.worker.process import FfmpegError, run_ffmpeg

Progress = Callable[[float], None]


def _part(progress: Progress, low: float, high: float) -> Progress:
    return lambda share: progress(low + (high - low) * share)


def analyze(kind: str, project: Project, params: dict[str, Any], log: Path,
            progress: Progress) -> dict[str, Any]:  # fmt: skip
    media = project.timeline().media.get(params["media"])
    if media is None:
        raise UserError(f"There is no media '{params['media']}'.", "Run media_scan again.")
    source = project.media_path(media.path)
    work = project.work / "analysis"
    work.mkdir(parents=True, exist_ok=True)
    make = {"sound": _sound, "scenes": _scenes, "transcript": _transcript, "vocals": _vocals}[kind]
    result = make(project, media, source, params["variant"], log, progress)
    path = cache_file(project, media, kind, params["variant"])  # type: ignore[arg-type]
    write_atomic(path, json.dumps(result, ensure_ascii=False))
    return {"media": params["media"], "kind": kind}


def _need_sound(media: Media) -> None:
    if not media.has_audio:
        raise UserError(f"{media.path} has no sound.", "Pick a file that has.")


def _sound(project: Project, media: Media, source: Path, _variant: str, log: Path,
           progress: Progress) -> dict[str, Any]:  # fmt: skip
    from clipwrench.worker import sound

    _need_sound(media)
    work = project.work / "analysis"
    audio = sound.load_mono(source, work, log)
    sound.save_levels(audio, cache_file(project, media, "sound", "levels"))
    progress(0.4)
    bpm, confidence = sound.tempo(audio)
    progress(0.6)
    return {**sound.loudness(source, work, log), "tempo_bpm": bpm, "tempo_confidence": confidence}


def _scenes(project: Project, media: Media, source: Path, _variant: str, log: Path,
            progress: Progress) -> dict[str, Any]:  # fmt: skip
    if not media.has_video:
        raise UserError(f"{media.path} has no picture.", "Pick a video file.")
    work = project.work / "analysis"
    report = work / f"part-scenes-{media.fingerprint}.txt"
    total = media.duration_us / 1_000_000 * 60

    def run(*decode: str) -> None:
        run_ffmpeg(("ffmpeg", "-nostdin", "-y", "-v", "error", "-progress", "pipe:1", *decode,
                    "-i", str(source), "-map", "0:v:0", "-an", "-vf",
                    "scale=320:-2:flags=fast_bilinear,format=yuv420p,scdet=threshold=8,"
                    f"metadata=mode=print:key=lavfi.scd.time:file={report.name}",
                    "-f", "null", "-"),
                   log, work, lambda n: progress(min(n / total, 0.99)))  # fmt: skip

    try:
        try:
            run("-hwaccel", "auto")
        except FfmpegError:
            run()
        found = [float(t) for t in re.findall(r"lavfi\.scd\.time=([\d.]+)", report.read_text())]
    except FfmpegError as exc:
        raise UserError(f"{media.path} can't be decoded ({exc.reason}).", "Try re-saving it.",
                        log=str(log)) from exc  # fmt: skip
    finally:
        report.unlink(missing_ok=True)
    return {"seconds": sorted({round(t, 6) for t in found})}


def _transcript(project: Project, media: Media, source: Path, language: str, log: Path,
                progress: Progress) -> dict[str, Any]:  # fmt: skip
    from clipwrench.worker import sound, speech

    _need_sound(media)
    for model in needed_for(language):
        speech.download(model, _part(progress, 0, 0.05))
    work = project.work / "analysis"
    audio = sound.load_mono(source, work, log)
    levels = cache_file(project, media, "sound", "levels")
    if not levels.exists():
        sound.save_levels(audio, levels)
    spoken = None if language == "auto" else language
    aligned = language == "en"
    end = 0.85 if aligned else 1.0
    words, heard = speech.recognize(speech.whisper(language), audio, spoken,
                                    _part(progress, 0.08, end))  # fmt: skip
    if aligned and words:
        words = speech.Aligner().align(audio, words, _part(progress, end, 1.0))
    return {"language": heard, "aligned": aligned,
            "words": [[round(a, 3), round(b, 3), text] for a, b, text in words]}  # fmt: skip


def sung(segments: Iterable[Any]) -> list[str]:
    """The words that were really sung. Over music without a voice the model makes up phrases like
    "see you in the next video", but only as a last guess it gives a very low score: -1.2 or less,
    where the faintest real singing we measured had -0.96."""
    return [
        w.word.strip()
        for s in segments
        if s.no_speech_prob < 0.5 and s.compression_ratio < 2.2 and s.avg_logprob > -1.1
        for w in s.words or []
        if w.probability > 0.5
    ]


def _vocals(project: Project, media: Media, source: Path, _variant: str, log: Path,
            progress: Progress) -> dict[str, Any]:  # fmt: skip
    """Listen for words in three places. Real lyrics come out as many confident words."""
    from clipwrench.worker import sound, speech

    _need_sound(media)
    model = next((m for m in (WHISPER_ANY, WHISPER_EN) if m.installed), None)
    if model is None:
        raise UserError(
            "Checking for vocals needs the speech model.",
            "Call transcribe on a clip with speech first; it installs the model.",
        )
    listener = speech.whisper("en" if model is WHISPER_EN else "auto")
    length = Fraction(media.duration_us, 1_000_000)
    heard: list[str] = []
    seconds = 0.0
    for number in range(3):
        start = max(float(length) * (2 * number + 1) / 6 - 15, 0)
        audio = sound.load_mono(source, project.work / "analysis", log, start=start, seconds=30)
        seconds += len(audio) / sound.SPEECH_RATE
        segments, _ = listener.transcribe(audio, word_timestamps=True, vad_filter=False,
                                          condition_on_previous_text=False)  # fmt: skip
        heard += sung(segments)
        progress((number + 1) / 3)
    per_minute = len(heard) / max(seconds, 1) * 60
    verdict = "yes" if per_minute > 20 else "maybe" if per_minute > 4 else "no"
    return {"vocals": verdict, "words_per_minute": round(per_minute, 1),
            "sample": " ".join(heard[:25])}  # fmt: skip
