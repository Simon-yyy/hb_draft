# -*- coding: utf-8 -*-
"""Fixture-only tests for store.py's extraction-admission boundary."""
import json
import sqlite3
import tempfile
from pathlib import Path
from unittest.mock import patch

from corelib import extraction_admission as admission_module
from corelib.extraction_admission import sha256_file, write_admission
from skills.store_indicators import store as store_module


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


def indicators(doc_id="DOC-001", value="10"):
    return {
        "doc_id": doc_id,
        "count": 1,
        "indicators": [{"indicator_name": "水分", "value": value, "unit": "%"}],
    }


def admission(indicator_path, *, doc_id="DOC-001", status="accepted"):
    return {
        "schema_version": "1.0",
        "doc_id": doc_id,
        "created_at": "2026-07-11T00:00:00+00:00",
        "extract_engine": "regex",
        "indicators": {
            "path": indicator_path.name,
            "sha256": sha256_file(indicator_path),
            "count": 1,
        },
        "audit": {
            "requested": True,
            "path": "extract_audit.json",
            "sha256": "fixture-audit-sha256",
            "status": "pass",
        },
        "decision": {"status": status, "reasons": ["fixture"]},
        "storage": {
            "state": "pending" if status == "accepted" else "not_permitted",
            "count": 0,
        },
    }


def expect_refusal(indicator_path, db_path, name):
    try:
        store_module.store(str(indicator_path), db_path=str(db_path))
    except RuntimeError as error:
        assert_equal("拒绝入库" in str(error), True, f"{name}.localized_refusal")
    except Exception as error:
        assert_equal(type(error).__name__, "RuntimeError", f"{name}.localized_refusal")
    else:
        assert_equal("store accepted non-admitted indicators", "localized refusal", f"{name}.refused")


def count_rows(db_path, doc_id):
    if not db_path.exists():
        return []
    conn = store_module.get_conn(str(db_path))
    try:
        cursor = conn.execute(
            "SELECT indicator_name, value FROM indicators WHERE doc_id=? ORDER BY id", (doc_id,)
        )
        try:
            return cursor.fetchall()
        finally:
            cursor.close()
    finally:
        conn.close()


def test_db_path_keyword_writes_and_marks_storage_after_commit():
    with tempfile.TemporaryDirectory() as directory:
        tmp_path = Path(directory)
        db_path = tmp_path / "indicators.db"
        indicator_path = tmp_path / "indicators.json"
        evidence_path = tmp_path / "extraction_admission.json"
        write_json(indicator_path, indicators())
        write_json(evidence_path, admission(indicator_path))
        store_module.store(str(indicator_path), db_path=str(db_path))
        assert_equal(count_rows(db_path, "DOC-001"), [("水分", "10")], "db_path.row_written")
        stored = json.loads(evidence_path.read_text(encoding="utf-8"))
        assert_equal(stored["storage"], {"state": "stored", "count": 1}, "db_path.storage_after_commit")


def test_missing_evidence_refuses_before_creating_database():
    with tempfile.TemporaryDirectory() as directory:
        tmp_path = Path(directory)
        db_path = tmp_path / "indicators.db"
        indicator_path = tmp_path / "indicators.json"
        write_json(indicator_path, indicators())
        expect_refusal(indicator_path, db_path, "missing")
        assert_equal(db_path.exists(), False, "missing.no_database_created")


def test_non_accepted_or_mismatched_evidence_refuses_before_creating_database():
    for name, evidence_doc_id, status, change_indicators in (
        ("needs_review", "DOC-001", "needs_review", False),
        ("rejected", "DOC-001", "rejected", False),
        ("doc_id_mismatch", "OTHER-001", "accepted", False),
        ("hash_mismatch", "DOC-001", "accepted", True),
    ):
        with tempfile.TemporaryDirectory() as directory:
            tmp_path = Path(directory)
            db_path = tmp_path / "indicators.db"
            indicator_path = tmp_path / "indicators.json"
            evidence_path = tmp_path / "extraction_admission.json"
            write_json(indicator_path, indicators())
            write_json(evidence_path, admission(indicator_path, doc_id=evidence_doc_id, status=status))
            if change_indicators:
                write_json(indicator_path, indicators(value="99"))
            expect_refusal(indicator_path, db_path, name)
            assert_equal(db_path.exists(), False, f"{name}.no_database_created")


def test_malformed_accepted_evidence_refuses_before_creating_database():
    with tempfile.TemporaryDirectory() as directory:
        tmp_path = Path(directory)
        db_path = tmp_path / "indicators.db"
        indicator_path = tmp_path / "indicators.json"
        evidence_path = tmp_path / "extraction_admission.json"
        write_json(indicator_path, indicators())
        invalid = admission(indicator_path)
        del invalid["storage"]
        write_json(evidence_path, invalid)
        expect_refusal(indicator_path, db_path, "malformed")
        assert_equal(db_path.exists(), False, "malformed.no_database_created")


def test_snapshot_authorization_commits_the_authorized_bytes():
    with tempfile.TemporaryDirectory() as directory:
        tmp_path = Path(directory)
        db_path = tmp_path / "indicators.db"
        indicator_path = tmp_path / "indicators.json"
        evidence_path = tmp_path / "extraction_admission.json"
        write_json(indicator_path, indicators(value="10"))
        write_json(evidence_path, admission(indicator_path))
        original_authorize = getattr(store_module, "authorize_storage", None)
        if original_authorize is None:
            assert_equal("missing", "public core authorization seam", "snapshot.public_seam_exported")
            return

        def rewrite_then_authorize(*args):
            write_json(indicator_path, indicators(value="99"))
            return original_authorize(*args)

        try:
            with patch.object(store_module, "authorize_storage", side_effect=rewrite_then_authorize):
                store_module.store(str(indicator_path), db_path=str(db_path))
        except Exception as error:
            assert_equal(type(error).__name__, "no exception", "snapshot.store_succeeds")
        else:
            assert_equal(count_rows(db_path, "DOC-001"), [("水分", "10")], "snapshot.committed_bytes")


def test_core_authorization_owns_direct_store_validation():
    authorize = getattr(admission_module, "authorize_storage", None)
    if authorize is None:
        assert_equal("missing", "public core authorization seam", "core_authorization.exported")
        return
    for name, evidence_doc_id, status, write_evidence, rewrite_indicators, malformed in (
        ("accepted", "DOC-001", "accepted", True, False, False),
        ("missing", "DOC-001", "accepted", False, False, False),
        ("needs_review", "DOC-001", "needs_review", True, False, False),
        ("rejected", "DOC-001", "rejected", True, False, False),
        ("doc_id_mismatch", "OTHER-001", "accepted", True, False, False),
        ("hash_mismatch", "DOC-001", "accepted", True, True, False),
        ("malformed", "DOC-001", "accepted", True, False, True),
    ):
        with tempfile.TemporaryDirectory() as directory:
            tmp_path = Path(directory)
            indicator_path = tmp_path / "indicators.json"
            evidence_path = tmp_path / "extraction_admission.json"
            write_json(indicator_path, indicators())
            if write_evidence:
                evidence = admission(indicator_path, doc_id=evidence_doc_id, status=status)
                if malformed:
                    del evidence["storage"]
                write_json(evidence_path, evidence)
            if rewrite_indicators:
                write_json(indicator_path, indicators(value="99"))
            try:
                result = authorize(indicator_path, indicator_path.read_bytes())
            except RuntimeError as error:
                if name == "accepted":
                    assert_equal(str(error), "accepted", "core_authorization.accepted")
                else:
                    assert_equal("拒绝入库" in str(error), True, f"core_authorization.{name}")
            except Exception as error:
                assert_equal(type(error).__name__, "RuntimeError", f"core_authorization.{name}")
            else:
                if name == "accepted":
                    assert_equal(result["data"]["doc_id"], "DOC-001", "core_authorization.accepted")
                else:
                    assert_equal("accepted", "localized refusal", f"core_authorization.{name}")


def test_atomic_evidence_write_preserves_previous_file_when_replace_fails():
    with tempfile.TemporaryDirectory() as directory:
        evidence_path = Path(directory) / "extraction_admission.json"
        previous = {"version": "previous"}
        write_json(evidence_path, previous)
        try:
            with patch.object(Path, "replace", side_effect=OSError("replace failed")):
                write_admission({"version": "next"}, evidence_path)
        except OSError:
            pass
        else:
            assert_equal("write succeeded", "replace failure", "atomic_write.surfaces_replace_failure")
        assert_equal(json.loads(evidence_path.read_text(encoding="utf-8")), previous, "atomic_write.previous_file_preserved")


def test_post_commit_evidence_failure_is_recoverable_and_does_not_misreport_success():
    with tempfile.TemporaryDirectory() as directory:
        tmp_path = Path(directory)
        db_path = tmp_path / "indicators.db"
        indicator_path = tmp_path / "indicators.json"
        evidence_path = tmp_path / "extraction_admission.json"
        write_json(indicator_path, indicators())
        write_json(evidence_path, admission(indicator_path))
        try:
            with patch.object(store_module, "write_admission", side_effect=OSError("disk full")):
                store_module.store(str(indicator_path), db_path=str(db_path))
        except RuntimeError as error:
            assert_equal("已提交" in str(error) and "重试" in str(error), True, "post_commit.recoverable_error")
        except Exception as error:
            assert_equal(type(error).__name__, "RuntimeError", "post_commit.recoverable_error")
        else:
            assert_equal("store reported success", "recoverable failure", "post_commit.recoverable_error")
        assert_equal(count_rows(db_path, "DOC-001"), [("水分", "10")], "post_commit.row_committed")


class ExplodingConnection:
    def __init__(self):
        self.closed = False

    def cursor(self):
        return self

    def execute(self, *_args):
        raise sqlite3.DatabaseError("query failed")

    def close(self):
        self.closed = True


def test_read_connections_close_when_queries_fail():
    for name, operation in (
        ("list", lambda: store_module.list_indicators("DOC-001")),
        ("search", lambda: store_module.search("水分")),
    ):
        conn = ExplodingConnection()
        try:
            with patch.object(store_module, "get_conn", return_value=conn):
                operation()
        except sqlite3.DatabaseError:
            pass
        else:
            assert_equal("query succeeded", "query failure", f"{name}.query_failure")
        assert_equal(conn.closed, True, f"{name}.connection_closed")


def test_setup_connection_closes_when_schema_setup_fails():
    with tempfile.TemporaryDirectory() as directory:
        conn = ExplodingConnection()
        try:
            with patch.object(store_module.sqlite3, "connect", return_value=conn):
                store_module.get_conn(str(Path(directory) / "indicators.db"))
        except sqlite3.DatabaseError:
            pass
        else:
            assert_equal("setup succeeded", "setup failure", "setup.schema_failure")
        assert_equal(conn.closed, True, "setup.connection_closed")


def test_refused_rerun_preserves_existing_rows():
    with tempfile.TemporaryDirectory() as directory:
        tmp_path = Path(directory)
        db_path = tmp_path / "indicators.db"
        indicator_path = tmp_path / "indicators.json"
        evidence_path = tmp_path / "extraction_admission.json"
        write_json(indicator_path, indicators(value="10"))
        write_json(evidence_path, admission(indicator_path))
        store_module.store(str(indicator_path), db_path=str(db_path))
        write_json(indicator_path, indicators(value="99"))
        write_json(evidence_path, admission(indicator_path, status="needs_review"))
        expect_refusal(indicator_path, db_path, "rerun")
        assert_equal(count_rows(db_path, "DOC-001"), [("水分", "10")], "rerun.old_row_preserved")


def main():
    test_db_path_keyword_writes_and_marks_storage_after_commit()
    test_missing_evidence_refuses_before_creating_database()
    test_non_accepted_or_mismatched_evidence_refuses_before_creating_database()
    test_malformed_accepted_evidence_refuses_before_creating_database()
    test_snapshot_authorization_commits_the_authorized_bytes()
    test_core_authorization_owns_direct_store_validation()
    test_atomic_evidence_write_preserves_previous_file_when_replace_fails()
    test_post_commit_evidence_failure_is_recoverable_and_does_not_misreport_success()
    test_read_connections_close_when_queries_fail()
    test_setup_connection_closes_when_schema_setup_fails()
    test_refused_rerun_preserves_existing_rows()
    print(f"\n{_passed} passed; {_failed} failed")
    raise SystemExit(1 if _failed else 0)


if __name__ == "__main__":
    main()
