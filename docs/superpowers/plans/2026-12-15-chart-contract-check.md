# Chart label and readiness check Implementation Plan

> **For agentic workers:** use the task-workflow and TDD skills. Steps use checkbox (`- [x]`) syntax.

**Goal:** Add a rendered-object check for requirements 9 (standard labels) and 13 (meaningful
readiness probe) of the chart contract, wire it into the gate, and bring the tree clean.

**Architecture:** A Python checker renders each chart through `hack/route_inventory.py`, splits the
manifest into source-tagged documents, and checks only `<chart-name>/templates/` documents. A small
bash wrapper exposes `--only` and `--self-test`. Unit tests exercise validation on synthetic
documents; a full run over the real tree finds the local templates and README exceptions to fix.

**Tech Stack:** Python 3, PyYAML, unittest, bash.

**Spec:** `docs/superpowers/specs/2026-12-15-chart-contract-check-design.md`

## Tasks

### Task 1: Checker and tests

**Files:**
- Create: `hack/check_chart_contract.py`
- Create: `hack/check-chart-contract.sh`
- Test: `hack/tests/test_check_chart_contract.py`

- [x] Write failing tests for `parse_documents`, `owned_documents`, `validate_labels`,
  `validate_readiness`, `has_readiness_exemption`, and `validate_chart`.
- [x] Run `python3 -m unittest discover -s hack/tests -p 'test_check_chart_contract.py' -v`; expect
  import failure.
- [x] Implement the checker and bash wrapper.
- [x] Rerun the unit tests; expect all pass.

### Task 2: Bring the tree clean

- [x] Run `hack/check-chart-contract.sh`; record findings.
- [x] Add the missing standard labels to local chart templates.
- [x] Add the README exception marker (and minimal README where missing) for each documented
  readiness exception.
- [x] Rerun the check; expect `result: OK`.

### Task 3: Wire and document, verify

- [x] Add `chart-contract` to `hack/check-all.sh`.
- [x] Update `AGENTS.md` §6 and `docs/charts/README.md` (requirements 9, 13, commands).
- [x] Run `hack/check-all.sh` and confirm zero failures.
