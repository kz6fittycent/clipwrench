"""Ready-made requests for clients that show prompts."""

from clipwrench.mcp.app import GUIDE, server


@server.prompt(title="Edit a video")
def edit_video(project: str, wishes: str = "") -> str:
    """Turn a folder of footage into a finished video."""
    return (f"{GUIDE}\n\n---\n\nEdit the footage in project '{project}' into a finished video. "
            f"What the user wants: {wishes or 'nothing specific; use your judgment'}. "
            "Look and listen first, then propose a short plan before you build.")  # fmt: skip


@server.prompt(title="Make a vertical short")
def make_short(project: str, topic: str = "", seconds: int = 45) -> str:
    """Pull one strong moment out of the footage as a vertical video."""
    return (f"{GUIDE}\n\n---\n\nMake one vertical short of about {seconds} seconds from the "
            f"footage in '{project}'. Topic: {topic or 'the strongest single moment'}. A vertical "
            "video needs its own project at 1080x1920. This version fits the whole picture inside "
            "it with bars and can't crop yet; tell the user so before you render.")  # fmt: skip


@server.prompt(title="Fix the sound")
def fix_audio(project: str) -> str:
    """Even out loudness and tidy up speech."""
    return (f"{GUIDE}\n\n---\n\nImprove the sound of the timeline in '{project}'. Measure every "
            "clip and music track with analyze_audio, use set_gain so that speech sits near -14 to "
            "-16 LUFS and music about 20 dB below it, and remove dead air of several seconds. "
            "Render, then "
            "report the numbers before and after.")  # fmt: skip
