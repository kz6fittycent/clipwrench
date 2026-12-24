"""Where speech may be cut, on made-up loudness curves."""

import numpy as np

from clipwrench.core.analysis import STEP, Levels, Word, cut_off, phrases, unexplained_sounds
from clipwrench.core.timeline import Format

FMT = Format(width=640, height=360, fps=(60, 1))


def levels(seconds: float, *loud: tuple[float, float]) -> Levels:
    db = np.full(round(seconds / STEP), -60.0)
    for a, b in loud:
        db[round(a / STEP) : round(b / STEP)] = -20
    return Levels(db)


def test_cuts_sit_in_the_pause_with_air_on_both_sides() -> None:
    sound = levels(4, (0.5, 1.0), (2.0, 2.5))
    first, second = phrases(
        [Word(0.5, 1.0, "one"), Word(2.0, 2.5, "two")], sound, FMT, 240, "tight"
    )
    assert (first.text, second.text) == ("one", "two")
    assert first.out == 69 and second.start == 113  # 0.15 s after, 0.12 s before
    assert first.clean_out and second.clean_in
    assert 0 <= first.start <= 23 and second.out == 159


def test_sloppy_word_times_do_not_move_the_cut() -> None:
    """Recognizers are often 100 ms off. The measured pause decides, not the word time."""
    sound = levels(4, (0.5, 1.0), (1.3, 1.8), (2.5, 3.0))
    words = [Word(0.45, 1.12, "one"), Word(1.15, 1.9, "two"), Word(2.4, 3.1, "three")]
    found = phrases(words, sound, FMT, 240, "tight")
    assert len(found) == 3
    for phrase in found:
        for edge in (phrase.start, phrase.out - 1):
            assert sound.quiet[round(edge / 60 / STEP)], phrase


def test_short_pause_is_shared_without_overlap() -> None:
    sound = levels(3, (0.5, 1.0), (1.14, 1.7))
    first, second = phrases([Word(0.5, 1.0, "a"), Word(1.14, 1.7, "b")], sound, FMT, 180, "tight")
    assert first.out == second.start == round(1.07 * 60)


def test_speech_without_pauses_is_not_split_or_is_called_tight() -> None:
    sound = levels(40, (1.0, 39.0))
    words = [Word(1 + i * 0.4, 1 + i * 0.4 + 0.3, f"w{i}") for i in range(90)]
    found = phrases(words, sound, FMT, 2400, "tight")
    assert len(found) > 1
    assert not any(p.clean_out for p in found[:-1]) and not any(p.clean_in for p in found[1:])
    assert " ".join(p.text for p in found).split() == [w.text for w in words]


def test_edges_stay_inside_the_file() -> None:
    sound = levels(1.0, (0.0, 1.0))
    (only,) = phrases([Word(0.0, 1.0, "all")], sound, FMT, 60)
    assert only.start == 0 and only.out == 60 and only.clean_in and only.clean_out
    # The recording goes on, but nothing quiet is near: whole words, marked as unsafe.
    (only,) = phrases([Word(2.0, 3.0, "mid")], levels(6, (0, 6)), FMT, 360)
    assert (only.start, only.out, only.clean_in, only.clean_out) == (120, 180, False, False)
    assert phrases([], sound, FMT, 60) == []


def test_silences_and_dropped_um() -> None:
    sound = levels(5, (0.5, 1.0), (1.4, 1.8), (2.2, 2.7))
    spans = sound.quiet_spans(0.7)
    assert [(round(a, 2), round(b, 2)) for a, b in spans] == [(2.7, 5.0)]
    found = unexplained_sounds([Word(0.5, 1.0, "so"), Word(2.2, 2.7, "then")], sound)
    assert [(round(a, 1), round(b, 1)) for a, b in found] == [(1.4, 1.8)]


# "The tank [1.2 s thinking] was leaking. [0.5 s] So I [3.5 s] stopped."
TALK = [Word(0.5, 1.0, "The tank"), Word(2.2, 2.8, "was leaking."), Word(3.3, 3.8, "So I"),
        Word(7.3, 7.8, "stopped.")]  # fmt: skip
SOUND = levels(9, *((w.start, w.end) for w in TALK))


def texts(pacing: str) -> list[str]:
    return [p.text for p in phrases(TALK, SOUND, FMT, 540, pacing)]


def test_a_pause_to_think_does_not_end_the_sentence() -> None:
    assert texts("relaxed") == ["The tank was leaking.", "So I", "stopped."]
    assert texts("brisk") == ["The tank", "was leaking.", "So I", "stopped."]
    assert phrases(TALK, SOUND, FMT, 540) == phrases(TALK, SOUND, FMT, 540, "relaxed")


def test_relaxed_keeps_more_air_but_never_overlaps() -> None:
    first, second, *_ = phrases(TALK, SOUND, FMT, 540)
    assert first.out == second.start == round(3.05 * 60)
    tight = phrases(TALK, SOUND, FMT, 540, "tight")
    assert tight[1].out < first.out


def test_trailing_dots_and_short_pauses_are_not_an_ending() -> None:
    words = [Word(0.5, 1.0, "well..."), Word(1.6, 2.0, "maybe.")]
    assert len(phrases(words, levels(3, (0.5, 1.0), (1.6, 2.0)), FMT, 180)) == 1


def test_endless_speech_is_still_split_at_a_pause() -> None:
    words = [Word(n, n + 0.4, f"w{n}") for n in range(1, 80)]
    found = phrases(words, levels(82, *((w.start, w.end) for w in words)), FMT, 4920)
    assert len(found) >= 2 and all(p.clean_out for p in found)


def test_a_run_on_breaks_at_its_longest_pause_and_not_after_so() -> None:
    words, at = [], 0.5
    for n in range(44):
        text = {15: "so", 25: "done"}.get(n, f"w{n}")
        words.append(Word(at, at + 0.6, text))
        at += 0.6 + {15: 0.9, 25: 0.8}.get(n, 0.2)
    sound = levels(at + 1, *((w.start, w.end) for w in words))
    first, second = phrases(words, sound, FMT, round(at * 60) + 60)
    assert first.words[-1].text == "done" and second.words[0].text == "w26"


def test_cutting_someone_off_is_noticed() -> None:
    assert cut_off(TALK, 0, 1.5, "relaxed") == (False, True)
    assert cut_off(TALK, 2.0, 3.0, "relaxed") == (True, False)
    assert cut_off(TALK, 0, 3.0, "relaxed") == (False, False)
    assert cut_off(TALK, 3.0, 5.0, "relaxed") == (False, False)  # 3.5 s of silence: they stopped
    assert cut_off(TALK, 0, 1.5, "tight") == (False, False)
