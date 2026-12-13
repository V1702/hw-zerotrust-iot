"""Owner rule 2026-12-06: every billed workflow follows docs/CI.md "Reuse of green results".

A workflow that runs on push/PR must look up a proof first and record one last, so identical inputs never
cost minutes twice; its inputs must be listed in scripts/ci/check_inputs.json. A new workflow without both
fails here. Exempt a workflow only by listing it in EXEMPT with the reason, reviewed by the owner.
"""
import json
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
WORKFLOWS = sorted((ROOT / ".github/workflows").glob("*.yml"))
MANIFEST = json.loads((ROOT / "scripts/ci/check_inputs.json").read_text())
EXEMPT = {}  # {"file.yml": "why"}  nothing is exempt today ("lint-stamps" is a step inside ci.yml, ~1 min)


def test_every_workflow_looks_up_and_records_a_proof():
    bad = []
    for wf in WORKFLOWS:
        if wf.name in EXEMPT:
            continue
        t = wf.read_text(encoding="utf-8")
        checks = set(re.findall(r"uses: \./\.github/actions/proof\n\s+with:\n\s+check: (\w+)", t))
        modes = len(re.findall(r"mode: record", t))
        if not checks or modes < 1 or not checks <= set(MANIFEST):
            bad.append(wf.name)
    assert not bad, f"{bad}: follow docs/CI.md 'Reuse of green results' (proof lookup first, Record proof last, manifest entry)"


def test_record_proof_cannot_redden_a_check():
    for wf in WORKFLOWS:
        t = wf.read_text(encoding="utf-8")
        for m in re.finditer(r"- name: Record proof[^\n]*\n((?:        [^\n]*\n)+)", t):
            assert "continue-on-error: true" in m.group(1), wf.name


def test_every_record_step_passes_the_lookup_key():
    # without `key:` the artifact has no proof name and continue-on-error hides it: reuse silently never happens
    for wf in WORKFLOWS:
        t = wf.read_text(encoding="utf-8")
        keyed = re.findall(r"mode: record\n(?:\s+label: [^\n]*\n)?\s+key: \S", t)
        assert len(keyed) == t.count("mode: record"), wf.name


def test_workflows_say_where_the_rule_lives():
    for wf in WORKFLOWS:
        assert "docs/CI.md" in wf.read_text(encoding="utf-8")[:600], f"{wf.name}: header must point to docs/CI.md"
