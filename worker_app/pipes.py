"""Messages between the worker app and the voice programs it starts, through their input and output.

One frame: a kind (J for JSON, B for sound), four bytes of length, the content. Standard library only: the voice
programs run in a Python environment of their own and share nothing else with the worker.
"""

import json
import os
import struct
import sys
import threading

MAX = 1_000_000
_HEAD = struct.Struct(">cI")


def frame(content: dict | bytes) -> bytes:
    data = content if isinstance(content, bytes) else json.dumps(content).encode()
    return _HEAD.pack(b"B" if isinstance(content, bytes) else b"J", len(data)) + data


def split(head: bytes) -> tuple[bytes, int]:
    kind, size = _HEAD.unpack(head)
    if kind not in (b"J", b"B") or size > MAX:
        raise ValueError("not a frame")
    return kind, size


HEAD_SIZE = _HEAD.size


def _exactly(file, size: int) -> bytes:
    data = b""
    while len(data) < size:
        more = file.read(size - len(data))
        if not more:
            raise EOFError
        data += more
    return data


class Channel:
    """The program's side. Takes over the real output, so that a library's print cannot break a frame."""

    def __init__(self):
        self._out = os.fdopen(os.dup(1), "wb", buffering=0)
        os.dup2(2, 1)
        sys.stdout = sys.stderr
        self._in, self._lock = sys.stdin.buffer, threading.Lock()

    def send(self, content: dict | bytes) -> None:
        with self._lock:
            self._out.write(frame(content))

    def receive(self) -> dict | bytes:
        """The next message. EOFError when the app closed the input: then the program ends."""
        kind, size = split(_exactly(self._in, HEAD_SIZE))
        data = _exactly(self._in, size)
        return data if kind == b"B" else json.loads(data)


def numbered(number: int, sound: bytes, size: int):
    """Sound cut into pieces of at most `size` bytes, each with the number of the job it belongs to."""
    head = number.to_bytes(4, "big")
    for at in range(0, len(sound), size):
        yield head + sound[at:at + size]
