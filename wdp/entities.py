"""Entity resolution: source name strings -> canonical WDP ids (SPEC §2).

Canonical ids follow the SPEC §2 scheme ``p{n}`` / ``t{n}`` / ``r{n}`` (players,
teams, referees), minted as stable per-namespace integers in ``data/aliases.yaml``
and seeded from the football-data.org spine (``data/spine/{match_id}.json``).

Why this module is SPEC-critical: a *wrong* entity binding silently corrupts the
audit (a card gets attributed to the wrong player / team). Therefore resolution
here is **exact-after-normalization only** — it NEVER guesses a nearest match.
Every source name is normalized (accents stripped, case-folded, whitespace
collapsed, initials/punctuation flattened) and compared against the explicit
``variants`` recorded for each canonical entity. Anything it cannot map to exactly
one canonical id comes back as an :class:`Unresolved` sentinel (a first-class,
inspectable result), not a silent nearest-match. Ambiguous names (a normalized
form that maps to two different canonical ids) are *also* returned unresolved.

The review UI's inline-alias-fix (SPEC §7) binds a previously unresolved name to a
canonical id via :meth:`EntityResolver.add_variant`, which appends the variant and
writes ``data/aliases.yaml`` back deterministically.

Lineup caveat (E6, see wdp/archive/E6_FINDING.md and data/aliases.yaml header):
player entities can only be seeded once a spine actually carries lineups. The
free tiers do not expose WC-2026 lineups, so ``players:`` stays empty until a paid
API-Football plan (or equivalent) populates them; the minting path below is proven
against paid-/apifootball-2022-shaped payloads in the tests.
"""

from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass, field
from pathlib import Path
from typing import Iterable

import yaml

#: Canonical id namespaces (SPEC §2) and their integer prefixes.
KIND_PREFIX: dict[str, str] = {"teams": "t", "players": "p", "referees": "r"}
#: Accept singular kind aliases at the API boundary.
_KIND_ALIASES: dict[str, str] = {
    "team": "teams",
    "player": "players",
    "referee": "referees",
    **{k: k for k in KIND_PREFIX},
}

DEFAULT_ALIASES_PATH = Path("data/aliases.yaml")

#: Re-emitted verbatim on every deterministic writeback so the doc/E6 note in
#: data/aliases.yaml survives review-UI edits (yaml.safe_dump drops comments).
ALIASES_HEADER = """\
# data/aliases.yaml — canonical entity id registry (SPEC §2).
#
# Id scheme (SPEC §2): teams t{n}, players p{n}, referees r{n}. Canonical
# integers are minted HERE, per-namespace, seeded from the football-data.org
# spine (data/spine/{match_id}.json).
#
# Minting rule (deterministic, append-only) — see wdp/entities.mint_from_spine:
#   1. Teams first, ordered by football-data fd_id ascending (name as tiebreak).
#   2. Then players, in team-mint order, each team's lineup then bench,
#      ordered by fd_id ascending (name as tiebreak).
#   3. Then referees, ordered by fd_id ascending (name as tiebreak).
# Within a namespace, a new entity always takes max(existing)+1, so existing ids
# are never renumbered when the registry is extended.
#
# Each entity carries its authoritative `name` plus a `variants` list of known
# name forms (tla/short-name/cross-source spellings). Resolution is exact after
# normalization (accents, case, whitespace, initials) — it NEVER guesses; see
# wdp/entities.py.
#
# LINEUP / PLAYER CAVEAT (E6, wdp/archive/E6_FINDING.md): the football-data.org
# free tier returns NO lineups, and API-Football's free plan only covers seasons
# 2022-2024 (not WC-2026). So 2026 fixture lineups + substitution minutes are
# PAYWALL-BLOCKED pending a paid API-Football plan; `players:` stays empty until
# then. The mint + lineup-normalization CODE path is proven against paid-tier /
# apifootball-2022-shaped payloads in the tests — no 2026 player ids are invented.
"""


# --- normalization ------------------------------------------------------------


def normalize_name(name: str | None) -> str:
    """Fold a source name to its match key (accents, case, punctuation, spacing).

    Deterministic and lossy on purpose: ``"L. Messi"`` and ``"L. MESSI"`` and
    ``"l messi"`` all fold to ``"l messi"``; ``"Kylian Mbappé"`` folds to
    ``"kylian mbappe"``. Comparison is exact on the folded form — this is the only
    place "fuzziness" (diacritic/case/whitespace insensitivity) is allowed, and it
    is symmetric (applied to both stored variants and query names).
    """
    if not name:
        return ""
    # Decompose accented chars, drop the combining marks (Mbappé -> Mbappe).
    decomposed = unicodedata.normalize("NFKD", name)
    stripped = "".join(c for c in decomposed if not unicodedata.combining(c))
    lowered = stripped.lower()
    # Flatten punctuation (initials "l." -> "l", hyphens, apostrophes) to spaces.
    flattened = re.sub(r"[^a-z0-9]+", " ", lowered)
    return re.sub(r"\s+", " ", flattened).strip()


# --- unresolved sentinel ------------------------------------------------------


@dataclass(frozen=True)
class Unresolved:
    """Explicit "could not map this name" result — never a silent nearest-match.

    Falsy so callers can write ``cid = r.resolve(name); if not cid: ...``. Carries
    the original ``name`` and a ``reason`` (``no_match`` | ``ambiguous``) so misses
    are inspectable (and later fixable via the review UI's inline alias binding).
    """

    name: str
    reason: str = "no_match"  # no_match | ambiguous
    kind: str | None = None

    def __bool__(self) -> bool:  # pragma: no cover - trivial
        return False


# --- registry helpers ---------------------------------------------------------


def _empty_registry() -> dict:
    return {"teams": {}, "players": {}, "referees": {}}


def _canonical_kind(kind: str | None) -> str | None:
    if kind is None:
        return None
    norm = _KIND_ALIASES.get(kind)
    if norm is None:
        raise ValueError(f"unknown entity kind: {kind!r}")
    return norm


def _numeric_suffix(cid: str) -> int:
    m = re.search(r"(\d+)$", cid)
    return int(m.group(1)) if m else 0


def _next_id(kind_entries: dict, prefix: str) -> str:
    n = max((_numeric_suffix(cid) for cid in kind_entries), default=0) + 1
    return f"{prefix}{n}"


def _dedup_variants(names: Iterable[str]) -> list[str]:
    """Keep first spelling per normalized form, drop blanks; preserve order."""
    out: list[str] = []
    seen: set[str] = set()
    for raw in names:
        if not raw:
            continue
        key = normalize_name(raw)
        if not key or key in seen:
            continue
        seen.add(key)
        out.append(raw)
    return out


# --- resolver -----------------------------------------------------------------


@dataclass
class EntityResolver:
    """Resolve source names to canonical ids against a loaded aliases registry."""

    data: dict
    path: Path | None = None
    #: recorded misses (inspectable log of names that did not resolve)
    misses: list[Unresolved] = field(default_factory=list)
    #: normalized-form -> set of canonical ids, per kind (built from ``data``)
    _index: dict[str, dict[str, set[str]]] = field(default_factory=dict, repr=False)

    def __post_init__(self) -> None:
        for kind in KIND_PREFIX:
            self.data.setdefault(kind, {})
        self._reindex()

    # -- construction --
    @classmethod
    def load(cls, path: str | Path = DEFAULT_ALIASES_PATH) -> "EntityResolver":
        p = Path(path)
        data = yaml.safe_load(p.read_text()) or _empty_registry()
        return cls(data=data, path=p)

    def _reindex(self) -> None:
        index: dict[str, dict[str, set[str]]] = {k: {} for k in KIND_PREFIX}
        for kind, entries in self.data.items():
            if kind not in index:
                continue
            for cid, entry in (entries or {}).items():
                for variant in self._entry_names(entry):
                    key = normalize_name(variant)
                    if key:
                        index[kind].setdefault(key, set()).add(cid)
        self._index = index

    @staticmethod
    def _entry_names(entry: dict) -> list[str]:
        names: list[str] = []
        if entry.get("name"):
            names.append(entry["name"])
        names.extend(entry.get("variants") or [])
        return names

    # -- query --
    def resolve(self, name: str, kind: str | None = None) -> str | Unresolved:
        """Return the canonical id for ``name`` or an :class:`Unresolved` sentinel.

        Exact match on the normalized form only. A normalized name that maps to
        two or more different canonical ids is returned ``Unresolved(reason=
        "ambiguous")`` — the resolver refuses to pick one.
        """
        want = _canonical_kind(kind)
        key = normalize_name(name)
        if not key:
            return self._miss(name, "no_match", want)
        ids: set[str] = set()
        kinds = [want] if want else list(KIND_PREFIX)
        for k in kinds:
            ids |= self._index.get(k, {}).get(key, set())
        if len(ids) == 1:
            return next(iter(ids))
        reason = "ambiguous" if len(ids) > 1 else "no_match"
        return self._miss(name, reason, want)

    def _miss(self, name: str, reason: str, kind: str | None) -> Unresolved:
        u = Unresolved(name=name, reason=reason, kind=kind)
        self.misses.append(u)
        return u

    def resolve_team(self, name: str) -> str | Unresolved:
        return self.resolve(name, "teams")

    def resolve_player(self, name: str) -> str | Unresolved:
        return self.resolve(name, "players")

    def resolve_referee(self, name: str) -> str | Unresolved:
        return self.resolve(name, "referees")

    def canonical_name(self, cid: str) -> str | None:
        for entries in self.data.values():
            if isinstance(entries, dict) and cid in entries:
                return entries[cid].get("name")
        return None

    def unresolved_names(self) -> list[str]:
        return [m.name for m in self.misses]

    # -- mutation (review-UI inline alias fix, SPEC §7) --
    def add_variant(
        self, canonical_id: str, variant: str, *, save: bool = True
    ) -> None:
        """Bind ``variant`` to an existing canonical id, then persist deterministically.

        Raises if the id is unknown, or if ``variant`` already resolves to a
        *different* canonical id (that would corrupt the audit — the caller must
        resolve the conflict explicitly, the resolver will not silently rebind).
        """
        kind = self._kind_of(canonical_id)
        if kind is None:
            raise KeyError(f"unknown canonical id: {canonical_id!r}")
        key = normalize_name(variant)
        if not key:
            raise ValueError("cannot bind an empty variant")
        existing = self._index.get(kind, {}).get(key, set())
        if existing and existing != {canonical_id}:
            raise ValueError(
                f"variant {variant!r} already resolves to {sorted(existing)}; "
                f"refusing to rebind to {canonical_id!r}"
            )
        entry = self.data[kind][canonical_id]
        variants = entry.setdefault("variants", [])
        if key not in {normalize_name(v) for v in variants}:
            variants.append(variant)
        self._index.setdefault(kind, {}).setdefault(key, set()).add(canonical_id)
        if save:
            self.save()

    def _kind_of(self, cid: str) -> str | None:
        for kind in KIND_PREFIX:
            if cid in self.data.get(kind, {}):
                return kind
        return None

    # -- persistence --
    def save(self, path: str | Path | None = None) -> Path:
        """Write the registry back to YAML (header preserved, key order stable)."""
        target = Path(path) if path is not None else self.path
        if target is None:
            raise ValueError("no path to save to")
        body = yaml.safe_dump(
            self.data, sort_keys=False, allow_unicode=True, default_flow_style=False
        )
        target.write_text(ALIASES_HEADER + "\n" + body)
        return target


# --- minting from a spine dict ------------------------------------------------


def _team_variants(team: dict) -> list[str]:
    return _dedup_variants(
        [team.get("name"), team.get("short_name"), team.get("tla")]
    )


def _ensure_entity(
    entries: dict, prefix: str, fd_id, names: list[str]
) -> str:
    """Find an existing canonical id by fd_id or known variant, else mint a new one."""
    norm_names = {normalize_name(n) for n in names if n}
    for cid, entry in entries.items():
        if fd_id is not None and entry.get("fd_id") == fd_id:
            return cid
        entry_keys = {normalize_name(n) for n in EntityResolver._entry_names(entry)}
        if norm_names & entry_keys:
            return cid
    cid = _next_id(entries, prefix)
    variants = _dedup_variants(names)
    entries[cid] = {
        "name": variants[0] if variants else "",
        "fd_id": fd_id,
        "variants": variants,
    }
    return cid


def mint_from_spine(spine: dict, registry: dict | None = None) -> dict:
    """Seed/extend a canonical id registry from a spine dict (SPEC §2 minting).

    Deterministic and append-only: teams by fd_id, then players (team order,
    lineup then bench, by fd_id), then referees by fd_id. Existing entities are
    matched by fd_id or a known variant and never re-minted. Returns the registry
    (mutated in place if one was passed).
    """
    reg = registry if registry is not None else _empty_registry()
    for kind in KIND_PREFIX:
        reg.setdefault(kind, {})

    teams = [t for t in (spine.get("home_team"), spine.get("away_team")) if t]
    teams.sort(key=lambda t: (t.get("fd_id") is None, t.get("fd_id"), t.get("name") or ""))

    for team in teams:
        _ensure_entity(reg["teams"], "t", team.get("fd_id"), _team_variants(team))

    # Players: team-mint order, each team's lineup then bench, by fd_id.
    for team in teams:
        players = list(team.get("lineup") or []) + list(team.get("bench") or [])
        players.sort(key=lambda p: (p.get("fd_id") is None, p.get("fd_id"), p.get("name") or ""))
        for p in players:
            if not p.get("name"):
                continue
            _ensure_entity(reg["players"], "p", p.get("fd_id"), [p["name"]])

    referees = list(spine.get("referees") or [])
    referees.sort(key=lambda r: (r.get("fd_id") is None, r.get("fd_id"), r.get("name") or ""))
    for r in referees:
        if not r.get("name"):
            continue
        _ensure_entity(reg["referees"], "r", r.get("fd_id"), [r["name"]])

    return reg


def seed_aliases_file(
    spine: dict, path: str | Path = DEFAULT_ALIASES_PATH
) -> EntityResolver:
    """Mint from ``spine`` and write ``aliases.yaml``; returns a resolver over it."""
    registry = mint_from_spine(spine)
    resolver = EntityResolver(data=registry, path=Path(path))
    resolver.save()
    return resolver
