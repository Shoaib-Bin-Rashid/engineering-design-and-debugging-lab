"""Structural integrity tests for all 12 system design specs and 15 postmortem entries."""

from __future__ import annotations

import re
from pathlib import Path

import pytest

from debuglabs.labs import LABS

REPO_ROOT = Path(__file__).resolve().parent.parent
SYSTEM_DESIGN_DIR = REPO_ROOT / "system-design"
POSTMORTEMS_PATH = REPO_ROOT / "debugging" / "POSTMORTEMS.md"

EXPECTED_SPECS = [
    "01-idempotent-payment-ledger.md",
    "02-distributed-rate-limiter.md",
    "03-offline-first-mobile-sync-engine.md",
    "04-sandboxed-code-evaluation-runner.md",
    "05-line-rate-dns-anomaly-triage.md",
    "06-reliable-webhook-delivery-system.md",
    "07-multi-tenant-rbac-authorization-service.md",
    "08-high-throughput-security-audit-log.md",
    "09-zero-downtime-schema-migration-orchestrator.md",
    "10-automated-regression-ci-pipeline.md",
    "11-vulnerability-finding-deduplication-pipeline.md",
    "12-ml-experiment-reproducibility-registry.md",
]

REQUIRED_SECTIONS = [
    "## 1. Problem Statement & Non-Functional Requirements",
    "## 2. System Architecture",
    "## 3. Data Model & API Contract",
    "## 4. Core Engineering Trade-Offs",
    "## 5. Failure Modes & Mitigations",
    "## 6. Security & Observability Invariants",
]

MERMAID_BLOCK_RE = re.compile(r"```mermaid\s*\n(.*?)\n```", re.DOTALL)
SLO_NUMBER_RE = re.compile(
    r"(?:\b(?:p50|p95|p99|QPS|TPS|EPS|RPS|RPO|RTO)\b|\b99\.\d+%|\b\d+(?:,\d+)*\s*(?:ms|s|min|MB|GB|TB|Gbps|/sec|/minute)\b)"
)
FAILURE_TABLE_RE = re.compile(r"\|\s*Failure Mode\s*\|", re.IGNORECASE)


def test_all_12_system_design_specs_exist() -> None:
    actual = sorted(p.name for p in SYSTEM_DESIGN_DIR.glob("*.md"))
    assert actual == EXPECTED_SPECS


@pytest.mark.parametrize("spec_filename", EXPECTED_SPECS)
def test_system_design_spec_structure(spec_filename: str) -> None:
    path = SYSTEM_DESIGN_DIR / spec_filename
    content = path.read_text(encoding="utf-8")

    # Verify all 6 required senior architecture sections exist in order.
    positions = []
    for heading in REQUIRED_SECTIONS:
        idx = content.find(heading)
        assert idx != -1, f"{spec_filename} missing required section: {heading}"
        positions.append(idx)
    assert positions == sorted(positions), f"{spec_filename} sections are out of order"

    # Verify valid fenced Mermaid architecture diagram exists and starts with a supported directive.
    mermaid_matches = MERMAID_BLOCK_RE.findall(content)
    assert len(mermaid_matches) >= 1, f"{spec_filename} missing fenced Mermaid diagram"
    first_line = mermaid_matches[0].strip().splitlines()[0].strip()
    assert first_line.startswith(("flowchart ", "graph ", "sequenceDiagram")), (
        f"{spec_filename} has unexpected Mermaid header: {first_line!r}"
    )

    # Verify concrete numeric SLO/scale metrics and failure-mode mitigation table exist.
    assert len(SLO_NUMBER_RE.findall(content)) >= 3, (
        f"{spec_filename} lacks concrete SLO/throughput metrics"
    )
    assert FAILURE_TABLE_RE.search(content) is not None, (
        f"{spec_filename} missing Failure Mode Markdown table"
    )


def test_postmortems_cover_all_15_labs() -> None:
    content = POSTMORTEMS_PATH.read_text(encoding="utf-8")
    for lab in LABS:
        assert f"`{lab.name}`" in content, f"POSTMORTEMS.md missing section for {lab.name}"
    for required_field in (
        "- **Symptom:**",
        "- **Root Cause:**",
        "- **Diagnostic Signal:**",
        "- **Fix:**",
        "- **Regression Invariant:**",
    ):
        assert content.count(required_field) == 15, (
            f"Expected 15 occurrences of {required_field!r} in POSTMORTEMS.md"
        )


def test_zero_non_latin_bengali_characters_in_repo() -> None:
    """Enforce ASCII/Latin-only script policy across all tracked text files."""
    bengali_re = re.compile(r"[\u0980-\u09ff]")
    for path in REPO_ROOT.rglob("*"):
        if not path.is_file():
            continue
        if any(part in {".git", ".pytest_cache", "__pycache__"} for part in path.parts):
            continue
        if path.suffix in {".md", ".py", ".toml", ".yml", ".yaml", ".txt"} or path.name == "LICENSE":
            text = path.read_text(encoding="utf-8")
            assert bengali_re.search(text) is None, f"Disallowed Unicode range found in {path}"
