"""Build the seven delivery assets from one immutable document snapshot."""
from __future__ import annotations

import copy
import hashlib
import json
import os
import re
import tempfile
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path

FORMAT_VERSION = "2.0"
BUNDLE_FILES = (
    "intermediate_specified.json", "ocr_text_specified.md", "tables_specified.md",
    "indicators_specified.json", "extracted_specified.md",
    "compliance_report_specified.json", "体检报告_specified.md",
)
_FRONT = {"目次": 0, "目录": 0, "前言": 1, "引言": 2}
_DUMP = {"全文（纯文本）", "全文纯文本", "水印 / 页眉页脚标注", "页眉页脚标注"}
_EMPTY = {"", "暂无", "无", "XXXX-XX-XX", "未识别"}


def walk_sections(sections):
    for node in sections or []:
        yield node
        yield from walk_sections(node.get("children", []))


def cell(value):
    if value is None:
        return ""
    if isinstance(value, (list, tuple)):
        value = "、".join(str(x) for x in value)
    return str(value).replace("\r", " ").replace("\n", "<br>").replace("|", "\\|")


def standard_identity(data, doc_dir=None):
    """从原始元数据、源文件与目录名中权威解析标准身份 (CR-09)。"""
    from corelib.standard_metadata import parse_standard_identity as meta_parse
    sn, title = meta_parse(data, doc_dir)
    if sn:
        return sn, title
    meta = data.get("meta") or {}
    return str(meta.get("standard_number") or data.get("doc_id") or ""), str(meta.get("title") or "").replace("_", " ").strip()


def normalize_metadata(data, doc_dir=None):
    from corelib.standard_metadata import resolve_standard_metadata
    return resolve_standard_metadata(data, doc_dir)


def clean_text(text: str) -> str:
    if not text:
        return ""
    lines = text.splitlines()
    cleaned_lines = []
    for line in lines:
        stripped = line.strip()
        if re.fullmatch(r"[ⅠⅡⅢⅣⅤⅥⅦⅧⅨⅩ\d]{1,4}", stripped):
            continue
        cleaned_lines.append(line)
    cleaned = "\n".join(cleaned_lines)
    # 缝合连续中文字符间的孤立空格
    cleaned = re.sub(r'([\u4e00-\u9fa5])\s+([\u4e00-\u9fa5])', r'\1\2', cleaned)
    return cleaned


def normalize_sections(sections):
    """Repair explicit split numbers, fuse orphaned headings, and split embedded clauses."""
    # 阶段 1：扁平化并修复拆分序号与融合孤立标题
    pre_nodes = []
    raw_list = list(sections or [])
    i = 0
    while i < len(raw_list):
        curr = copy.deepcopy(raw_list[i])
        i += 1
        if str(curr.get("title") or "").strip() in _DUMP:
            continue
        c_num = str(curr.get("number") or "").strip()
        c_title = str(curr.get("title") or "").strip()
        c_text = str(curr.get("text") or "").strip()

        # 针对 number="3", title="1", text="" 且下一节点 number="" 的情况
        if c_num and c_title.isdigit() and not c_text and i < len(raw_list):
            nxt = raw_list[i]
            n_num = str(nxt.get("number") or "").strip()
            n_title = str(nxt.get("title") or "").strip()
            if not n_num and n_title:
                curr["number"] = f"{c_num}.{c_title}"
                curr["title"] = n_title
                curr["text"] = nxt.get("text") or ""
                curr["children"] = (curr.get("children") or []) + (nxt.get("children") or [])
                i += 1  # 消费掉后一个节点
        pre_nodes.append(curr)

    flat = []

    def visit(nodes, parent=None):
        for original in nodes or []:
            if str(original.get("title") or "").strip() in _DUMP:
                continue
            node = copy.deepcopy(original)
            children = node.pop("children", [])
            number = str(node.get("number") or "").strip()
            title = str(node.get("title") or "").strip()
            normalized_title = re.sub(r"\s+", "", title)
            if normalized_title in ("前言", "前書言", "前書言言") or node.get("id") == "foreword":
                title = "前言"
            elif normalized_title in _FRONT:
                title = normalized_title
            child_mains = {str(c.get("number") or "").split(".")[0] for c in children
                           if re.match(r"^\d+\.\d", str(c.get("number") or ""))}
            if number.isdigit() and len(child_mains) == 1 and number not in child_mains:
                node["source_number"] = number
                number = next(iter(child_mains))
            if title.isdigit() and re.fullmatch(r"\d+(?:\.\d+)*", number):
                node["source_number"] = number
                number = number + ("." if "." not in number else "") + title
                lines = str(node.get("text") or "").splitlines()
                title = lines.pop(0).strip() if lines and len(lines[0]) <= 120 and not lines[0].endswith("。") else ""
                node["text"] = "\n".join(lines)

            # 拆分文本中内嵌的明显子条款（如在 3.1 正文中发现了 3.2 钻孔自然瓦斯流量...）
            body_text = str(node.get("text") or "")
            embedded_children = []
            if number and re.match(r"^\d+\.\d+$", number):
                match_sub = re.search(r"\n+(\d+(?:\.\d+)+)\s*\n+([^\n]{1,60})\n+(.*)", body_text, re.DOTALL)
                if match_sub:
                    sub_n, sub_t, sub_body = match_sub.group(1), match_sub.group(2).strip(), match_sub.group(3).strip()
                    node["text"] = body_text[:match_sub.start()].strip()
                    embedded_children.append({
                        "id": f"{node.get('id', 's')}_sub",
                        "number": sub_n,
                        "title": sub_t,
                        "text": sub_body,
                        "level": len(sub_n.split(".")),
                        "children": []
                    })

            node.update(number=number, title=title, children=[])
            node["level"] = len(number.split(".")) if number else int(node.get("level") or 1)
            flat.append((node, parent))
            visit(children, node)
            for emb in embedded_children:
                flat.append((emb, parent))

    visit(pre_nodes)
    numbered = {}
    appendices = {}
    for node, _ in flat:
        if node["number"]:
            numbered.setdefault(node["number"], node)
        match = re.search(r"附录\s*([A-Z])", node["title"])
        if match:
            appendices[match[1]] = node
    roots = []
    for node, old_parent in flat:
        number = node["number"]
        parent = None
        if re.fullmatch(r"\d+(?:\.\d+)+", number):
            parent = numbered.get(number.rsplit(".", 1)[0])
        elif (m := re.match(r"^([A-Z])(?:\.|\d)", number or node["title"])):
            parent = appendices.get(m.group(1))
        if parent is None and not number:
            parent = old_parent
        if parent is not None and parent is not node:
            parent["children"].append(node)
        else:
            roots.append(node)
    # 保留原件阅读顺序：严禁按 _FRONT 预设权重重排根节点
    return roots


def normalize_document(data, doc_dir=None):
    document = copy.deepcopy(data)
    document["meta"] = normalize_metadata(document, doc_dir)
    document["sections"] = normalize_sections(document.get("sections", []))
    document["asset_format_version"] = FORMAT_VERSION
    return document


def table_number(table):
    match = re.search(r"(?:续)?表\s*([A-Z]\s*\.\s*\d+(?:\.\d+)*|\d+(?:\.\d+)*)(?!\d|%)", str(table.get("title") or ""))
    return re.sub(r"\s+", "", match[1]) if match else ""


def audit_table_quality(table):
    quality = copy.deepcopy(table.get("quality") or {})
    header = list(table.get("header") or [])
    rows = [list(r) for r in table.get("rows") or []]
    
    flags = list(quality.get("flags") or [])
    ev_raw = quality.get("evidence") or ""
    if isinstance(ev_raw, list):
        evidence_list = [str(x) for x in ev_raw if x]
    elif isinstance(ev_raw, str) and ev_raw.strip():
        evidence_list = [ev_raw.strip()]
    else:
        evidence_list = []

    status = quality.get("status") or "pass"

    # 1. 结构压扁与极端列数 (如 GA 300.7-2001 双列表被拉扁成 16 列)
    if len(header) >= 12 and len(rows) <= 2:
        status = "warn"
        flags.append("possible_flattened_columns")
        evidence_list.append("列数异常过多且行数极少，疑似结构被横向压扁")
    
    # 2. 检查未闭合公式与残缺符号 (如 $In}$, $\\_sn}$, 0.3{ 等)
    all_cells = [str(x) for x in header] + [str(c) for r in rows for c in r]
    broken_latex = []
    for c in all_cells:
        if "{" in c and "}" not in c:
            broken_latex.append(c)
        elif "}" in c and "{" not in c:
            broken_latex.append(c)
        elif "$" in c and c.count("$") % 2 != 0:
            broken_latex.append(c)
    if broken_latex:
        status = "warn"
        flags.append("broken_formula_symbols")
        evidence_list.append(f"表内包含 {len(broken_latex)} 处残缺数学/符号标记")

    # 3. 检查表头 OCR 残片
    junk_headers = [h for h in header if h.strip() in ("ω", "乙", "V0", "8 8", "=")]
    if junk_headers:
        status = "warn"
        flags.append("ocr_fragment_header")
        evidence_list.append(f"表头包含 OCR 残片: {'、'.join(junk_headers[:3])}")

    quality["status"] = status
    quality["flags"] = list(dict.fromkeys(flags))
    quality["evidence"] = "；".join(evidence_list)
    return quality


def render_table(table, index=1, include_title=True):
    lines = []
    if include_title:
        title = table.get("title") or f"未识别表题（{table.get('id') or index}）"
        lines.extend([f"**{cell(title)}**", ""])
    quality = audit_table_quality(table)
    if quality.get("status") in ("warn", "fail", "needs_review"):
        evid = quality.get("evidence") or "需对照原稿"
        lines.extend([f"> ⚠ **表格质量待核验**（{quality['status']}）：{cell(evid)}。请以原件 PDF 为准。", ""])
    header = list(table.get("header") or [])
    rows = [list(r) for r in table.get("rows") or []]
    width = max([len(header)] + [len(r) for r in rows])
    if width:
        header += [""] * (width - len(header))
        lines.extend(["| " + " | ".join(cell(x) for x in header) + " |",
                      "| " + " | ".join(["---"] * width) + " |"])
        lines.extend("| " + " | ".join(cell(x) for x in r + [""] * (width - len(r))) + " |" for r in rows)
    elif table.get("raw_html"):
        lines.append(table["raw_html"])
    else:
        lines.append("> 未识别出表格行列，需核对原稿；不能据此认定原文无表。")
    for key in ("unit", "notes", "footnotes", "note"):
        if table.get(key):
            lines.append(f"{key}：{cell(table[key])}")
    return "\n".join(lines)


def render_full_text(document, source_faithful: bool = True):
    """生成保真正文 ocr_text_specified.md，默认原稿保真模式（按物理页序与块原位发射）"""
    if source_faithful:
        from corelib.source_render import render_source_faithful_md
        text, _ = render_source_faithful_md(document)
        return text.rstrip() + "\n"

    from corelib.standard_metadata import render_metadata_card
    meta = document["meta"]
    doc_info = {
        "source_file": document.get("source_file"),
        "pages": document.get("page_count") or document.get("pages") or (document.get("sections") and max([s.get("page", 0) for s in document["sections"] if isinstance(s.get("page"), int)] + [0])) or "",
        "parsed_at": document.get("parsed_at") or meta.get("parsed_at") or "",
    }
    lines = [render_metadata_card(meta, doc_info).strip(), ""]
    tables = document.get("tables") or []
    used = set()

    def emit_table(index):
        if index not in used:
            lines.extend([render_table(tables[index], index + 1), ""])
            used.add(index)

    def emit(nodes, depth=0):
        for node in nodes:
            title, number = node.get("title", ""), node.get("number", "")
            if title in ("封面", "cover") or node.get("id") == "cover":
                emit(node.get("children", []), depth)
                continue
            level = min(6, max(2 + depth, 1 + len(number.split(".")))) if number else min(6, 2 + depth)
            heading = f"{number} {title}".strip()
            if heading:
                lines.extend(["#" * level + " " + heading, ""])
            if node.get("text"):
                cleaned = clean_text(str(node["text"])).strip()
                if cleaned:
                    lines.extend([cleaned, ""])
            refs = {re.sub(r"\s+", "", x) for x in re.findall(r"表\s*([A-Z]\s*\.\s*\d+(?:\.\d+)*|\d+(?:\.\d+)*)(?!\d|%)", heading + "\n" + str(node.get("text") or ""))}
            for i, table in enumerate(tables):
                if table.get("id") in (node.get("table_ids") or []) or (table_number(table) and table_number(table) in refs):
                    emit_table(i)
            emit(node.get("children", []), depth + 1)

    emit(document.get("sections") or [])
    if len(used) < len(tables):
        lines.extend(["## 未定位到正文的表格", ""])
        for i in range(len(tables)):
            emit_table(i)
    if document.get("figures"):
        lines.extend(["## 图清单", ""])
        for figure in document["figures"]:
            lines.append(f"- {cell(figure.get('title') or figure.get('id'))}（第 {figure.get('page', '')} 页）")
            image = figure.get("image_path") or figure.get("path")
            if image:
                lines.append(f"![{cell(figure.get('title'))}]({image})")
    return "\n".join(lines).rstrip() + "\n"


def render_tables(document):
    """生成 tables_specified.md，委托 source_render 统一实现"""
    from corelib.source_render import render_tables_specified_md
    return render_tables_specified_md(document).rstrip() + "\n"


def normalize_indicators(document, source_indicators=None):
    from skills.extract_indicators.extract import extract_from_tables, extract_from_text, parse_value_unit
    items = (extract_from_tables(document) + extract_from_text(document) if source_indicators is None
             else source_indicators.get("indicators", []))
    result = []
    for source in items:
        item = copy.deepcopy(source)
        name = str(item.get("indicator_name") or item.get("name") or "")
        value = str(item.get("value") if item.get("value") is not None else "")
        parsed = parse_value_unit(value)
        operator = item.get("operator") or item.get("op") or (parsed or {}).get("op", "")
        lower = item.get("min_value", item.get("lower"))
        upper = item.get("max_value", item.get("upper"))
        if operator in ("≤", "<") and upper is None and lower is not None:
            lower, upper = None, lower
        if lower is None and upper is None and parsed:
            lower, upper = parsed["lower"], parsed["upper"]
        problems = []
        if not name or re.fullmatch(r"[\d\W]+", name):
            problems.append("指标名缺失或仅由数值构成")
        if isinstance(lower, (float, int)) and isinstance(upper, (float, int)) and lower > upper:
            problems.append("数值范围逆序，需对照原稿")
        if item.get("source_quality_status") in ("warn", "fail", "needs_review"):
            problems.append("来源表格尚待审核")
        if not item.get("section"):
            problems.append("未绑定引用条款")
        unit = item.get("unit") or (parsed or {}).get("unit", "")
        item.update(id=len(result) + 1, category=item.get("category") or "未分类",
                    name=name, indicator_name=name, value=value, operator=operator, op=operator,
                    min_value=lower, lower=lower, max_value=upper, upper=upper, unit=unit,
                    test_method=item.get("test_method") or "", section=item.get("section") or "",
                    source_table=item.get("source_table") or item.get("source_loc") or "",
                    source_loc=item.get("source_loc") or item.get("source_table") or "",
                    validation_issues=problems)
        result.append(item)
    return result


def build_auxiliary_assets(document, source_indicators=None):
    from skills.check_compliance.check import check
    meta = document["meta"]
    items = normalize_indicators(document, source_indicators)
    decision = "needs_review" if items else "not_extracted"
    admission = {"decision": decision, "reason": "指定版未提供与当前文件绑定的准入审核证据",
                 "permitted_count": 0, "total_extracted": len(items)}
    indicators = {"asset_format_version": FORMAT_VERSION, "doc_id": document.get("doc_id") or meta["standard_number"],
                  "standard_number": meta["standard_number"], "standard_title": meta["title"],
                  "count": len(items), "total_count": len(items),
                  "extract_engine": "regex" if source_indicators is None else source_indicators.get("extract_engine", "unknown"),
                  "admission_decision": decision, "indicators": items}
    extracted = [f"# {meta['standard_number']} {meta['title']} - 技术指标", "",
                 f"指标数：{len(items)}；提取方式：{indicators['extract_engine']}；准入状态：{decision}。", "",
                 "| 序号 | 指标分类 | 技术指标项 | 规范要求值 | 比较符 | 下限 | 上限 | 单位 | 试验方法 | 引用章节 |",
                 "| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |"]
    for item in items:
        extracted.append("| " + " | ".join(cell(item.get(k)) for k in
                         ("id", "category", "name", "value", "operator", "min_value", "max_value", "unit", "test_method", "section")) + " |")
    rules = check(document)
    counts = Counter(r["status"] for r in rules)
    summary = {status: counts[status] for status in ("pass", "warn", "fail", "needs_review", "not_applicable")}
    summary["overall_rating"] = "NEEDS_REVIEW" if counts["fail"] or counts["needs_review"] else "WARN" if counts["warn"] else "PASS"
    report = {"asset_format_version": FORMAT_VERSION, "standard_no": meta["standard_number"], "title": meta["title"],
              "doc_id": document.get("doc_id") or meta["standard_number"],
              "checked_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
              "evaluation_version": "结构性辅助检查；历史文件与识别缺陷单独标注",
              "summary": summary, "rules": rules, "extraction_admission": admission}
    labels = {"pass": "通过", "warn": "警告", "fail": "不通过", "needs_review": "待人工核查", "not_applicable": "不适用"}
    md = [f"# {meta['standard_number']} {meta['title']} - 解析体检报告", "",
          f"综合评级：{summary['overall_rating']}；体检时间：{report['checked_at']}。", "",
          "## 元数据", "", "| 属性 | 值 |", "| --- | --- |"]
    for key in ("standard_number", "title", "publish_date", "implement_date", "english_title", "drafting_units", "drafters", "proposing_org", "technical_committee"):
        md.append(f"| {key} | {cell(meta.get(key))} |")
    md += ["", "## 规范性检查", "", "；".join(f"{labels[k]} {summary[k]}" for k in labels), "",
           "| 规则 | 状态 | 说明 | 位置 | 证据 |", "| --- | --- | --- | --- | --- |"]
    for rule in rules:
        md.append("| " + " | ".join(cell(v) for v in [rule.get("rule_id"), labels[rule["status"]], rule.get("message"), rule.get("location"), rule.get("evidence")]) + " |")
    quality = Counter((t.get("quality") or {}).get("status", "未评估") for t in document.get("tables", []))
    md += ["", "## 解析与指标审核", "", f"表格质量分布：{cell(dict(quality))}。",
           f"识别指标 {len(items)} 项；{admission['reason']}，准入状态 {decision}。",
           "表格错位、人名错字、未识别图像等仍需原稿核验。结构性检查通过不代表内容保真或已入库。", ""]
    return {BUNDLE_FILES[3]: indicators, BUNDLE_FILES[4]: "\n".join(extracted) + "\n",
            BUNDLE_FILES[5]: report, BUNDLE_FILES[6]: "\n".join(md)}


def build_bundle(data, doc_dir=None, source_indicators=None):
    document = normalize_document(data, doc_dir)
    bundle = {BUNDLE_FILES[0]: document, BUNDLE_FILES[1]: render_full_text(document),
              BUNDLE_FILES[2]: render_tables(document)}
    bundle.update(build_auxiliary_assets(document, source_indicators))
    return bundle


def _recover_from_backup(directory: Path, backup_dir: Path) -> None:
    """从备份目录恢复上一版本资产 (V-09)。"""
    try:
        for name in BUNDLE_FILES:
            b_file = backup_dir / name
            if b_file.is_file():
                try:
                    os.replace(b_file, directory / name)
                except OSError:
                    pass
        b_manifest = backup_dir / ".asset_bundle.json"
        if b_manifest.is_file():
            try:
                os.replace(b_manifest, directory / ".asset_bundle.json")
            except OSError:
                pass
        import shutil
        shutil.rmtree(backup_dir, ignore_errors=True)
    except Exception:
        pass


def write_bundle(directory, bundle):
    """通过独立暂存区验证后再原子发布整组 7 大资产并支持中断回滚 (CR-12 / V-09)。"""
    import shutil
    import time
    directory = Path(directory)
    directory.mkdir(parents=True, exist_ok=True)

    # 1. 验证引用的图片资源物理存在性，严禁以生成空白图片补齐 (CR-06 / V-03 / V-09)
    img_refs = set()
    for name in ("ocr_text_specified.md", "tables_specified.md"):
        content_str = bundle.get(name) or ""
        if isinstance(content_str, str):
            for m in re.finditer(r"!\[.*?\]\((images/[^)]+)\)", content_str):
                img_refs.add(m.group(1))

    missing_images = []
    for rel_img in img_refs:
        abs_img = directory / rel_img
        if not abs_img.is_file() or abs_img.stat().st_size == 0:
            missing_images.append(rel_img)

    # 2. 编码整组文件
    encoded = {name: ((json.dumps(bundle[name], ensure_ascii=False, indent=2, allow_nan=False) + "\n")
                      if name.endswith(".json") else bundle[name]).encode("utf-8") for name in BUNDLE_FILES}

    # 3. 在独立暂存目录中一次性构建
    staging_dir = directory / f".staging_bundle_{os.getpid()}_{int(time.time()*1000)}"
    staging_dir.mkdir(parents=True, exist_ok=True)
    manifest = {
        "asset_format_version": FORMAT_VERSION,
        "published_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "sha256": {name: hashlib.sha256(content).hexdigest() for name, content in encoded.items()},
        "status": "incomplete" if missing_images else "complete",
    }
    if missing_images:
        manifest["missing_images"] = sorted(list(missing_images))

    # 准备前一完整版本的备份以支持中断恢复保证 (V-09)
    backup_dir = directory / f".backup_bundle_{os.getpid()}_{int(time.time()*1000)}"
    has_prior = (directory / ".asset_bundle.json").is_file()
    if has_prior:
        shutil.rmtree(backup_dir, ignore_errors=True)
        backup_dir.mkdir(parents=True, exist_ok=True)
        for name in BUNDLE_FILES:
            cur_f = directory / name
            if cur_f.is_file():
                shutil.copy2(cur_f, backup_dir / name)
        shutil.copy2(directory / ".asset_bundle.json", backup_dir / ".asset_bundle.json")

    try:
        # 先在暂存区写入全部 7 大资产
        for name, content in encoded.items():
            staging_file = staging_dir / name
            with open(staging_file, "wb") as f:
                f.write(content)
                f.flush()
                os.fsync(f.fileno())

        # 写入暂存清单
        staging_manifest = staging_dir / ".asset_bundle.json"
        with open(staging_manifest, "w", encoding="utf-8") as f:
            json.dump(manifest, f, ensure_ascii=False, indent=2)
            f.flush()
            os.fsync(f.fileno())

        # 4. 全部暂存就绪且校验通过后，原子提交至正式目录
        try:
            for name in BUNDLE_FILES:
                src = staging_dir / name
                dst = directory / name
                os.replace(src, dst)
            os.replace(staging_manifest, directory / ".asset_bundle.json")
            # 完整发布成功，移除临时备份
            if backup_dir.exists():
                shutil.rmtree(backup_dir, ignore_errors=True)
        except BaseException:
            # 发生中断时立即从备份恢复，保证前一完整交付可用 (V-09)
            if has_prior and backup_dir.exists():
                _recover_from_backup(directory, backup_dir)
            raise
    finally:
        if staging_dir.exists():
            shutil.rmtree(staging_dir, ignore_errors=True)

    return {name: directory / name for name in BUNDLE_FILES}


def bundle_is_current(directory):
    directory = Path(directory)
    # 若存在未完成中断残留备份，先执行恢复
    for p in directory.glob(".backup_bundle*"):
        if p.is_dir() and (p / ".asset_bundle.json").is_file():
            _recover_from_backup(directory, p)

    try:
        manifest_file = directory / ".asset_bundle.json"
        if not manifest_file.is_file():
            return False
        manifest = json.loads(manifest_file.read_text(encoding="utf-8"))
        if manifest.get("status") == "incomplete" or manifest.get("missing_images"):
            return False
        if manifest.get("asset_format_version") != FORMAT_VERSION or set(manifest.get("sha256", {})) != set(BUNDLE_FILES):
            return False

        # 校验引用图片物理存在性与非空
        img_refs = set()
        for name in ("ocr_text_specified.md", "tables_specified.md"):
            p = directory / name
            if p.is_file():
                for m in re.finditer(r"!\[.*?\]\((images/[^)]+)\)", p.read_text(encoding="utf-8", errors="ignore")):
                    img_refs.add(m.group(1))
        for rel_img in img_refs:
            abs_img = directory / rel_img
            if not abs_img.is_file() or abs_img.stat().st_size == 0:
                return False

        return all(hashlib.sha256((directory / name).read_bytes()).hexdigest() == manifest["sha256"][name] for name in BUNDLE_FILES)
    except (OSError, ValueError, UnicodeError):
        return False
