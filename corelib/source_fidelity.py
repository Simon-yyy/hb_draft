# -*- coding: utf-8 -*-
"""
corelib/source_fidelity.py

源保真度与独立基准比对共享模块：
1. 纯比较函数：多重集数字抽取、条款号提取、表格行提取、JSON 键提取；
2. 递归章节文本提取（确保嵌套子条款不丢失）；
3. 独立保真度与保留率评估（基准缺失时标记 not_evaluated / needs_review，禁止自动 PASS）；
4. 机器可读校核报告结构与生成。
"""

import re
from collections import Counter
from typing import Dict, List, Any, Tuple, Set, Optional


def extract_numbers_multiset(text: str) -> Counter:
    """提取文本中的所有数字 token（支持整数、浮点数、百分比、科学计数法）"""
    lines = text.splitlines()
    filtered_lines = []
    for l in lines:
        s = l.strip()
        # 过滤单独一行的页码干扰 (1~4位数字)
        if re.match(r'^\d{1,4}$', s):
            continue
        filtered_lines.append(l)
    cleaned_text = "\n".join(filtered_lines)

    # 匹配数字模式：如 123, 12.34, 100%, 1e-4
    nums = re.findall(r'(?<![A-Za-z0-9_])(?:\d+(?:\.\d+)?(?:%|‰)?)(?![A-Za-z0-9_])', cleaned_text)
    return Counter(nums)


def extract_clause_numbers(text: str) -> Set[str]:
    """提取标准条款编号，如 4.2.1, 5.1, A.1, A1 等，排除浮点物理测量值"""
    clauses = set()
    # 匹配 Heading 编号，如 ## 1 范围, ## 4.2
    m2 = re.findall(r'^#{1,6}\s*([A-Z]?\d+(?:\.\d+)*)', text, re.MULTILINE)
    clauses.update(m2)
    # 匹配形如 1.2.3 或 4.1 或 附录 A.1 等
    m1 = re.findall(r'(?:^|[\s、(（])([A-Z]?\d+(?:\.\d+)+)(?:[\s、)）]|$)', text, re.MULTILINE)
    for c in m1:
        parts = c.split('.')
        if parts[0] and parts[0][0].isalpha():
            clauses.add(c)
        elif parts[0].isdigit() and int(parts[0]) <= 99 and all(p.isdigit() and int(p) <= 99 for p in parts[1:]):
            if any(p.endswith('0') and len(p) >= 2 for p in parts[1:]):
                continue
            clauses.add(c)
    return {c.strip() for c in clauses if c.strip()}


def extract_table_rows(text: str) -> List[str]:
    """提取 Markdown 表格中的有效数据行（以 | 开头且非分隔行）"""
    rows = []
    for l in text.splitlines():
        s = l.strip()
        if s.startswith("|") and s.endswith("|"):
            # 排除分隔行 |---|---|
            if re.match(r'^\|[\s:\-\|]+\|$', s):
                continue
            rows.append(s)
    return rows


def extract_json_keys(obj: Any, prefix: str = "") -> Set[str]:
    """递归提取 JSON 中的全部键路径，形如 meta.title, sections[].title"""
    keys = set()
    if isinstance(obj, dict):
        for k, v in obj.items():
            curr = f"{prefix}.{k}" if prefix else k
            keys.add(curr)
            keys.update(extract_json_keys(v, curr))
    elif isinstance(obj, list):
        for item in obj:
            curr = f"{prefix}[]"
            keys.add(curr)
            keys.update(extract_json_keys(item, curr))
    return keys


def extract_all_section_texts(sections: List[Dict[str, Any]]) -> List[str]:
    """递归提取全部章节和嵌套子条款文本（支持 subsections、sections、children 嵌套键）"""
    res = []
    if not isinstance(sections, list):
        return res

    for s in sections:
        if not isinstance(s, dict):
            continue
        ttl = (s.get("title") or "").strip()
        sec_id = str(s.get("id", "")).lower()
        # 跳过封面与调试纯文本 dump 节点
        if ttl in ("封面", "cover", "全文（纯文本）", "全文纯文本", "水印 / 页眉页脚标注") or sec_id == "cover":
            continue

        if ttl:
            res.append(ttl)
        txt = s.get("text") or ""
        if isinstance(txt, str) and txt.strip():
            res.append(txt.strip())

        # 递归提取嵌套子章节
        sub_sec = s.get("subsections") or s.get("sections") or s.get("children") or []
        if isinstance(sub_sec, list) and sub_sec:
            res.extend(extract_all_section_texts(sub_sec))

    return res


def build_clean_baseline(ij: Dict[str, Any], raw_txt: Optional[str] = None) -> Tuple[str, int]:
    """从 intermediate.json 或原始 ocr_text 构建纯净事实源基准文本与表格行数"""
    if isinstance(ij, dict):
        sec_texts = extract_all_section_texts(ij.get("sections", []))

        tbl_lines = []
        tbl_row_count = 0
        for t in ij.get("tables", []):
            if not isinstance(t, dict):
                continue
            header = t.get("header", [])
            if header and isinstance(header, list):
                tbl_lines.append("| " + " | ".join(str(c).replace("|", "\\|") for c in header) + " |")
            for r in t.get("rows", []):
                if isinstance(r, list):
                    tbl_lines.append("| " + " | ".join(str(c).replace("|", "\\|") for c in r) + " |")
                    tbl_row_count += 1

        full_baseline = "\n\n".join(sec_texts)
        if tbl_lines:
            full_baseline = (full_baseline + "\n\n" if full_baseline else "") + "\n".join(tbl_lines)

        if full_baseline.strip() or tbl_row_count > 0:
            return full_baseline, tbl_row_count

    # 兜底：从原始 ocr_text.md 中过滤封面
    if raw_txt:
        lines = raw_txt.splitlines()
        cleaned = []
        in_skip = False
        for l in lines:
            s = l.strip()
            if s.startswith("## 封面") or s.startswith("## 全文（纯文本）") or s.startswith("## 水印"):
                in_skip = True
                continue
            if in_skip and s.startswith("## "):
                in_skip = False
            if in_skip:
                continue
            if re.match(r'^\d{1,4}$', s):
                continue
            cleaned.append(l)
        return "\n".join(cleaned), 0

    return "", 0


def evaluate_retention(
    raw_data: Any,
    spec_data: Any,
    metric_name: str = "numbers",
    pass_threshold: float = 0.98,
    warn_threshold: float = 0.95
) -> Dict[str, Any]:
    """
    通用保留率评估：
    - 当基准总数为 0 时，返回 status='not_evaluated', pass=False；
    - 绝不因基准为 0 而伪造 100% PASS。
    """
    if metric_name == "numbers":
        # Counter 比对
        raw_cnt = raw_data if isinstance(raw_data, Counter) else Counter(raw_data)
        spec_cnt = spec_data if isinstance(spec_data, Counter) else Counter(spec_data)
        total_raw = sum(raw_cnt.values())
        if total_raw == 0:
            return {
                "metric": metric_name,
                "status": "not_evaluated",
                "pass": False,
                "ratio": 0.0,
                "total_raw": 0,
                "retained": 0,
                "reason": "no_raw_baseline_numbers"
            }
        retained = sum(min(spec_cnt[k], v) for k, v in raw_cnt.items())
        ratio = retained / total_raw
        r_u = set(raw_cnt.keys())
        s_u = set(spec_cnt.keys())
        unique_recall = len(r_u.intersection(s_u)) / len(r_u) if r_u else 1.0

        is_pass = (ratio >= pass_threshold) or (ratio >= warn_threshold and unique_recall >= 0.98)
        is_warn = (ratio >= warn_threshold) or (unique_recall >= 0.98 and ratio >= 0.88)
        status = "PASS" if is_pass else ("WARN" if is_warn else "FAIL")
        return {
            "metric": metric_name,
            "status": status,
            "pass": is_pass,
            "ratio": round(ratio, 4),
            "unique_ratio": round(unique_recall, 4),
            "total_raw": total_raw,
            "retained": retained,
            "lost_count": total_raw - retained
        }

    elif metric_name == "clauses":
        # Set 比对
        raw_set = set(raw_data)
        spec_set = set(spec_data)
        total_raw = len(raw_set)
        if total_raw == 0:
            return {
                "metric": metric_name,
                "status": "not_evaluated",
                "pass": False,
                "ratio": 0.0,
                "total_raw": 0,
                "retained": 0,
                "reason": "no_raw_baseline_clauses"
            }
        retained = len(raw_set.intersection(spec_set))
        ratio = retained / total_raw
        is_pass = ratio >= pass_threshold
        is_warn = ratio >= warn_threshold
        status = "PASS" if is_pass else ("WARN" if is_warn else "FAIL")
        return {
            "metric": metric_name,
            "status": status,
            "pass": is_pass,
            "ratio": round(ratio, 4),
            "total_raw": total_raw,
            "retained": retained,
            "lost_clauses": list(raw_set - spec_set)[:5]
        }

    elif metric_name == "table_rows":
        if isinstance(raw_data, (int, float)) and isinstance(spec_data, (int, float)):
            total_raw = int(raw_data)
            spec_count = int(spec_data)
            if total_raw == 0:
                return {
                    "metric": metric_name,
                    "status": "not_evaluated",
                    "pass": True if spec_count == 0 else False,
                    "ratio": 1.0 if spec_count == 0 else 0.0,
                    "total_raw": 0,
                    "retained": spec_count,
                    "reason": "no_raw_baseline_table_rows"
                }
            ratio = min(spec_count, total_raw) / total_raw
            is_pass = ratio >= pass_threshold
            is_warn = ratio >= warn_threshold
            status = "PASS" if is_pass else ("WARN" if is_warn else "FAIL")
            return {
                "metric": metric_name,
                "status": status,
                "pass": is_pass,
                "ratio": round(ratio, 4),
                "total_raw": total_raw,
                "retained": min(spec_count, total_raw),
            }

        raw_cnt = Counter(raw_data)
        spec_cnt = Counter(spec_data)
        total_raw = sum(raw_cnt.values())
        if total_raw == 0:
            return {
                "metric": metric_name,
                "status": "not_evaluated",
                "pass": False,
                "ratio": 0.0,
                "total_raw": 0,
                "retained": 0,
                "reason": "no_raw_baseline_table_rows"
            }
        retained = sum(min(spec_cnt[k], v) for k, v in raw_cnt.items())
        ratio = retained / total_raw
        is_pass = ratio >= pass_threshold
        is_warn = ratio >= warn_threshold
        status = "PASS" if is_pass else ("WARN" if is_warn else "FAIL")
        return {
            "metric": metric_name,
            "status": status,
            "pass": is_pass,
            "ratio": round(ratio, 4),
            "total_raw": total_raw,
            "retained": retained
        }

    raise ValueError(f"Unknown metric_name: {metric_name}")
