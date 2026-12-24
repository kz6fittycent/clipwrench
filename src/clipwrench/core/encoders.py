"""Pick a video encoder by running it, never by looking for it in a list."""

import subprocess
from dataclasses import dataclass

VAAPI_DEVICE = "/dev/dri/renderD128"


@dataclass(frozen=True)
class Encoder:
    name: str
    codec: str
    global_args: tuple[str, ...] = ()
    filter_suffix: str = "format=yuv420p"
    quality_args: tuple[str, ...] = ()
    hdr: bool = False


_VAAPI = ("-vaapi_device", VAAPI_DEVICE)
_NVENC_Q = ("-preset", "p5", "-rc", "vbr", "-cq", "19", "-b:v", "0")

CANDIDATES: tuple[Encoder, ...] = (
    Encoder("hevc_nvenc", "hevc", (), "format=yuv420p", _NVENC_Q),
    Encoder("h264_nvenc", "h264", (), "format=yuv420p", _NVENC_Q),
    Encoder("hevc_vaapi", "hevc", _VAAPI, "format=nv12,hwupload", ("-qp", "20")),
    Encoder("h264_vaapi", "h264", _VAAPI, "format=nv12,hwupload", ("-qp", "20")),
    Encoder("hevc_qsv", "hevc", (), "format=nv12", ("-global_quality", "20")),
    Encoder("libx264", "h264", (), "format=yuv420p", ("-preset", "medium", "-crf", "18")),
    Encoder("libx265", "hevc", (), "format=yuv420p", ("-preset", "medium", "-crf", "20")),
    Encoder("hevc_nvenc", "hevc", (), "format=p010le", (*_NVENC_Q, "-profile:v", "main10"), True),
    Encoder(
        "hevc_vaapi",
        "hevc",
        _VAAPI,
        "format=p010,hwupload",
        ("-qp", "20", "-profile:v", "main10"),
        True,
    ),
    Encoder(
        "libx265",
        "hevc",
        (),
        "format=yuv420p10le",
        ("-preset", "medium", "-crf", "20", "-profile:v", "main10"),
        True,
    ),
)


@dataclass(frozen=True)
class EncoderTest:
    name: str
    works: bool
    detail: str


def test_encoder(encoder: Encoder) -> EncoderTest:
    """Encode ten real 4K60 frames."""
    cmd = [
        "ffmpeg", "-hide_banner", "-nostdin", "-v", "error", *encoder.global_args,
        "-f", "lavfi", "-i", "testsrc2=size=3840x2160:rate=60",
        "-frames:v", "10", "-vf", encoder.filter_suffix,
        "-c:v", encoder.name, *encoder.quality_args, "-f", "null", "-",
    ]  # fmt: skip
    try:
        done = subprocess.run(  # noqa: S603
            cmd, stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=60, check=False
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        return EncoderTest(encoder.name, False, str(exc))
    detail = done.stderr.strip().splitlines()
    return EncoderTest(encoder.name, done.returncode == 0, detail[0] if detail else "ok")


def choose_encoder(
    skip: frozenset[str] = frozenset(), hdr: bool = False
) -> tuple[Encoder | None, list[EncoderTest]]:
    """The first encoder that really works, leaving out any that failed during this job."""
    results: list[EncoderTest] = []
    for encoder in CANDIDATES:
        if encoder.name in skip or encoder.hdr != hdr:
            continue
        result = test_encoder(encoder)
        results.append(result)
        if result.works:
            return encoder, results
    return None, results


def ffmpeg_version() -> str:
    done = subprocess.run(
        ["ffmpeg", "-version"],  # noqa: S607
        capture_output=True, text=True, stdin=subprocess.DEVNULL, check=True,
    )  # fmt: skip
    return done.stdout.splitlines()[0]


def missing_filters(required: tuple[str, ...]) -> list[str]:
    """Filters this ffmpeg lacks. Checked before work starts, never discovered halfway."""
    done = subprocess.run(
        ["ffmpeg", "-hide_banner", "-filters"],  # noqa: S607
        capture_output=True, text=True, stdin=subprocess.DEVNULL, check=True,
    )  # fmt: skip
    present = {parts[1] for line in done.stdout.splitlines() if len(parts := line.split()) > 2}
    return [name for name in required if name not in present]
