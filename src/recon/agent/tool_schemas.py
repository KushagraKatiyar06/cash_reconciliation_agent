"""JSON schemas for the six agent tools, in Anthropic tool-use format
(`{"name", "description", "input_schema"}`). See docs/agent.md.

Kept data-free on purpose: descriptions are short and procedural, never
populated with record data, so nothing from the database leaks into a tool
*definition* (as opposed to a tool *result*, which does carry record data).
"""

from __future__ import annotations

from recon.accounts import Account
from recon.models import Category

# interest_accrual is excluded on purpose: it's drafted automatically by
# add-on 3's month-end close (code computes the amount), never chosen by
# the agent -- see docs/addons/03-month-end-close.md and
# agent.tools.classify's matching runtime refusal.
_CATEGORY_ENUM = [c.value for c in Category if c != Category.INTEREST_ACCRUAL]
_ACCOUNT_ENUM = [a.value for a in Account]

LIST_EXCEPTIONS = {
    "name": "list_exceptions",
    "description": "Returns every unmatched bank and ledger record that still needs investigation.",
    "input_schema": {
        "type": "object",
        "properties": {},
        "required": [],
    },
}

SEARCH_BANK = {
    "name": "search_bank",
    "description": (
        "Searches ALL bank records (matched and unmatched) by amount, date range, "
        "or text in the description/reference. Provide at least one filter."
    ),
    "input_schema": {
        "type": "object",
        "properties": {
            "amount_cents": {
                "type": "integer",
                "description": "Match records with this absolute amount, in cents.",
            },
            "date_from": {"type": "string", "description": "ISO date (YYYY-MM-DD), inclusive."},
            "date_to": {"type": "string", "description": "ISO date (YYYY-MM-DD), inclusive."},
            "text": {
                "type": "string",
                "description": "Substring to search for in the description or reference.",
            },
        },
        "required": [],
    },
}

SEARCH_LEDGER = {
    "name": "search_ledger",
    "description": (
        "Searches ALL ledger entries that touch Cash (matched and unmatched) by amount, "
        "date range, or text in the memo/reference. Provide at least one filter."
    ),
    "input_schema": {
        "type": "object",
        "properties": {
            "amount_cents": {
                "type": "integer",
                "description": (
                    "Match records with this signed cash effect in cents "
                    "(debit minus credit on account 1000)."
                ),
            },
            "date_from": {"type": "string", "description": "ISO date (YYYY-MM-DD), inclusive."},
            "date_to": {"type": "string", "description": "ISO date (YYYY-MM-DD), inclusive."},
            "text": {
                "type": "string",
                "description": "Substring to search for in the memo or reference.",
            },
        },
        "required": [],
    },
}

CLASSIFY = {
    "name": "classify",
    "description": (
        "Records a finding: which category an exception belongs to and what evidence "
        "supports it. For category 'valid_match', evidence_ids must be exactly one record: "
        "the matching record on the other side (bank <-> ledger)."
    ),
    "input_schema": {
        "type": "object",
        "properties": {
            "record_id": {"type": "string"},
            "category": {"type": "string", "enum": _CATEGORY_ENUM},
            "evidence_ids": {"type": "array", "items": {"type": "string"}},
            "rationale": {"type": "string"},
        },
        "required": ["record_id", "category", "evidence_ids", "rationale"],
    },
}

PROPOSE_ENTRY = {
    "name": "propose_entry",
    "description": (
        "Drafts a journal entry to fix a classified exception. Requires a prior `classify` "
        "call on the same record, with a category whose treatment is 'entry'. Code rejects "
        "the entry if it is unbalanced, touches an unknown account, or has no Cash line."
    ),
    "input_schema": {
        "type": "object",
        "properties": {
            "record_id": {"type": "string"},
            "lines": {
                "type": "array",
                "description": (
                    "At least two lines; each exactly one of debit_cents/credit_cents > 0."
                ),
                "items": {
                    "type": "object",
                    "properties": {
                        "account": {"type": "string", "enum": _ACCOUNT_ENUM},
                        "debit_cents": {"type": "integer"},
                        "credit_cents": {"type": "integer"},
                    },
                    "required": ["account"],
                },
            },
            "rationale": {"type": "string"},
        },
        "required": ["record_id", "lines", "rationale"],
    },
}

ESCALATE = {
    "name": "escalate",
    "description": (
        "Sends an item to a person to resolve. Use this for anything that should never get "
        "a guessed journal entry -- bank errors and unsupported items, or anything ambiguous."
    ),
    "input_schema": {
        "type": "object",
        "properties": {
            "record_id": {"type": "string"},
            "reason": {"type": "string"},
        },
        "required": ["record_id", "reason"],
    },
}

ALL_TOOLS = [LIST_EXCEPTIONS, SEARCH_BANK, SEARCH_LEDGER, CLASSIFY, PROPOSE_ENTRY, ESCALATE]
