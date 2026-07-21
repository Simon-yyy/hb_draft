# -*- coding: utf-8 -*-
"""
store_indicators：指标入库 SQLite + 查询。

入库：python store.py indicators.json
查询：python store.py --list --doc-id ID
     python store.py --search 关键词
"""
import argparse
import os
import sqlite3
import sys
from datetime import datetime
from pathlib import Path

from corelib.extraction_admission import authorize_storage, write_admission

DB_PATH = os.path.join(Path(__file__).resolve().parent.parent.parent, "db", "indicators.db")


def get_conn(db_path=DB_PATH):
    os.makedirs(os.path.dirname(db_path), exist_ok=True)
    conn = sqlite3.connect(db_path)
    try:
        conn.execute("""CREATE TABLE IF NOT EXISTS indicators (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            doc_id TEXT,
            indicator_name TEXT,
            value TEXT,
            unit TEXT,
            op TEXT,
            lower REAL,
            upper REAL,
            test_method TEXT,
            section TEXT,
            source_type TEXT,
            source_loc TEXT,
            created_at TEXT
        )""")
        conn.execute("CREATE INDEX IF NOT EXISTS idx_doc ON indicators(doc_id)")
        conn.execute("CREATE INDEX IF NOT EXISTS idx_name ON indicators(indicator_name)")
        conn.commit()
    except BaseException:
        conn.close()
        raise
    return conn


def store(indicators_json_path, *, db_path=DB_PATH):
    indicators_path = Path(indicators_json_path)
    try:
        indicators_bytes = indicators_path.read_bytes()
    except OSError:
        indicators_bytes = None
    authorization = authorize_storage(indicators_path, indicators_bytes)
    data = authorization["data"]
    doc_id = data["doc_id"]
    indicators = data["indicators"]
    evidence_path = authorization["evidence_path"]
    admission = authorization["admission"]
    conn = get_conn(db_path)
    now = datetime.now().isoformat(timespec="seconds")
    cur = None
    try:
        cur = conn.cursor()
        # 可选：先删该 doc_id 旧数据（重跑幂等）
        cur.execute("DELETE FROM indicators WHERE doc_id=?", (doc_id,))
        rows = [(doc_id, ind.get("indicator_name",""), ind.get("value",""), ind.get("unit",""),
                 ind.get("op",""), ind.get("lower"), ind.get("upper"), ind.get("test_method",""),
                 ind.get("section",""), ind.get("source_type",""), ind.get("source_loc",""), now)
                for ind in indicators]
        cur.executemany("""INSERT INTO indicators
            (doc_id,indicator_name,value,unit,op,lower,upper,test_method,section,source_type,source_loc,created_at)
            VALUES (?,?,?,?,?,?,?,?,?,?,?,?)""", rows)
        conn.commit()
    finally:
        if cur is not None:
            cur.close()
        conn.close()
    admission["storage"] = {"state": "stored", "count": len(rows)}
    try:
        write_admission(admission, evidence_path)
    except OSError as error:
        raise RuntimeError("指标已提交，但提取准入证据更新失败；请重试入库以恢复证据状态") from error
    print(f"[ok] 入库 {len(rows)} 条指标 (doc_id={doc_id}) -> {db_path}")


def list_indicators(doc_id):
    conn = get_conn()
    try:
        cur = conn.cursor()
        cur.execute("SELECT indicator_name,value,unit,op,section,source_loc FROM indicators WHERE doc_id=?", (doc_id,))
        rows = cur.fetchall()
    finally:
        conn.close()
    print(f"=== doc_id={doc_id} 共 {len(rows)} 条 ===")
    for r in rows:
        print(f"  {r[0]:<12} {r[1]:<14} {r[2]:<8} {r[3]:<4} §{r[4]:<8} [{r[5]}]")


def search(keyword):
    conn = get_conn()
    try:
        cur = conn.cursor()
        cur.execute("SELECT doc_id,indicator_name,value,unit,op FROM indicators WHERE indicator_name LIKE ?",
                    (f"%{keyword}%",))
        rows = cur.fetchall()
    finally:
        conn.close()
    print(f"=== 搜索 '{keyword}' 命中 {len(rows)} 条 ===")
    for r in rows:
        print(f"  [{r[0]}] {r[1]} {r[2]} {r[3]} {r[4]}")


def main():
    ap = argparse.ArgumentParser(description="指标入库/查询")
    ap.add_argument("json", nargs="?", help="indicators.json（入库时）")
    ap.add_argument("--list", action="store_true", help="列出某标准所有指标")
    ap.add_argument("--search", default="", help="按指标名模糊搜索")
    ap.add_argument("--doc-id", default="")
    args = ap.parse_args()

    if args.list:
        if not args.doc_id:
            print("需要 --doc-id"); sys.exit(1)
        list_indicators(args.doc_id)
    elif args.search:
        search(args.search)
    elif args.json:
        store(args.json)
    else:
        ap.print_help()


if __name__ == "__main__":
    main()
