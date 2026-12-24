"""How many words do cuts damage on real speech, using exactly what transcript_read hands out?

    CLIPWRENCH_TEST_MODELS=... python -m tests.quality.cuts <file> <start s> <length s> <cuts>

First check, on every safe break: does the sound that a cut throws away contain any speech? The
judge is wav2vec2, which writes down raw letters and has no idea what a sentence should be.

Second check, on a sample: drop a few phrases, join the rest as the renderer would, let Whisper
listen again, and count words next to the join that disappeared. This reads too high, because
Whisper leaves out small dangling words ("so", "and") that are plainly there.
"""

import difflib
import itertools
import os
import random
import re
import sys
import tempfile
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import numpy as np

common = tempfile.mkdtemp()
os.environ["SNAP_USER_COMMON"] = common
Path(common, "models").symlink_to(Path(os.environ["CLIPWRENCH_TEST_MODELS"]).resolve())

from clipwrench.core.analysis import Levels, Word, phrases  # noqa: E402
from clipwrench.core.timeline import Format  # noqa: E402
from clipwrench.worker import sound, speech  # noqa: E402

RATE = sound.SPEECH_RATE
FMT = Format(width=640, height=360, fps=(60, 1))


def norm(text: str) -> str:
    return re.sub(r"[^a-z0-9']", "", text.lower())


def main(source: Path, start: float, length: float, count: int) -> None:
    work = Path(common)
    audio = sound.load_mono(source, work, work / "log", start=start, seconds=length)
    listener = speech.whisper("en")
    began = time.perf_counter()
    rough, _ = speech.recognize(listener, audio, "en", lambda _: None)
    middle = time.perf_counter()
    aligner = speech.Aligner()
    words = aligner.align(audio, rough, lambda _: None)
    done = time.perf_counter()
    sound.save_levels(audio, work / "levels.npy")
    levels = Levels.load(work / "levels.npy")
    found = phrases([Word(*w) for w in words], levels, FMT, len(audio) * 60 // RATE, "tight")
    print(f"{source.name}: {len(words)} words, {len(found)} phrases, "
          f"{length:.0f} s of sound heard in {middle - began:.0f} s, aligned in "
          f"{done - middle:.0f} s", flush=True)  # fmt: skip

    from faster_whisper import WhisperModel  # after speech.whisper has set up its stub

    folder = str(speech.needed_for("en")[0].folder)
    checker = WhisperModel(folder, device="cpu", compute_type="int8", cpu_threads=1, num_workers=5)

    def heard(piece: np.ndarray, want: list[str]) -> set[int]:
        segments, _ = checker.transcribe(piece, language="en", beam_size=5,
                                         condition_on_previous_text=False)  # fmt: skip
        got = [n for s in segments for w in s.text.split() if (n := norm(w))]
        blocks = difflib.SequenceMatcher(None, want, got, autojunk=False).get_matching_blocks()
        return {k for m in blocks for k in range(m.a, m.a + m.size)}

    pairs = [(i, j) for i in range(2, len(found)) for j in range(i + 2, min(i + 4, len(found) - 2))
             if found[i].clean_out and found[j].clean_in]  # fmt: skip
    pairs = sorted(random.Random(7).sample(pairs, min(count, len(pairs))))
    at = lambda frame: frame * RATE // 60  # noqa: E731
    at_seconds = lambda seconds: int(seconds * RATE)  # noqa: E731
    text = lambda group: [n for p in group for w in p.words if (n := norm(w.text))]  # noqa: E731

    letters = {v: k for k, v in aligner.vocab.items() if k.isalpha()}
    breaks = [(p, q) for p, q in itertools.pairwise(found) if p.clean_out]
    spoken = []
    for p, q in breaks:
        low = max(at_seconds(p.words[-1].start) - RATE, 0)
        piece = audio[low : min(at_seconds(q.words[0].end) + RATE, len(audio))]
        piece = (piece - piece.mean()) / (piece.std() + 1e-7)
        best = aligner.session.run(None, {aligner.input: piece[None].astype(np.float32)})[0][0]
        step = len(piece) / len(best)
        dropped = [letters[k] for n, k in enumerate(best.argmax(1))
                   if k in letters and at(p.out) <= low + n * step < at(q.start)]  # fmt: skip
        if dropped:
            spoken.append(f"{p.text[-20:]} / {q.text[:20]}: {''.join(dropped)}")
    print(f"  breaks that throw away speech: {len(spoken)}/{len(breaks)}  {'; '.join(spoken)}",
          flush=True)  # fmt: skip

    def damage(pair: tuple[int, int]) -> str:
        i, j = pair
        first, last = at(found[i - 2].start), at(found[j + 2].out)
        before, after = text(found[i - 2 : i + 1]), text(found[j : j + 3])
        dropped = text(found[i + 1 : j])
        n, both = len(before), before + after
        full = heard(audio[first:last], before + dropped + after)
        base = {k for k in (n - 2, n - 1) if k in full}
        base |= {k for k in (n, n + 1) if k + len(dropped) in full}
        joined = np.concatenate([audio[first : at(found[i].out)], audio[at(found[j].start) : last]])
        lost = [both[k] for k in sorted(base - heard(joined, both))]
        return f"{' '.join(before[-3:])} // {' '.join(after[:3])} {lost}" if lost else ""

    with ThreadPoolExecutor(5) as pool:
        results = list(pool.map(damage, pairs))
    bad = [r for r in results if r]
    print(f"  joins where Whisper misses a word: {len(bad)}/{len(pairs)}  {'; '.join(bad)}")


if __name__ == "__main__":
    main(Path(sys.argv[1]).resolve(), float(sys.argv[2]), float(sys.argv[3]), int(sys.argv[4]))
