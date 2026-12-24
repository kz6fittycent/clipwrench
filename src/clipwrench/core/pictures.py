"""Stills for the model to look at: single frames and contact sheets."""

import contextlib
import os
import subprocess
import tempfile
from collections.abc import Sequence
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from fractions import Fraction
from pathlib import Path
from typing import Literal

from clipwrench.core import captions, render_plan, strips, titles
from clipwrench.core.errors import UserError
from clipwrench.core.project import Project
from clipwrench.core.timeline import Format, Media, Timeline

FONT_PLACES = (
    Path(os.environ.get("SNAP", "/")) / "usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
    Path("/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf"),
)
SHEET_COLUMNS = 5
CELL_WIDTH = 304  # five across stays inside the size models see without shrinking
VIEW_SIZE = 1536


@dataclass(frozen=True)
class Shot:
    path: Path
    frame: int  # at the project rate
    label: str = ""
    hdr: Literal["HLG", "PQ"] | None = None
    # For a frame of the timeline: what the renderer would do to make it.
    inputs: tuple[str, ...] = ()
    graph: str = ""
    files: dict[str, bytes | Path] = field(default_factory=dict)


def composed(project: Project, timeline: Timeline, frame: int, label: str = "") -> Shot:
    """One frame of the timeline as it will be rendered: size, color, titles, dissolves, blurs.

    Only stabilizing is left out, because it needs the whole clip. A blur that follows something
    is shown once a render or preview has worked out its path.
    """
    part = timeline.slice(frame, frame + 1)
    fmt, clip = part.format, part.video[0]
    used = {clip.media} | ({part.before.media} if part.before else set())
    sources = {m: project.media_path(part.media[m].path).absolute() for m in used}
    drawn = {t.id: titles.draw(t, fmt.width, fmt.height) for t in part.titles}
    files: dict[str, bytes | Path] = {d.name: d.png for d in drawn.values()}
    tracks = render_plan.known_tracks(part, 0, project.work / "cache")
    for name, *_ in tracks:
        if name:
            files[name] = (project.work / "cache" / name).absolute()
    said = strips.strip(part, 0, captions.on_screen(project, timeline), frame)
    if said:
        files[said.name] = said.text.encode()
        files |= {name: strips.picture(shown, said.band) for name, shown in said.pictures.items()}
    where = (said.name, said.band.x, said.band.y) if said else None
    inputs, graph, _ = render_plan.picture_graph(
        part, 0, sources, drawn, render_plan.Prepared("", tuple(tracks), where)
    )
    return Shot(sources[clip.media], frame, label, fmt.hdr, tuple(inputs), graph, files)


def _font() -> Path:
    for place in FONT_PLACES:
        if place.is_file():
            return place
    raise UserError("The label font is missing.", "Reinstall the app, or install fonts-dejavu.")


def _run(args: Sequence[str], cwd: str) -> subprocess.CompletedProcess[bytes]:
    return subprocess.run(  # noqa: S603
        ["ffmpeg", "-nostdin", "-y", "-v", "error", *args],  # noqa: S607
        cwd=cwd, stdin=subprocess.DEVNULL, capture_output=True, timeout=60, check=False,
    )  # fmt: skip


def _grab(shot: Shot, rate: Fraction, scale: str, folder: str, name: str) -> None:
    """The same half-frame-early seek as the renderer, so both show the same picture."""
    at = max(shot.frame / rate - 1 / (2 * rate), Fraction(0))
    filters = [scale]
    if shot.hdr:
        source = Media(path="", fingerprint="", duration_us=0, has_video=True, has_audio=False,
                       hdr=shot.hdr)  # fmt: skip
        filters = render_plan.to_project_colors(source, Format(width=16, height=16)) + filters
    # JPEG has its own color matrix; without this, colors look slightly wrong.
    filters.append("scale=out_color_matrix=bt601:out_range=pc,format=yuvj420p")
    if shot.label:
        # Text goes through a file, never through filter syntax.
        Path(folder, f"{name}.txt").write_text(shot.label, encoding="utf-8")
        filters.append(f"drawtext=fontfile=font.ttf:textfile={name}.txt:expansion=none:"
                       "fontsize=17:fontcolor=white:box=1:boxcolor=black@0.7:boxborderw=4:"
                       "x=4:y=h-th-6")  # fmt: skip
    if shot.graph:
        for file, content in shot.files.items():
            place = Path(folder, file)
            with contextlib.suppress(FileExistsError):  # titles are shared between stills
                if isinstance(content, bytes):
                    part = Path(folder, f"{name}-{file}")
                    part.write_bytes(content)
                    part.replace(place)
                else:
                    place.symlink_to(content)
        graph = f"{shot.graph};[out]{','.join(filters)}[still]"
        source_args = [*shot.inputs, "-filter_complex", graph, "-map", "[still]"]
    else:
        source_args = ["-ss", f"{float(at):.6f}", "-i", str(shot.path.absolute()),
                       "-map", "0:v:0", "-vf", ",".join(filters)]  # fmt: skip
    done = _run((*source_args, "-frames:v", "1", "-q:v", "3", f"{name}.jpg"), folder)
    if done.returncode != 0 or not Path(folder, f"{name}.jpg").exists():
        raise UserError(f"No picture could be read at frame {shot.frame} of {shot.path.name}.",
                        "Try a slightly earlier frame.")  # fmt: skip


def _grab_all(shots: Sequence[Shot], rate: Fraction, scale: str, folder: str) -> list[str]:
    Path(folder, "font.ttf").symlink_to(_font())
    names = [f"shot{number:03}" for number in range(len(shots))]
    with ThreadPoolExecutor(6) as pool:
        list(pool.map(lambda pair: _grab(pair[0], rate, scale, folder, pair[1]),
                      zip(shots, names, strict=True)))  # fmt: skip
    return names


def frames(shots: Sequence[Shot], rate: Fraction, full_size: bool = False) -> list[bytes]:
    limit = f"min({VIEW_SIZE}\\,iw)"
    tall = f"min({VIEW_SIZE}\\,ih)"
    scale = "null" if full_size else (
        f"scale=w={limit}:h={tall}:force_original_aspect_ratio=decrease")  # fmt: skip
    with tempfile.TemporaryDirectory() as folder:
        names = _grab_all(shots, rate, scale, folder)
        return [Path(folder, f"{name}.jpg").read_bytes() for name in names]


def contact_sheet(shots: Sequence[Shot], rate: Fraction, shape: tuple[int, int]) -> bytes:
    """One picture holding every shot, each with its time and frame burned in."""
    height = round(CELL_WIDTH * shape[1] / shape[0] / 2) * 2
    scale = (f"scale={CELL_WIDTH}:{height}:force_original_aspect_ratio=decrease,"
             f"pad={CELL_WIDTH}:{height}:-1:-1")  # fmt: skip
    columns = min(SHEET_COLUMNS, len(shots))
    rows = -(-len(shots) // columns)
    with tempfile.TemporaryDirectory() as folder:
        _grab_all(shots, rate, scale, folder)
        done = _run(("-i", "shot%03d.jpg", "-frames:v", "1", "-vf",
                     f"tile={columns}x{rows}:padding=4:color=black", "-q:v", "4", "sheet.jpg"),
                    folder)  # fmt: skip
        if done.returncode != 0:
            raise UserError("The contact sheet could not be put together.", "Ask for fewer frames.")
        return Path(folder, "sheet.jpg").read_bytes()
