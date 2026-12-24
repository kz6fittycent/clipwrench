"""Watches and listens to a finished file the way a careful editor would.

Every check compares the file itself with what the timeline promised. A finding always says where,
what and how to fix it. What could not be checked is listed too, never passed over.
"""

import difflib
import io
import json
import re
import subprocess
from collections.abc import Callable
from pathlib import Path
from typing import Any

import numpy as np

from clipwrench.core import analysis, titles
from clipwrench.core.analysis import Word
from clipwrench.core.errors import UserError
from clipwrench.core.project import Project, write_atomic
from clipwrench.core.speech_models import WHISPER_ANY, WHISPER_EN, needed_for
from clipwrench.core.timeline import Timeline
from clipwrench.worker import sound
from clipwrench.worker.mix import measure
from clipwrench.worker.process import run_ffmpeg

MIN_UNDER_SPEECH = 12.0  # dB; music closer than this makes words hard to follow
READ_WORDS_PER_SECOND = 3.0
AROUND = 2.5  # seconds listened to on each side of a cut


def _finding(severity: str, check: str, frame: int | None, what: str, fix: str
             ) -> dict[str, Any]:  # fmt: skip
    return {"severity": severity, "check": check, "frame": frame, "what": what, "fix": fix}


def _picture_faults(file: Path, timeline: Timeline, log: Path, work: Path,
                    progress: Callable[[float], None]) -> list[dict[str, Any]]:  # fmt: skip
    """Black and frozen stretches. Fades to black and stills that were asked for don't count."""
    rate = float(timeline.format.rate)
    said = run_ffmpeg(
        ("ffmpeg", "-nostdin", "-hide_banner", "-nostats", "-v", "info", "-progress", "pipe:1",
         "-hwaccel", "auto", "-i", str(file), "-map", "0:v:0", "-vf",
         "scale=320:-2:flags=fast_bilinear,format=yuv420p,blackdetect=d=0.05:pix_th=0.06:pic_th=0.99,"
         "freezedetect=n=-60dB:d=1.5", "-an", "-f", "null", "-"),
        log, work, lambda n: progress(min(n / max(timeline.frames, 1), 1)),
    )  # fmt: skip
    text = "\n".join(said)
    starts = timeline.starts()
    fades = []
    for clip, at in zip(timeline.video, starts, strict=True):
        fades += [(at - 1, at + clip.fade_in), (at + clip.frames - clip.fade_out - 1,
                                                at + clip.frames + 1)]  # fmt: skip
    found = []
    black = [(float(a), float(b)) for a, b in
             re.findall(r"black_start:\s*([\d.]+)\s+black_end:\s*([\d.]+)", text)]  # fmt: skip
    for a, b in black:
        first, last = round(a * rate), round(b * rate)
        if any(low <= first and last <= high for low, high in fades if high - low > 2):
            continue
        place = timeline.describe(timeline.locate(min(first, timeline.frames - 1))[0])
        found.append(_finding(
            "problem", "black", first,
            f"The picture is black from frame {first} to {last} ({last - first} frames), in "
            f"{place}.", "Trim that part of the clip, or use other footage there."))  # fmt: skip
    frozen = re.findall(r"freeze_start:\s*([\d.]+)(?:(?!freeze_start)[\s\S])*?"
                        r"(?:freeze_end:\s*([\d.]+)|\Z)", text)  # fmt: skip
    for start, end in frozen:
        a, b = float(start), float(end) if end else timeline.frames / rate
        if any(x <= a + 0.1 and b <= y + 0.1 for x, y in black):
            continue
        first, last = round(a * rate), round(b * rate)
        place = timeline.describe(timeline.locate(min(first, timeline.frames - 1))[0])
        found.append(_finding(
            "check", "frozen", first,
            f"Nothing moves from frame {first} to {last}, in {place}.",
            "Fine for a still or a screen recording. Otherwise use another part."))  # fmt: skip
    return found


def _still(file: Path, frame: int, timeline: Timeline) -> Any:
    fmt = timeline.format
    at = max(float((frame - 0.5) / fmt.rate), 0)
    raw = subprocess.run(  # noqa: S603
        ["ffmpeg", "-nostdin", "-v", "error", "-ss", f"{at:.6f}", "-i", str(file), "-map", "0:v:0",  # noqa: S607
         "-frames:v", "1", "-vf", "format=gray", "-f", "rawvideo", "-"],
        capture_output=True, check=True, stdin=subprocess.DEVNULL,
    ).stdout  # fmt: skip
    return np.frombuffer(raw, np.uint8).reshape(fmt.height, fmt.width).astype(np.float32)


def _title_faults(file: Path, timeline: Timeline) -> list[dict[str, Any]]:
    """Is every letter of every title really in the picture, and long enough to read?"""
    from PIL import Image

    found = []
    fmt = timeline.format
    for title in timeline.titles:
        shown = title.frames - title.lead - title.tail
        first, last = title.start, title.start + shown
        name = f"The title '{' / '.join(title.lines)}'"
        words = sum(len(line.split()) for line in title.lines)
        seconds = float(shown / fmt.rate)
        needed = max(words / READ_WORDS_PER_SECOND, 1.0)
        if seconds < needed:
            found.append(_finding(
                "problem", "title", first,
                f"{name} is up for {seconds:.1f} s, too short to read.",
                f"Show it for at least {round(needed * float(fmt.rate))} frames."))  # fmt: skip
        if last > timeline.frames:
            found.append(_finding("problem", "title", first, f"{name} is cut off by the end.",
                                  "Start it earlier."))  # fmt: skip
        middle = min((first + last) // 2, timeline.frames - 1)
        index = timeline.locate(middle)[0]
        begins = timeline.starts()[index]
        clip = timeline.video[index]
        if middle - begins < clip.fade_in or begins + clip.frames - middle <= clip.fade_out:
            continue  # the picture is fading there, letters and all
        # Draw it again from its text and compare: letters are white, their edges dark.
        art = titles.draw(title.model_copy(update={"lead": 0, "tail": 0}), fmt.width, fmt.height)
        picture = Image.open(io.BytesIO(art.png))
        alpha = np.asarray(picture.getchannel("A"), np.float32) / 255
        tone = np.asarray(picture.convert("L"), np.float32)
        frame = _still(file, middle, timeline)
        area = frame[art.y : art.y + art.height, art.x : art.x + art.width]
        alpha, tone = (
            alpha[: area.shape[0], : area.shape[1]],
            tone[: area.shape[0], : area.shape[1]],
        )
        letters = (alpha > 0.98) & (tone > 235)
        limit = {None: 200, "HLG": 150, "PQ": 115}[fmt.hdr]
        # Look at each part of the width on its own, so one missing letter can't hide.
        missing = []
        step = max(art.height // 3, 12)
        for x in range(0, art.width, step):
            part = letters[:, x : x + step]
            if part.sum() >= 12:
                hit = float((area[:, x : x + step][part] > limit).mean())
                missing.append(hit < 0.7)
        if missing and any(missing):
            share = round(100 * sum(missing) / len(missing))
            found.append(_finding(
                "problem", "title", middle,
                f"{name} is not fully visible: about {share}% of its width is missing or covered.",
                "Look at this frame with view_frames, and shorten or move the title."))  # fmt: skip
    return found


def _transcripts(project: Project, timeline: Timeline) -> dict[str, tuple[str, list[Word], Any]]:
    result = {}
    for media_id in {c.media for c in timeline.video}:
        media = timeline.media[media_id]
        pattern = analysis.cache_file(project, media, "transcript", "*").name
        files = sorted((project.work / "analysis").glob(pattern))
        if files:
            language = files[0].stem.rpartition("-")[2]
            result[media_id] = (language, *analysis.load_speech(project, media, language))
    return result


def _joined(timeline: Timeline, index: int) -> bool:
    """Does the next clip simply carry on where this one stops?"""
    a, b = timeline.video[index], timeline.video[index + 1]
    return a.media == b.media and a.out == b.start_in and a.speed == b.speed


def _cut_words(timeline: Timeline, spoken: dict[str, tuple[str, list[Word], Any]]
               ) -> dict[tuple[int, str], dict[str, Any]]:  # fmt: skip
    """Cuts that the source's own word times place inside a word."""
    found: dict[tuple[int, str], dict[str, Any]] = {}
    rate = float(timeline.format.rate)
    starts = timeline.starts()
    for index, clip in enumerate(timeline.video):
        if clip.media not in spoken or clip.gain_db < -30:
            continue
        _, words, levels = spoken[clip.media]
        for side, frame in (("start", clip.start_in), ("end", clip.out)):
            if clip.lead if side == "start" else clip.tail:
                continue  # the edge of a partial preview, not a cut
            neighbor = index - 1 if side == "start" else index
            if 0 <= neighbor < len(timeline.video) - 1 and _joined(timeline, neighbor):
                continue
            at = frame / rate
            word = next((w for w in words if w.start + 0.03 < at < w.end - 0.03), None)
            if word is None:
                continue
            around = levels.quiet[int(at / analysis.STEP) - 4 : int(at / analysis.STEP) + 4]
            if len(around) and around.mean() > 0.6:
                continue  # the word's written time is generous, but the cut is in silence
            where = starts[index] if side == "start" else starts[index] + clip.frames
            whole = word.start if side == "start" else word.end  # keep the word
            found[index, side] = _finding(
                "problem", "clipped word", where,
                f"{timeline.describe(index)} {'starts' if side == 'start' else 'stops'} inside "
                f"the word '{word.text}'.",
                f"Move its {'in' if side == 'start' else 'out'} from {frame} to about "
                f"{round(whole * rate)}, or use the phrase edges from transcript_read.",
            )  # fmt: skip
    return found


def _plain(text: str) -> str:
    return re.sub(r"[^\w']", "", text.lower().replace("\u2019", "'"))


def _listen(file: Path, timeline: Timeline, spoken: dict[str, tuple[str, list[Word], Any]],
            log: Path, work: Path, progress: Callable[[float], None]
            ) -> tuple[list[dict[str, Any]], int]:  # fmt: skip
    """Transcribe the finished mix around every cut and look for words that got lost."""
    from clipwrench.worker import speech

    fmt, starts = timeline.format, timeline.starts()
    rate = float(fmt.rate)
    # What should be heard, on the timeline's clock.
    expected: list[tuple[float, float, str, int]] = []
    for index, (clip, start) in enumerate(zip(timeline.video, starts, strict=True)):
        if clip.media not in spoken or not 0.7 <= clip.rate <= 1.5 or clip.gain_db < -30:
            continue
        first = clip.source_frame(0) / rate
        for word in spoken[clip.media][1]:
            a, b = ((t - first) / float(clip.rate) + start / rate for t in (word.start, word.end))
            if start / rate <= (a + b) / 2 < (start + clip.frames) / rate and _plain(word.text):
                expected.append((a, b, word.text, index))
    cuts = [at for n, at in enumerate(starts) if n and not _joined(timeline, n - 1)]
    cuts = [0, *cuts, timeline.frames]
    near = {c for c in cuts if any(abs(b - c / rate) < 1.2 or abs(a - c / rate) < 1.2
                                   for a, b, _, _ in expected)}  # fmt: skip
    if not near:
        return [], 0
    language = next(iter(spoken.values()))[0]
    model = next((m for m in needed_for(language) if m in (WHISPER_EN, WHISPER_ANY)), None)
    if model is None or not model.installed:
        raise UserError("The speech model is not installed.", "Call transcribe once.")
    listener = speech.whisper(language)
    audio = sound.load_mono(file, work, log)
    found = []
    # Neighboring cuts share one stretch, which also gives the recognizer some context.
    spans: list[list[float]] = []
    for cut in sorted(near):
        a, b = max(cut / rate - AROUND, 0), cut / rate + AROUND
        if spans and a <= spans[-1][1] and b - spans[-1][0] < 28:
            spans[-1][1] = b
        else:
            spans.append([a, b])
    heard: list[tuple[float, float, str]] = []
    for number, (a, b) in enumerate(spans):
        inside = [w for w in expected if w[1] > a and w[0] < b]
        low = min([a, *(w[0] - 0.1 for w in inside)])  # never begin inside a word ourselves
        high = max([b, *(w[1] + 0.1 for w in inside)])
        piece = audio[int(max(low, 0) * sound.SPEECH_RATE) : int(high * sound.SPEECH_RATE)]
        got, _ = speech.recognize(listener, piece, None if language == "auto" else language,
                                  lambda _: None)  # fmt: skip
        heard += [(s + max(low, 0), e + max(low, 0), t) for s, e, t in got]
        progress((number + 1) / len(spans))
    for a, b in spans:
        wanted = [w for w in expected if a <= (w[0] + w[1]) / 2 < b]
        got_text = [_plain(t) for s, e, t in heard if a - 0.5 <= (s + e) / 2 < b + 0.5]
        got_text = [t for t in got_text if t]
        matcher = difflib.SequenceMatcher(None, [_plain(w[2]) for w in wanted], got_text,
                                          autojunk=False)  # fmt: skip
        for kind, i, j, k, m in matcher.get_opcodes():
            if kind == "equal":
                continue
            said, instead = "".join(_plain(w[2]) for w in wanted[i:j]), "".join(got_text[k:m])
            if said == instead or (instead and difflib.SequenceMatcher(
                    None, said, instead).ratio() > 0.7):  # fmt: skip
                continue  # 'gas tank' heard as 'gastank'
            for begins, ends, text, _ in wanted[i:j]:
                gaps = {c: min(abs(begins - c / rate), abs(ends - c / rate)) for c in near}
                cut = min(gaps, key=gaps.__getitem__)
                distance = gaps[cut]
                if distance < 0.6:
                    replaced = " ".join(got_text[k:m]) or "nothing"
                    found.append(_finding(
                        "check", "words at a cut", cut,
                        f"'{text}' next to this cut was heard as '{replaced[:60]}'.",
                        "The recognizer often misses short words. Compare with the source, and "
                        "move the cut if the word is really damaged."))  # fmt: skip
    return found, len(near)


def _thrown_away(timeline: Timeline, spoken: dict[str, tuple[str, list[Word], Any]],
                 project: Project, log: Path, work: Path) -> list[dict[str, Any]]:  # fmt: skip
    """Whisper leaves out small words. Letters heard just past a cut mean a word was torn."""
    from clipwrench.worker import speech

    english = {m: s for m, s in spoken.items() if s[0] == "en"}
    if not english:
        return []
    found = []
    rate, starts = float(timeline.format.rate), timeline.starts()
    aligner = speech.Aligner()
    for media_id, (_, words, levels) in english.items():
        audio = sound.load_mono(project.media_path(timeline.media[media_id].path), work, log)
        for index, clip in enumerate(timeline.video):
            if clip.media != media_id or clip.gain_db < -30:
                continue
            for side, frame in (("start", clip.start_in), ("end", clip.out)):
                neighbor = index - 1 if side == "start" else index
                if 0 <= neighbor < len(timeline.video) - 1 and _joined(timeline, neighbor):
                    continue
                at = frame / rate
                step = int(at / analysis.STEP)
                if levels.quiet[max(step - 6, 0) : step + 6].any():
                    continue  # there is a moment of quiet at the cut
                if any(w.start - 0.05 < at < w.end + 0.05 for w in words):
                    continue  # judged by the word times already
                a, b = (at - 0.6, at) if side == "start" else (at, at + 0.6)
                piece = audio[int(max(a, 0) * sound.SPEECH_RATE) : int(b * sound.SPEECH_RATE)]
                letters = aligner.letters_in(piece)
                if len(letters) >= 2:
                    where = starts[index] + (0 if side == "start" else clip.frames)
                    found.append(_finding(
                        "problem", "clipped word", where,
                        f"{timeline.describe(index)} {'starts' if side == 'start' else 'stops'} "
                        "in the middle of a sound that is not in the transcript, perhaps an 'um'.",
                        "Move the cut to a pause: transcript_read gives safe edges."))  # fmt: skip
    return found


def _sound_faults(file: Path, timeline: Timeline, made: dict[str, Any], log: Path, work: Path
                  ) -> tuple[list[dict[str, Any]], dict[str, Any]]:  # fmt: skip
    found = []
    levels: dict[str, Any] = dict(measure(("-i", str(file)), log, work))
    balance = made.get("sound", {})
    peak, loud = levels["true_peak_dbtp"], levels["integrated_lufs"]
    if peak is not None and peak > -0.95:
        found.append(_finding("problem", "peaks", None, f"The true peak is {peak} dBTP.",
                              "Lower the loudest gain, or render again."))  # fmt: skip
    target = timeline.loudness
    if loud is None:
        found.append(_finding("problem", "loudness", None, "The file is silent.",
                              "Check that the clips have sound."))  # fmt: skip
    elif target is not None and abs(loud - target) > 2:
        found.append(_finding(
            "check", "loudness", None,
            f"The mix is at {loud} LUFS, and the target is {target}.",
            "Raise quiet clips with set_gain, or lower loud music."))  # fmt: skip
    levels["music_under_speech_db"] = {}
    for item in balance.get("music", []):
        under = item["db_under_speech"]
        levels["music_under_speech_db"][item["id"]] = under
        if under is not None and under < MIN_UNDER_SPEECH:
            music = next((m for m in timeline.music if m.id == item["id"]), None)
            found.append(_finding(
                "problem", "music", music.start if music else None,
                f"Music {item['id']} is only {under} dB under the speech, too loud to talk over.",
                f"Lower it by {round(20 - under)} dB with set_gain, or use duck_db."))  # fmt: skip
    return found, levels


def review(project: Project, output: str, log: Path,
           progress: Callable[[float], None]) -> dict[str, Any]:  # fmt: skip
    from clipwrench.core.renders import made_file, rendered_timeline
    from clipwrench.worker.render import verify

    file = project.output / output
    made = made_file(project, output)
    timeline = rendered_timeline(project, made)
    work = project.work / "analysis"
    work.mkdir(parents=True, exist_ok=True)
    source = file.absolute()
    findings: list[dict[str, Any]] = []
    not_checked: list[str] = []
    try:
        lengths = verify(source, timeline)
    except UserError as exc:
        findings.append(_finding("problem", "sync", None, str(exc), "Render again."))
        lengths = {}
    findings += _picture_faults(source, timeline, log, work, lambda x: progress(0.35 * x))
    findings += _title_faults(source, timeline)
    progress(0.4)
    faults, levels = _sound_faults(source, timeline, made, log, work)
    findings += faults
    progress(0.45)

    spoken = _transcripts(project, timeline)
    unread = {timeline.media[c.media].path for c in timeline.video
              if c.media not in spoken and timeline.media[c.media].has_audio}  # fmt: skip
    if unread:
        not_checked.append("Words at the cuts in " + ", ".join(sorted(unread)[:10])
                           + ": no transcript. Call transcribe if there is speech.")  # fmt: skip
    if any(s[0] != "en" for s in spoken.values()):
        not_checked.append("Exact word edges: word times are only exact for English.")
    torn = _cut_words(timeline, spoken)
    listened = 0
    if spoken:
        try:
            heard, listened = _listen(source, timeline, spoken, log, work,
                                      lambda x: progress(0.45 + 0.45 * x))  # fmt: skip
            findings += _thrown_away(timeline, spoken, project, log, work)
            known = {f["frame"] for f in torn.values()}
            findings += [f for f in heard if f["frame"] not in known]
        except UserError as exc:
            not_checked.append(f"Listening to the finished sound: {exc}")
    findings += torn.values()

    order = {"problem": 0, "check": 1}
    findings.sort(key=lambda f: (order[f["severity"]], f["frame"] or 0))
    result = {
        "file": f"output/{output}", "revision": made["revision"],
        "problems": sum(f["severity"] == "problem" for f in findings),
        "to_check": sum(f["severity"] == "check" for f in findings),
        "findings": findings, "levels": levels, **lengths,
        "cuts_listened_to": listened, "not_checked": not_checked,
    }  # fmt: skip
    write_atomic(project.work / "renders" / f"{Path(output).name}.review.json", json.dumps(result))
    return result
