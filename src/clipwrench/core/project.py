"""Projects on disk: a folder of media, a timeline, and every revision of it."""

import fcntl
import json
import os
import re
from collections.abc import Iterator
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path

from pydantic import ValidationError

from clipwrench.core import settings
from clipwrench.core.edits import Edit, apply_edits
from clipwrench.core.errors import ConflictError, UserError
from clipwrench.core.paths import media_root
from clipwrench.core.probe import MediaInfo, fingerprint, probe
from clipwrench.core.timeline import Format, History, Media, Timeline, filling

PROJECT_FILE = "project.json"
MEDIA_SUFFIXES = frozenset(
    ".mp4 .mov .mkv .webm .avi .m4v .mts .m2ts .ts .mpg .mpeg .wav .mp3 .flac .m4a .aac .ogg .opus"
    .split()
)  # fmt: skip


def write_atomic(path: Path, text: str) -> None:
    temp = path.with_name(f".{path.name}.{os.getpid()}.tmp")
    with temp.open("w", encoding="utf-8") as file:
        file.write(text)
        file.flush()
        os.fsync(file.fileno())
    temp.replace(path)


@dataclass
class Scanned:
    name: str
    media_id: str | None
    info: MediaInfo | None
    fingerprint: str
    problem: str


def _format_of(info: MediaInfo) -> Format:
    assert info.rate is not None  # noqa: S101
    return Format(
        width=info.width // 2 * 2,
        height=info.height // 2 * 2,
        fps=(info.rate.numerator, info.rate.denominator),
    )


class Project:
    """A folder of footage and one edit of it.

    A folder has a main edit and may have more, such as shorts. They share the footage and
    everything learned about it; each has its own timeline and history. Folder names can't hold a
    slash, so 'trip/short' always means the edit 'short' of the folder 'trip'.
    """

    def __init__(self, folder: Path, edit_name: str = "") -> None:
        self.folder = folder
        self.edit_name = edit_name
        self.id = f"{folder.name}/{edit_name}" if edit_name else folder.name

    @property
    def file(self) -> Path:
        if self.edit_name:
            return self.folder / "edits" / f"{self.edit_name}.json"
        return self.folder / PROJECT_FILE

    @property
    def plain_name(self) -> str:
        """For the names of finished files."""
        return self.id.replace("/", "-")

    @property
    def past(self) -> Path:
        """Where this edit's revisions and its lock are."""
        return self.work / "edits" / self.edit_name if self.edit_name else self.work

    @property
    def work(self) -> Path:
        return self.folder / ".work"

    @property
    def output(self) -> Path:
        return self.folder / "output"

    # Finding projects

    @staticmethod
    def _folder(project_id: str) -> Path:
        root = media_root().resolve()
        folder = root / project_id
        if not re.fullmatch(r"[^/\0]{1,120}", project_id) or project_id.startswith("."):
            raise UserError(f"'{project_id}' is not a project ID.", "Use one from the list.")
        if folder.resolve() != folder:
            raise UserError(f"'{project_id}' points outside {root}.", "Use a real folder there.")
        return folder

    @classmethod
    def _place(cls, project_id: str) -> "Project":
        name, slash, edit = project_id.partition("/")
        folder = cls._folder(name)
        if slash and (not re.fullmatch(r"[^/\0.][^/\0]{0,79}", edit)
                      or (folder / "edits").resolve() != folder / "edits"):  # fmt: skip
            raise UserError(f"'{project_id}' is not a project ID.", "Use one from the list.")
        return cls(folder, edit)

    def edits(self) -> list["Project"]:
        """The other edits of this folder's footage."""
        found = sorted((self.folder / "edits").glob("*.json"))
        names = [f.stem for f in found if not f.name.startswith(".")]
        return [Project(self.folder, name) for name in names]

    def add_edit(self, name: str, size: tuple[int, int] | None, copy: bool) -> "Project":
        """Another edit of the same footage: empty, or beginning as a copy of this one."""
        now = self.timeline()
        if not now.media:
            raise UserError(f"'{self.id}' has no footage yet.", "Call media_scan on it first.")
        made = self._place(f"{self.folder.name}/{name.strip()}")
        if made.file.exists():
            raise UserError(f"'{made.id}' already exists.", "Open it, or pick another name.")
        new = Timeline(name=name, format=now.format, pacing=now.pacing, media=now.media,
                       next_id=now.next_id, loudness=now.loudness)  # fmt: skip
        if copy:
            new = now.model_copy(update={"name": name, "revision": 1, "history": History()})
        new = new.model_copy(deep=True)
        new.format.auto = False
        if size:
            new.format.width, new.format.height = size
            for clip in new.video:
                clip.zoom = filling(clip.zoom, new.media.get(clip.media), new.format)
        made.file.parent.mkdir(exist_ok=True)
        made._write(new)
        return made

    @classmethod
    def create(cls, name: str, fmt: Format | None = None) -> "Project":
        """Make a project. If the user already made the folder, it is adopted as it is."""
        safe = re.sub(r"[/\0]", "-", name).strip().strip(".")
        project = cls(cls._folder(safe))
        if (project.folder / PROJECT_FILE).exists():
            raise UserError(f"Project '{safe}' already exists.", "Open it, or pick another name.")
        project.folder.mkdir(exist_ok=True)
        project.output.mkdir(exist_ok=True)
        (project.work / "history").mkdir(parents=True, exist_ok=True)
        pacing = settings.load().pacing
        project._write(Timeline(name=name, format=fmt or Format(auto=True), pacing=pacing))
        return project

    @classmethod
    def open(cls, project_id: str) -> "Project":
        project = cls._place(project_id)
        if not project.file.is_file():
            known = ", ".join(e.id for p in cls.all() for e in (p, *p.edits())) or "none yet"
            raise UserError(f"There is no project '{project_id}'.", f"Projects: {known}.")
        return project

    @classmethod
    def all(cls) -> list["Project"]:
        found = sorted(media_root().resolve().glob(f"*/{PROJECT_FILE}"))
        return [cls(path.parent) for path in found]

    # Reading and writing the timeline

    def timeline(self) -> Timeline:
        return self._read(self.file)

    def _read(self, path: Path) -> Timeline:
        try:
            return Timeline.model_validate_json(path.read_text(encoding="utf-8"))
        except (OSError, ValidationError) as exc:
            raise UserError(
                f"The timeline of '{self.id}' can't be read ({path.name}).",
                f"Earlier revisions are in {self.past / 'history'}.",
            ) from exc

    def revision(self, number: int) -> Timeline:
        """A past revision, unchanged since it was written."""
        path = self._history_file(number)
        if not path.is_file():
            raise UserError(f"There is no revision {number}.", "Read the timeline again.")
        return self._read(path)

    def _history_file(self, revision: int) -> Path:
        return self.past / "history" / f"{revision:06}.json"

    def _write(self, timeline: Timeline) -> None:
        """History first: replacing project.json is the moment the revision exists."""
        text = json.dumps(timeline.model_dump(mode="json"), indent=1, ensure_ascii=False)
        self._history_file(timeline.revision).parent.mkdir(parents=True, exist_ok=True)
        write_atomic(self._history_file(timeline.revision), text)
        write_atomic(self.file, text)

    @contextmanager
    def _locked(self, expected_revision: int | None) -> Iterator[Timeline]:
        self.past.mkdir(parents=True, exist_ok=True)
        with (self.past / "lock").open("w") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            current = self.timeline()
            if expected_revision is not None and expected_revision != current.revision:
                raise ConflictError(
                    f"The timeline is at revision {current.revision}, not {expected_revision}.",
                    "Read it again, check your edit still makes sense, and retry.",
                )
            yield current

    def _commit(self, current: Timeline, changed: Timeline) -> Timeline:
        """Save as a new revision that can be undone."""
        changed.revision = current.revision + 1
        changed.history = current.history.model_copy(deep=True)
        changed.history.undo.append(current.revision)
        changed.history.redo = []
        self._write(changed)
        return changed

    def edit(self, expected_revision: int, edits: list[Edit]) -> Timeline:
        with self._locked(expected_revision) as current:
            return self._commit(current, apply_edits(current, edits))

    def _step(self, expected_revision: int, back: bool) -> Timeline:
        with self._locked(expected_revision) as current:
            history = current.history.model_copy(deep=True)
            source, target = (history.undo, history.redo) if back else (history.redo, history.undo)
            if not source:
                word = "undo" if back else "redo"
                raise UserError(f"There is nothing to {word}.", "")
            restored = self._read(self._history_file(source.pop()))
            target.append(current.revision)
            restored.revision, restored.history = current.revision + 1, history
            restored.next_id = max(restored.next_id, current.next_id)
            self._write(restored)
            return restored

    def undo(self, expected_revision: int) -> Timeline:
        return self._step(expected_revision, back=True)

    def redo(self, expected_revision: int) -> Timeline:
        return self._step(expected_revision, back=False)

    def snapshot(self, name: str) -> Timeline:
        """Name the current revision. This is a label, not an edit."""
        with self._locked(None) as current:
            current.history.snapshots[name] = current.revision
            self._write(current)
            return current

    def restore(self, expected_revision: int, name: str) -> Timeline:
        with self._locked(expected_revision) as current:
            if name not in current.history.snapshots:
                known = ", ".join(current.history.snapshots) or "none"
                raise UserError(f"There is no snapshot '{name}'.", f"Snapshots: {known}.")
            restored = self._read(self._history_file(current.history.snapshots[name]))
            restored.next_id = max(restored.next_id, current.next_id)
            return self._commit(current, restored)

    def diff(self, old: int, new: int) -> list[str]:
        """Plain-language differences between two revisions."""
        a, b = (self._read(self._history_file(r)) for r in (old, new))
        lines: list[str] = []
        for kind, before, after in (("clip", a.video, b.video), ("music", a.music, b.music),
                                    ("title", a.titles, b.titles)):  # fmt: skip
            was = {item.id: item for item in before}
            now = {item.id: item for item in after}
            lines += [f"removed {kind} {i}" for i in was if i not in now]
            lines += [f"added {kind} {i}" for i in now if i not in was]
            for i in was.keys() & now.keys():
                x, y = was[i].model_dump(), now[i].model_dump()
                changes = [f"{k} {x[k]} -> {y[k]}" for k in x if x[k] != y[k]]
                if changes:
                    lines.append(f"changed {kind} {i}: {', '.join(changes)}")
            order = [i for i in was if i in now], [i for i in now if i in was]
            if order[0] != order[1]:
                lines.append(f"{kind} order is now {', '.join(now)}")
        if a.loudness != b.loudness:
            lines.append(f"loudness {a.loudness} -> {b.loudness}")
        if a.captions != b.captions:
            lines.append("captions in the picture changed")
        if a.pacing != b.pacing:
            lines.append(f"pacing {a.pacing} -> {b.pacing}")
        if a.markers != b.markers:
            lines.append("markers changed")
        if a.format != b.format:
            lines.append(f"format is now {b.format.width}x{b.format.height} at {b.format.rate} fps")
        return lines

    # Media

    def media_path(self, name: str) -> Path:
        """Turn an untrusted relative name into a real file inside this project, or refuse."""
        root = self.folder.resolve()
        path = (root / name).resolve()
        if not path.is_relative_to(root) or not path.is_file():
            raise UserError(
                f"'{name}' is not a file in this project.",
                f"Copy it into {self.folder} (links to other folders are not followed).",
            )
        return path

    def files(self) -> list[str]:
        """Media files in the folder, ignoring anything we generated."""
        found: list[str] = []
        for path in sorted(self.folder.rglob("*")):
            relative = path.relative_to(self.folder)
            if relative.parts[0] == "output" or any(p.startswith(".") for p in relative.parts):
                continue
            inside = path.resolve().is_relative_to(self.folder.resolve())
            if path.suffix.lower() in MEDIA_SUFFIXES and path.is_file() and inside:
                found.append(str(relative))
        return found

    def probe_cached(self, path: Path) -> tuple[MediaInfo, str]:
        mark = fingerprint(path)
        saved = self.work / "probe" / f"{mark}.json"
        if saved.exists():
            return MediaInfo.from_json(saved.read_text()), mark
        info = probe(path)
        saved.parent.mkdir(parents=True, exist_ok=True)
        write_atomic(saved, info.to_json())
        return info, mark

    def scan(self) -> tuple[Timeline, list[Scanned]]:
        """Look at every media file in the folder and add the new ones, as one revision."""

        def look(name: str) -> Scanned:
            try:
                info, mark = self.probe_cached(self.media_path(name))
            except UserError as exc:
                return Scanned(name, None, None, "", str(exc))
            return Scanned(name, None, info, mark, "")

        with ThreadPoolExecutor(6) as pool:
            found = list(pool.map(look, self.files()))
        with self._locked(None) as current:
            changed = current.model_copy(deep=True)
            known = {(m.path, m.fingerprint): media_id for media_id, m in current.media.items()}
            for item in found:
                if item.info is None or item.problem:
                    continue
                item.media_id = known.get((item.name, item.fingerprint))
                if item.media_id is None:
                    item.media_id = self._register(changed, item.name, item.fingerprint, item.info)
            # The sharpest camera sets the format, not whichever file sorts first.
            usable = [i.info for i in found if i.info and i.info.rate and not i.problem]
            if changed.format.auto and usable and not changed.video and not changed.music:
                best = max(usable, key=lambda i: (i.width * i.height, i.duration_us))
                changed.format = _format_of(best)
            if changed == current:
                return current, found
            return self._commit(current, changed), found

    @staticmethod
    def _register(timeline: Timeline, name: str, mark: str, info: MediaInfo) -> str:
        media_id = f"m{timeline.next_id}"
        timeline.next_id += 1
        timeline.media[media_id] = Media(
            path=name,
            fingerprint=mark,
            duration_us=info.duration_us,
            has_video=info.video_codec is not None,
            has_audio=info.audio_codec is not None,
            hdr=info.hdr,
            size=(info.width, info.height),
        )
        return media_id

    def add_media(self, expected_revision: int, name: str) -> tuple[Timeline, str]:
        """Probe a file and add it. Returns the new timeline and the media ID."""
        path = self.media_path(name)
        info, mark = self.probe_cached(path)
        relative = str(path.relative_to(self.folder.resolve()))
        with self._locked(expected_revision) as current:
            for media_id, known in current.media.items():
                if known.path == relative and known.fingerprint == mark:
                    return current, media_id
            changed = current.model_copy(deep=True)
            media_id = self._register(changed, relative, mark, info)
            if changed.format.auto and info.rate and not changed.music:
                changed.format = _format_of(info)
            return self._commit(current, changed), media_id
