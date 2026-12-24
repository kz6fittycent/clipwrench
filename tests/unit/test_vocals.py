"""Which of the words that the model hears in music were really sung."""

from types import SimpleNamespace as Made

from clipwrench.worker.analyze import sung


def segment(text: str, score: float, no_speech: float) -> Made:
    words = [Made(word=f" {w}", probability=0.6) for w in text.split()]
    return Made(words=words, avg_logprob=score, no_speech_prob=no_speech, compression_ratio=0.8)


def test_phrases_made_up_over_an_instrumental_are_not_vocals() -> None:
    """Scores as measured on real instrumental tracks."""
    assert sung([segment("I'll see you in the next video, bye!", -1.21, 0.36),
                 segment("Thanks for watching!", -0.87, 0.93)]) == []  # fmt: skip


def test_faint_singing_still_counts() -> None:
    assert sung([segment("rock me baby", -0.96, 0.2)]) == ["rock", "me", "baby"]
