"""Per-source claim parsers (SPEC §4). Each ``parse(raw, ...) -> [Claim]`` runs
against archived raw, never a live page (re-parseability). bbc is the first;
guardian/espn/wikipedia/etc. follow the same shape over ``wdp.claim``."""
