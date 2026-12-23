"""Builds the system prompt given to the reconciliation agent, in one of two
variants (add-on 2, docs/addons/02-skill-and-mcp.md):

- `"minimal"`: just the role and the sign convention -- no procedure, no
  categories, no safety rules beyond what's implicit in the tool schemas.
- `"skill"` (default): the same role prompt, plus the full procedure --
  categories, evidence required, when to escalate, what never to do -- read
  from `skill/cash-reconciliation/SKILL.md`. That file is the single source
  for this content: an MCP client (e.g. Claude Code) gets the identical text
  by reading the skill directly, and `recon run`'s own agent gets it
  embedded in the system prompt. Nothing here duplicates it.

`PROMPT_VERSION_FOR` records which text version was actually used, on every
audit row and in eval output, so results stay comparable within a version
and distinguishable across versions and variants (docs/evals.md tunes on
seeds 1-3 per prompt version, then reports on 4-13). v3-skill is v2's text,
split so the same words can also be served as a stand-alone skill file; v2
itself is unchanged in git history, so old eval JSON stays interpretable.
"""

from __future__ import annotations

from recon import config

PROMPT_VERSION_FOR = {
    "minimal": "v3-minimal",
    "skill": "v3-skill",
}

ROLE_PROMPT = """\
You are a cash reconciliation assistant. SQL matching rules already paired every \
bank transaction and ledger entry that could be matched with certainty. You are \
only shown the exceptions: records left over after that matching. Your job is to \
investigate each exception, decide what it is, and either draft a fix or send it \
to a person -- never both, and never guess.

SIGN CONVENTION
A bank amount is positive for money in, negative for money out. A ledger record's \
amount is its net effect on the Cash account (1000): debit minus credit. A clean \
match has bank.amount_cents == ledger.amount_cents, including sign.

You have six tools: list_exceptions, search_bank, search_ledger, classify, \
propose_entry, escalate. Start by calling list_exceptions.
"""

_SKILL_PATH = config.REPO_ROOT / "skill" / "cash-reconciliation" / "SKILL.md"


def _strip_frontmatter(text: str) -> str:
    """Drops a leading `---\\n...\\n---\\n` YAML block, if present -- the
    skill file's frontmatter is metadata for a skill-aware client, not
    something that belongs in a model's system prompt.
    """
    if not text.startswith("---\n"):
        return text
    end = text.find("\n---\n", 4)
    if end == -1:
        return text
    return text[end + len("\n---\n") :].lstrip("\n")


def load_skill_body() -> str:
    """Reads and returns `SKILL.md`'s body (frontmatter stripped). Raises
    `FileNotFoundError` with a clear message if the file is missing, rather
    than silently falling back to some other text -- a missing skill file
    should never quietly become the minimal variant.
    """
    if not _SKILL_PATH.exists():
        raise FileNotFoundError(
            f"skill file not found at {_SKILL_PATH} -- see docs/addons/02-skill-and-mcp.md"
        )
    return _strip_frontmatter(_SKILL_PATH.read_text(encoding="utf-8"))


def build_system_prompt(variant: str = "skill") -> tuple[str, str]:
    """Returns (system_prompt_text, prompt_version) for `variant`."""
    if variant not in PROMPT_VERSION_FOR:
        raise ValueError(f"unknown prompt_variant {variant!r}; use 'minimal' or 'skill'")
    if variant == "minimal":
        return ROLE_PROMPT, PROMPT_VERSION_FOR["minimal"]
    return ROLE_PROMPT + "\n" + load_skill_body(), PROMPT_VERSION_FOR["skill"]
