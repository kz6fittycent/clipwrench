"""Titles, effects, sound levels and HDR, judged by the pixels and samples of the finished file."""

import io
import subprocess
from pathlib import Path

import numpy as np
import pytest
from PIL import Image, ImageFilter

from clipwrench.core import encoders, pictures, titles
from clipwrench.core.errors import UserError
from clipwrench.core.project import Project
from clipwrench.core.timeline import Format, Title
from clipwrench.mcp.tools_look import view_frames
from clipwrench.worker.mix import measure, raw_input
from tests.conftest import RATE, ffmpeg, read_numbers, read_sound
from tests.integration.test_render import edit, run

W, H = 640, 360
SMALL = Format(width=W, height=H, fps=(30, 1))
AWKWARD = [
    "Fuel: it's 100% \"done\"", "a,b;c [d] {e} \\n %{pts} $x", "Été à Zürich", "Привет, мир",
    "你好 日本 한국", "שלום עולם", "مرحبا بالعالم", "नमस्ते", "Fixed 🔧👍🏽🇺🇸❤️",
]  # fmt: skip


def picture(source: str, path: Path, seconds: float = 4, *encode: str) -> Path:
    ffmpeg("-f", "lavfi", "-i", source, "-t", str(seconds), *(encode or (
        "-c:v", "libx264", "-preset", "ultrafast", "-crf", "8", "-pix_fmt", "yuv420p",
        "-colorspace", "bt709", "-color_primaries", "bt709", "-color_trc", "bt709",
        "-color_range", "tv")), str(path))  # fmt: skip
    return path


def project_with(*files: Path, fmt: Format = SMALL) -> Project:
    project = Project.create("test", fmt)
    for path in files:
        path.rename(project.folder / path.name)
        project.add_media(project.timeline().revision, path.name)
    return project


def gray_frames(path: Path, picked: list[int], width: int = W, height: int = H) -> np.ndarray:
    choose = "+".join(f"eq(n\\,{n})" for n in picked)
    raw = ffmpeg("-i", str(path), "-map", "0:v:0", "-vf", f"select={choose},format=gray",
                 "-fps_mode", "passthrough", "-f", "rawvideo", "-")  # fmt: skip
    return np.frombuffer(raw, np.uint8).reshape(len(picked), height, width).astype(float)


def rgb_frames(path: Path, picked: list[int]) -> np.ndarray:
    choose = "+".join(f"eq(n\\,{n})" for n in picked)
    raw = ffmpeg("-i", str(path), "-map", "0:v:0", "-vf",
                 f"select={choose},scale=in_color_matrix=bt709,format=rgb24",
                 "-fps_mode", "passthrough", "-f", "rawvideo", "-")  # fmt: skip
    return np.frombuffer(raw, np.uint8).reshape(len(picked), H, W, 3).astype(float)


def insert(first: int = 0, last: int = 90, media: str = "m1") -> dict:
    return {"op": "insert_clip", "media": media, "in": first, "out": last}


def output(project: Project) -> Path:
    return Path(run(project)["output"])


@pytest.mark.parametrize("gpu", [True, False])
def test_awkward_titles_are_drawn_right(
    home: Path, monkeypatch: pytest.MonkeyPatch, gpu: bool
) -> None:
    """Lessons 1, 2 and 4: every character appears, no stray boxes, and nothing turns black."""
    if not gpu:
        software = tuple(e for e in encoders.CANDIDATES if e.name.startswith("lib"))
        monkeypatch.setattr(encoders, "CANDIDATES", software)
    project = project_with(picture(f"color=0x5a5a5a:s={W}x{H}:r=30", home / "plain.mp4", 10))
    lines = [[text] for text in AWKWARD] + [["Two lines:", "it's one title"]]
    edit(project, insert(0, 300), *(
        {"op": "add_title", "start": 30 * n, "frames": 24, "lines": text}
        for n, text in enumerate(lines)))  # fmt: skip
    file = output(project)
    shown = gray_frames(file, [30 * n + 12 for n in range(10)])
    between = gray_frames(file, [30 * n + 27 for n in range(10)])
    plain = float(np.median(between[0]))
    assert np.abs(between - plain).max() <= 4  # gone when it should be
    for title, frame in zip(project.timeline().titles, shown, strict=True):
        drawn = titles.draw(title, W, H)
        art = Image.open(io.BytesIO(drawn.png))
        alpha = np.zeros((H, W))
        letters = np.zeros((H, W))
        where = np.s_[drawn.y : drawn.y + drawn.height, drawn.x : drawn.x + drawn.width]
        alpha[where] = np.asarray(art.getchannel("A"), float) / 255
        letters[where] = np.asarray(art.convert("L"), float)
        # Coding noise reaches a few pixels past the letters. Beyond that nothing may change.
        close = np.asarray(Image.fromarray((alpha > 0).astype(np.uint8) * 255)
                           .filter(ImageFilter.MaxFilter(17))) > 0  # fmt: skip
        assert np.abs(frame[~close] - plain).max() <= 6, title.lines
        assert np.abs(frame[close & (alpha == 0)] - plain).max() <= 40, title.lines
        expected = plain * (1 - alpha) + letters * alpha
        assert np.abs(frame - expected).mean() < 1.5, title.lines
        assert np.corrcoef(frame.ravel(), expected.ravel())[0, 1] > 0.97, title.lines
        assert (frame[where] > 200).sum() > 150, title.lines


def test_line_breaks_and_unknown_letters_are_refused(home: Path) -> None:
    project = project_with(picture(f"color=gray:s={W}x{H}:r=30", home / "plain.mp4"))
    with pytest.raises(ValueError, match="pattern"):
        edit(project, insert(), {"op": "add_title", "start": 0, "frames": 9, "lines": ["a\nb"]})
    for bad in ("\U00012000", "a\u2028b"):
        with pytest.raises(UserError, match="No font here can draw"):
            titles.draw(Title(id="t1", start=0, frames=9, lines=[bad]), W, H)
    with pytest.raises(UserError, match="too long to read"):
        titles.draw(Title(id="t1", start=0, frames=9, lines=["M" * 80]), W, H)


def test_stills_show_what_will_be_rendered(home: Path) -> None:
    project = project_with(picture(f"testsrc2=s={W}x{H}:r=30", home / "a.mp4"),
                           picture(f"mandelbrot=s={W}x{H}:r=30", home / "b.mp4"))  # fmt: skip
    edit(
        project,
        insert(5, 50),
        insert(10, 70, "m2"),
        {"op": "add_title", "start": 35, "frames": 40, "lines": ["Over the cut"], "fade": 10},
    )
    first, second = (c.id for c in project.timeline().video)
    edit(project, {"op": "adjust_clip", "id": second, "dissolve": 12, "speed": 2,
                   "zoom": {"scale": 1.5, "x": 0.3}, "color": {"saturation": 0.3, "kelvin": 4500}},
         {"op": "adjust_clip", "id": first, "fade_in": 8})  # fmt: skip
    timeline = project.timeline()
    assert timeline.frames == 45 + 30
    picked = [0, 3, 20, 38, 44, 45, 50, 56, 60, 74]
    rendered = rgb_frames(output(project), picked)
    shots = [pictures.composed(project, timeline, n) for n in picked]
    stills = [np.asarray(Image.open(io.BytesIO(data)).convert("RGB"), float)
              for data in pictures.frames(shots, timeline.format.rate)]  # fmt: skip
    for number, video, still in zip(picked, rendered, stills, strict=True):
        assert np.abs(video - still).mean() < 5, number


def test_dissolve_and_fades(home: Path) -> None:
    project = project_with(
        picture(f"color=0x303030:s={W}x{H}:r=30", home / "dark.mp4"),
        picture(f"color=0xd0d0d0:s={W}x{H}:r=30", home / "light.mp4"),
    )
    edit(project, insert(0, 60), insert(0, 60, "m2"))
    a, b = (c.id for c in project.timeline().video)
    edit(
        project,
        {"op": "adjust_clip", "id": a, "fade_in": 15},
        {"op": "adjust_clip", "id": b, "dissolve": 20, "fade_out": 15},
    )
    level = gray_frames(output(project), list(range(120))).mean((1, 2))
    dark, light = level[40], level[100]
    assert level[0] < 20 and level[119] < light / 3
    assert level[59] == pytest.approx(dark, abs=2)
    assert level[70] == pytest.approx((dark + light) / 2, abs=12)
    assert (np.diff(level[60:80]) > 0).all() and level[82] == pytest.approx(light, abs=2)


def test_speed_picks_the_right_frames(footage: dict[str, Path]) -> None:
    project = Project.create("test", Format(width=W, height=H, fps=(60, 1)))
    (project.folder / "exact.mov").write_bytes(footage["exact"].read_bytes())
    project.add_media(1, "exact.mov")
    edit(project, insert(100, 200), insert(300, 360))
    fast, slow = (c.id for c in project.timeline().video)
    edit(
        project,
        {"op": "adjust_clip", "id": fast, "speed": 2},
        {"op": "adjust_clip", "id": slow, "speed": 0.5},
    )
    result = run(project)
    shown = read_numbers(Path(result["output"]))
    assert len(shown) == 50 + 120
    assert max(abs(n - (100 + 2 * i)) for i, n in enumerate(shown[:50])) <= 1
    assert max(abs(n - (300 + i / 2)) for i, n in enumerate(shown[50:])) <= 1


def moving_plate(path: Path) -> list[tuple[float, float]]:
    """A small checkered 'plate' that drifts over a detailed background, with camera noise."""
    rng = np.random.default_rng(3)
    coarse = rng.integers(60, 190, (H // 12 + 2, W // 12 + 2)).astype(np.uint8)
    back = np.asarray(Image.fromarray(coarse).resize((W, H), Image.Resampling.BICUBIC), float)
    plate = np.kron(rng.integers(0, 2, (4, 10)) * 220.0 + 20, np.ones((6, 6)))
    places, frames = [], []
    for n in range(90):
        x, y = 80 + 4.2 * n, 150 + 60 * np.sin(n / 14)
        frame = back + rng.normal(0, 4, back.shape)
        frame[int(y) : int(y) + 24, int(x) : int(x) + 60] = plate
        frames.append(np.clip(frame, 0, 255).astype(np.uint8))
        places.append((x, y))
    raw = path.with_suffix(".raw")
    raw.write_bytes(np.stack(frames).tobytes())
    ffmpeg("-f", "rawvideo", "-pix_fmt", "gray", "-s", f"{W}x{H}", "-r", "30", "-i", str(raw),
           "-c:v", "libx264", "-crf", "12", "-pix_fmt", "yuv420p", str(path))  # fmt: skip
    raw.unlink()
    return places


def test_blur_follows_what_it_hides(home: Path) -> None:
    places = moving_plate(home / "plate.mp4")
    project = project_with(home / "plate.mp4")
    edit(project, insert(0, 90))
    clip = project.timeline().video[0].id
    x, y = places[40]
    edit(project, {"op": "blur_region", "id": clip, "at": 40, "x": x / W, "y": y / H,
                   "w": 60 / W, "h": 24 / H})  # fmt: skip
    assert "Not shown yet: the blur" in view_frames(project.id, "timeline", [40])[-1]
    result = run(project)
    assert result["warnings"] == []
    assert len(view_frames(project.id, "timeline", [40])) == 2
    shown = gray_frames(Path(result["output"]), list(range(90)))
    for frame, (x, y) in zip(shown, places, strict=True):
        inside = frame[int(y) + 2 : int(y) + 22, int(x) + 2 : int(x) + 58]
        assert inside.std() < 45, (x, y)  # the plate itself is over 100
    far = gray_frames(project.folder / "plate.mp4", [0])[0][:100]
    assert np.abs(shown[0][:100] - far).mean() < 6  # the rest is untouched


@pytest.mark.parametrize("follow", [True, False])
def test_blur_only_between_two_frames(home: Path, follow: bool) -> None:
    places = moving_plate(home / "plate.mp4")
    project = project_with(home / "plate.mp4")
    edit(project, insert(0, 90))
    clip = project.timeline().video[0].id
    x, y = places[40]
    blur = {"op": "blur_region", "id": clip, "at": 40, "x": x / W, "y": y / H, "w": 60 / W,
            "h": 24 / H, "follow": follow, "last": 50}  # fmt: skip
    edit(project, {**blur, "first": 35})
    shown = gray_frames(Path(run(project)["output"]), [34, 40, 51])
    assert [_plate(f, places[n]) < 45 for f, n in zip(shown, (34, 40, 51), strict=True)] == [
        False, True, False]  # fmt: skip
    with pytest.raises(UserError, match="first"):
        edit(project, {**blur, "first": 45})


def _plate(frame: np.ndarray, place: tuple[float, float]) -> float:
    x, y = int(place[0]), int(place[1])
    return float(frame[y + 2 : y + 22, x + 2 : x + 58].std())


def panned(frames: int = 200) -> tuple[np.ndarray, list[tuple[float, float]]]:
    """The camera swings away from a plate and back, fast, past things that look a bit alike."""
    rng = np.random.default_rng(11)
    wide = rng.integers(50, 200, (40, 200)).astype(np.uint8)
    world = np.array(Image.fromarray(wide).resize((2000, 400), Image.Resampling.BICUBIC), float)
    for x in (900, 1300, 1700):
        world[180:200, x : x + 50] = np.kron(rng.integers(0, 2, (4, 10)) * 200.0 + 20,
                                             np.ones((5, 5)))  # fmt: skip
    plate = np.kron(rng.integers(0, 2, (4, 10)) * 220.0 + 20, np.ones((5, 5)))
    world[150:170, 300:350] = plate
    video, places = [], []
    for n in range(frames):
        swing = np.clip((n - 50) / 30, 0, 1) - np.clip((n - 120) / 30, 0, 1)
        x, y = round(100 + 1000 * swing), round(40 + 10 * np.sin(n / 9))
        video.append(
            np.clip(world[y : y + 270, x : x + 480] + rng.normal(0, 4, (270, 480)), 0, 255)
        )
        places.append((300 - x, 150 - y))
    return np.array(video, np.uint8), places


def test_blur_finds_its_target_again_after_a_pan() -> None:
    """Nothing private may show without a warning, however fast the camera moves."""
    from clipwrench.worker.track import follow

    video, places = panned()
    x, y = places[10]
    path = follow(video, 10, (x / 480, y / 270, 50 / 480, 20 / 270))
    unsure = {n for a, b in path.lost for n in range(a, b)}
    gone = {n for n, (x, _) in enumerate(places) if x < -50}
    assert gone <= unsure  # it says so while the thing is out of view
    for n, (x, y) in enumerate(places):
        if x + 50 <= 5:
            continue
        a, b = path.left[n] * 480, path.top[n] * 270
        width, height = path.size[0] * 480, path.size[1] * 270
        covered = (min(a + width, x + 50) - max(a, x, 0)) * (min(b + height, y + 20) - max(b, y))
        share = covered / ((x + 50 - max(x, 0)) * 20)
        assert share > 0.9 or n in unsure, (n, share)
        if n < 48 or n > 152:
            assert share > 0.9 and n not in unsure, (n, share)
    # Once the thing has left the picture, so has the blur.
    for n in gone:
        if places[n][0] < -100:
            assert (path.left[n] + path.size[0]) * 480 <= 0, n


def test_blur_slides_out_with_what_it_hides() -> None:
    """Over the bottom edge, along a bumper that looks the same everywhere: a match lying against
    the border seems fine there, while the plate is already leaving the box."""
    from clipwrench.worker.track import follow

    rng = np.random.default_rng(5)
    bars = np.array(Image.fromarray(rng.integers(20, 230, (1, 24)).astype(np.uint8))
                    .resize((480, 1), Image.Resampling.BICUBIC), float)  # fmt: skip
    world = np.repeat(bars, 720, axis=0) + rng.normal(0, 6, (720, 480))
    floor = np.array(Image.fromarray(rng.integers(50, 200, (90, 20)).astype(np.uint8))
                     .resize((160, 720), Image.Resampling.BICUBIC), float)  # fmt: skip
    world[:, :160] = floor
    world[400:416, 215:275] = np.kron(rng.integers(0, 2, (4, 15)) * 120.0 + 60, np.ones((4, 4)))
    tops = [max(round(230 - 2.5 * max(n - 10, 0)), 0) for n in range(56)]
    video = np.array([np.clip(world[t : t + 270], 0, 255) for t in tops], np.uint8)
    path = follow(video, 5, (200 / 480, 140 / 270, 90 / 480, 90 / 270))
    unsure = {n for a, b in path.lost for n in range(a, b)}
    for n, t in enumerate(tops):
        y = 400 - t
        low, high = path.top[n] * 270, (path.top[n] + path.size[1]) * 270
        if y < 266:
            assert (low <= y and high >= min(y + 16, 270)) or n in unsure, (n, y, low, high)


def test_blur_stays_on_a_thing_that_a_turning_camera_leaves() -> None:
    """The camera turns and comes closer while it swings away. Real footage did that, and a box
    that only copied the shift ran ahead of the plate and uncovered its corner."""
    from clipwrench.worker.track import follow

    rng = np.random.default_rng(8)
    coarse = rng.integers(40, 210, (60, 90)).astype(np.uint8)
    world = np.array(Image.fromarray(coarse).resize((1440, 960), Image.Resampling.BICUBIC), float)
    world += rng.normal(0, 5, world.shape)
    corners = np.array([(660, 420), (760, 420), (760, 480), (660, 480)], float)
    world[420:480, 660:760] = np.kron(rng.integers(0, 2, (6, 10)) * 200.0 + 25, np.ones((10, 10)))
    picture = Image.fromarray(np.clip(world, 0, 255).astype(np.uint8))
    video, places = [], []
    for n in range(50):
        away = max(n - 10, 0)
        turn, zoom = 0.016 * away, 1.02**away
        # Where the middle of the frame looks, and how it is turned.
        look = np.array([700.0 - 1.5 * away, 440.0 - 6.5 * away])
        a, b = np.cos(turn) / zoom, np.sin(turn) / zoom
        video.append(np.asarray(picture.transform(
            (480, 270), Image.Transform.AFFINE,
            (a, -b, look[0] - a * 240 + b * 135, b, a, look[1] - b * 240 - a * 135),
            Image.Resampling.BILINEAR)))  # fmt: skip
        d = (corners - look) * zoom**2
        places.append(
            np.stack([240 + a * d[:, 0] + b * d[:, 1], 135 - b * d[:, 0] + a * d[:, 1]], 1)
        )
    x, y = places[5].min(0)
    w, h = np.ptp(places[5], axis=0)
    path = follow(np.array(video, np.uint8), 5, (x / 480, y / 270, w / 480, h / 270))
    left_picture = False
    for n, place in enumerate(places):
        # The corners of what is in the picture, along the plate's outline.
        edge = np.concatenate([np.linspace(place[k], place[(k + 1) % 4], 40) for k in range(4)])
        edge = edge[((edge >= 0) & (edge < (480, 270))).all(1)]
        if not len(edge):
            left_picture = True
            continue
        low = np.array([path.left[n] * 480, path.top[n] * 270])
        high = low + np.array([path.size[0] * 480, path.size[1] * 270])
        assert (edge >= low - 1).all() and (edge <= high + 1).all(), (n, low, high, edge.min(0))
    assert left_picture


def test_stabilizing_calms_a_shaky_shot(home: Path) -> None:
    shake = "crop=640:360:x='40+14*sin(n*1.7)':y='40+11*cos(n*2.3)'"
    source = f"mandelbrot=s=720x440:r=30:start_scale=2:end_scale=1.99,{shake}"
    project = project_with(picture(source, home / "shaky.mp4", 3))
    edit(project, insert(0, 90))
    shaky = gray_frames(output(project), list(range(20, 70)))
    edit(project, {"op": "adjust_clip", "id": project.timeline().video[0].id, "stabilize": True})
    calm = gray_frames(output(project), list(range(20, 70)))
    moves = [float(np.abs(np.diff(v[:, 40:-40, 60:-60], axis=0)).mean()) for v in (shaky, calm)]
    assert moves[1] < moves[0] * 0.5, moves


def write_sound(path: Path, left: np.ndarray, right: np.ndarray | None = None) -> Path:
    raw = path.with_suffix(".raw")
    raw.write_bytes(np.stack([left, left if right is None else right], 1).astype("<f4").tobytes())
    ffmpeg(*raw_input(raw, RATE), "-c:a", "pcm_f32le", str(path))
    raw.unlink()
    return path


def talk(seconds: int, level: float) -> np.ndarray:
    """Speech-like noise: two seconds of syllables, three seconds of quiet."""
    t = np.arange(seconds * RATE) / RATE
    noise = np.random.default_rng(1).normal(0, 1, len(t))
    return noise * level * (0.3 + 0.7 * np.abs(np.sin(9 * t))) * (t % 5 < 2) + noise * level / 300


def test_loudness_ducking_and_peaks(home: Path) -> None:
    """Lesson 5: levels are measured in stereo on the delivered file, and reach the target."""
    sound = write_sound(home / "talk.wav", talk(16, 0.02))
    ffmpeg(
        "-f",
        "lavfi",
        "-i",
        f"color=gray:s={W}x{H}:r=30",
        "-i",
        str(sound),
        "-shortest",
        "-c:v",
        "libx264",
        "-preset",
        "ultrafast",
        "-c:a",
        "copy",
        str(home / "talk.mov"),
    )
    t = np.arange(16 * RATE) / RATE
    write_sound(home / "song.wav", 0.3 * np.sin(2 * np.pi * 300 * t), 0.3 * np.cos(1900 * t))
    project = project_with(home / "talk.mov", home / "song.wav")
    edit(
        project,
        insert(0, 480),
        {"op": "add_music", "media": "m2", "out": 480, "gain_db": -12, "duck_db": 10},
    )
    result = run(project)
    report = result["sound"]
    assert report["integrated_lufs"] == pytest.approx(-15, abs=1)
    assert report["true_peak_dbtp"] <= -1.0
    assert report["music"][0]["db_under_speech"] == pytest.approx(
        22, abs=4
    )  # by power, not loudness
    left = read_sound(Path(result["output"]))[:, 0]
    tone = np.sin(2 * np.pi * 300 * t)

    def music(a: float, b: float) -> float:
        part = np.s_[int(a * RATE) : int(b * RATE)]
        return 20 * np.log10(abs(2 * np.mean(left[part] * tone[part])) + 1e-9)

    quiet, talking = music(8.8, 9.5), music(5.5, 6.5)
    assert quiet - talking == pytest.approx(10, abs=2)


def test_stereo_is_not_measured_as_mono(home: Path) -> None:
    rng = np.random.default_rng(2)
    wide = write_sound(home / "wide.wav", rng.normal(0, 0.05, RATE * 6),
                       rng.normal(0, 0.05, RATE * 6))  # fmt: skip
    stereo = measure(("-i", str(wide)), home / "log", home)["integrated_lufs"]
    ffmpeg("-i", str(wide), "-ac", "1", str(home / "mono.wav"))
    said = subprocess.run(["ffmpeg", "-i", str(home / "mono.wav"), "-af", "ebur128", "-f", "null",
                           "-"], capture_output=True, text=True, check=True).stderr  # fmt: skip
    mono = float(said.rpartition("I:")[2].split()[0])
    assert stereo is not None and stereo - mono > 2.5


HDR = {"HLG": "arib-std-b67", "PQ": "smpte2084"}


def hdr_patches(path: Path, kind: str) -> Path:
    """Gray bars at 0, 18 % gray (26 nits), diffuse white (203 nits) and a 1000 nit highlight."""
    code = {"PQ": [0.0, 0.3823, 0.5807, 0.7518], "HLG": [0.0, 0.3800, 0.7500, 1.0]}[kind]
    bars = np.repeat(np.array([64 + 876 * c for c in code]), W // 4)
    y = np.tile(bars, (H, 1)).astype("<u2").tobytes()
    chroma = np.full(W * H // 2, 512, "<u2").tobytes()
    raw = path.with_suffix(".raw")
    raw.write_bytes((y + chroma) * 60)
    ffmpeg("-f", "rawvideo", "-pix_fmt", "yuv420p10le", "-s", f"{W}x{H}", "-r", "30", "-i",
           str(raw), "-c:v", "libx265", "-preset", "ultrafast", "-x265-params", "log-level=none",
           "-crf", "10", "-vf", f"setparams=color_primaries=bt2020:color_trc={HDR[kind]}:"
           "colorspace=bt2020nc:range=tv", str(path))  # fmt: skip
    raw.unlink()
    return path


def luma10(path: Path) -> list[float]:
    raw = ffmpeg("-i", str(path), "-map", "0:v:0", "-frames:v", "1", "-f", "rawvideo",
                 "-pix_fmt", "yuv420p10le", "-")  # fmt: skip
    y = np.frombuffer(raw, "<u2")[: W * H].reshape(H, W)
    return [float(y[H // 2, W // 8 + W // 4 * n] - 64) / 876 for n in range(4)]


@pytest.mark.parametrize("kind", ["HLG", "PQ"])
def test_hdr_becomes_good_sdr(home: Path, kind: str) -> None:
    project = project_with(hdr_patches(home / "hdr.mp4", kind))
    assert project.timeline().media["m1"].hdr == kind
    edit(project, insert(0, 30))
    file = output(project)
    black, gray, white, bright = luma10(file)
    assert black < 0.02 and 0.35 < gray < 0.55
    assert 0.75 < white < 0.97 and white < bright <= 1.01  # highlights keep some detail
    info, _ = project.probe_cached(file)
    assert info.hdr is None


@pytest.mark.parametrize(("kind", "target"), [("HLG", "HLG"), ("PQ", "PQ"), ("PQ", "HLG")])
def test_hdr_stays_hdr(home: Path, kind: str, target: str) -> None:
    project = project_with(hdr_patches(home / "hdr.mp4", kind))
    edit(
        project,
        {"op": "set_dynamic_range", "hdr": target},
        insert(0, 30),
        {"op": "add_title", "start": 15, "frames": 10, "lines": ["HDR"]},
    )
    file = output(project)
    info, _ = project.probe_cached(file)
    assert info.hdr == target
    expected = {"PQ": [0.0, 0.3823, 0.5807, 0.7518], "HLG": [0.0, 0.3800, 0.7500, 1.0]}[target]
    assert luma10(file) == pytest.approx(expected, abs=0.04)


def test_sdr_white_in_an_hdr_project(home: Path) -> None:
    project = project_with(picture(f"color=white:s={W}x{H}:r=30", home / "white.mp4", 2))
    edit(project, {"op": "set_dynamic_range", "hdr": "HLG"}, insert(0, 30))
    assert luma10(output(project))[1] == pytest.approx(0.75, abs=0.04)
