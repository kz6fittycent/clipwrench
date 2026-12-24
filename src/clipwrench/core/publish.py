"""The texts that go with a finished video, kept within what the platforms accept."""

from collections.abc import Sequence

from clipwrench.core.errors import UserError

# From YouTube's API reference and TikTok's posting reference, December 2026.
TITLE, DESCRIPTION, TAGS, ONE_TAG, CAPTION = 100, 5000, 500, 100, 2200


def tidy(text: str) -> str:
    """Line breaks stay; other control characters go."""
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    return "".join(c for c in text if c == "\n" or c.isprintable()).strip()


def _cost(tag: str) -> int:
    return len(tag) + (2 if " " in tag else 0)  # YouTube counts quotes around a tag with a space


def clean_tags(tags: Sequence[str]) -> list[str]:
    found: dict[str, str] = {}
    for tag in tags:
        plain = " ".join(tidy(tag).replace(",", " ").split()).lstrip("#").strip()
        if plain:
            found.setdefault(plain.casefold(), plain)
    return list(found.values())


def with_chapters(description: str, chapters: str) -> str:
    """The description, with the chapter list at its end unless it is in there already."""
    if not chapters or chapters in description:
        return description
    return f"{description}\n\n{chapters}" if description else chapters


def check(title: str, description: str, tags: Sequence[str], caption: str) -> None:
    """Refuse what a platform would refuse, or silently cut off."""
    wrong = []
    if not title or "\n" in title:
        wrong.append("The title must be one line of text.")
    if len(title) > TITLE:
        wrong.append(f"The title has {len(title)} characters; YouTube takes {TITLE}.")
    if any(c in title + description for c in "<>"):
        wrong.append("YouTube does not accept < or > in the title or description.")
    size = len(description.encode())
    if size > DESCRIPTION:
        wrong.append(f"The description, with its chapters, is {size} bytes; YouTube takes "
                     f"{DESCRIPTION}.")  # fmt: skip
    if long := [t for t in tags if len(t) > ONE_TAG]:
        wrong.append(f"The tag '{long[0][:40]}...' is longer than {ONE_TAG} characters.")
    total = sum(map(_cost, tags)) + max(len(tags) - 1, 0)
    if total > TAGS:
        wrong.append(f"The tags add up to {total} characters; YouTube takes {TAGS}.")
    if (units := len(caption.encode("utf-16-le")) // 2) > CAPTION:
        wrong.append(f"The short caption has {units} characters; TikTok takes {CAPTION}.")
    if wrong:
        raise UserError(" ".join(wrong), "Shorten or change it, and call this again.")
