"""An encoder is only used after its picture has been looked at."""

import pytest

from clipwrench.core import encoders
from clipwrench.core.encoders import CANDIDATES, Encoder

GOOD = Encoder("libx264", "h264", (), "format=yuv420p", ("-preset", "ultrafast", "-crf", "18"))
# Runs without an error, like AMD's driver did, and writes a stream that shows garbage.
BROKEN = Encoder(
    "libx264", "h264", (), "format=yuv420p,negate", ("-preset", "ultrafast", "-crf", "18")
)


def test_a_broken_picture_is_noticed_though_ffmpeg_reports_success() -> None:
    result = encoders.test_encoder(BROKEN)
    assert not result.works and "picture comes out broken" in result.detail
    assert encoders.test_encoder(GOOD).works


def test_the_next_encoder_is_used_instead(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(encoders, "CANDIDATES", (BROKEN, GOOD))
    chosen, tried = encoders.choose_encoder()
    assert chosen == GOOD and [t.works for t in tried] == [False, True]


def test_drivers_that_change_the_header_have_it_read_from_the_stream() -> None:
    """Without this, every video made on a Radeon 7730U was green."""
    for encoder in CANDIDATES:
        args = encoder.output_args(120)
        assert ("hvc1" in args) == (encoder.codec == "hevc")
        by_driver = encoder.name in ("hevc_vaapi", "hevc_qsv")
        assert ("extract_extradata" in args) == by_driver, encoder.name


@pytest.mark.parametrize("name", ["libx264", "libx265"])
def test_the_ones_that_always_work_pass(name: str) -> None:
    found = [encoders.test_encoder(e) for e in CANDIDATES if e.name == name]
    assert found and all(r.works for r in found), found
