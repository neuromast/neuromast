"""Line framing on `serial`, `tcp` and `mqtt`: counter, tab, tag, tab, JSON, line feed."""

from dataclasses import dataclass

from .keys import same_tag, tag16

UNTAGGED = "-"


class FrameError(ValueError):
    """A line that is not a frame."""


@dataclass(frozen=True)
class Frame:
    """One line: its counter, its tag and the exact JSON bytes."""

    counter: int
    tag: str
    body: bytes

    def verifies(self, key: bytes) -> bool:
        """Tell whether the tag is this frame's tag under `key`."""
        return same_tag(self.tag, frame_tag(key, self.counter, self.body))


def frame_tag(key: bytes, counter: int, body: bytes) -> str:
    """Tag the counter in ASCII decimal, one line feed, and the exact JSON bytes."""
    return tag16(key, str(counter).encode() + b"\n" + body)


def encode_frame(key: bytes | None, counter: int, body: bytes) -> bytes:
    """Build a line; with no key it is untagged, at counter 0 with tag `-`."""
    if b"\n" in body or b"\t" in body:
        raise FrameError("a frame's JSON holds no raw tab or line feed")
    if key is None:
        counter, tag = 0, UNTAGGED
    else:
        tag = frame_tag(key, counter, body)
    return str(counter).encode() + b"\t" + tag.encode() + b"\t" + body + b"\n"


def parse_frame(line: bytes) -> Frame:
    """Split a line, with or without its line feed, into a frame."""
    line = line.removesuffix(b"\n")
    if b"\n" in line:
        raise FrameError("a frame holds no embedded line feed")
    fields = line.split(b"\t")
    if len(fields) != 3:
        raise FrameError("a frame has three tab-separated fields")
    counter, tag, body = fields
    if not counter.isdigit() or (counter.startswith(b"0") and counter != b"0"):
        raise FrameError("the counter is not canonical decimal")
    try:
        number = int(counter)
    except ValueError as exc:
        raise FrameError("the counter cannot be converted to an integer") from exc
    if tag == UNTAGGED.encode():
        if number != 0:
            raise FrameError("an untagged line has counter 0")
    elif len(tag) != 32 or tag.strip(b"0123456789abcdef"):
        raise FrameError("the tag is not 32 lower-case hex characters")
    return Frame(number, tag.decode(), body)
