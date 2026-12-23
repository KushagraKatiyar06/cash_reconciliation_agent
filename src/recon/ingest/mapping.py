"""SAP-field <-> core-id conventions shared by `exporters.py` and
`reconcile.py`. Keeping the mapping in one place means both directions
(write a doc number, read it back) can't drift -- see docs/decisions.md,
add-on 1.

`BELNR` is a real SAP document number: in a real system SAP assigns it at
posting time, so it already *is* the stable identity of the document -- no
tiebreak is needed to invert it, unlike the bank side (see `BANK_SEQ` below).
"""

from __future__ import annotations

BUKRS = "1000"  # fixed company code: this build is single-entity (spec scope)


def gl_id_to_belnr(gl_id: str) -> str:
    """ "G0001" -> "0000000001". Round-trips through `belnr_to_gl_id` for any
    id of the normal `G####` shape (including the opening entry, G0000).
    """
    return gl_id[1:].zfill(10)


def belnr_to_gl_id(belnr: str) -> str:
    """Inverse of `gl_id_to_belnr`. Also accepts the larger synthetic BELNRs
    `recon.ingest.messy` hands out for its extra reversed-document pair,
    which are deliberately outside the normal 4-digit id space so they can
    never collide with a real generated id.
    """
    n = int(belnr)
    return f"G{n:04d}"
