"""The terminal screen: what the AI is doing, how to connect it, and whether all is well."""

import time
from dataclasses import dataclass, field
from typing import Any, ClassVar

from rich.text import Text
from textual import on, work
from textual.app import App, ComposeResult
from textual.binding import BindingType
from textual.containers import Horizontal, Vertical, VerticalScroll
from textual.widgets import (
    Button,
    DataTable,
    Footer,
    RichLog,
    Select,
    Static,
    TabbedContent,
    TabPane,
)

from clipwrench import APP_NAME, APP_TITLE
from clipwrench.core import activity, connect, health, jobs
from clipwrench.core.desktop import open_folder
from clipwrench.core.errors import UserError
from clipwrench.core.paths import media_root
from clipwrench.core.project import Project
from clipwrench.core.words import STATUS_WORDS, TOOL_WORDS, ago, clean, job_words, length

GREEN = "bold #5fd75f"
MARKS = {"ok": ("✓", GREEN), "note": ("•", "yellow"), "problem": ("✗", "red")}
JOB_COLORS = {"done": GREEN, "running": "cyan", "failed": "red", "interrupted": "yellow"}
NO_PROJECT = "Your footage folder is empty. See the Connect tab for the first steps."


@dataclass
class Now:
    """Everything the screen shows, read in one go away from the drawing thread."""

    clients: list[activity.Client] = field(default_factory=list)
    steps: list[activity.Step] = field(default_factory=list)
    jobs: list[dict[str, Any]] = field(default_factory=list)
    projects: list[tuple[str, str, str]] = field(default_factory=list)  # folder, length, state


def read_projects() -> list[tuple[str, str, str]]:
    made = {project.id: project for project in Project.all()}
    rows = []
    folders = [f for f in media_root().iterdir() if f.is_dir() and not f.name.startswith(".")]
    for folder in sorted(folders, key=lambda f: -f.stat().st_mtime):
        if folder.name not in made:
            rows.append((folder.name, "", "not started yet"))
            continue
        for project in (made[folder.name], *made[folder.name].edits()):
            try:
                timeline = project.timeline()
            except UserError:
                rows.append((project.id, "", "can't be read"))
                continue
            state = f"{len(timeline.video)} clips"
            if not project.edit_name:
                state += f", {len(list(project.output.glob('*.mp4')))} finished"
            rows.append((project.id, length(timeline), state))
    return rows


def bar(share: float, width: int = 20) -> str:
    full = round(max(0.0, min(share, 1.0)) * width)
    return "█" * full + "░" * (width - full)


class ClipWrench(App[None]):
    TITLE = APP_TITLE
    ENABLE_COMMAND_PALETTE = False
    CSS = """
    Screen { overflow: hidden; }
    #tabs { height: 1fr; }
    #status { height: auto; padding: 0 1; background: $panel; }
    TabPane { padding: 0 1; }
    .title { text-style: bold; color: $accent; margin-top: 1; }
    #projects { height: 1fr; min-height: 3; }
    #jobs { height: 1fr; min-height: 3; }
    #log { height: 1fr; min-height: 3; }
    .buttons { height: auto; }
    .buttons Button { margin-right: 1; min-width: 12; }
    #empty { color: $text-muted; }
    #app { width: 40; }
    .step { margin-top: 1; }
    #code { padding: 0 1; margin: 1 0; background: $boost; }
    #check { height: auto; }
    """
    BINDINGS: ClassVar[list[BindingType]] = [
        ("w", "tab('work')", "Work"),
        ("c", "tab('connect')", "Connect"),
        ("h", "tab('health')", "Check-up"),
        ("o", "open", "Open folder"),
        ("x", "cancel", "Cancel job"),
        ("q", "quit", "Quit"),
    ]

    def __init__(self) -> None:
        super().__init__()
        self.last_step = 0
        self.first = True
        self.checked = False
        self.shown: dict[str, Any] = {}
        self.sure: tuple[str, float] = ("", 0.0)  # job asked about, and when

    def compose(self) -> ComposeResult:
        yield Static(id="status", markup=False)
        with TabbedContent(id="tabs"):
            with TabPane("Work", id="work"):
                yield Static("Projects", classes="title")
                yield Static(NO_PROJECT, id="empty", markup=False)
                yield DataTable(id="projects", cursor_type="row")
                yield Static("Jobs", classes="title")
                yield DataTable(id="jobs", cursor_type="row")
                with Horizontal(classes="buttons"):
                    yield Button("Open folder", id="open", compact=True)
                    yield Button("Cancel job", id="cancel", compact=True)
                yield Static("What your AI is doing", classes="title")
                yield RichLog(id="log", wrap=True, max_lines=500)
            with TabPane("Connect", id="connect"), VerticalScroll():
                yield Static(id="footage", classes="step", markup=False)
                yield Button("Open that folder", id="open-media", compact=True)
                yield Static("2. Which AI app do you use?", classes="step")
                options = [(app.title, app.key) for app in connect.apps()]
                yield Select(options, id="app", value="claude", allow_blank=False)
                with Vertical(id="check"):
                    yield Static(id="say", markup=False)
                    yield Static(id="code", markup=False)
                    with Horizontal(classes="buttons"):
                        yield Button("Copy", id="copy", variant="primary", compact=True)
                    yield Static(id="then", markup=False)
                yield Static(id="ask", classes="step", markup=False)
                yield Static(id="waiting", classes="step", markup=False)
            with TabPane("Check-up", id="health"), VerticalScroll():
                yield Static("Checking…", id="results", markup=False)
                yield Button("Check again", id="again", compact=True)
        yield Footer()

    def on_mount(self) -> None:
        self.query_one("#projects", DataTable).add_columns("Project", "Length", "State")
        self.query_one("#jobs", DataTable).add_columns("Job", "Project", "Progress", "Status")
        self.query_one("#footage", Static).update(
            f"1. Put your videos in a folder of their own, inside:\n   {media_root()}\n"
            "   For example: a folder named Vacation with your clips in it."
        )
        self.query_one("#ask", Static).update(
            f'4. Tell your AI what you want, for example:\n   "Use {APP_NAME} to make a short '
            'video from my Vacation folder, with a title."'
        )
        self.resume()
        self.refresh_now()
        self.set_interval(1.0, self.refresh_now)

    # Reading, away from the drawing thread

    @work(thread=True, group="resume")
    def resume(self) -> None:
        jobs.resume_interrupted()

    @work(thread=True, exclusive=True, group="read")
    def refresh_now(self) -> None:
        try:
            now = Now(activity.clients(), activity.steps(self.last_step), jobs.recent(30),
                      read_projects())  # fmt: skip
        except Exception as exc:  # a full disk or a folder that vanished: say so and go on
            self.call_from_thread(self.show_status, f"Can't read the current state: {exc}")
            return
        self.call_from_thread(self.show_now, now)

    @work(thread=True, exclusive=True, group="health")
    def run_checks(self) -> None:
        text = Text()
        for check in health.checks():
            mark, color = MARKS[check.status]
            text.append(f"{mark} ", color).append(f"{check.name}: ", "bold")
            text.append(clean(check.detail) + "\n")
            if check.fix:
                text.append(f"  {check.fix}\n", "dim")
            self.call_from_thread(self.query_one("#results", Static).update, text.copy())
        text.append("\nThat was everything.")
        self.call_from_thread(self.query_one("#results", Static).update, text)

    # Showing

    def show_status(self, text: str, color: str = "") -> None:
        self.query_one("#status", Static).update(
            Text(f"{APP_TITLE}  ", "bold").append(text, color or "not bold")
        )

    def show_now(self, now: Now) -> None:
        connected = [clean(c.name) for c in now.clients if c.connected]
        if connected:
            self.show_status(f"● Connected: {', '.join(connected)}", GREEN)
        elif now.clients:
            last = now.clients[0]
            self.show_status(f"○ No AI is connected right now. {clean(last.name)} was, "
                             f"{ago(last.last)}. Start it to go on.")  # fmt: skip
        else:
            self.show_status("○ No AI has connected yet. Follow the steps under Connect.")
        self.query_one("#waiting", Static).update(
            Text(f"✓ {connected[0]} is connected. Go ahead and ask it for a video.", GREEN)
            if connected
            else "Waiting for your AI to connect. This line changes when it does."
        )
        if self.first:
            self.first = False
            self.action_tab("work" if now.clients else "connect")

        self.query_one("#empty").display = not now.projects
        self.query_one("#projects").display = bool(now.projects)
        self.fill("projects", [(name, (clean(name), size, state))
                               for name, size, state in now.projects])  # fmt: skip
        self.fill("jobs", [(job["id"], self.job_row(job)) for job in now.jobs])
        log = self.query_one("#log", RichLog)
        for step in now.steps:
            self.last_step = max(self.last_step, step.id)
            log.write(self.step_line(step))

    def fill(self, table_id: str, rows: list[tuple[str, tuple[str | Text, ...]]]) -> None:
        """Redraw a table only when something changed, and keep the cursor on its row."""
        if self.shown.get(table_id) == rows:
            return
        table = self.query_one(f"#{table_id}", DataTable)
        chosen = self.chosen(table_id)
        self.shown[table_id] = rows
        table.clear()
        for key, cells in rows:
            table.add_row(*(Text(c) if isinstance(c, str) else c for c in cells), key=key)
        keys = [key for key, _ in rows]
        if chosen in keys:
            table.move_cursor(row=keys.index(chosen))

    def chosen(self, table_id: str) -> str:
        rows = self.shown.get(table_id) or []
        row = self.query_one(f"#{table_id}", DataTable).cursor_row
        return str(rows[row][0]) if 0 <= row < len(rows) else ""

    @staticmethod
    def job_row(job: dict[str, Any]) -> tuple[str | Text, ...]:
        status = str(job["status"])
        share = float(job["progress"])
        progress = f"{bar(share)} {share:4.0%}" if status in ("running", "queued") else ""
        words = STATUS_WORDS.get(status, status)
        if job["error"]:
            words += f": {clean(job['error'])[:160]}"
        return (job_words(job), clean(job["project"] or ""), progress,
                Text(words, JOB_COLORS.get(status, "")))  # fmt: skip

    @staticmethod
    def step_line(step: activity.Step) -> Text:
        line = Text(time.strftime("%H:%M:%S ", time.localtime(step.time)), "dim")
        line.append(f"{clean(step.client)} ", "bold")
        line.append(TOOL_WORDS.get(step.tool, f"used {clean(step.tool)}"))
        if step.project:
            line.append(f" ({clean(step.project)})")
        if step.problem:
            line.append(f", but: {clean(step.problem)}", "yellow")
        return line

    # Doing

    def action_tab(self, name: str) -> None:
        self.query_one("#tabs", TabbedContent).active = name

    @on(TabbedContent.TabActivated)
    def tab_shown(self, event: TabbedContent.TabActivated) -> None:
        if event.pane.id == "health" and not self.checked:
            self.checked = True
            self.run_checks()

    @on(Select.Changed, "#app")
    def app_chosen(self, event: Select.Changed) -> None:
        chosen = connect.app(str(event.value))
        self.query_one("#say", Static).update(f"3. {chosen.say}")
        self.query_one("#code", Static).update(chosen.text)
        note = "" if chosen.tested else "\nWe have not tried this app ourselves yet."
        self.query_one("#then", Static).update(chosen.then + note)

    @on(Button.Pressed, "#copy")
    def copy(self) -> None:
        key = str(self.query_one("#app", Select).value)
        self.copy_to_clipboard(connect.app(key).text)
        self.notify("Copied. If pasting gives something else, your terminal doesn't allow this. "
                    f"Then run: {APP_NAME} connect {key}", timeout=10, markup=False)  # fmt: skip

    @on(Button.Pressed, "#again")
    def check_again(self) -> None:
        self.run_checks()

    @on(Button.Pressed, "#open")
    def action_open(self) -> None:
        name = self.chosen("projects")
        folder = media_root() / name.partition("/")[0]  # trip/short is an edit of trip
        self.open(folder / "output" if name and (folder / "output").is_dir() else folder)

    @on(Button.Pressed, "#open-media")
    def open_media(self) -> None:
        self.open(media_root())

    @work(thread=True)
    def open(self, folder: Any) -> None:
        if not open_folder(folder):
            self.call_from_thread(self.notify, f"It is here: {folder}", timeout=15, markup=False)

    @on(Button.Pressed, "#cancel")
    def action_cancel(self) -> None:
        job_id = self.chosen("jobs")
        job = jobs.get(job_id) if job_id else None
        if job is None or job["status"] in jobs.FINISHED:
            self.notify("Choose a job that is still going, with the arrow keys or the mouse.")
        elif self.sure[0] == job_id and time.monotonic() - self.sure[1] < 5:
            jobs.cancel(job_id)
            self.notify(f"Cancelled: {job_words(job)}", markup=False)
        else:
            self.sure = (job_id, time.monotonic())
            self.notify(f"Press again to cancel: {job_words(job)}", timeout=5, markup=False)
