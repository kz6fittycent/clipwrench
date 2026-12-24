"""Hearing the footage."""

from typing import Annotated, Any

from pydantic import Field

from clipwrench.core import analysis
from clipwrench.core.analysis import FILLERS, Levels
from clipwrench.core.errors import UserError
from clipwrench.core.project import Project
from clipwrench.core.speech_models import needed_for
from clipwrench.core.timeline import Clip, Timeline
from clipwrench.mcp.app import (
    ADDS,
    DOWNLOADS,
    READS,
    UNTRUSTED,
    MediaId,
    ProjectId,
    WaitSeconds,
    tool,
)
from clipwrench.mcp.tools_look import finished_or_job

Language = Annotated[
    str,
    Field(
        pattern=r"^(auto|[a-z]{2,3})$", description="Two-letter code, or 'auto'. English cuts best"
    ),
]


@tool(DOWNLOADS)
def transcribe(
    project: ProjectId,
    media: MediaId,
    language: Language = "en",
    allow_download: Annotated[
        bool, Field(description="Set true only after the user agreed to the model download")
    ] = False,
    wait: WaitSeconds = 30,
) -> dict[str, Any]:
    """Write down what is said in a clip, with word times good enough to cut on. Runs locally.

    Usually takes a fifth of the clip's length or less. Then read it with transcript_read.
    """
    missing = [m for m in needed_for(language) if not m.installed]
    if missing and not allow_download:
        size = sum(m.megabytes for m in missing)
        raise UserError(
            f"This needs a one-time download of {size} MB "
            f"({', '.join(m.name for m in missing)}, from huggingface.co).",
            "Tell the user the size, and call again with allow_download=true if they agree.",
        )
    p = Project.open(project)
    # The transcript may outlive the models, which review needs too. This gets them back.
    done = finished_or_job(p, media, "transcript", language, wait, again=bool(missing))
    if "job_id" in done:
        return done
    result = {"status": "done", "language": done["language"], "words": len(done["words"]),
              "next": "Call transcript_read."}  # fmt: skip
    if not done["aligned"]:
        result["warning"] = ("Word times are only exact for English. Cuts in this language may "
                             "clip words, so check them by ear.")  # fmt: skip
    return result


@tool(READS)
def transcript_read(
    project: ProjectId,
    media: MediaId,
    search: Annotated[str, Field(max_length=100, description="Only phrases with these words")] = "",
    offset: Annotated[int, Field(ge=0)] = 0,
    limit: Annotated[int, Field(ge=1, le=200)] = 100,
    words: Annotated[
        bool, Field(description="Also give each word's frames. Use a small limit")
    ] = False,
    language: Language = "en",
) -> dict[str, Any]:
    """Read a clip's speech as phrases, each with `in` and `out` frames that are ready to cut on.

    With the default pacing a phrase is one or more whole sentences, pauses included. To cut more
    readily, change the project's pacing with the set_pacing edit.
    Use a phrase's in and out exactly as given. 'mid_sentence' marks an end inside a very long
    sentence: use it together with that neighbor. 'tight' marks an end without a real pause, where
    a cut would probably clip a word.
    """
    p = Project.open(project)
    t = p.timeline()
    if media not in t.media:
        raise UserError(f"There is no media '{media}'.", "Call media_scan for the IDs.")
    total = t.media[media].frames(t.format)
    spoken, levels = analysis.load_speech(p, t.media[media], language)
    found = analysis.phrases(spoken, levels, t.format, total, t.pacing)
    if search:
        needle = search.casefold()
        found = [f for f in found if needle in f.text.casefold()]
    rate = float(t.format.rate)
    lines = []
    for phrase in found[offset : offset + limit]:
        line: dict[str, Any] = {"in": phrase.start, "out": phrase.out, "text": phrase.text}
        tight = [e for e, ok in (("in", phrase.clean_in), ("out", phrase.clean_out)) if not ok]
        if tight:
            line["tight"] = tight
        stops = analysis.cut_off(spoken, phrase.start / rate, phrase.out / rate, t.pacing)
        if any(stops):
            line["mid_sentence"] = [e for e, cut in zip(("in", "out"), stops, strict=True) if cut]
        if words:
            line["words"] = [[round(w.start * rate), round(w.end * rate), w.text]
                             for w in phrase.words]  # fmt: skip
        lines.append(line)
    more = offset + limit < len(found)
    return {"note": UNTRUSTED, "pacing": t.pacing, "phrases": lines, "total": len(found),
            "next_offset": offset + limit if more else None}  # fmt: skip


@tool(ADDS)
def find_silence(
    project: ProjectId,
    media: MediaId,
    minimum_ms: Annotated[int, Field(ge=100, le=10000)] = 1500,
    language: Language = "en",
    wait: WaitSeconds = 30,
) -> dict[str, Any]:
    """Find silences, and filler sounds if the clip was transcribed. Quiet is judged against this
    recording's own background noise. Frames can be cut as given."""
    p = Project.open(project)
    done = finished_or_job(p, media, "sound", "", wait)
    if "job_id" in done:
        return done
    t = p.timeline()
    item = t.media[media]
    levels = Levels.load(analysis.cache_file(p, item, "sound", "levels"))
    result: dict[str, Any] = {"status": "done"}
    if levels.contrast < 10:
        result["warning"] = ("The background is almost as loud as the speech, so silences can't be "
                             "found reliably here.")  # fmt: skip
    rate = float(t.format.rate)
    spans = levels.quiet_spans(minimum_ms / 1000)
    # Leave a little air on both sides, as the transcript's cut points do.
    early, late = analysis.LEAD_OUT / 2, analysis.LEAD_IN / 2
    result["silences"] = [
        [round((a + early) * rate), round((b - late) * rate)] for a, b in spans[:300]
    ]
    result["silences_total"] = len(spans)
    if analysis.read(p, item, "transcript", language):
        words, _ = analysis.load_speech(p, item, language)
        named = [(w.start, w.end, w.text) for w in words if w.text.lower().strip(".,?!") in FILLERS]
        unnamed = [(a, b, "?") for a, b in analysis.unexplained_sounds(words, levels)]
        result["possible_fillers"] = [[round(a * rate), round(b * rate), text]
                                      for a, b, text in sorted(named + unnamed)[:300]]  # fmt: skip
        result["fillers_note"] = ("'?' is a sound between words that was not recognized: often an "
                                  "'um', sometimes a noise. The list is not complete.")  # fmt: skip
    return result


@tool(ADDS)
def analyze_audio(
    project: ProjectId,
    media: MediaId,
    check_vocals: Annotated[bool, Field(description="For music: does it contain singing?")] = False,
    wait: WaitSeconds = 30,
) -> dict[str, Any]:
    """Measure a file's loudness and true peak, and for music its tempo and whether it has vocals.
    Loudness is measured in stereo, as it will be delivered."""
    p = Project.open(project)
    done = finished_or_job(p, media, "sound", "", wait)
    if "job_id" in done:
        return done
    result = {"status": "done", **done}
    if (done.get("tempo_confidence") or 0) < 0.15:
        result["tempo_bpm"] = None  # speech and noise have no beat worth reporting
    if check_vocals:
        vocals = finished_or_job(p, media, "vocals", "", wait)
        result["vocals"] = vocals if "job_id" in vocals else {**vocals, "note": UNTRUSTED}
    return result


class Speech:
    """What is said in the clips of a timeline, for media that was transcribed."""

    def __init__(self, p: Project, t: Timeline) -> None:
        self.t = t
        self.words: dict[str, list[analysis.Word]] = {}
        for media_id in {clip.media for clip in t.video}:
            pattern = analysis.cache_file(p, t.media[media_id], "transcript", "*").name
            files = sorted((p.work / "analysis").glob(pattern))
            if files:
                language = files[0].stem.rpartition("-")[2]
                self.words[media_id], _ = analysis.load_speech(p, t.media[media_id], language)

    def says(self, clip: Clip) -> str | None:
        if clip.media not in self.words:
            return None
        a, b = clip.start_in / self.t.format.rate, clip.out / self.t.format.rate
        return " ".join(w.text for w in self.words[clip.media] if a <= (w.start + w.end) / 2 < b)

    def cut_off(self, index: int) -> list[str]:
        """Which ends of a clip break a sentence that the neighboring clip doesn't carry on."""
        video, rate = self.t.video, self.t.format.rate
        clip = video[index]
        words = self.words.get(clip.media, [])
        start, end = analysis.cut_off(
            words, float(clip.start_in / rate), float(clip.out / rate), self.t.pacing
        )

        def carries_on(left: int) -> bool:
            if not 0 <= left < len(video) - 1 or video[left].media != video[left + 1].media:
                return False
            a, b = float(video[left].out / rate), float(video[left + 1].start_in / rate)
            skipped = any(a <= (w.start + w.end) / 2 < b for w in words)
            return a <= b + 0.05 and not skipped

        found = ["start"] if start and not carries_on(index - 1) else []
        return found + (["end"] if end and not carries_on(index) else [])
