# -*- coding: utf-8 -*-
"""
extract_indicators：从 intermediate.json 抽取技术指标 → indicators.json

抽取两层（确定性优先）：
  1. 表格：识别"指标表"（含数值列 + 单位/试验方法列），按行抽。
  2. 正文：用正则抽 "≥/≤/±/范围" 句式。

字段：indicator_name, value, unit, op, lower, upper, test_method,
      section, source_type, source_loc
"""
import argparse
import json
import os
import re
import sys
from pathlib import Path

_ROOT = Path(__file__).resolve().parents[2]
if str(_ROOT) not in sys.path:
    sys.path.insert(0, str(_ROOT))

# 数值范围/比较运算符正则
# 例: ≥315  ≤ 0.5%  3.0～5.0  315±5  不小于315  不大于0.5
_NUM = r"-?\d+(?:\.\d+)?"
# 比较：>= >= ≤ <= >= 不小于 不少于 不大于 不多于  最大不超过 至多 至少 最小不低于 不低于 达到 应达到
_OP_PATTERNS = [
    (r"(?:≥|>=|≧|不小于|不少于|至少|最小不低于|最低不少于|不低于|达到|应达到)\s*(" + _NUM + r")\s*(%[a-zA-Zµμ℃°]*/?(?:[a-zA-Z\u4e00-\u9fff]*))?", "≥"),
    (r"(?:≤|<=|≦|不大于|不多于|至多|最大不超过|最高不超过|不超过)\s*(" + _NUM + r")\s*(%[a-zA-Zµμ℃°]*/?(?:[a-zA-Z\u4e00-\u9fff]*))?", "≤"),
    # 范围：明确范围符 ~～至（任意数字），支持前后带单位，或两端均带小数的连字符范围（排除型号 3.2-1）
    (r"(" + _NUM + r")\s*(?:%|[a-zA-Zµμ℃°]+)?\s*[~～至]\s*(" + _NUM + r")\s*(%[a-zA-Zµμ℃°]*/?(?:[a-zA-Z\u4e00-\u9fff]*))?", "~"),
    (r"(\d+\.\d+)\s*[-—]\s*(\d+\.\d+)\s*([a-zA-Zµμ%℃°]+)?", "~"),
    (r"(" + _NUM + r")\s*±\s*(" + _NUM + r")\s*(%[a-zA-Zµμ℃°]*/?(?:[a-zA-Z\u4e00-\u9fff]*))?", "±"),
    (r"=\s*(" + _NUM + r")\s*(%[a-zA-Zµμ℃°]*/?(?:[a-zA-Z\u4e00-\u9fff]*))?", "="),
]
_UNIT_RE = re.compile(r"(%|[a-zA-Zµμ]+/?[a-zA-Z0-9]*|℃|°C|mm|cm|MPa|kPa|kg|g|mg|L|mL|%)")


def parse_value_unit(value_str):
    """从 '≥315 MPa' 抽 (op, lower, upper, unit, raw)。
    返回 None 表示不像指标。"""
    s = value_str.strip()
    if not s:
        return None
    # 去掉前后说明性括注
    for pat, op in _OP_PATTERNS:
        m = re.search(pat, s)
        if not m:
            continue
        g = m.groups()
        unit = (g[-1] or "").strip() if g else ""
        # 单位清洗
        unit = _clean_unit(unit)
        if op in ("≥", "≤", "="):
            num = float(g[0])
            return {"op": op, "lower": num, "upper": None, "unit": unit, "value": s}
        elif op == "~":
            lo, hi = float(g[0]), float(g[1])
            return {"op": op, "lower": lo, "upper": hi, "unit": unit, "value": s}
        elif op == "±":
            base, tol = float(g[0]), float(g[1])
            return {"op": "±", "lower": base - tol, "upper": base + tol, "unit": unit, "value": s}
    return None


def _clean_unit(u):
    if not u:
        return ""
    u = u.strip()
    # 常见单位（含中文）：MPa/%/mm/g/℃ 等；数字后直接跟的单位
    m = re.match(r"^((?:MPa|kPa|Pa|mL|L|mg|kg|g|mmHg|mm|cm|m|℃|°C|%|mol|ppm|μm|nm|Hz|kHz|MHz|V|A|W|kW|J|cal|dB|lux|r/min|r/min|d/(?:d|kg)/[a-zA-Zμ]+|[a-zA-Zµμ]+(?:/[a-zA-Zμ0-9]+)?))", u)
    return m.group(1) if m else ""


# 名称中常见单位（中文 + 英文），按长度降序匹配，避免短单位抢先
_NAME_UNITS = ["mg/kg", "μg/kg", "CFU/g", "CFU/mL", "MPa", "kPa", "mmHg",
               "g/l", "g/L", "mL", "mg", "kg", "mm", "cm", "μm", "nm", "mol",
               "ppm", "Hz", "kHz", "MHz", "kW", "dB", "°C", "℃", "%", "T", "g"]
# 名称中以 "/" 分隔的单位后缀模式（如 "质量分数/%" "质量浓度(20℃)/g/l"）
# 优先匹配复合单位 mg/kg 等，再匹配简单 /% /g /l
_SLASH_UNIT_RE = re.compile(r"/(mg/kg|mg/L|μg/kg|CFU/g|CFU/mL|IU/KG|IU/kg|g/l|g/L|kg|mL|mg|mm|cm|%|g)$", re.IGNORECASE)


def _split_name_and_unit(raw_name):
    """从指标名中分离 (clean_name, unit)。
    支持三种形态：
      - '水分，%'            -> ('水分','%')
      - '铅（以Pb计），mg/kg ≤' -> ('铅（以Pb计）','mg/kg')
      - '苄嘧磺隆质量分数/%'  -> ('苄嘧磺隆质量分数','%')  斜杠分隔
      - '质量浓度(20℃)/g/l'  -> ('质量浓度(20℃)','g/l')
    """
    s = raw_name
    # 去掉运算符及之后（如 'mg/kg ≤' 的 ' ≤'，单位在运算符前）
    s = re.split(r"[≥≤≦≧±]|不小于|不大于|不超过|不少于|至多|至少", s)[0].strip()
    unit = ""
    # 1) 优先处理斜杠分隔单位（/%、/g/l、/mg/kg 等）
    m = _SLASH_UNIT_RE.search(s)
    if m:
        unit = m.group(1)
        s = s[:m.start()].rstrip("，,。；;()（） ").strip()
        return s, unit
    # 2) 末尾已知单位
    for u in sorted(_NAME_UNITS, key=len, reverse=True):
        if s.endswith(u) or s.endswith(u + "。") or s.endswith(u + "，"):
            unit = u
            s = s[:s.rfind(u)].rstrip("，,。；; ").strip()
            break
    return s, unit


# 明显是动词/描述性短语而非指标名的（误抽过滤）。指标名应是名词性。
_BAD_NAME_PREFIXES = ("应", "分别", "常温", "每箱", "最终", "出厂", "型式",
                      "重新", "最初", "不得", "可", "需", "宜", "当")
_BAD_NAME_KEYWORDS = ("储存", "抽样", "包装", "标识", "标签", "运输", "贮存",
                      "验收", "判定")


def _is_valid_indicator_name(name):
    """指标名是否合理（剔除明显误抽的动词/描述性短语）。"""
    n = name.strip()
    if not n or len(n) < 2:
        return False
    # 以动词/描述词开头 → 误抽
    for p in _BAD_NAME_PREFIXES:
        if n.startswith(p):
            return False
    # 名称就是动词短语（含这些关键词且短）→ 误抽
    if len(n) <= 8 and any(k in n for k in _BAD_NAME_KEYWORDS):
        return False
    return True


def is_indicator_column(col_values):
    """判断一列是否为"指标值列"：超过 30% 的单元格含数值比较/范围。"""
    if not col_values:
        return False
    hit = sum(1 for v in col_values if v and parse_value_unit(str(v)))
    return hit / len(col_values) >= 0.3


def find_indicator_table(table):
    """在表里找指标列结构。
    支持两种真实结构：
      A) 值列含完整指标(如 '≥315 MPa')：返回 (name_idx, value_idx, method_idx)
      B) 名称列含运算符 + 值列纯数字(如 名称'水分，% ≤' 值'30')：
         返回 (name_idx, value_idx, method_idx, op_in_name=True)
    """
    header = table.get("header", [])
    rows = table.get("rows", [])
    if not header or not rows:
        return None
    ncol = len(header)

    col_values = [[] for _ in range(ncol)]
    for r in rows:
        for i in range(min(ncol, len(r))):
            col_values[i].append(r[i])

    # 结构A：找"纯数值比较列"
    value_idx = None
    for i, vals in enumerate(col_values):
        if is_indicator_column(vals):
            value_idx = i; break

    op_in_name = False
    if value_idx is None:
        # 结构B：找"名称列含运算符 + 紧邻列是纯数字"
        for i, vals in enumerate(col_values):
            has_op = any(re.search(r"[≥≤≦≧±]|不小于|不大于|不超过|不少于|至多|至少", str(v)) for v in vals)
            if not has_op:
                continue
            # 紧邻右列应是纯数字
            for j in (i+1,):
                if j < ncol:
                    num_ratio = sum(1 for v in col_values[j] if re.match(r"^\s*-?\d", str(v))) / max(1, len(col_values[j]))
                    if num_ratio >= 0.4:
                        value_idx = j; op_in_name = True; break
            if value_idx is not None:
                break
    if value_idx is None:
        return None

    # 指标名列：结构B时是含运算符的那列；否则找含"项目/指标"字样的列
    if op_in_name:
        name_idx = value_idx - 1
    else:
        name_idx = 0
        for i, h in enumerate(header):
            if re.search(r"项目|指标|要求|名称|参数|特性|性能", str(h)):
                name_idx = i; break
    # 试验方法列
    method_idx = None
    for i, h in enumerate(header):
        if re.search(r"试验方法|检测方法|测试方法|检验方法|方法", str(h)):
            method_idx = i; break
    return (name_idx, value_idx, method_idx, op_in_name)


def _extract_eval_table(t, data, source_quality):
    """从综合评价表/评分表中扫描含有明确数值指标的单元格。"""
    results = []
    section = t.get("section_id", "") or _section_for_table(data, t)
    title = t.get("title", "")
    loc = title[:20] if title else f"p{t.get('page','')}"
    header = t.get("header", [])
    rows = t.get("rows", [])
    method_col = None
    for i, h in enumerate(header):
        if re.search(r"方法|依据|方式", str(h)):
            method_col = i
            break

    cur_cat = ""
    cur_subcat = ""
    for r in rows:
        # 跟踪继承当前一级大类与二级分项
        c0 = str(r[0]).strip() if len(r) > 0 else ""
        c1 = str(r[1]).strip() if len(r) > 1 else ""
        if c0 and len(c0) <= 8 and not c0.isdigit():
            cur_cat = c0
        if c1 and len(c1) <= 8 and not c1.isdigit():
            cur_subcat = c1

        method = str(r[method_col]).strip() if (method_col is not None and method_col < len(r)) else ""
        for c in r:
            text = str(c).strip()
            if not text or len(text) < 4:
                continue
            for sent in re.split(r"[，,。；;\n]", text):
                if not re.search(r"[≥≤≦≧±]|不小于|不少于|至少|不低于|达到|不大于|不多于|不超过", sent):
                    continue
                for pat, op in _OP_PATTERNS:
                    for m in re.finditer(pat, sent):
                        pre = sent[:m.start()].strip()
                        pre = re.sub(r"(应|宜|需|必须)$", "", pre).strip()
                        words = re.findall(r"[\u4e00-\u9fffA-Za-z0-9（）()]{2,15}", pre)
                        if not words:
                            continue
                        name = words[-1].strip()
                        # 智能规范化常见指标名
                        if "普及率" in pre:
                            name = "节水型器具普及率"
                        elif "漏失率" in pre:
                            name = "用水器具漏失率"
                        elif "产水率" in pre:
                            name = "净化水设备产水率"
                        else:
                            name = re.sub(r"^(应|需|宜|分别|要求|重点评价的|各用水环节重点评价的|环节重点评价的)", "", name).strip()

                        if not _is_valid_indicator_name(name):
                            continue

                        # 注入分项前缀以形成语义完整的全称
                        prefix = cur_subcat or cur_cat
                        full_name = f"{prefix}-{name}" if prefix and prefix not in name else name

                        g = m.groups()
                        unit = _clean_unit((g[-1] or ""))
                        if op in ("≥", "≤", "="):
                            lo = float(g[0])
                            pv = {"op": op, "lower": lo, "upper": None}
                        elif op == "~":
                            pv = {"op": op, "lower": float(g[0]), "upper": float(g[1])}
                        else:
                            base, tol = float(g[0]), float(g[1])
                            pv = {"op": "±", "lower": base - tol, "upper": base + tol}
                        results.append({
                            "category": cur_cat or "评价指标",
                            "sub_category": cur_subcat,
                            "indicator_name": full_name,
                            "value": sent[m.start():m.end()].strip(),
                            "unit": unit or "%",
                            "op": pv["op"], "lower": pv["lower"], "upper": pv["upper"],
                            "test_method": method,
                            "section": section, "source_type": "table", "source_loc": loc,
                            **({"source_quality_status": source_quality} if source_quality else {}),
                        })
    return results


def _extract_horizontal_table(table, data):
    """横向指标表抽取：指标作为列(列头含运算符/单位)，数据行是值。
    如列头 ['产品名称','维生素Emg/kg ≥','水分% ≤']，每行一个产品的指标值。
    返回指标列表，或 None(非横向表)。"""
    header = table.get("header", [])
    rows = table.get("rows", [])
    if not header or not rows:
        return None
    # 横向指标列：列头必须含明确运算符（≥/≤/±/不大于等）。
    # 注意：不能仅凭"/单位"判定，因为规格参数表(标称外径/截面积)也有单位但不是指标。
    op_re = re.compile(r"[≥≤≦≧±]|不小于|不大于|不超过|不少于|至多|至少")
    indicator_cols = []  # [(idx, header_text)]
    for i, h in enumerate(header):
        h = str(h).strip()
        if op_re.search(h):
            indicator_cols.append((i, h))
    if len(indicator_cols) < 2:   # 至少2个含运算符的列才算横向指标表
        return None
    # 名称列：第一个非指标列，或"产品名称/项目"列
    name_idx = 0
    for i, h in enumerate(header):
        if i not in [c[0] for c in indicator_cols] and re.search(r"名称|项目|产品|类别", str(h)):
            name_idx = i; break
    section = table.get("section_id", "")
    title = table.get("title", "")
    loc = title[:20] if title else f"p{table.get('page','')}"
    out = []
    for r in rows:
        if name_idx >= len(r):
            continue
        prod_name = str(r[name_idx]).strip()
        for col_idx, col_header in indicator_cols:
            if col_idx >= len(r):
                continue
            val = str(r[col_idx]).strip()
            if not val or not re.search(r"\d", val):
                continue
            # 排除型号/编号类值（含字母+×+多段，如 "WGSB-3.2-1×0.24"）
            if re.search(r"[A-Za-z]", val) and ("×" in val or val.count("-") >= 2 or val.count(".") >= 2):
                continue
            # 列头含运算符：拼 "列头 + 值" 解析
            combined = f"{col_header} {val}"
            pv = parse_value_unit(combined)
            if pv is None:
                # 列头可能不含运算符（只有单位），用值本身试
                pv = parse_value_unit(val)
                if pv is None:
                    continue
            # 范围(~)类指标在横向表里易误判型号，要求值纯数字形态
            if pv["op"] == "~" and not re.match(r"^\s*\d+(\.\d+)?\s*[~～\-—至]\s*\d+(\.\d+)?\s*[a-zA-Z%°℃]*\s*$", val):
                continue
            clean_name, name_unit = _split_name_and_unit(col_header)
            full_name = f"{prod_name}-{clean_name}" if prod_name and clean_name else (clean_name or col_header)
            out.append({
                "indicator_name": full_name,
                "value": pv["value"], "unit": pv["unit"] or name_unit,
                "op": pv["op"], "lower": pv["lower"], "upper": pv["upper"],
                "test_method": "",
                "section": section, "source_type": "table",
                "source_loc": f"{loc}(横向)",
            })
    return out if out else None


def extract_from_tables(data):
    """从所有表格抽指标。

    M4 质量门控（通过 Table.should_skip_for_extraction 集中判断，行为与原内联逻辑等价）：
      - quality.status == 'fail'：跳过该表（不进指标库）。
      - quality.status == 'warn'：正常抽取，每条指标带 source_quality_status='warn'。
      - quality.status == 'needs_review'：跳过（强制人工复核）。
      - quality.flags 含 'possible_row_shift'：该表整表跳过（串行未消，抽了也是错的）。
      - 无 quality 字段（旧 intermediate.json）：兼容，正常抽取（quality=None → 不跳过）。
    """
    from contracts.intermediate import Table, TableQualityFlag

    results = []
    for t in data.get("tables", []):
        # 用 Table model 包装（构造时校验 quality.status/flags 合法性）
        tbl = Table.model_validate(t)
        if tbl.should_skip_for_extraction():
            q = tbl.quality
            # 保留两段诊断 print（区分 status 跳过 vs row_shift 跳过）
            if TableQualityFlag.POSSIBLE_ROW_SHIFT in (q.flags if q else []):
                print(f"[gate] skip {tbl.id or '?'} (possible_row_shift 未消除)")
            else:
                print(f"[gate] skip {tbl.id or '?'} (quality={q.status.value if q else '?'} "
                      f"score={q.score if q else '?'} flags={[f.value for f in (q.flags if q else [])]})")
            continue
        # source_quality：warn/pass 时记录到每条指标（与原逻辑一致）
        status = tbl.quality.status.value if tbl.quality else None
        source_quality = status if status in ("warn", "pass") else None

        # 先尝试横向指标表（指标作为列，列头含运算符）
        horiz = _extract_horizontal_table(t, data)
        if horiz:
            for ind in horiz:
                if source_quality:
                    ind["source_quality_status"] = source_quality
            results.extend(horiz)
            continue
        cols = find_indicator_table(t)
        if not cols:
            eval_inds = _extract_eval_table(t, data, source_quality)
            if eval_inds:
                results.extend(eval_inds)
            continue
        name_idx, value_idx, method_idx, op_in_name = cols
        section = t.get("section_id", "") or _section_for_table(data, t)
        title = t.get("title", "")
        loc = title[:20] if title else f"p{t.get('page','')}"
        for r in t.get("rows", []):
            if max(name_idx, value_idx) >= len(r):
                continue
            name = str(r[name_idx]).strip()
            value_raw = str(r[value_idx]).strip()
            method = str(r[method_idx]).strip() if method_idx is not None and method_idx < len(r) else ""
            if not name or not value_raw:
                continue
            # 结构B：名称含运算符，把 名称+值 拼成完整指标串
            if op_in_name:
                combined = f"{name} {value_raw}"
                pv = parse_value_unit(combined)
                if pv is None:
                    continue
                # 从名称里分离 指标名 + 单位
                clean_name, name_unit = _split_name_and_unit(name)
                results.append({
                    "indicator_name": clean_name or name,
                    "value": pv["value"],
                    "unit": pv["unit"] or name_unit,
                    "op": pv["op"], "lower": pv["lower"], "upper": pv["upper"],
                    "test_method": method,
                    "section": section, "source_type": "table", "source_loc": loc,
                    **({"source_quality_status": source_quality} if source_quality else {}),
                })
            else:
                pv = parse_value_unit(value_raw)
                if pv is None:
                    continue
                # 结构A：值列含完整指标，但名称列可能也带单位（如"质量分数/%"），分离之
                clean_name, name_unit = _split_name_and_unit(name)
                results.append({
                    "indicator_name": clean_name or name,
                    "value": pv["value"],
                    "unit": pv["unit"] or name_unit,
                    "op": pv["op"], "lower": pv["lower"], "upper": pv["upper"],
                    "test_method": method,
                    "section": section, "source_type": "table", "source_loc": loc,
                    **({"source_quality_status": source_quality} if source_quality else {}),
                })
    return results


def extract_from_text(data):
    """从正文抽 "XXX(指标名)≥数值 单位" 句式。"""
    results = []
    # 合并所有节正文
    for s in _flatten(data["sections"]):
        text = s.get("text", "")
        if not text:
            continue
        # 找含比较符的句子
        for sent in re.split(r"[。；;\n]", text):
            if not re.search(r"[≥≤≦≧±]|不小于|不大于|不超过|不少于|至多|至少", sent):
                continue
            # 指标名 = 比较符前的名词短语（简化：取数字前的 2-8 字）
            for pat, op in _OP_PATTERNS:
                for m in re.finditer(pat, sent):
                    # 指标名：从匹配位置往前找最近的名词
                    pre = sent[:m.start()]
                    name_match = re.search(r"([\u4e00-\u9fff]{2,10})\s*$", pre)
                    name = name_match.group(1) if name_match else ""
                    g = m.groups()
                    unit = _clean_unit((g[-1] or ""))
                    if op in ("≥", "≤", "="):
                        lo = float(g[0]); pv = {"op": op, "lower": lo, "upper": None}
                    elif op == "~":
                        pv = {"op": op, "lower": float(g[0]), "upper": float(g[1])}
                    else:  # ±
                        base, tol = float(g[0]), float(g[1])
                        pv = {"op": "±", "lower": base - tol, "upper": base + tol}
                    results.append({
                        "indicator_name": name,
                        "value": sent[m.start():m.end()].strip(),
                        "unit": unit, "op": pv["op"], "lower": pv["lower"], "upper": pv["upper"],
                        "test_method": "",
                        "section": s.get("number", ""), "source_type": "text",
                        "source_loc": f"§{s.get('number','')}",
                    })
                    break  # 一个句子只取第一个匹配，避免重复
    return results


def _flatten(sections):
    out = []
    def walk(ns):
        for n in ns:
            out.append(n); walk(n.get("children", []))
    walk(sections)
    return out


def _section_for_table(data, table):
    """表无 section_id 时，按页找最近的章节。"""
    return ""


def main():
    ap = argparse.ArgumentParser(description="抽取技术指标")
    ap.add_argument("intermediate_json", help="parse_standard 输出的 intermediate.json")
    ap.add_argument("--doc-id", default="")
    ap.add_argument("--out", default="")
    args = ap.parse_args()

    data = json.load(open(args.intermediate_json, encoding="utf-8"))
    doc_id = args.doc_id or data.get("doc_id", "")

    from_tables = extract_from_tables(data)
    from_text = extract_from_text(data)

    # 指标名合理性过滤：剔除明显非指标的误抽（动词/描述性短语、过短名称）
    all_raw = from_tables + from_text
    filtered = [ind for ind in all_raw if _is_valid_indicator_name(ind["indicator_name"])]

    # 简单去重：同名+同值视为重复（表格优先）
    seen = set(); indicators = []
    for ind in filtered:
        key = (ind["indicator_name"], ind["value"], ind["unit"])
        if key in seen or not ind["indicator_name"]:
            continue
        seen.add(key)
        ind["doc_id"] = doc_id
        indicators.append(ind)

    out_path = args.out or os.path.join(os.path.dirname(args.intermediate_json), "indicators.json")
    with open(out_path, "w", encoding="utf-8") as f:
        json.dump({"doc_id": doc_id, "count": len(indicators), "indicators": indicators},
                  f, ensure_ascii=False, indent=2)

    print(f"[ok] doc_id={doc_id}")
    print(f"     表格抽: {len(from_tables)}  正文抽: {len(from_text)}  去重后: {len(indicators)}")
    print(f"     -> {out_path}")


if __name__ == "__main__":
    main()
