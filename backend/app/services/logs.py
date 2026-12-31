"""Execution log writer: bounded, line-buffered and redacted before anything reaches the database."""

import threading
import time
import uuid

from sqlalchemy import insert

from app.config import get_settings
from app.db import session_scope
from app.models import ExecutionLog, utcnow
from app.security.redaction import MASK, redact


class LogWriter:
    def __init__(self, execution_id: uuid.UUID, flush_seconds: float = 0.5):
        self._id = execution_id
        self._limit = get_settings().max_output_bytes
        self._flush_seconds = flush_seconds
        self._partial = {"stdout": b"", "stderr": b""}
        self._in_key = {"stdout": False, "stderr": False}
        self._rows: list[dict] = []
        self._size = 0
        self._truncated = False
        self._last = time.monotonic()
        self._lock = threading.Lock()
        self.tail = ""

    def write(self, stream: str, chunk: bytes) -> None:
        with self._lock:
            data = self._partial[stream] + chunk
            *lines, rest = data.split(b"\n")
            if len(rest) > 16_384:  # a line that never ends must not grow without bound
                lines.append(rest)
                rest = b""
            self._partial[stream] = rest
            for line in lines:
                self._add(stream, line)
            if time.monotonic() - self._last > self._flush_seconds:
                self._flush()

    def system(self, message: str) -> None:
        with self._lock:
            self._append("system", redact(message))

    def _add(self, stream: str, raw: bytes) -> None:
        if self._truncated:
            return
        self._size += len(raw) + 1
        if self._size > self._limit:
            self._truncated = True
            self._append("system", f"Output limit of {self._limit} bytes reached. The rest was discarded.")
            return
        text = raw.decode(errors="replace").replace("\x00", "").rstrip("\r")
        # A private key spans lines, so remember being inside one.
        if self._in_key[stream]:
            self._in_key[stream] = "-----END" not in text
            return
        if "-----BEGIN" in text and "PRIVATE KEY" in text:
            self._in_key[stream] = "-----END" not in text
            text = MASK
        self._append(stream, redact(text))

    def _append(self, stream: str, message: str) -> None:
        self._rows.append({"execution_id": self._id, "stream": stream, "message": message, "created_at": utcnow()})
        if stream != "system":
            self.tail = f"{self.tail}{message}\n"[-6000:]

    def _flush(self) -> None:
        self._last = time.monotonic()
        if self._rows:
            rows, self._rows = self._rows, []
            with session_scope() as db:
                db.execute(insert(ExecutionLog), rows)

    def close(self) -> None:
        with self._lock:
            for stream, rest in self._partial.items():
                if rest:
                    self._add(stream, rest)
                self._partial[stream] = b""
            self._flush()
