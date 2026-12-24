import pytest
from pydantic import TypeAdapter, ValidationError

from clipwrench.core.edits import Edit, apply_edits
from clipwrench.core.errors import UserError
from clipwrench.core.timeline import Format, Media, Timeline, json_schema

EDITS = TypeAdapter(list[Edit])


def timeline() -> Timeline:
    media = Media(
        path="a.mov", fingerprint="f", duration_us=10_000_000, has_video=True, has_audio=True
    )
    return Timeline(name="t", format=Format(fps=(60, 1)), media={"m1": media})


def run(base: Timeline, *edits: dict) -> Timeline:
    return apply_edits(base, EDITS.validate_python(list(edits)))


def insert(a: int, b: int, **more: object) -> dict:
    return {"op": "insert_clip", "media": "m1", "in": a, "out": b, **more}


def spans(t: Timeline) -> list[tuple[str, int, int]]:
    return [(c.id, c.start_in, c.out) for c in t.video]


def test_insert_split_move_trim_remove() -> None:
    t = run(timeline(), insert(0, 100), insert(200, 260, index=0))
    assert spans(t) == [("c2", 200, 260), ("c1", 0, 100)]
    t = run(t, {"op": "split_clip", "id": "c1", "offset": 40})
    assert spans(t) == [("c2", 200, 260), ("c1", 0, 40), ("c3", 40, 100)]
    assert t.starts() == [0, 60, 100]
    t = run(t, {"op": "move_clip", "id": "c3", "index": 0},
            {"op": "trim_clip", "id": "c2", "out": 210}, {"op": "remove", "id": "c1"})  # fmt: skip
    assert spans(t) == [("c3", 40, 100), ("c2", 200, 210)]


def test_batch_is_all_or_nothing_and_says_which_edit_failed() -> None:
    base = run(timeline(), insert(0, 100))
    before = base.model_dump_json()
    with pytest.raises(
        UserError, match=r"Edit 2 \(remove\).*no clip 'nope'.*Clips: c1, c2"
    ) as error:
        run(base, insert(0, 10), {"op": "remove", "id": "nope"})
    assert "Nothing was changed" in str(error.value)
    assert base.model_dump_json() == before


def test_past_the_end_names_clip_position_and_fix() -> None:
    with pytest.raises(UserError, match=r"Clip 1 \(c1, a.mov\) at 0:00:00\+0f.*Trim 'out' to 600"):
        run(timeline(), insert(0, 601))
    assert run(timeline(), insert(0, 600)).frames == 600


@pytest.mark.parametrize("bad", [
    insert(0, 10.5), insert(5, 5), insert(9, 3), insert(-1, 3), insert(0, 5, extra="rm"),
    {"op": "ffmpeg", "args": "-i x"},
])  # fmt: skip
def test_rejects_fractions_empty_spans_and_unknown_fields(bad: dict) -> None:
    with pytest.raises((ValidationError, UserError)):
        run(timeline(), bad)


def test_round_trip_and_schema() -> None:
    t = run(timeline(), insert(0, 100), {"op": "add_music", "media": "m1", "out": 90})
    assert Timeline.model_validate_json(t.model_dump_json()) == t
    assert '"in":0' in t.model_dump_json()
    assert "schema" in json_schema()["properties"]


def test_audio_positions_do_not_drift_at_ntsc_rates() -> None:
    fmt = Format(fps=(30000, 1001))
    lengths = [fmt.sample_at(i + 1) - fmt.sample_at(i) for i in range(30000)]
    assert sum(lengths) == 1001 * 48000
    assert set(lengths) == {1601, 1602}
