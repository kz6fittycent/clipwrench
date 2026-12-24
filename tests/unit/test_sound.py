"""Tempo on made-up music and on noise."""

import numpy as np
import pytest

from clipwrench.worker.sound import SPEECH_RATE, tempo


@pytest.mark.parametrize("bpm", [80, 105, 120, 140])
def test_tempo_of_a_steady_beat(bpm: int) -> None:
    rng = np.random.default_rng(1)
    audio = rng.normal(0, 0.005, SPEECH_RATE * 30).astype(np.float32)
    hit = rng.normal(0, 0.5, 1600) * np.exp(-np.arange(1600) / 300)
    for beat in np.arange(0, 29.5, 60 / bpm):
        at = int(beat * SPEECH_RATE)
        audio[at : at + 1600] += hit.astype(np.float32)
    found, confidence = tempo(audio)
    assert found == pytest.approx(bpm, abs=1.5) and confidence > 0.3


def test_noise_has_no_confident_tempo() -> None:
    noise = np.random.default_rng(2).normal(0, 0.1, SPEECH_RATE * 30).astype(np.float32)
    assert tempo(noise)[1] < 0.15
