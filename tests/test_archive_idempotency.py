"""M0 acceptance: running the archiver twice is a no-op (checksummed)."""

from datetime import datetime, timedelta, timezone

from wdp.archive.store import ArchiveStore


class TickingClock:
    def __init__(self):
        self.now = datetime(2026, 7, 17, 12, 0, 0, tzinfo=timezone.utc)

    def __call__(self) -> datetime:
        self.now += timedelta(seconds=90)
        return self.now


def payload_files(root):
    return sorted(
        p for p in root.rglob("*")
        if p.is_file() and not p.name.endswith(".sha256")
    )


def test_same_content_twice_writes_once(tmp_path):
    store = ArchiveStore(root=tmp_path, now=TickingClock())
    path1, written1 = store.save("fd419841", "bbc", b"<html>live</html>", "html")
    path2, written2 = store.save("fd419841", "bbc", b"<html>live</html>", "html")

    assert written1 is True
    assert written2 is False
    assert path2 == path1
    assert payload_files(tmp_path) == [path1]


def test_changed_content_writes_new_timestamped_payload(tmp_path):
    store = ArchiveStore(root=tmp_path, now=TickingClock())
    path1, _ = store.save("fd419841", "bbc", b"v1", "html")
    path2, written2 = store.save("fd419841", "bbc", b"v2 updated", "html")

    assert written2 is True
    assert path2 != path1
    assert payload_files(tmp_path) == [path1, path2]


def test_sha256_sidecar_written(tmp_path):
    store = ArchiveStore(root=tmp_path, now=TickingClock())
    path, _ = store.save("fd419841", "espn", b'{"commentary": []}', "json")
    sidecar = path.with_name(path.name + ".sha256")
    assert sidecar.is_file()
    assert len(sidecar.read_text().strip()) == 64


def test_sources_are_isolated(tmp_path):
    store = ArchiveStore(root=tmp_path, now=TickingClock())
    store.save("fd419841", "bbc", b"same", "html")
    _, written = store.save("fd419841", "guardian", b"same", "html")
    assert written is True
