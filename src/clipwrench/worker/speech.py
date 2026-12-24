"""Transcription with word times that are good enough to cut on."""

import hashlib
import json
import os
import re
import sys
import types
from collections.abc import Callable
from typing import TYPE_CHECKING, Any

import numpy as np

from clipwrench.core.errors import UserError
from clipwrench.core.speech_models import ALIGNER_EN, SpeechModel, needed_for, threads
from clipwrench.worker.sound import SPEECH_RATE, Samples

if TYPE_CHECKING:
    from faster_whisper import WhisperModel

Timed = tuple[float, float, str]
GROUP_SECONDS = 15.0
# Whisper sometimes writes half a minute without a full stop, and we cut between sentences.
# It copies the style of the text it is shown with every window.
PUNCTUATED = (
    "Okay, here is the first part. It works well. So, what do we do next? "
    "We keep going, and then we check it."
)


def download(model: SpeechModel, progress: Callable[[float], None]) -> None:
    if model.installed:
        return
    os.environ["HF_HUB_DISABLE_TELEMETRY"] = "1"
    os.environ["HF_HUB_DISABLE_PROGRESS_BARS"] = "1"
    from huggingface_hub import hf_hub_download

    model.folder.mkdir(parents=True, exist_ok=True)
    try:
        for number, file in enumerate(model.files):
            progress(number / len(model.files))
            hf_hub_download(model.repo, file, revision=model.revision, local_dir=model.folder)
    except Exception as exc:
        raise UserError(f"The speech model {model.name} could not be downloaded.",
                        "Check the internet connection and try again.") from exc  # fmt: skip
    digest = hashlib.sha256()
    with (model.folder / model.big_file).open("rb") as data:
        while block := data.read(1 << 22):
            digest.update(block)
    if not digest.hexdigest().startswith(model.sha256_start):
        (model.folder / model.big_file).unlink()
        raise UserError(f"The download of {model.name} is damaged.", "Try again.")
    (model.folder / ".complete").touch()


def whisper(language: str) -> "WhisperModel":
    # faster-whisper imports PyAV only to read files. We hand it samples, so a stub will do,
    # and no second copy of libav enters this process.
    sys.modules.setdefault("av", types.ModuleType("av"))
    from faster_whisper import WhisperModel

    folder = needed_for(language)[0].folder
    return WhisperModel(str(folder), device="cpu", compute_type="int8", cpu_threads=threads())


def recognize(model: "WhisperModel", audio: Samples, language: str | None,
              progress: Callable[[float], None]) -> tuple[list[Timed], str]:  # fmt: skip
    segments, info = model.transcribe(
        audio, language=language, word_timestamps=True, beam_size=5,
        condition_on_previous_text=False, vad_filter=False,
        hotwords=PUNCTUATED if language == "en" else None,
    )  # fmt: skip
    words: list[Timed] = []
    for segment in segments:
        progress(min(segment.end * SPEECH_RATE / max(len(audio), 1), 1.0))
        words += [(w.start, w.end, w.word.strip()) for w in segment.words or [] if w.word.strip()]
    return words, info.language


class Aligner:
    """Finds where known words were said, from wav2vec2 letter probabilities."""

    def __init__(self) -> None:
        import onnxruntime

        options = onnxruntime.SessionOptions()
        options.intra_op_num_threads = threads()
        file = ALIGNER_EN.folder / "onnx/model_quantized.onnx"
        self.session = onnxruntime.InferenceSession(str(file), options)
        self.input = self.session.get_inputs()[0].name
        self.vocab: dict[str, int] = json.loads((ALIGNER_EN.folder / "vocab.json").read_text())

    def _letters(self, text: str) -> list[int]:
        spelled = re.sub(r"[^A-Z']", "", text.upper().replace("\u2019", "'"))
        return [self.vocab[c] for c in spelled]

    def _group(self, audio: Samples, words: list[Timed]) -> list[Timed | None]:
        start = max(words[0][0] - 0.3, 0)
        piece = audio[int(start * SPEECH_RATE) : int((words[-1][1] + 0.3) * SPEECH_RATE)]
        if len(piece) < SPEECH_RATE // 10:
            return [None] * len(words)
        piece = (piece - piece.mean()) / (piece.std() + 1e-7)
        logits: Any = self.session.run(None, {self.input: piece[None].astype(np.float32)})[0]
        logp = logits[0] - np.logaddexp.reduce(logits[0], axis=1, keepdims=True)

        blank, space = self.vocab["<pad>"], self.vocab["|"]
        tokens: list[int] = []
        owner: list[int] = []
        for number, word in enumerate(words):
            letters = self._letters(word[2])
            tokens += [*letters, space]
            owner += [number] * len(letters) + [-1]
        states = np.full(2 * len(tokens) + 1, blank)
        states[1::2] = tokens
        count, steps = len(states), len(logp)
        if steps < len(tokens):
            return [None] * len(words)
        # A letter may follow a letter directly unless they are the same.
        may_skip = np.zeros(count, bool)
        may_skip[3::2] = states[3::2] != states[1:-2:2]
        score = np.full(count, -np.inf)
        score[:2] = logp[0, states[:2]]
        back = np.zeros((steps, count), np.int8)
        for step in range(1, steps):
            one = np.concatenate([[-np.inf], score[:-1]])
            two = np.where(may_skip, np.concatenate([[-np.inf, -np.inf], score[:-2]]), -np.inf)
            options = np.stack([score, one, two])
            back[step] = options.argmax(0)
            score = options.max(0) + logp[step, states]
        state = count - 1 if score[-1] > score[-2] else count - 2
        hits: dict[int, tuple[int, int]] = {}
        for step in range(steps - 1, -1, -1):
            if state % 2 and owner[state // 2] >= 0:
                word_number = owner[state // 2]
                hits[word_number] = (step, hits.get(word_number, (step, step))[1])
            state -= int(back[step, state])
        length = len(piece) / SPEECH_RATE / steps
        return [(start + hits[n][0] * length, start + (hits[n][1] + 1) * length, word[2])
                if n in hits else None for n, word in enumerate(words)]  # fmt: skip

    def letters_in(self, audio: Samples) -> str:
        """The letters plainly heard in a short sound, with no idea what they should be."""
        if len(audio) < SPEECH_RATE // 10:
            return ""
        piece = (audio - audio.mean()) / (audio.std() + 1e-7)
        logits: Any = self.session.run(None, {self.input: piece[None].astype(np.float32)})[0]
        best = logits[0].argmax(-1)
        names = {number: letter for letter, number in self.vocab.items() if len(letter) == 1}
        kept = [int(n) for i, n in enumerate(best) if i == 0 or n != best[i - 1]]
        return "".join(names.get(n, "") for n in kept).replace("|", "")

    def align(self, audio: Samples, words: list[Timed],
              progress: Callable[[float], None]) -> list[Timed]:  # fmt: skip
        found: list[Timed | None] = []
        at = 0
        while at < len(words):
            end = at + 1
            while end < len(words) and words[end][1] < words[at][0] + GROUP_SECONDS:
                end += 1
            if end < len(words) and end - at > 4:  # break at the widest gap near the end
                late = range(at + (end - at) * 2 // 3, end)
                end = max(late, key=lambda i: words[i][0] - words[i - 1][1])
            found += self._group(audio, words[at:end])
            at = end
            progress(at / len(words))
        return _fill(words, found)


def _fill(heard: list[Timed], aligned: list[Timed | None]) -> list[Timed]:
    """Words the aligner can't spell, such as numbers, keep Whisper's time within their gap."""
    result: list[Timed] = []
    for number, (rough, exact) in enumerate(zip(heard, aligned, strict=True)):
        if exact is None:
            low = result[-1][1] if result else 0.0
            later = next((w for w in aligned[number + 1 :] if w), None)
            high = max(later[0] if later else rough[1], low + 0.02)
            start = min(max(rough[0], low), high - 0.02)
            exact = (start, min(max(rough[1], start + 0.02), high), rough[2])
        result.append(exact)
    return result
