"""Local review UI (SPEC §7): FastAPI + HTMX, single process, localhost.

``wdp review`` starts it. M4 part 1/3 (this slice) is the app skeleton + queue
view; the draft editor + decisions writing and alias-fix + PDF viewer land in the
following slices.
"""

from wdp.review.app import create_app
from wdp.review.data import ReviewClaim, ReviewCluster, ReviewMatch, load_review_match
from wdp.review.decisions import (
    Decision,
    read_decisions,
    save_decision,
    write_decisions,
)

__all__ = [
    "create_app",
    "ReviewClaim",
    "ReviewCluster",
    "ReviewMatch",
    "load_review_match",
    "Decision",
    "read_decisions",
    "save_decision",
    "write_decisions",
]
