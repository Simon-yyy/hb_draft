# -*- coding: utf-8 -*-
"""
LLM 指标提取：读 ocr_text.md，用大模型语义提取技术指标 → indicators.json。

相比纯正则，能理解"型号不是指标""采样方案是特殊结构"等语义。
提取结果转回结构化JSON，保证入库准确性。
"""
import json
import os
import sys
from pathlib import Path

from corelib.llm_client import text_json
from skills.extract_indicators import llm_prompts


def extract_with_llm(ocr_md_path, doc_id="", *, model=None, max_tokens=8000):
    """读 ocr_text.md，LLM提取指标，返回与正则版同结构的 {doc_id,count,indicators}。"""
    text = open(ocr_md_path, encoding="utf-8").read()
    if not text.strip():
        return {"doc_id": doc_id, "count": 0, "indicators": []}

    prompt = llm_prompts.build_extract_prompt(text)
    result = text_json(prompt, model=model, max_tokens=max_tokens, temperature=0.1)

    indicators = result.get("indicators", [])
    # 规范化字段（LLM可能漏字段或类型不一致）
    cleaned = []
    for ind in indicators:
        if not isinstance(ind, dict):
            continue
        name = str(ind.get("indicator_name", "")).strip()
        if not name:
            continue
        cleaned.append({
            "indicator_name": name,
            "value": str(ind.get("value", "")).strip(),
            "unit": str(ind.get("unit", "")).strip(),
            "op": str(ind.get("op", "")).strip(),
            "lower": _to_num(ind.get("lower")),
            "upper": _to_num(ind.get("upper")),
            "test_method": str(ind.get("test_method", "")).strip(),
            "section": str(ind.get("section", "")).strip(),
            "category": str(ind.get("category", "")).strip(),
            "source_type": "llm",
            "source_loc": "ocr_text.md",
            "doc_id": doc_id,
        })
    return {"doc_id": doc_id, "count": len(cleaned), "indicators": cleaned}


def _to_num(v):
    """转数值，失败返回 None。"""
    if v is None or v == "":
        return None
    try:
        return float(v)
    except (ValueError, TypeError):
        return None


if __name__ == "__main__":
    import argparse
    ap = argparse.ArgumentParser(description="LLM指标提取")
    ap.add_argument("ocr_md", help="ocr_text.md 路径")
    ap.add_argument("--doc-id", default="")
    ap.add_argument("--out", default="")
    args = ap.parse_args()
    doc_id = args.doc_id or os.path.basename(os.path.dirname(os.path.abspath(args.ocr_md)))
    result = extract_with_llm(args.ocr_md, doc_id)
    out_path = args.out or os.path.join(os.path.dirname(args.ocr_md), "indicators.json")
    with open(out_path, "w", encoding="utf-8") as f:
        json.dump(result, f, ensure_ascii=False, indent=2)
    print(f"[ok] LLM提取 {result['count']} 条指标 -> {out_path}")
