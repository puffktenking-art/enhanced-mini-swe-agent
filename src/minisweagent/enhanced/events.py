import hashlib
import json
from datetime import datetime, timezone
from pathlib import Path
from threading import Lock


class EventLog:
    """One host-side directory per task. Raw evidence remains available after clipping prompts."""

    def __init__(self, directory: Path):
        self.directory = Path(directory)
        self.directory.mkdir(parents=True, exist_ok=True)
        self._lock = Lock()

    def record(self, event: str, **data) -> None:
        row = {"event": event, "time": datetime.now(timezone.utc).isoformat(), **data}
        with self._lock, (self.directory / "events.jsonl").open("a", encoding="utf-8") as stream:
            stream.write(json.dumps(row, ensure_ascii=False) + "\n")

    def retain(self, content: str, suffix: str) -> str:
        data = content.encode("utf-8")
        name = hashlib.sha256(data).hexdigest() + suffix
        path = self.directory / name
        with self._lock:
            if not path.exists():
                path.write_bytes(data)
        return name
