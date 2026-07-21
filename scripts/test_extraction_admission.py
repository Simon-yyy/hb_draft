# -*- coding: utf-8 -*-
"""Local, fixture-only tests for the extraction admission public seam."""
import json
import tempfile
from contextlib import redirect_stdout
from io import StringIO
from pathlib import Path

from corelib.extraction_admission import (
    evaluate_admission,
    load_admission,
    sha256_file,
    write_admission,
)
from scripts import run_all, stage2_extract


_passed = 0
_failed = 0


def assert_equal(actual, expected, name):
    global _passed, _failed
    if actual == expected:
        _passed += 1
        print(f"  [PASS] {name}")
    else:
        _failed += 1
        print(f"  [FAIL] {name}: expected {expected!r}, got {actual!r}")


def write_json(path, value):
    path.write_text(json.dumps(value, ensure_ascii=False), encoding="utf-8")


def indicators(doc_id="DOC-001"):
    result = {
        "doc_id": doc_id,
        "count": 1,
        "indicators": [{"indicator_name": "水分", "value": "10", "unit": "%"}],
    }
    result["indicators"][0]["op"] = "<="
    return result


def audit(doc_id="DOC-001", status="pass", *, error=None):
    result = {"items": [{"check": "完整性", "status": status}]}
    if error is not None:
        result["error"] = error
    return {"doc_id": doc_id, "result": result}


def evaluate(tmp_path, *, engine="regex", audit_requested=True, audit_value=None,
             indicator_value=None, expected_doc_id="DOC-001", audit_exists=True):
    indicator_path = tmp_path / "indicators.json"
    write_json(indicator_path, indicators() if indicator_value is None else indicator_value)
    audit_path = tmp_path / "extract_audit.json"
    if audit_exists:
        write_json(audit_path, audit() if audit_value is None else audit_value)
    elif audit_path.exists():
        audit_path.unlink()
    return evaluate_admission(
        indicator_path,
        audit_path,
        doc_id=expected_doc_id,
        extract_engine=engine,
        audit_requested=audit_requested,
    )


def assert_decision(result, status, reason, name):
    assert_equal(result["decision"]["status"], status, f"{name}.status")
    assert_equal(result["decision"]["reasons"], [reason], f"{name}.reason")


def test_decision_matrix():
    with tempfile.TemporaryDirectory() as directory:
        tmp_path = Path(directory)
        assert_decision(evaluate(tmp_path), "accepted", "regex_audit_pass", "regex_pass")
        assert_decision(
            evaluate(tmp_path, audit_value=audit(status="warn")),
            "accepted", "regex_audit_warn", "regex_warn",
        )
        assert_decision(
            evaluate(tmp_path, engine="llm"),
            "needs_review", "extract_engine_llm_requires_review", "llm",
        )
        assert_decision(
            evaluate(tmp_path, audit_requested=False, audit_exists=False),
            "needs_review", "audit_not_requested", "no_audit",
        )
        assert_decision(
            evaluate(tmp_path, audit_exists=False),
            "needs_review", "audit_missing", "audit_missing",
        )
        assert_decision(
            evaluate(tmp_path, audit_value=audit(status="fail")),
            "needs_review", "audit_fail", "audit_fail",
        )
        assert_decision(
            evaluate(tmp_path, audit_value=audit(error="audit runtime error")),
            "needs_review", "audit_error", "audit_error",
        )
        assert_decision(
            evaluate(tmp_path, indicator_value={"doc_id": "DOC-001"}),
            "rejected", "indicators_malformed", "malformed_indicators",
        )
        assert_decision(
            evaluate(tmp_path, indicator_value=indicators("OTHER-001")),
            "rejected", "doc_id_mismatch", "indicator_doc_id_mismatch",
        )
        assert_decision(
            evaluate(tmp_path, audit_value=audit("OTHER-001")),
            "rejected", "doc_id_mismatch", "audit_doc_id_mismatch",
        )


def test_unreadable_indicators_are_rejected():
    with tempfile.TemporaryDirectory() as directory:
        tmp_path = Path(directory)
        indicator_path = tmp_path / "indicators.json"
        indicator_path.write_text("{not json", encoding="utf-8")
        audit_path = tmp_path / "extract_audit.json"
        write_json(audit_path, audit())
        result = evaluate_admission(
            indicator_path, audit_path, doc_id="DOC-001", extract_engine="regex", audit_requested=True
        )
        assert_decision(result, "rejected", "indicators_unreadable", "unreadable_indicators")


def test_empty_or_malformed_audit_items_require_review():
    with tempfile.TemporaryDirectory() as directory:
        tmp_path = Path(directory)
        assert_decision(
            evaluate(tmp_path, audit_value={"doc_id": "DOC-001", "result": {"items": []}}),
            "needs_review", "audit_error", "empty_audit_items",
        )
        assert_decision(
            evaluate(tmp_path, audit_value={"doc_id": "DOC-001", "result": {"items": [None]}}),
            "needs_review", "audit_error", "malformed_audit_items",
        )


def test_null_indicator_item_is_rejected_before_storage():
    with tempfile.TemporaryDirectory() as directory:
        result = evaluate(Path(directory), indicator_value={
            "doc_id": "DOC-001", "count": 1, "indicators": [None],
        })
        assert_decision(result, "rejected", "indicators_malformed", "null_indicator_item")


def test_indicator_without_a_name_is_rejected_before_storage():
    with tempfile.TemporaryDirectory() as directory:
        result = evaluate(Path(directory), indicator_value={
            "doc_id": "DOC-001", "count": 1, "indicators": [{}],
        })
        assert_decision(result, "rejected", "indicators_malformed", "unnamed_indicator_item")


def test_na_audit_status_is_accepted_and_preserved():
    with tempfile.TemporaryDirectory() as directory:
        result = evaluate(Path(directory), audit_value=audit(status="na"))
        assert_decision(result, "accepted", "regex_audit_na", "na_audit_status")
        assert_equal(result["audit"]["status"], "na", "na_audit_status.observed_status")


def test_admission_serialization_binds_hashes_and_storage_state():
    with tempfile.TemporaryDirectory() as directory:
        tmp_path = Path(directory)
        result = evaluate(tmp_path)
        admission_path = tmp_path / "extraction_admission.json"
        write_admission(result, admission_path)
        loaded = load_admission(admission_path)
        assert_equal(loaded["schema_version"], "1.0", "serialization.schema_version")
        assert_equal(loaded["doc_id"], "DOC-001", "serialization.doc_id")
        assert_equal(loaded["extract_engine"], "regex", "serialization.extract_engine")
        assert_equal(loaded["indicators"]["path"], "indicators.json", "serialization.indicators_path")
        assert_equal(loaded["indicators"]["sha256"], sha256_file(tmp_path / "indicators.json"), "serialization.indicators_hash")
        assert_equal(loaded["indicators"]["count"], 1, "serialization.indicators_count")
        assert_equal(loaded["audit"]["requested"], True, "serialization.audit_requested")
        assert_equal(loaded["audit"]["path"], "extract_audit.json", "serialization.audit_path")
        assert_equal(loaded["audit"]["sha256"], sha256_file(tmp_path / "extract_audit.json"), "serialization.audit_hash")
        assert_equal(loaded["audit"]["status"], "pass", "serialization.audit_status")
        assert_equal(loaded["storage"]["state"], "pending", "serialization.storage_state")


def orchestrate(tmp_path, *, engine="regex", audit_requested=True, audit_value=None,
                audit_exists=True, no_store=False):
    indicator_path = tmp_path / "indicators.json"
    write_json(indicator_path, indicators())
    audit_path = tmp_path / "extract_audit.json"
    if audit_exists:
        write_json(audit_path, audit() if audit_value is None else audit_value)
    requested_storage = []

    def request_storage(path):
        requested_storage.append(Path(path))

    admission = stage2_extract.orchestrate_admission(
        indicator_path,
        audit_path,
        doc_id="DOC-001",
        extract_engine=engine,
        audit_requested=audit_requested,
        no_store=no_store,
        request_storage=request_storage,
    )
    evidence_path = tmp_path / "extraction_admission.json"
    return admission, load_admission(evidence_path), requested_storage


def test_stage2_defaults_to_regex_and_keeps_explicit_llm_option():
    default_args = stage2_extract.build_parser().parse_args(["output/DOC-001"])
    explicit_llm = stage2_extract.build_parser().parse_args(["output/DOC-001", "--engine", "llm"])
    assert_equal(default_args.engine, "regex", "stage2_default_engine")
    assert_equal(explicit_llm.engine, "llm", "stage2_explicit_llm")


def test_run_all_defaults_to_regex_and_keeps_explicit_llm_option():
    default_args = run_all.build_parser().parse_args(["fixture.pdf"])
    explicit_llm = run_all.build_parser().parse_args(["fixture.pdf", "--extract-engine", "llm"])
    assert_equal(default_args.extract_engine, "regex", "run_all_default_extract_engine")
    assert_equal(explicit_llm.extract_engine, "llm", "run_all_explicit_llm")


def test_accepted_stage2_admission_writes_evidence_and_requests_storage():
    with tempfile.TemporaryDirectory() as directory:
        admission, persisted, requested_storage = orchestrate(Path(directory))
        assert_decision(admission, "accepted", "regex_audit_pass", "orchestration_accepted")
        assert_equal(persisted["decision"]["status"], "accepted", "orchestration_accepted.persisted_decision")
        assert_equal(persisted["storage"]["state"], "pending", "orchestration_accepted.persisted_storage")
        assert_equal(requested_storage, [Path(directory) / "indicators.json"], "orchestration_accepted.storage_requested")


def test_no_store_marks_accepted_admission_as_skipped_without_requesting_storage():
    with tempfile.TemporaryDirectory() as directory:
        admission, persisted, requested_storage = orchestrate(Path(directory), no_store=True)
        assert_equal(admission["storage"]["state"], "skipped_by_user", "no_store.storage_state")
        assert_equal(persisted["storage"]["state"], "skipped_by_user", "no_store.persisted_storage_state")
        assert_equal(requested_storage, [], "no_store.storage_not_requested")


def test_nonaccepted_stage2_admissions_write_evidence_without_requesting_storage():
    cases = [
        ("llm", True, audit(), True, "extract_engine_llm_requires_review"),
        ("regex", False, None, False, "audit_not_requested"),
        ("regex", True, None, False, "audit_missing"),
        ("regex", True, audit(status="fail"), True, "audit_fail"),
        ("regex", True, audit(error="audit runtime error"), True, "audit_error"),
    ]
    for index, (engine, audit_requested, audit_value, audit_exists, reason) in enumerate(cases):
        with tempfile.TemporaryDirectory() as directory:
            admission, persisted, requested_storage = orchestrate(
                Path(directory),
                engine=engine,
                audit_requested=audit_requested,
                audit_value=audit_value,
                audit_exists=audit_exists,
            )
            assert_decision(admission, "needs_review", reason, f"orchestration_nonaccepted_{index}")
            assert_equal(persisted["decision"]["status"], "needs_review", f"orchestration_nonaccepted_{index}.persisted_decision")
            assert_equal(persisted["storage"]["state"], "not_permitted", f"orchestration_nonaccepted_{index}.persisted_storage")
            assert_equal(requested_storage, [], f"orchestration_nonaccepted_{index}.storage_not_requested")


def test_audit_execution_failure_overrides_a_stale_passing_audit_without_storage():
    with tempfile.TemporaryDirectory() as directory:
        tmp_path = Path(directory)
        indicator_path = tmp_path / "indicators.json"
        audit_path = tmp_path / "extract_audit.json"
        write_json(indicator_path, indicators())
        write_json(audit_path, audit(status="pass"))
        requested_storage = []
        admission = stage2_extract.orchestrate_admission(
            indicator_path,
            audit_path,
            doc_id="DOC-001",
            extract_engine="regex",
            audit_requested=True,
            audit_execution_failed=True,
            request_storage=lambda path: requested_storage.append(Path(path)),
        )
        persisted = load_admission(tmp_path / "extraction_admission.json")
        assert_decision(admission, "needs_review", "audit_execution_failed", "audit_execution_failure")
        assert_equal(admission["audit"]["status"], "pass", "audit_execution_failure.observed_stale_status")
        assert_equal(admission["audit"]["execution_failed"], True, "audit_execution_failure.recorded")
        assert_equal(persisted["decision"]["reasons"], ["audit_execution_failed"], "audit_execution_failure.persisted_reason")
        assert_equal(requested_storage, [], "audit_execution_failure.storage_not_requested")


def test_invalid_indicators_write_rejected_evidence_before_stage2_loads_them():
    cases = [
        ("missing", None, "indicators_unreadable"),
        ("malformed", "{not json", "indicators_unreadable"),
        ("bad_shape", {"doc_id": "DOC-001"}, "indicators_malformed"),
    ]
    for name, indicator_value, reason in cases:
        with tempfile.TemporaryDirectory() as directory:
            tmp_path = Path(directory)
            indicator_path = tmp_path / "indicators.json"
            if isinstance(indicator_value, str):
                indicator_path.write_text(indicator_value, encoding="utf-8")
            elif indicator_value is not None:
                write_json(indicator_path, indicator_value)
            loaded, admission = stage2_extract.load_indicators_for_stage2(
                indicator_path,
                doc_id="DOC-001",
                extract_engine="regex",
            )
            persisted = load_admission(tmp_path / "extraction_admission.json")
            assert_equal(loaded, None, f"invalid_indicators_{name}.not_loaded")
            assert_decision(admission, "rejected", reason, f"invalid_indicators_{name}")
            assert_equal(persisted["storage"]["state"], "not_permitted", f"invalid_indicators_{name}.storage_not_permitted")


def test_indicator_missing_a_rendered_required_field_is_rejected_before_storage():
    for field in ("indicator_name", "value", "unit", "op"):
        with tempfile.TemporaryDirectory() as directory:
            item = indicators()["indicators"][0].copy()
            item.pop(field)
            result = evaluate(Path(directory), indicator_value={
                "doc_id": "DOC-001", "count": 1, "indicators": [item],
            })
            assert_decision(result, "rejected", "indicators_malformed", f"missing_rendered_field_{field}")


def stage2_artifacts(tmp_path):
    (tmp_path / "ocr_text.md").write_text("fixture", encoding="utf-8")
    write_json(tmp_path / "intermediate.json", {"doc_id": tmp_path.name})
    write_json(tmp_path / "indicators.json", indicators(tmp_path.name))
    write_json(tmp_path / "extract_audit.json", audit(tmp_path.name))


def report_artifacts(tmp_path):
    write_json(tmp_path / "indicators.json", {
        "doc_id": "DOC-001", "count": 0, "indicators": [],
    })
    write_json(tmp_path / "compliance_report.json", {
        "doc_id": "DOC-001", "checked_at": "2026-07-11T00:00:00",
        "summary": {}, "results": [],
    })


def test_report_renders_admission_evidence_and_supports_old_output():
    with tempfile.TemporaryDirectory() as directory:
        tmp_path = Path(directory)
        report_artifacts(tmp_path)
        write_json(tmp_path / "extraction_admission.json", {
            "decision": {"status": "accepted", "reasons": ["regex_audit_pass"]},
            "storage": {"state": "stored", "count": 1},
        })
        report = Path(run_all.build_report("DOC-001", tmp_path))
        content = report.read_text(encoding="utf-8")
        assert_equal("## 指标入库准入" in content, True, "report_admission.section")
        assert_equal("`accepted`" in content, True, "report_admission.decision")
        assert_equal("`stored`（1 条）" in content, True, "report_admission.storage")
        assert_equal("`regex_audit_pass`" in content, True, "report_admission.reasons")
        assert_equal("`extraction_admission.json`" in content, True, "report_admission.evidence_path")

    with tempfile.TemporaryDirectory() as directory:
        tmp_path = Path(directory)
        report_artifacts(tmp_path)
        report = Path(run_all.build_report("DOC-001", tmp_path))
        content = report.read_text(encoding="utf-8")
        assert_equal(report.exists(), True, "report_without_admission.builds")
        assert_equal("## 指标入库准入" in content, False, "report_without_admission.no_section")
        assert_equal("已入库" in content, False, "report_without_admission.no_stored_claim")
        assert_equal("`legacy_unrecorded`" in content, True, "report_without_admission.legacy_storage_state")


def test_report_uses_recorded_storage_state_for_nonstored_admission():
    cases = [
        ("needs_review", "not_permitted"),
        ("accepted", "skipped_by_user"),
        ("accepted", "pending"),
    ]
    for decision_status, storage_state in cases:
        with tempfile.TemporaryDirectory() as directory:
            tmp_path = Path(directory)
            report_artifacts(tmp_path)
            write_json(tmp_path / "extraction_admission.json", {
                "decision": {"status": decision_status, "reasons": ["fixture"]},
                "storage": {"state": storage_state, "count": 0},
            })
            content = Path(run_all.build_report("DOC-001", tmp_path)).read_text(encoding="utf-8")
            name = f"report_{storage_state}"
            assert_equal("已入库。" in content, False, f"{name}.no_unconditional_stored_claim")
            assert_equal(
                f"已记录入库结果：`{storage_state}`（0 条）" in content,
                True,
                f"{name}.recorded_storage_state",
            )


def test_report_handles_invalid_admission_evidence():
    cases = [
        ("invalid_json", "{not json"),
        ("non_object", "[]"),
    ]
    for name, evidence in cases:
        with tempfile.TemporaryDirectory() as directory:
            tmp_path = Path(directory)
            report_artifacts(tmp_path)
            (tmp_path / "extraction_admission.json").write_text(evidence, encoding="utf-8")
            content = Path(run_all.build_report("DOC-001", tmp_path)).read_text(encoding="utf-8")
            assert_equal("## 指标入库准入" in content, True, f"report_invalid_{name}.section")
            assert_equal("`evidence_invalid`" in content, True, f"report_invalid_{name}.decision")
            assert_equal("`unknown`（? 条）" in content, True, f"report_invalid_{name}.storage")


def test_report_handles_malformed_nested_admission_evidence():
    cases = [
        ("decision_list", {"decision": [], "storage": {"state": "pending", "count": 0}}),
        ("storage_list", {"decision": {"status": "accepted", "reasons": []}, "storage": []}),
        ("reasons_string", {"decision": {"status": "accepted", "reasons": "fixture"}, "storage": {"state": "pending", "count": 0}}),
    ]
    for name, evidence in cases:
        with tempfile.TemporaryDirectory() as directory:
            tmp_path = Path(directory)
            report_artifacts(tmp_path)
            write_json(tmp_path / "extraction_admission.json", evidence)
            content = Path(run_all.build_report("DOC-001", tmp_path)).read_text(encoding="utf-8")
            assert_equal("`evidence_invalid`" in content, True, f"report_nested_{name}.decision")
            assert_equal("`unknown`（? 条）" in content, True, f"report_nested_{name}.storage")


def test_extraction_failure_rejects_stale_artifacts_before_audit_or_storage():
    with tempfile.TemporaryDirectory() as directory:
        tmp_path = Path(directory)
        stage2_artifacts(tmp_path)
        calls = []

        def run_command(command):
            calls.append(command)
            return 7

        result = stage2_extract.main([str(tmp_path)], run_command=run_command)
        persisted = load_admission(tmp_path / "extraction_admission.json")
        assert_equal(result, 7, "extraction_failure.return_code")
        assert_equal(len(calls), 1, "extraction_failure.stops_after_extract")
        assert_decision(persisted, "rejected", "extract_execution_failed", "extraction_failure")
        assert_equal(persisted["storage"]["state"], "not_permitted", "extraction_failure.storage_not_permitted")


def test_storage_failure_propagates_and_keeps_pending_evidence():
    for storage_result, expected_returncode in ((9, 9), (False, 1)):
        with tempfile.TemporaryDirectory() as directory:
            tmp_path = Path(directory)
            stage2_artifacts(tmp_path)
            return_codes = iter([0, 0, storage_result])
            calls = []

            def run_command(command):
                calls.append(command)
                return next(return_codes)

            result = stage2_extract.main(
                [str(tmp_path)],
                run_command=run_command,
                report_builder=lambda doc_id, out_dir: str(tmp_path / "unused.md"),
            )
            persisted = load_admission(tmp_path / "extraction_admission.json")
            suffix = "false" if storage_result is False else "nonzero"
            assert_equal(result, expected_returncode, f"storage_failure_{suffix}.return_code")
            assert_equal(len(calls), 3, f"storage_failure_{suffix}.stops_before_compliance")
            assert_equal(persisted["storage"]["state"], "pending", f"storage_failure_{suffix}.evidence_remains_pending")


def test_successful_storage_summary_uses_persisted_stored_evidence():
    with tempfile.TemporaryDirectory() as directory:
        tmp_path = Path(directory)
        stage2_artifacts(tmp_path)
        calls = []
        output = StringIO()

        def run_command(command):
            calls.append(command)
            if len(calls) == 3:
                evidence_path = tmp_path / "extraction_admission.json"
                persisted = load_admission(evidence_path)
                persisted["storage"] = {"state": "stored", "count": 1}
                write_admission(persisted, evidence_path)
            return 0

        with redirect_stdout(output):
            result = stage2_extract.main(
                [str(tmp_path)],
                run_command=run_command,
                report_builder=lambda doc_id, out_dir: str(tmp_path / "report.md"),
            )
        persisted = load_admission(tmp_path / "extraction_admission.json")
        assert_equal(result, 0, "storage_success.return_code")
        assert_equal(persisted["storage"]["state"], "stored", "storage_success.persisted_state")
        assert_equal("stored" in output.getvalue(), True, "storage_success.summary_uses_persisted_state")


def test_stage2_final_summary_uses_recorded_storage_state():
    with tempfile.TemporaryDirectory() as directory:
        tmp_path = Path(directory)
        stage2_artifacts(tmp_path)
        return_codes = iter([0, 0, 0])
        output = StringIO()
        with redirect_stdout(output):
            result = stage2_extract.main(
                [str(tmp_path), "--no-store"],
                run_command=lambda command: next(return_codes),
                report_builder=lambda doc_id, out_dir: str(tmp_path / "report.md"),
            )
        assert_equal(result, 0, "stage2_summary.return_code")
        assert_equal("skipped_by_user" in output.getvalue(), True, "stage2_summary.recorded_storage_state")
        assert_equal("db/indicators.db" in output.getvalue(), False, "stage2_summary.no_false_db_claim")


def test_run_all_propagates_failures_and_skips_later_stages():
    stage1_calls = []
    stage1_output = StringIO()
    with redirect_stdout(stage1_output):
        stage1_result = run_all.main(
            ["fixture.pdf", "--stage", "all"],
            run_command=lambda command: stage1_calls.append(command) or 5,
        )
    assert_equal(stage1_result, 5, "run_all.stage1_failure_return_code")
    assert_equal(len(stage1_calls), 1, "run_all.stage1_failure_skips_stage2")
    assert_equal("output" in stage1_output.getvalue(), False, "run_all.stage1_failure_no_success_message")

    return_codes = iter([0, 6])
    stage2_output = StringIO()
    with redirect_stdout(stage2_output):
        stage2_result = run_all.main(
            ["fixture.pdf", "--stage", "all"],
            run_command=lambda command: next(return_codes),
        )
    assert_equal(stage2_result, 6, "run_all.stage2_failure_return_code")
    assert_equal("output" in stage2_output.getvalue(), False, "run_all.stage2_failure_no_success_message")


def main():
    test_decision_matrix()
    test_unreadable_indicators_are_rejected()
    test_empty_or_malformed_audit_items_require_review()
    test_null_indicator_item_is_rejected_before_storage()
    test_indicator_without_a_name_is_rejected_before_storage()
    test_na_audit_status_is_accepted_and_preserved()
    test_admission_serialization_binds_hashes_and_storage_state()
    test_stage2_defaults_to_regex_and_keeps_explicit_llm_option()
    test_run_all_defaults_to_regex_and_keeps_explicit_llm_option()
    test_accepted_stage2_admission_writes_evidence_and_requests_storage()
    test_no_store_marks_accepted_admission_as_skipped_without_requesting_storage()
    test_nonaccepted_stage2_admissions_write_evidence_without_requesting_storage()
    test_audit_execution_failure_overrides_a_stale_passing_audit_without_storage()
    test_invalid_indicators_write_rejected_evidence_before_stage2_loads_them()
    test_indicator_missing_a_rendered_required_field_is_rejected_before_storage()
    test_report_renders_admission_evidence_and_supports_old_output()
    test_report_uses_recorded_storage_state_for_nonstored_admission()
    test_report_handles_invalid_admission_evidence()
    test_report_handles_malformed_nested_admission_evidence()
    test_extraction_failure_rejects_stale_artifacts_before_audit_or_storage()
    test_storage_failure_propagates_and_keeps_pending_evidence()
    test_successful_storage_summary_uses_persisted_stored_evidence()
    test_stage2_final_summary_uses_recorded_storage_state()
    test_run_all_propagates_failures_and_skips_later_stages()
    print(f"\n{_passed} passed; {_failed} failed")
    raise SystemExit(1 if _failed else 0)


if __name__ == "__main__":
    main()
