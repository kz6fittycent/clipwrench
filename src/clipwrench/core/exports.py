"""Hand the edit over to a manual editor: MLT for Shotcut and Kdenlive, or OpenTimelineIO."""

import json
from typing import Any
from xml.etree import ElementTree as ET  # only writes; nothing is parsed here

from clipwrench.core.project import Project
from clipwrench.core.timeline import Span, Timeline


def left_out(t: Timeline) -> list[str]:
    """What a manual editor has to do again. Said plainly, so nobody is surprised."""
    found = []
    if t.titles:
        found.append(f"{len(t.titles)} titles")
    if t.captions:
        found.append("captions in the picture")
    clips, music = t.video, t.music
    counts = {
        "speed changes": sum(c.rate != 1 for c in clips),
        "zooms": sum(c.zoom is not None for c in clips),
        "color changes": sum(c.color is not None for c in clips),
        "blurs": sum(len(c.blur) for c in clips),
        "stabilizing": sum(c.stabilize for c in clips),
        "dissolves and fades": sum(
            bool(c.dissolve or c.fade_in or c.fade_out or c.sound_in or c.sound_out) for c in clips
        ),
        "music fades and ducking": sum(bool(m.fade_in or m.fade_out or m.duck_db) for m in music),
    }
    for name, used in counts.items():
        if used:
            found.append(f"{name} ({used})")
    if t.loudness is not None:
        found.append("automatic loudness")
    return found


def _source_frames(t: Timeline, span: Span) -> int:
    return span.out - span.start_in


def mlt(project: Project, t: Timeline) -> str:
    fmt = t.format
    root = ET.Element("mlt", LC_NUMERIC="C", producer="main")
    wide, tall = fmt.width, fmt.height
    ET.SubElement(root, "profile", width=str(wide), height=str(tall), progressive="1",
                  frame_rate_num=str(fmt.rate.numerator), frame_rate_den=str(fmt.rate.denominator),
                  sample_aspect_num="1", sample_aspect_den="1", display_aspect_num=str(wide),
                  display_aspect_den=str(tall),
                  colorspace="2020" if fmt.hdr else "709")  # fmt: skip

    def prop(parent: ET.Element, name: str, value: str) -> None:
        ET.SubElement(parent, "property", name=name).text = value

    for media_id in {s.media for s in [*t.video, *t.music]}:
        media = t.media[media_id]
        last = media.frames(fmt) - 1
        chain = ET.SubElement(root, "producer", {"id": media_id, "in": "0", "out": str(last)})
        prop(chain, "resource", str(project.media_path(media.path).absolute()))
        prop(chain, "length", str(last + 1))
        prop(chain, "mlt_service", "avformat")

    def entry(parent: ET.Element, span: Span) -> None:
        item = ET.SubElement(parent, "entry", {
            "producer": span.media, "in": str(span.start_in),
            "out": str(span.out - 1)})  # fmt: skip
        if span.gain_db:
            volume = ET.SubElement(item, "filter")
            prop(volume, "mlt_service", "volume")
            prop(volume, "level", str(span.gain_db))

    names = ["video"]
    track = ET.SubElement(root, "playlist", id="video")
    prop(track, "shotcut:video", "1")
    prop(track, "shotcut:name", "V1")
    for clip in t.video:
        entry(track, clip)
    for number, music in enumerate(t.music, 1):
        names.append(f"music{number}")
        track = ET.SubElement(root, "playlist", id=names[-1])
        prop(track, "shotcut:audio", "1")
        prop(track, "shotcut:name", f"A{number}")
        if music.start:
            ET.SubElement(track, "blank", length=str(music.start))
        entry(track, music)
    main = ET.SubElement(root, "tractor", id="main")
    prop(main, "shotcut", "1")
    for name in names:
        ET.SubElement(
            main, "track", {"producer": name, **({} if name == "video" else {"hide": "video"})}
        )
    for number in range(1, len(names)):
        mix = ET.SubElement(main, "transition")
        for key, value in (("a_track", "0"), ("b_track", str(number)), ("mlt_service", "mix"),
                           ("always_active", "1"), ("sum", "1")):  # fmt: skip
            prop(mix, key, value)
    ET.indent(root)
    return '<?xml version="1.0" encoding="utf-8"?>\n' + ET.tostring(root, encoding="unicode") + "\n"


def otio(project: Project, t: Timeline) -> str:
    rate = float(t.format.rate)

    def span(start: int, frames: int) -> dict[str, Any]:
        def at(value: int) -> dict[str, Any]:
            return {"OTIO_SCHEMA": "RationalTime.1", "rate": rate, "value": float(value)}

        return {"OTIO_SCHEMA": "TimeRange.1", "start_time": at(start), "duration": at(frames)}

    def clip(item: Span) -> dict[str, Any]:
        media = t.media[item.media]
        effects = []
        speed = getattr(item, "rate", 1)
        if speed != 1:
            effects = [{"OTIO_SCHEMA": "LinearTimeWarp.1", "name": "speed", "metadata": {},
                        "effect_name": "LinearTimeWarp", "time_scalar": float(speed)}]  # fmt: skip
        return {
            "OTIO_SCHEMA": "Clip.2", "name": media.path, "effects": effects, "markers": [],
            "enabled": True, "metadata": {"clipwrench": {"id": item.id, "gain_db": item.gain_db}},
            "source_range": span(item.start_in, _source_frames(t, item)),
            "active_media_reference_key": "DEFAULT_MEDIA",
            "media_references": {"DEFAULT_MEDIA": {
                "OTIO_SCHEMA": "ExternalReference.1", "metadata": {}, "name": media.path,
                "available_range": span(0, media.frames(t.format)), "available_image_bounds": None,
                "target_url": project.media_path(media.path).absolute().as_uri()}},
        }  # fmt: skip

    def track(name: str, kind: str, children: list[dict[str, Any]]) -> dict[str, Any]:
        return {"OTIO_SCHEMA": "Track.1", "name": name, "kind": kind, "children": children,
                "source_range": None, "effects": [], "markers": [], "enabled": True,
                "metadata": {}}  # fmt: skip

    tracks = [track("V1", "Video", [clip(c) for c in t.video]),
              track("A1", "Audio", [clip(c) for c in t.video])]  # fmt: skip
    for number, music in enumerate(t.music, 2):
        gap = {"OTIO_SCHEMA": "Gap.1", "name": "", "source_range": span(0, music.start),
               "effects": [], "markers": [], "enabled": True, "metadata": {}}  # fmt: skip
        tracks.append(track(f"A{number}", "Audio", [*([gap] if music.start else []), clip(music)]))
    stack: dict[str, Any] = {
        "OTIO_SCHEMA": "Stack.1", "name": "tracks", "children": tracks, "source_range": None,
        "effects": [], "enabled": True, "metadata": {},
        "markers": [{"OTIO_SCHEMA": "Marker.2", "name": m.label, "color": "GREEN", "metadata": {},
                     "marked_range": span(m.frame, 0), "comment": ""} for m in t.markers],
    }  # fmt: skip
    return json.dumps({"OTIO_SCHEMA": "Timeline.1", "name": project.id, "metadata": {},
                       "global_start_time": None, "tracks": stack}, indent=1)  # fmt: skip
