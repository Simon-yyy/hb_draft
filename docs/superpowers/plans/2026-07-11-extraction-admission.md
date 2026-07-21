# Extraction Admission Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Ensure that only a locally extracted, audited, hash-bound indicator result can enter SQLite, while producing a durable extraction admission record.

**Architecture:** `corelib.extraction_admission` owns one decision interface: it reads the existing indicators/audit artifacts, classifies the admission, and owns the JSON evidence plus store authorization. `stage2_extract` invokes it after extraction/audit; `store.py` verifies it before its existing write; the report only renders the recorded evidence.

**Tech Stack:** Python 3.11 stdlib (`hashlib`, `json`, `pathlib`, `tempfile`), existing SQLite and script-style test runners.

---

### Task 1: Add the admission decision seam with test-first evidence

**Files:**
- Create: `scripts/test_extraction_admission.py`
- Create: `corelib/extraction_admission.py`

- [ ] **Step 1: Write the failing decision tests**

Create test fixtures in a temporary directory with literal `indicators.json` and `extract_audit.json` files. Test `evaluate_admission` at the public seam for: regex/pass => `accepted`; regex/warn => `accepted`; llm => `needs_review`; no audit => `needs_review`; audit `fail` or `error` => `needs_review`; malformed indicators => `rejected`. Assert the independent literal status and reason codes.

- [ ] **Step 2: Run the new test to verify RED**

Run: `C:\\Users\\linzh\\AppData\\Local\\Programs\\Python\\Python311\\python.exe scripts\\test_extraction_admission.py`

Expected: failure because `corelib.extraction_admission` does not exist.

- [ ] **Step 3: Implement the smallest decision module**

Implement only `evaluate_admission`, `write_admission`, `load_admission`, and SHA-256 calculation. Emit the agreed fields: schema version, doc id, extract engine, indicators/audit path plus SHA-256, decision, reasons, and storage state. Preserve all existing artifacts unchanged.

- [ ] **Step 4: Run the decision test to verify GREEN**

Run the Task 1 command. Expected: all decision cases pass without network, GPU, or output under the project `output/` tree.

### Task 2: Make direct SQLite storage require the evidence seam

**Files:**
- Modify: `skills/store_indicators/store.py`
- Create: `scripts/test_store_admission.py`

- [ ] **Step 1: Write failing store-authorization tests**

Use a temporary SQLite path and a literal indicators file. Assert: a matching accepted admission writes one row; missing admission, `needs_review`, and a changed indicators file all raise a localized refusal before opening or mutating the database; a non-admitted rerun leaves a previously accepted row unchanged.

- [ ] **Step 2: Run the store test to verify RED**

Run: `C:\\Users\\linzh\\AppData\\Local\\Programs\\Python\\Python311\\python.exe scripts\\test_store_admission.py`

Expected: direct `store()` still accepts a bare indicators file, so refusal assertions fail.

- [ ] **Step 3: Implement store authorization minimally**

Have `store()` ask `corelib.extraction_admission` to authorize the sibling evidence before calling `get_conn`. Add an optional `db_path` keyword for tests while retaining the existing CLI and default `DB_PATH`. Mark accepted evidence as stored only after the existing transaction commits. Keep old rows untouched when authorization is refused.

- [ ] **Step 4: Run the store test to verify GREEN**

Run the Task 2 command. Expected: all temporary-database cases pass.

### Task 3: Integrate the decision into stage 2 without changing its CLI surface

**Files:**
- Modify: `scripts/stage2_extract.py`
- Modify: `scripts/run_all.py`
- Extend: `scripts/test_extraction_admission.py`

- [ ] **Step 1: Write failing orchestration-seam tests**

Test a public stage-2 helper with temporary artifact paths: accepted regex plus audit requests storage; `--no-audit`, LLM, audit fail, and audit error write evidence but do not request storage; `--no-store` records `skipped_by_user`; the default engine value is regex in both parsers.

- [ ] **Step 2: Run the decision test to verify RED**

Run: `C:\\Users\\linzh\\AppData\\Local\\Programs\\Python\\Python311\\python.exe scripts\\test_extraction_admission.py`

Expected: the helper/default behavior does not yet exist and the new assertions fail.

- [ ] **Step 3: Implement the narrow stage-2 integration**

After the existing extraction and optional audit, write admission evidence. Invoke `store.py` only for an accepted decision and when `--no-store` is absent. Change only the default engine values from `llm` to `regex`; keep parameter names, explicit LLM selection, extraction algorithms, audit implementation, and compliance invocation intact.

- [ ] **Step 4: Run the decision test to verify GREEN**

Run the Task 3 command. Expected: decision and stage-2 behavior match the agreed state table.

### Task 4: Surface the result and keep documents honest

**Files:**
- Modify: `scripts/run_all.py`
- Modify: `README.md`
- Modify: `skills/extract_indicators/SKILL.md`
- Modify: `skills/store_indicators/SKILL.md`
- Modify: `CONTEXT.md`
- Extend: `scripts/test_extraction_admission.py`

- [ ] **Step 1: Write failing report compatibility tests**

Build a temporary minimal report input. Assert that an existing admission record adds the decision, storage outcome, reasons, and relative evidence path; assert that an old output without the record still produces the pre-existing report path and does not fail.

- [ ] **Step 2: Run the report test to verify RED**

Run: `C:\\Users\\linzh\\AppData\\Local\\Programs\\Python\\Python311\\python.exe scripts\\test_extraction_admission.py`

Expected: the new admission summary is absent.

- [ ] **Step 3: Implement the smallest report and documentation changes**

Render only a compact admission summary when the evidence exists. Document the local regex default, explicit LLM candidate behavior, mandatory authorization for store, and the glossary term “提取准入”; do not alter unrelated wording or the intermediate contract.

- [ ] **Step 4: Run all focused and existing local checks**

Run:

```powershell
$env:PYTHONDONTWRITEBYTECODE='1'
& 'C:\\Users\\linzh\\AppData\\Local\\Programs\\Python\\Python311\\python.exe' scripts\\test_extraction_admission.py
& 'C:\\Users\\linzh\\AppData\\Local\\Programs\\Python\\Python311\\python.exe' scripts\\test_store_admission.py
& 'C:\\Users\\linzh\\AppData\\Local\\Programs\\Python\\Python311\\python.exe' scripts\\test_contracts.py
& 'C:\\Users\\linzh\\AppData\\Local\\Programs\\Python\\Python311\\python.exe' scripts\\test_llm_client_parse.py
& 'C:\\Users\\linzh\\AppData\\Local\\Programs\\Python\\Python311\\python.exe' scripts\\run_quality_unit_tests.py
& 'C:\\Users\\linzh\\AppData\\Local\\Programs\\Python\\Python311\\python.exe' scripts\\smoke_imports.py
```

Expected: all commands exit 0; no network, model, GPU, samples, real output, or real database mutation occurs.

## Plan self-review

- Scope coverage: Tasks 1–4 cover decision, direct storage, orchestration, report, documentation, regression, rollback protection, and local-first defaults.
- No placeholders: every task identifies its files, RED command, GREEN intent, and verification command.
- Type consistency: the same `accepted`, `needs_review`, and `rejected` decision values, SHA-256 binding, and evidence filename are used across every task.
- Dependency order: Task 1 is the prefactor; Task 2 closes the direct-store seam; Task 3 uses the established seam; Task 4 renders and documents the result.
