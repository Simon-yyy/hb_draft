"""Decide whether an existing indicator extraction may be admitted to storage."""
from __future__ import annotations

import hashlib
import json
import tempfile
from datetime import datetime, timezone
from pathlib import Path


SCHEMA_VERSION = "1.0"


def sha256_file(path):
    """Return the SHA-256 digest for a file without interpreting its content."""
    digest = hashlib.sha256()
    with Path(path).open("rb") as handle:
        for chunk in iter(lambda: handle.read(65536), b""):
            digest.update(chunk)
    return digest.hexdigest()


def evaluate_admission(indicators_path, audit_path, *, doc_id, extract_engine, audit_requested,
                       audit_execution_failed=False, extraction_execution_failed=False):
    """Build an additive admission record from existing extraction artifacts."""
    indicators_path = Path(indicators_path)
    audit_path = Path(audit_path) if audit_path is not None else None
    record = {
        "schema_version": SCHEMA_VERSION,
        "doc_id": doc_id,
        "created_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "extract_engine": extract_engine,
        "extraction": {"execution_failed": bool(extraction_execution_failed)},
        "indicators": {
            "path": _relative_name(indicators_path),
            "sha256": _file_hash_or_none(indicators_path),
            "count": None,
        },
        "audit": {
            "requested": bool(audit_requested),
            "execution_failed": bool(audit_execution_failed),
            "path": _relative_name(audit_path) if audit_requested and audit_path else None,
            "sha256": _file_hash_or_none(audit_path) if audit_requested and audit_path else None,
            "status": "skipped" if not audit_requested else "missing",
        },
        "decision": {"status": "rejected", "reasons": []},
        "storage": {"state": "not_permitted", "count": 0},
    }

    if extraction_execution_failed:
        return _finish(record, "rejected", "extract_execution_failed")

    indicators, indicator_error = _load_indicators(indicators_path)
    if indicator_error:
        return _finish(record, "rejected", indicator_error)
    record["indicators"]["count"] = indicators["count"]
    if indicators["doc_id"] != doc_id:
        return _finish(record, "rejected", "doc_id_mismatch")

    audit_data, audit_status = _read_audit(audit_path, audit_requested)
    record["audit"]["status"] = audit_status
    if audit_data is not None and audit_data["doc_id"] != doc_id:
        return _finish(record, "rejected", "doc_id_mismatch")

    if audit_execution_failed:
        return _finish(record, "needs_review", "audit_execution_failed")
    if extract_engine == "llm":
        return _finish(record, "needs_review", "extract_engine_llm_requires_review")
    if extract_engine != "regex":
        return _finish(record, "needs_review", "extract_engine_requires_review")
    if not audit_requested:
        return _finish(record, "needs_review", "audit_not_requested")
    if audit_status == "missing":
        return _finish(record, "needs_review", "audit_missing")
    if audit_status == "error":
        return _finish(record, "needs_review", "audit_error")
    if audit_status == "fail":
        return _finish(record, "needs_review", "audit_fail")
    return _finish(record, "accepted", f"regex_audit_{audit_status}")


def write_admission(admission, path):
    """Serialize an admission record without changing its source artifacts."""
    path = Path(path)
    with tempfile.NamedTemporaryFile(
        mode="w",
        encoding="utf-8",
        dir=path.parent,
        prefix=f".{path.name}.",
        suffix=".tmp",
        delete=False,
    ) as handle:
        json.dump(admission, handle, ensure_ascii=False, indent=2)
        handle.write("\n")
        temporary_path = Path(handle.name)
    try:
        temporary_path.replace(path)
    except OSError:
        temporary_path.unlink(missing_ok=True)
        raise
    return path


def load_admission(path):
    """Load a serialized admission record."""
    with Path(path).open(encoding="utf-8") as handle:
        return json.load(handle)


def authorize_storage(indicators_path, indicators_bytes):
    """Authorize one immutable indicators snapshot for direct SQLite storage."""
    indicators_path = Path(indicators_path)
    if not isinstance(indicators_bytes, (bytes, bytearray)):
        _refuse_storage("无法读取指标文件")
    try:
        data = json.loads(bytes(indicators_bytes).decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError):
        _refuse_storage("无法读取指标文件")
    if not isinstance(data, dict):
        _refuse_storage("指标文件缺少有效 doc_id")
    doc_id = data.get("doc_id", "")
    extracted_indicators = data.get("indicators")
    if not isinstance(doc_id, str) or not doc_id or not isinstance(extracted_indicators, list):
        _refuse_storage("指标文件缺少有效 doc_id")

    evidence_path = indicators_path.with_name("extraction_admission.json")
    try:
        admission = load_admission(evidence_path)
    except (OSError, json.JSONDecodeError, UnicodeDecodeError):
        _refuse_storage("缺少或无法读取提取准入证据")
    if not isinstance(admission, dict) or admission.get("schema_version") != SCHEMA_VERSION:
        _refuse_storage("提取准入证据格式无效")
    if admission.get("doc_id") != doc_id:
        _refuse_storage("提取准入证据的 doc_id 不匹配")
    indicators = admission.get("indicators")
    if (
        not isinstance(indicators, dict)
        or indicators.get("path") != indicators_path.name
        or isinstance(indicators.get("count"), bool)
        or indicators.get("count") != len(extracted_indicators)
    ):
        _refuse_storage("提取准入证据的指标文件不匹配")
    if indicators.get("sha256") != hashlib.sha256(indicators_bytes).hexdigest():
        _refuse_storage("指标文件摘要不匹配")
    decision = admission.get("decision")
    storage = admission.get("storage")
    if not isinstance(decision, dict) or decision.get("status") != "accepted":
        _refuse_storage("提取准入决定不是 accepted")
    if (
        not isinstance(storage, dict)
        or storage.get("state") not in {"pending", "stored"}
        or isinstance(storage.get("count"), bool)
        or not isinstance(storage.get("count"), int)
    ):
        _refuse_storage("提取准入证据格式无效")
    return {"data": data, "evidence_path": evidence_path, "admission": admission}


def _load_indicators(path):
    try:
        with path.open(encoding="utf-8") as handle:
            value = json.load(handle)
    except (OSError, json.JSONDecodeError, UnicodeDecodeError):
        return None, "indicators_unreadable"
    if not isinstance(value, dict):
        return None, "indicators_malformed"
    doc_id = value.get("doc_id")
    count = value.get("count")
    items = value.get("indicators")
    if not isinstance(doc_id, str) or not doc_id or isinstance(count, bool) or not isinstance(count, int):
        return None, "indicators_malformed"
    if not isinstance(items, list) or count != len(items):
        return None, "indicators_malformed"
    if not all(isinstance(item, dict) for item in items):
        return None, "indicators_malformed"
    if not all(
        isinstance(item.get("indicator_name"), str)
        and item["indicator_name"]
        and all(key in item for key in ("value", "unit", "op"))
        for item in items
    ):
        return None, "indicators_malformed"
    return value, None


def _read_audit(path, requested):
    if not requested:
        return None, "skipped"
    if path is None or not path.is_file():
        return None, "missing"
    try:
        with path.open(encoding="utf-8") as handle:
            value = json.load(handle)
    except (OSError, json.JSONDecodeError, UnicodeDecodeError):
        return None, "error"
    if not isinstance(value, dict) or not isinstance(value.get("doc_id"), str) or not value["doc_id"]:
        return None, "error"
    result = value.get("result")
    if not isinstance(result, dict) or result.get("error"):
        return value, "error"
    items = result.get("items")
    if not isinstance(items, list) or not items:
        return value, "error"
    statuses = [item.get("status") for item in items if isinstance(item, dict)]
    if len(statuses) != len(items) or any(status not in {"pass", "warn", "fail", "na"} for status in statuses):
        return value, "error"
    if "fail" in statuses:
        return value, "fail"
    if "warn" in statuses:
        return value, "warn"
    if "na" in statuses:
        return value, "na"
    return value, "pass"


def _file_hash_or_none(path):
    try:
        return sha256_file(path)
    except OSError:
        return None


def _relative_name(path):
    return path.name


def _refuse_storage(reason):
    raise RuntimeError(f"拒绝入库：{reason}")


def _finish(record, status, reason):
    record["decision"] = {"status": status, "reasons": [reason]}
    record["storage"] = {"state": "pending" if status == "accepted" else "not_permitted", "count": 0}
    return record
