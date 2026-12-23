"""Static checks that the layering rules in docs/architecture.md hold: the
agent can neither post to the ledger nor see the answer key.
See docs/conventions.md rules 4 and 5.
"""

from __future__ import annotations

import ast
from pathlib import Path

AGENT_DIR = Path(__file__).resolve().parents[1] / "src" / "recon" / "agent"
MATCHING_DIR = Path(__file__).resolve().parents[1] / "src" / "recon" / "matching"
MCP_SERVER_PATH = Path(__file__).resolve().parents[1] / "src" / "recon" / "mcp_server.py"

FORBIDDEN_FOR_AGENT = {"sqlite3", "recon.entries.posting", "recon.generate.answer_key"}
FORBIDDEN_FOR_MATCHING = {"recon.generate.answer_key"}
FORBIDDEN_FOR_MCP_SERVER = {"recon.entries.posting"}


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


def _violations_in_files(paths: list[Path], forbidden: set[str], *, root: Path) -> list[str]:
    violations = []
    for path in paths:
        for module in _imported_modules(path):
            if module in forbidden or any(module.startswith(f"{prefix}.") for prefix in forbidden):
                violations.append(f"{path.relative_to(root)}: imports {module}")
    return violations


def _violations(directory: Path, forbidden: set[str]) -> list[str]:
    return _violations_in_files(_py_files(directory), forbidden, root=directory.parents[2])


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


def test_mcp_server_does_not_import_posting():
    violations = _violations_in_files(
        [MCP_SERVER_PATH], FORBIDDEN_FOR_MCP_SERVER, root=MCP_SERVER_PATH.parents[2]
    )
    assert not violations, violations


def test_mcp_server_registers_exactly_the_six_tools():
    from recon.agent.tool_schemas import ALL_TOOLS
    from recon.mcp_server import TOOL_NAMES

    assert sorted(TOOL_NAMES) == sorted(t["name"] for t in ALL_TOOLS)
