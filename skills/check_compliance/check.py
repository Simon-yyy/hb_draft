# -*- coding: utf-8 -*-
"""
check_compliance：对照 GB/T 1.1-2020 做规范性体检。

输入 intermediate.json，输出 compliance_report.json（逐条体检结果）。
确定性规则走代码，不依赖 LLM；需语义判断的标 needs_review。
"""
import argparse
import json
import os
import re
import sys
from datetime import datetime


def flatten(sections):
    out = []
    def walk(ns):
        for n in ns:
            out.append(n); walk(n.get("children", []))
    walk(sections)
    return out


def _norm_title(title: str) -> str:
    """去掉空白（含全角空格 U+3000）。标准常用「前　言」排版，需归一成「前言」。"""
    return re.sub(r"[\s\u3000]+", "", title or "")


def _title_has(secs, keyword: str) -> bool:
    return any(keyword in _norm_title(s.get("title", "")) for s in secs)


def check(data):
    """返回 [result, ...]，每个 result 含 rule_id/status/message/location/evidence。"""
    results = []
    secs = flatten(data.get("sections", []))
    full = data.get("full_text", "")
    refs = data.get("references", {}).get("list", [])
    tables = data.get("tables", [])
    figures = data.get("figures", [])

    # ---- C1 必备前置要素：前言、范围 ----
    has_qianyan = _title_has(secs, "前言")
    has_fanwei = _title_has(secs, "范围") or any(s.get("number") == "1" for s in secs)
    results.append(_res("C1", has_qianyan, "前言",
                        "必备要素「前言」", "缺失「前言」章节"))
    results.append(_res("C1", has_fanwei, "范围",
                        "必备要素「范围」", "缺失「范围」章节"))

    # ---- C2 规范性引用文件 ----
    has_ref_chapter = _title_has(secs, "规范性引用文件")
    if refs or re.search(r"规范性引用文件", full):
        results.append(_res("C2", has_ref_chapter, "规范性引用文件",
                            "存在引用但应有「规范性引用文件」章节", "引用了文件但缺失该章节"))
    else:
        results.append({"rule_id": "C2", "status": "pass", "message": "无规范性引用文件（可选）",
                        "location": "", "evidence": ""})

    # ---- C4 章节编号连续性（一级章 1,2,3...）----
    level1 = [s for s in secs if s["level"] == 1 and s["number"].isdigit()]
    nums = sorted(int(s["number"]) for s in level1)
    if nums:
        max_n = max(nums)
        # OCR 偶发把页码/噪声识别为一级章号，避免 range(1, max_n+1) 撑爆内存
        if max_n > 200 or len(nums) > 200:
            results.append({"rule_id": "C4", "status": "warn",
                            "message": f"一级章编号异常(最大号{max_n}，共{len(nums)}个)，跳过连续性检查",
                            "location": str(nums[:10]), "evidence": ""})
        else:
            expected = list(range(1, max_n + 1))
            gaps = sorted(set(expected) - set(nums))
            if gaps and len(gaps) <= len(nums):  # 有缺号但不全是
                results.append({"rule_id": "C4", "status": "warn",
                                "message": f"一级章编号可能不连续，缺失：{gaps[:10]}",
                                "location": f"一级章号{nums[:10]}", "evidence": ""})
            else:
                results.append({"rule_id": "C4", "status": "pass",
                                "message": "一级章编号连续", "location": str(nums[:10]), "evidence": ""})
    else:
        results.append({"rule_id": "C4", "status": "warn",
                        "message": "未识别到一级编号章", "location": "", "evidence": ""})

    # ---- C5 章节层级规范：子节号=父号.序号 ----
    # 注意：个别父级缺失常因 OCR 把某标题识别丢失（非标准本身问题），
    # 故少量缺失(≤2)降为 warn，大量缺失才判 fail。
    bad = []
    for s in secs:
        num = s["number"]
        if "." not in num:
            continue
        parent = num.rsplit(".", 1)[0]
        # 父号应存在
        if not any(x["number"] == parent for x in secs):
            bad.append(num)
    if not bad:
        c5_status, c5_msg = "pass", "章节层级规范"
    elif len(bad) <= 2:
        c5_status, c5_msg = "warn", f"个别父级缺失(可能OCR标题丢失)：{bad[:5]}"
    else:
        c5_status, c5_msg = "fail", f"子节号父级缺失较多：{bad[:5]}"
    results.append({"rule_id": "C5", "status": c5_status, "message": c5_msg,
                    "location": ",".join(bad[:10]), "evidence": ""})

    # ---- C6 引用文件格式：编号+年代号 ----
    bad_refs = []
    for r in refs:
        num = r.get("number", "")
        # 应含 4 位年代号（如 -2020）
        if not re.search(r"[-—]\d{4}", num):
            bad_refs.append(num)
    if refs:
        results.append({"rule_id": "C6", "status": "warn" if bad_refs else "pass",
                        "message": f"引用文件缺年代号：{bad_refs[:5]}" if bad_refs else "引用文件格式规范",
                        "location": "", "evidence": ""})
    else:
        results.append({"rule_id": "C6", "status": "pass", "message": "无引用文件",
                        "location": "", "evidence": ""})

    # ---- C7 正文引用与清单一致性 ----
    # 正文里出现的标准编号，若不在清单中则提示（需语义，标 needs_review）
    cited = set(re.findall(r"(?:GB/T|GB|HG/T|QB/T|YY/T|ISO)\s*[\d．.\-—]+(?:-\d{4})?", full))
    ref_nums = set(r["number"] for r in refs)
    orphan = cited - ref_nums - {data.get("doc_id", "")}
    # 去掉自身编号
    sn = data.get("meta", {}).get("standard_number", "")
    orphan = {o for o in orphan if sn not in o}
    results.append({"rule_id": "C7", "status": "needs_review" if orphan else "pass",
                    "message": f"正文引用但未在清单：{sorted(orphan)[:5]}" if orphan else "引用一致",
                    "location": "", "evidence": ""})

    # ---- C8 图/表编号连续 ----
    def check_seq(items, prefix):
        nums = []
        for it in items:
            m = re.search(prefix + r"\s*(\d+)", it.get("title", ""))
            if m:
                nums.append(int(m.group(1)))
        if not nums:
            return None
        nums = sorted(set(nums))
        max_n = max(nums)
        if max_n > 200 or len(nums) > 200:
            return (nums[:10], [f"异常最大号{max_n}，跳过连续性检查"])
        gaps = sorted(set(range(1, max_n + 1)) - set(nums))
        return (nums, gaps)
    t = check_seq(tables, "表")
    if t:
        nums, gaps = t
        results.append({"rule_id": "C8", "status": "warn" if gaps else "pass",
                        "message": f"表编号缺失：{gaps}" if gaps else "表编号连续",
                        "location": str(nums), "evidence": ""})
    else:
        results.append({"rule_id": "C8", "status": "pass", "message": "无表",
                        "location": "", "evidence": ""})

    # ---- C9 图/表有标题 ----
    no_title_tables = [tb["id"] for tb in tables if not tb.get("title", "").strip()]
    no_title_figs = [fg["id"] for fg in figures if not fg.get("title", "").strip()]
    status = "fail" if (no_title_tables or no_title_figs) else "pass"
    msg = []
    if no_title_tables: msg.append(f"表无题:{no_title_tables[:5]}")
    if no_title_figs: msg.append(f"图无题:{no_title_figs[:5]}")
    results.append({"rule_id": "C9", "status": status,
                    "message": "；".join(msg) if msg else "图表均有标题",
                    "location": "", "evidence": ""})

    # ---- C10 标准编号格式 ----
    sn = data.get("meta", {}).get("standard_number", "") or data.get("doc_id", "")
    if sn:
        ok = bool(re.match(r"^(GB/T|GB|Q/[A-Z]{2,4}|HG/T|QB/T|QX/T)", sn))
        results.append({"rule_id": "C10", "status": "pass" if ok else "warn",
                        "message": f"编号格式规范({sn})" if ok else f"编号格式待核({sn})",
                        "location": sn, "evidence": ""})
    else:
        results.append({"rule_id": "C10", "status": "needs_review",
                        "message": "未提取到标准编号，需人工核对封面", "location": "", "evidence": ""})

    return results


def _res(rule, ok, name, pass_msg, fail_msg):
    return {"rule_id": rule, "status": "pass" if ok else "fail",
            "message": pass_msg if ok else fail_msg,
            "location": name, "evidence": ""}


def main():
    ap = argparse.ArgumentParser(description="规范性体检")
    ap.add_argument("intermediate_json")
    ap.add_argument("--doc-id", default="")
    args = ap.parse_args()

    data = json.load(open(args.intermediate_json, encoding="utf-8"))
    out_dir = os.path.dirname(args.intermediate_json)
    from skills.parse_standard.cover_meta import enrich_intermediate_cover
    data = enrich_intermediate_cover(data, out_dir)
    doc_id = args.doc_id or data.get("doc_id", "")
    results = check(data)

    # 统计
    from collections import Counter
    stat = Counter(r["status"] for r in results)

    out_path = os.path.join(os.path.dirname(args.intermediate_json), "compliance_report.json")
    with open(out_path, "w", encoding="utf-8") as f:
        json.dump({"doc_id": doc_id, "checked_at": datetime.now().isoformat(timespec="seconds"),
                   "summary": dict(stat), "results": results}, f, ensure_ascii=False, indent=2)

    print(f"[ok] doc_id={doc_id}  体检 {len(results)} 条")
    print(f"     pass={stat.get('pass',0)}  warn={stat.get('warn',0)}  "
          f"fail={stat.get('fail',0)}  needs_review={stat.get('needs_review',0)}")
    for r in results:
        flag = {"pass": "[OK]", "warn": "[WARN]", "fail": "[FAIL]", "needs_review": "[?]"}[r["status"]]
        msg = r["message"][:50]
        try:
            print(f"     {flag} {r['rule_id']:<4} {msg}")
        except UnicodeEncodeError:
            print(f"     {flag} {r['rule_id']:<4} {msg.encode('gbk', 'replace').decode('gbk')}")
    print(f"     -> {out_path}")


if __name__ == "__main__":
    main()
