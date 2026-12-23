"""Central configuration: paths, model defaults, run limits.

Everything here can be overridden by environment variables so that CI and local
runs behave the same way without editing code. Nothing in this module reads
random state or wall-clock time -- it is pure constants and env lookups.
"""

from __future__ import annotations

import os
from pathlib import Path

from dotenv import load_dotenv

# Repo root is three levels up from this file: src/recon/config.py -> repo root.
REPO_ROOT = Path(__file__).resolve().parents[2]

# Picks up a .env file at the repo root if one exists (gitignored; never
# committed). Lets API keys live outside the shell environment without any
# extra wiring. override=True: a stale/placeholder value already sitting in
# the shell's environment (e.g. leftover from an unrelated earlier session)
# should not silently win over the project's own .env.
load_dotenv(REPO_ROOT / ".env", override=True)

DATA_DIR = Path(os.environ.get("RECON_DATA_DIR", REPO_ROOT / "data"))
RUNS_DIR = DATA_DIR / "runs"
KEYS_DIR = DATA_DIR / "keys"
EVALS_DIR = Path(os.environ.get("RECON_EVALS_DIR", REPO_ROOT / "runs" / "evals"))
# Top-level, not under DATA_DIR: add-on 3's evidence folders are the thing a
# scheduled CI run uploads as an artifact, not local scratch data -- see
# docs/addons/03-month-end-close.md and .gitignore.
EVIDENCE_DIR = Path(os.environ.get("RECON_EVIDENCE_DIR", REPO_ROOT / "evidence"))

DEFAULT_MONTH = os.environ.get("RECON_MONTH", "2026-11")

# Model id used by the live agent client. Override for cheaper/faster
# experimentation; always recorded on audit rows and eval output. The default
# happens to be a valid id on both providers below.
MODEL = os.environ.get("RECON_MODEL", "claude-sonnet-5")

# UF NaviGator AI Toolkit: an OpenAI-compatible gateway that also serves
# Claude models to accounts with that tier (docs.navigator.ai.ufl.edu). Used
# by --provider navigator in `recon run`, as an alternative to a direct
# Anthropic API key. A personal key's default tier only has access to UF's
# locally-hosted open-weight models -- gpt-oss-120b supports tool calling
# and needs no extra approval, so it's the default for this provider. The
# project spec allows "any tool-calling model"; Claude is not required.
NAVIGATOR_BASE_URL = os.environ.get("NAVIGATOR_BASE_URL", "https://api.navigator.ai.ufl.edu/v1")
NAVIGATOR_API_KEY_ENV = "NAVIGATOR_TOOLKIT_API_KEY"
NAVIGATOR_DEFAULT_MODEL = os.environ.get("NAVIGATOR_MODEL", "gpt-oss-120b")

# The single source of truth for prompt text/version is recon.agent.prompts
# .build_system_prompt, not this module -- it lives next to the prompt text
# it versions, so the two can never drift apart.

# Hard ceiling on agent loop turns, so a confused model can't run forever.
MAX_TURNS = int(os.environ.get("RECON_MAX_TURNS", "80"))

# Max rows returned by search_bank / search_ledger, to keep tool results small.
SEARCH_RESULT_LIMIT = 25


def db_path(seed: int) -> Path:
    """Path to the SQLite database for a given seed's run."""
    return RUNS_DIR / str(seed) / "recon.db"


def report_path(seed: int) -> Path:
    return RUNS_DIR / str(seed) / "report.md"


def key_path(seed: int) -> Path:
    return KEYS_DIR / f"seed_{seed}.json"


def export_dir(seed: int) -> Path:
    """Where `recon export` writes a seed's SAP/bank-style files, and where
    `recon run --source files` reads them back from -- add-on 1
    (docs/addons/01-ingestion.md).
    """
    return DATA_DIR / "exports" / str(seed)


def evidence_dir(period: str, run_id: str) -> Path:
    """`evidence/<period>/<run_id>/` -- add-on 3 (docs/addons/03-month-end-close.md)."""
    return EVIDENCE_DIR / period / run_id


def ensure_dirs(seed: int) -> None:
    """Create the directories a run needs. Safe to call repeatedly."""
    (RUNS_DIR / str(seed)).mkdir(parents=True, exist_ok=True)
    KEYS_DIR.mkdir(parents=True, exist_ok=True)
