"""Static checks that the layering rules in docs/architecture.md hold: the
agent can neither post to the ledger nor see the answer key.
See docs/conventions.md rules 4 and 5.
"""

from __future__ import annotations

import ast
from pathlib import Path

AGENT_DIR = Path(__file__).resolve().parents[1] / "src" / "recon" / "agent"
MATCHING_DIR = Path(__file__).resolve().parents[1] / "src" / "recon" / "matching"

FORBIDDEN_FOR_AGENT = {"sqlite3", "recon.entries.posting", "recon.generate.answer_key"}
FORBIDDEN_FOR_MATCHING = {"recon.generate.answer_key"}


def _py_files(directory: Path) -> list[Path]:
    return sorted(directory.glob("*.py"))


def _imported_modules(path: Path) -> set[str]:
    tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
    modules: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            modules.update(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module:
            modules.add(node.module)
    return modules


def _violations(directory: Path, forbidden: set[str]) -> list[str]:
    violations = []
    for path in _py_files(directory):
        for module in _imported_modules(path):
            if module in forbidden or any(module.startswith(f"{prefix}.") for prefix in forbidden):
                violations.append(f"{path.relative_to(directory.parents[2])}: imports {module}")
    return violations


def test_agent_dir_is_not_empty():
    assert _py_files(AGENT_DIR)


def test_agent_modules_do_not_import_forbidden_modules():
    violations = _violations(AGENT_DIR, FORBIDDEN_FOR_AGENT)
    assert not violations, violations


def test_agent_modules_do_not_reference_answer_key_path():
    violations = []
    for path in _py_files(AGENT_DIR):
        text = path.read_text(encoding="utf-8")
        if "data/keys" in text or "data\\keys" in text:
            violations.append(path.name)
    assert not violations, violations


def test_matching_modules_do_not_import_answer_key():
    violations = _violations(MATCHING_DIR, FORBIDDEN_FOR_MATCHING)
    assert not violations, violations
