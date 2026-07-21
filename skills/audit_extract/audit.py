# -*- coding: utf-8 -*-
"""
提取审核Agent②（纯文本模型）：审核 extracted.md / indicators.json 是否准确完整。

读 【ocr_text.md（原文）】+ 【indicators.json（提取结果）】，用纯文本模型比对：
- 完整性：有无漏抽（原文有数值指标但结果没有）
- 准确性：有无误抽（结果里有但原文不是指标，如型号）
- 字段合理性：单位/运算符/lower-upper 是否自洽

输出 extract_audit.json（同 pass/warn/fail/needs_review 四态 + 证据）。
"""
import argparse
import json
import os
import sys
from datetime import datetime
from pathlib import Path

from corelib.llm_client import text_json

PROMPT_AUDIT_EXTRACT = """\
你是信息提取质量审核员。我会给你【标准原文OCR文本】和【从中提取的技术指标JSON】。
请审核提取结果的完整性和准确性，按以下JSON结构输出：

{
  "overall_quality": <提取质量评分 0-100>,
  "items": [
    {
      "check": "完整性",
      "status": "pass|warn|fail",
      "evidence": "<原文中存在但未提取的指标，列出具体的，无则'无遗漏'>"
    },
    {
      "check": "准确性",
      "status": "pass|warn|fail",
      "evidence": "<被误抽的非指标项(如型号/描述)，列出具体的，无则'无误抽'>"
    },
    {
      "check": "字段合理性",
      "status": "pass|warn|fail|na",
      "evidence": "<指标值/单位/运算符/上下限是否自洽，如'≥315'的lower应为315>"
    }
  ],
  "missing_indicators": ["<应抽但漏抽的指标名1>", "..."],
  "wrong_indicators": ["<误抽的项1>", "..."],
  "summary": "<一句话总结提取质量>"
}

审核要点：
1. 完整性：重点找原文里有 ≥/≤/±/数值要求 但提取结果遗漏的指标。
2. 准确性：重点找提取结果里不该是指标的项（型号编号、纯描述、工艺参数）。
3. 字段合理性：检查 value/op/lower/upper 是否数学自洽（如'≥315' lower=315对，lower=0错）。
4. status含义：pass=无问题；warn=轻微问题；fail=明显错误。"""


def audit(out_dir, *, model=None):
    """审核提取结果。"""
    ocr_md = os.path.join(out_dir, "ocr_text.md")
    ind_json = os.path.join(out_dir, "indicators.json")
    if not os.path.exists(ocr_md) or not os.path.exists(ind_json):
        print(f"[error] 缺 ocr_text.md 或 indicators.json")
        return None

    ocr_text = open(ocr_md, encoding="utf-8").read()
    indicators = json.load(open(ind_json, encoding="utf-8"))
    # 控制 ocr_text 长度，避免超 token（取关键部分：含数值的段落）
    ocr_excerpt = _excerpt_with_numbers(ocr_text, max_chars=6000)

    prompt = (PROMPT_AUDIT_EXTRACT
              + "\n\n===== 原文OCR文本（节选）=====\n" + ocr_excerpt
              + "\n\n===== 提取的指标JSON =====\n" + json.dumps(indicators.get("indicators", []), ensure_ascii=False, indent=2))
    try:
        result = text_json(prompt, model=model, max_tokens=3000, temperature=0.1)
    except Exception as e:
        result = {"overall_quality": 0, "error": str(e), "items": []}

    doc_id = os.path.basename(out_dir.rstrip("/\\"))
    out = {
        "doc_id": doc_id, "audited_at": datetime.now().isoformat(timespec="seconds"),
        "result": result,
    }
    out_path = os.path.join(out_dir, "extract_audit.json")
    with open(out_path, "w", encoding="utf-8") as f:
        json.dump(out, f, ensure_ascii=False, indent=2)
    return out


def _excerpt_with_numbers(text, max_chars=6000):
    """从原文抽取含数值/指标的段落（控制长度）。"""
    import re
    lines = text.splitlines()
    keep = []
    for ln in lines:
        if re.search(r"\d", ln) and len(ln.strip()) > 3:
            keep.append(ln)
    excerpt = "\n".join(keep)
    if len(excerpt) > max_chars:
        excerpt = excerpt[:max_chars] + "\n... (截断)"
    return excerpt


def main():
    ap = argparse.ArgumentParser(description="提取审核Agent②（文本模型）")
    ap.add_argument("out_dir", help="output/<doc_id> 目录")
    ap.add_argument("--model", default=None)
    args = ap.parse_args()
    r = audit(args.out_dir, model=args.model)
    if r:
        res = r["result"]
        q = res.get("overall_quality", "?")
        print(f"[ok] 提取质量评分：{q}/100")
        for it in res.get("items", []):
            print(f"    {it.get('check')}: {it.get('status')} - {it.get('evidence','')[:50]}")
        print(f"    -> {os.path.join(args.out_dir, 'extract_audit.json')}")


if __name__ == "__main__":
    main()
