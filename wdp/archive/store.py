"""Private raw-archive writer.

Layout per SPEC §1: {WDP_RAW_ARCHIVE_PATH}/{match_id}/{source_id}/{timestamp}.{ext}
plus a .sha256 sidecar per payload. Idempotent: content identical to the most
recent stored payload for that (match, source) is not written again, so
re-running an archive pass is a no-op (M0 acceptance).
"""

import hashlib
import os
from datetime import datetime, timezone
from pathlib import Path


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


class ArchiveStore:
    def __init__(self, root: str | Path | None = None, now=_utcnow):
        root = root or os.environ.get("WDP_RAW_ARCHIVE_PATH")
        if not root:
            raise ValueError("archive root not set (WDP_RAW_ARCHIVE_PATH)")
        self.root = Path(root)
        self._now = now

    def save(
        self, match_id: str, source_id: str, content: bytes, ext: str
    ) -> tuple[Path, bool]:
        """Store a payload; returns (path, written).

        written=False means the latest stored payload already has this content.
        """
        target_dir = self.root / match_id / source_id
        digest = hashlib.sha256(content).hexdigest()
        latest = self._latest_payload(target_dir)
        if latest is not None and self._digest_of(latest) == digest:
            return latest, False

        target_dir.mkdir(parents=True, exist_ok=True)
        stamp = self._now().strftime("%Y%m%dT%H%M%SZ")
        path = target_dir / f"{stamp}.{ext}"
        counter = 1
        while path.exists():
            path = target_dir / f"{stamp}-{counter}.{ext}"
            counter += 1
        path.write_bytes(content)
        path.with_name(path.name + ".sha256").write_text(digest + "\n")
        return path, True

    def _latest_payload(self, target_dir: Path) -> Path | None:
        if not target_dir.is_dir():
            return None
        payloads = sorted(
            p for p in target_dir.iterdir()
            if p.is_file() and not p.name.endswith(".sha256")
        )
        return payloads[-1] if payloads else None

    @staticmethod
    def _digest_of(payload: Path) -> str:
        sidecar = payload.with_name(payload.name + ".sha256")
        if sidecar.is_file():
            return sidecar.read_text().strip()
        return hashlib.sha256(payload.read_bytes()).hexdigest()
