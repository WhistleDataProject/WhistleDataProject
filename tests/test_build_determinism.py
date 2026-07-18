"""Deterministic build — ``wdp build`` twice ⇒ byte-identical dist/ (M5 box 1).

Acceptance (PLAN S20 / MILESTONES M5 box 1, SPEC §10): the published dataset is a
pure function of the committed inputs. Building the DuckDB store and exporting the
CC BY 4.0 dataset twice from the same data/ + rules/ produces byte-for-byte
identical ``dist/data/`` — every Parquet, the README, and the LICENSE.

Determinism comes from: matches processed in ``match_id`` order, every loader
sorting its rows, Parquet written ``ORDER BY ALL``, and static README/LICENSE text
(no wall-clock, no filesystem-order dependence).

Offline (SPEC §10): assembled from committed fixtures + rules, no network.
"""

from __future__ import annotations

import hashlib
import shutil
from pathlib import Path

import pytest

from wdp.build import build_db, export_dataset, open_db
from wdp.entities import EntityResolver

ROOT = Path(__file__).resolve().parent.parent
FIXTURES = ROOT / "fixtures"
DATA = ROOT / "data"
GOLDEN_MATCHES = ["fd537409", "fd537369"]


@pytest.fixture
def data_root(tmp_path: Path) -> Path:
    """A committed-style data/ root from the golden fixtures (non-empty value-add)."""
    root = tmp_path / "data"
    for m in GOLDEN_MATCHES:
        (root / "spine").mkdir(parents=True, exist_ok=True)
        (root / "claims" / m).mkdir(parents=True, exist_ok=True)
        (root / "incidents").mkdir(parents=True, exist_ok=True)
        shutil.copyfile(DATA / "spine" / f"{m}.json", root / "spine" / f"{m}.json")
        shutil.copyfile(
            FIXTURES / m / "golden" / "claims.jsonl",
            root / "claims" / m / "claims.jsonl",
        )
        shutil.copyfile(
            FIXTURES / m / "golden" / "incidents.yaml",
            root / "incidents" / f"{m}.yaml",
        )
    return root


def _build_dist(data_root: Path, dist_data: Path) -> None:
    con = open_db(":memory:")
    build_db(con, data_root=data_root, resolver=EntityResolver.load())
    export_dataset(con, dist_data, ruleset_version="test.0.0")
    con.close()


def _digest(root: Path) -> dict[str, str]:
    """{relative-path: sha256} for every file under ``root``, sorted."""
    out: dict[str, str] = {}
    for path in sorted(root.rglob("*")):
        if path.is_file():
            out[path.relative_to(root).as_posix()] = hashlib.sha256(
                path.read_bytes()
            ).hexdigest()
    return out


def test_dist_is_byte_identical_across_two_builds(tmp_path: Path, data_root: Path):
    """Two independent builds of the same inputs ⇒ identical dist/data bytes."""
    dist_a = tmp_path / "a" / "data"
    dist_b = tmp_path / "b" / "data"
    _build_dist(data_root, dist_a)
    _build_dist(data_root, dist_b)

    digest_a = _digest(dist_a)
    digest_b = _digest(dist_b)

    # Same set of files (parquet + README + LICENSE), and every one byte-identical.
    assert set(digest_a) == set(digest_b)
    assert digest_a == digest_b


def test_reexport_over_existing_dist_is_stable(tmp_path: Path, data_root: Path):
    """Re-running the export into a populated dist/ leaves identical bytes."""
    dist = tmp_path / "data"
    _build_dist(data_root, dist)
    first = _digest(dist)
    _build_dist(data_root, dist)  # overwrite in place
    assert _digest(dist) == first
