# -*- coding: utf-8 -*-
"""
corelib/conversion_quality.py

转换质量与核验审计模块 (Conversion Quality & Verification Audit):
依据《PDF完整识别升级实施方案》5.3节实现统一的 4 维质量评估接口：
1. 证据留存度 (evidence_retention)：页完整性、原图保留、切图保真度
2. 识别还原度 (recognition_quality)：公式识别有效性、字符完整性、数学表达
3. 结构完整度 (structure_integrity)：表格结构、合并单元格、网格完整度、章节层级
4. 验证审计度 (verification_audit)：基于确认标注的真值比对与范围审计

产出标准 quality_report.json 并挂入 intermediate.json。
"""
from __future__ import annotations

import json
import os
import re
import time
from typing import Any, Dict, List, Optional, Tuple


def compute_conversion_quality(
    doc_dict: Dict[str, Any],
    *,
    annotations: Optional[Dict[str, Any]] = None,
    out_dir: Optional[str] = None,
    execution_meta: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    """计算 4 维转换质量报告并生成标准问题清单。

    Args:
        doc_dict: intermediate.json 对应的数据字典
        annotations: 可选的原件人工确认标注 (annotations.v1.json)
        out_dir: 结果输出目录，用于核对证据文件存在性
        execution_meta: 执行元数据 (engine, models, versions, etc.)

    Returns:
        符合方案 5.3 节约定的 quality_report 字典
    """
    now_iso = time.strftime("%Y-%m-%dT%H:%M:%S")
    issues: List[Dict[str, Any]] = []
    issue_counter = 0

    def add_issue(
        category: str,
        severity: str,
        description: str,
        *,
        page: Optional[int] = None,
        object_id: Optional[str] = None,
        evidence_image: Optional[str] = None,
        treatment: Optional[str] = None,
    ) -> None:
        nonlocal issue_counter
        issue_counter += 1
        issues.append({
            "id": f"ISSUE-{issue_counter:03d}",
            "category": category,
            "severity": severity,  # "critical", "warning", "info"
            "description": description,
            "page": page,
            "object_id": object_id,
            "evidence_image": evidence_image,
            "treatment": treatment or "pending_review",
        })

    # ==================== 1. 证据留存度 (evidence_retention) ====================
    source_page_count = doc_dict.get("source_page_count") or doc_dict.get("page_count", 0)
    requested_pages = doc_dict.get("requested_pages") or []
    processed_pages = doc_dict.get("processed_pages") or []
    successful_pages = doc_dict.get("successful_pages") or []
    failed_pages = doc_dict.get("failed_pages") or []
    blank_pages = doc_dict.get("blank_pages") or []

    # 检查缺页
    missing_pages = [p for p in requested_pages if p not in processed_pages and p not in blank_pages]
    if missing_pages:
        for mp in missing_pages:
            add_issue(
                category="evidence_retention",
                severity="critical",
                description=f"请求的物理第 {mp} 页未在处理页集合中",
                page=mp,
                treatment="mark_fidelity_degraded",
            )
    if failed_pages:
        for fp in failed_pages:
            add_issue(
                category="evidence_retention",
                severity="critical",
                description=f"物理第 {fp} 页解析失败或出现错误",
                page=fp,
                treatment="mark_page_failed",
            )

    # 检查切图保真度（图与公式）
    figures = doc_dict.get("figures") or []
    formulas = doc_dict.get("formulas") or []

    crop_failures = 0
    for fig in figures:
        if fig.get("image_crop_failed") or fig.get("status") == "missing_source_image":
            crop_failures += 1
            add_issue(
                category="evidence_retention",
                severity="warning",
                description=f"插图 {fig.get('id')} 裁剪失败或来源图像丢失",
                page=fig.get("page"),
                object_id=fig.get("id"),
                evidence_image=fig.get("image_path"),
                treatment="fallback_placeholder",
            )

    for f in formulas:
        if f.get("image_crop_failed") or f.get("status") == "missing_source_image":
            crop_failures += 1
            add_issue(
                category="evidence_retention",
                severity="warning",
                description=f"公式 {f.get('id')} 裁剪失败或来源图像丢失",
                page=f.get("page"),
                object_id=f.get("id"),
                evidence_image=f.get("image_path"),
                treatment="fallback_placeholder",
            )

    if out_dir:
        for fig in figures:
            p = fig.get("image_path")
            if p and not fig.get("image_crop_failed"):
                full_p = p if os.path.isabs(p) else os.path.join(out_dir, p)
                if not os.path.isfile(full_p):
                    crop_failures += 1
                    add_issue(
                        category="evidence_retention",
                        severity="warning",
                        description=f"插图 {fig.get('id')} 引用文件在磁盘缺失: {p}",
                        page=fig.get("page"),
                        object_id=fig.get("id"),
                        treatment="missing_disk_image",
                    )
        for f in formulas:
            p = f.get("image_path")
            if p and not f.get("image_crop_failed"):
                full_p = p if os.path.isabs(p) else os.path.join(out_dir, p)
                if not os.path.isfile(full_p):
                    crop_failures += 1
                    add_issue(
                        category="evidence_retention",
                        severity="warning",
                        description=f"公式 {f.get('id')} 引用文件在磁盘缺失: {p}",
                        page=f.get("page"),
                        object_id=f.get("id"),
                        treatment="missing_disk_image",
                    )

    evidence_status = "passed"
    if missing_pages or failed_pages:
        evidence_status = "failed"
    elif crop_failures > 0:
        evidence_status = "needs_review"

    evidence_retention = {
        "status": evidence_status,
        "source_page_count": source_page_count,
        "requested_page_count": len(requested_pages),
        "processed_page_count": len(processed_pages),
        "missing_pages": missing_pages,
        "failed_pages": failed_pages,
        "blank_pages": blank_pages,
        "crop_failures": crop_failures,
    }

    # ==================== 2. 识别还原度 (recognition_quality) ====================
    full_text = doc_dict.get("full_text") or ""
    has_replacement_char = "\ufffd" in full_text

    formula_recog_total = len(formulas)
    formula_succeeded = 0
    formula_needs_review = 0
    formula_failed = 0
    formula_not_run = 0

    for f in formulas:
        r_status = f.get("recognition_status") or "not_run"
        expr = (f.get("expression") or "").strip()
        f_id = f.get("id")
        pno = f.get("page")
        img = f.get("image_path")

        if r_status == "succeeded":
            formula_succeeded += 1
        elif r_status == "needs_review":
            formula_needs_review += 1
            add_issue(
                category="recognition_quality",
                severity="warning",
                description=f"公式 {f_id} 模型识别置信度不足或存在待核标记",
                page=pno,
                object_id=f_id,
                evidence_image=img,
                treatment="flag_for_review",
            )
        elif r_status == "failed":
            formula_failed += 1
            add_issue(
                category="recognition_quality",
                severity="critical",
                description=f"公式 {f_id} 识别失败",
                page=pno,
                object_id=f_id,
                evidence_image=img,
                treatment="record_failure",
            )
        else:
            formula_not_run += 1

        if not expr and r_status != "not_run":
            add_issue(
                category="recognition_quality",
                severity="critical",
                description=f"公式 {f_id} 表达式为空",
                page=pno,
                object_id=f_id,
                evidence_image=img,
                treatment="empty_expression",
            )

    recog_status = "passed"
    if formula_failed > 0 or has_replacement_char:
        recog_status = "failed"
    elif formula_needs_review > 0:
        recog_status = "needs_review"
    elif formula_not_run == formula_recog_total and formula_recog_total > 0:
        recog_status = "not_reviewed"

    recognition_quality = {
        "status": recog_status,
        "full_text_length": len(full_text),
        "has_replacement_char": has_replacement_char,
        "formula_counts": {
            "total": formula_recog_total,
            "succeeded": formula_succeeded,
            "needs_review": formula_needs_review,
            "failed": formula_failed,
            "not_run": formula_not_run,
        },
    }

    # ==================== 3. 结构完整度 (structure_integrity) ====================
    tables = doc_dict.get("tables") or []
    table_failed = 0
    table_needs_review = 0
    table_passed = 0

    for t in tables:
        t_id = t.get("id")
        pno = t.get("page")
        q = t.get("quality") or {}
        st = q.get("status")
        flags = q.get("flags") or []

        if st == "fail":
            table_failed += 1
            add_issue(
                category="structure_integrity",
                severity="critical",
                description=f"表格 {t_id} (第 {pno} 页) 结构质量不合格: {','.join(flags)}",
                page=pno,
                object_id=t_id,
                treatment="fallback_to_image",
            )
        elif st in ("needs_review", "warn"):
            table_needs_review += 1
            add_issue(
                category="structure_integrity",
                severity="warning",
                description=f"表格 {t_id} (第 {pno} 页) 存在结构或文字风险: {','.join(flags)}",
                page=pno,
                object_id=t_id,
                treatment="flag_for_review",
            )
        else:
            table_passed += 1

    struct_status = "passed"
    if table_failed > 0:
        struct_status = "failed"
    elif table_needs_review > 0:
        struct_status = "needs_review"

    structure_integrity = {
        "status": struct_status,
        "table_counts": {
            "total": len(tables),
            "passed": table_passed,
            "needs_review": table_needs_review,
            "failed": table_failed,
        },
        "section_count": len(doc_dict.get("sections") or []),
    }

    # ==================== 4. 验证审计度 (verification_audit) ====================
    verif_status = "not_reviewed"
    verif_scope = "none"
    audit_details: Dict[str, Any] = {}

    if annotations and isinstance(annotations, dict):
        verif_scope = annotations.get("scope", "key_elements")
        annotated_formulas = annotations.get("formulas") or []
        annotated_tables = annotations.get("tables") or []

        # S-01: 校验源件哈希与标注确认状态
        annot_sha256 = annotations.get("source_sha256")
        doc_sha256 = doc_dict.get("source_sha256")
        if annot_sha256 and doc_sha256 and annot_sha256 != doc_sha256:
            add_issue(
                category="verification_audit",
                severity="critical",
                description=f"标注源摘要 ({annot_sha256[:12]}...) 与输入文档源摘要 ({doc_sha256[:12]}...) 不匹配",
                treatment="reject_annotation_sha_mismatch",
            )
        annot_status = str(annotations.get("status", "")).strip().lower()
        if annot_status in ("draft", "unconfirmed", "pending", "rejected", "provisional"):
            add_issue(
                category="verification_audit",
                severity="critical",
                description=f"标注文件状态为 '{annotations.get('status')}'，未确认或草稿标注不能作为核验放行依据",
                treatment="reject_unconfirmed_annotation",
            )

        verified_formulas = 0
        failed_formulas = 0
        missing_formulas = 0

        # 分式结构解析助手 (CV-01)
        def _clean_latex_escapes(s: str) -> str:
            if not s:
                return ""
            return s.replace("\x0crac", r"\frac").replace("\t", r"\t").replace("\r", r"\r").replace("\n", r"\n")

        def _extract_frac_parts(expr_str: str):
            if not expr_str:
                return None
            cleaned = _clean_latex_escapes(expr_str)
            m = re.search(r"frac\{([^}]+)\}\{([^}]+)\}", cleaned)
            if m:
                return m.group(1).strip(), m.group(2).strip()
            m2 = re.search(r"\(([^()]+)\)\s*/\s*\(?([a-zA-Z0-9_]+)\)?", cleaned)
            if m2:
                return m2.group(1).strip(), m2.group(2).strip()
            return None

        def _get_var_tokens(s):
            cleaned = _clean_latex_escapes(s)
            tokens = re.findall(r"\b([a-zA-Z]+(?:_\{?\d+\}?|\d+)?)\b", cleaned)
            MATH_KEYWORDS = {"frac", "times", "cdot", "div", "left", "right", "mathrm", "textrm", "mathit"}
            return {t.replace("{", "").replace("}", "").replace("_", "") for t in tokens if t.lower() not in MATH_KEYWORDS}

        # 比对公式
        for exp_f in annotated_formulas:
            exp_num = exp_f.get("formula_num", "").strip()
            exp_page = exp_f.get("page")
            exp_tokens = exp_f.get("required_tokens") or exp_f.get("constants") or []

            # 校验标注项自身状态 (S-01)
            item_status = str(exp_f.get("status", "")).strip().lower()
            if item_status in ("draft", "unconfirmed", "rejected"):
                failed_formulas += 1
                add_issue(
                    category="verification_audit",
                    severity="critical",
                    description=f"公式标注项 {exp_num} 自身处于 '{exp_f.get('status')}' 状态，未确认",
                    page=exp_page,
                    object_id=exp_num,
                    treatment="reject_unconfirmed_item",
                )
                continue

            # 在提取的公式中匹配
            matched_f = None
            # 1. 优先完全匹配 formula_num 且为 display 公式
            for act_f in formulas:
                act_num = (act_f.get("formula_num") or "").strip()
                if exp_num and exp_num == act_num:
                    matched_f = act_f
                    break
            # 2. 次选包含匹配
            if not matched_f:
                for act_f in formulas:
                    act_num = (act_f.get("formula_num") or "").strip()
                    if exp_num and exp_num in act_num:
                        matched_f = act_f
                        break
            # 3. 兜底按页面匹配（优先含等号或分式的主公式）
            if not matched_f:
                for act_f in formulas:
                    if exp_page and act_f.get("page") == exp_page:
                        expr = act_f.get("latex_raw") or act_f.get("expression") or act_f.get("text") or ""
                        if "=" in expr or r"\frac" in expr or act_f.get("kind") == "display":
                            matched_f = act_f
                            break

            if not matched_f:
                missing_formulas += 1
                add_issue(
                    category="verification_audit",
                    severity="critical",
                    description=f"确认标注的公式 {exp_num} (第 {exp_page} 页) 在输出中缺失",
                    page=exp_page,
                    object_id=exp_num,
                    treatment="missing_annotated_object",
                )
            else:
                expr_text = (matched_f.get("expression") or "").strip()
                raw_text = (matched_f.get("latex_raw") or "").strip()
                combined = f"{expr_text} {raw_text}"
                clean_act = combined.replace(r"\%", "%").replace(r"\ ", "").replace(" ", "")
                clean_act_nobrace = clean_act.replace("{", "").replace("}", "")
                token_missing = []
                for tok in exp_tokens:
                    clean_tok = tok.replace(r"\%", "%").replace(r"\ ", "").replace(" ", "")
                    clean_tok_nobrace = clean_tok.replace("{", "").replace("}", "")
                    if clean_tok not in clean_act and clean_tok_nobrace not in clean_act_nobrace:
                        token_missing.append(tok)

                # CV-01: 校验分式分子分母与关键元素结构
                formula_struct_error = None
                exp_frac = _extract_frac_parts(exp_f.get("expression_latex") or "") or _extract_frac_parts(exp_f.get("expression_ascii") or "")
                act_frac = _extract_frac_parts(raw_text) or _extract_frac_parts(expr_text)

                if exp_frac and act_frac:
                    exp_num_part, exp_den_part = exp_frac
                    act_num_part, act_den_part = act_frac

                    exp_num_vars = _get_var_tokens(exp_num_part)
                    exp_den_vars = _get_var_tokens(exp_den_part)
                    act_num_vars = _get_var_tokens(act_num_part)
                    act_den_vars = _get_var_tokens(act_den_part)

                    # 检查分子与分母变量是否颠倒（例如本应在分母的 m_2 出现在分子，而 m_1 跑到了分母）
                    if (exp_num_vars and exp_den_vars) and (act_num_vars and act_den_vars):
                        den_in_num = exp_den_vars.intersection(act_num_vars) - exp_num_vars
                        num_in_den = exp_num_vars.intersection(act_den_vars) - exp_den_vars
                        if den_in_num or num_in_den:
                            inverted = list(den_in_num.union(num_in_den))
                            formula_struct_error = f"分式分子与分母颠倒或变量位置错误: 涉及变量 {inverted}"

                if token_missing or formula_struct_error:
                    failed_formulas += 1
                    err_msgs = []
                    if token_missing:
                        err_msgs.append(f"缺少关键元素: {', '.join(token_missing)}")
                    if formula_struct_error:
                        err_msgs.append(formula_struct_error)
                    add_issue(
                        category="verification_audit",
                        severity="critical",
                        description=f"公式 {exp_num} 核验失败: {'; '.join(err_msgs)}",
                        page=exp_page,
                        object_id=exp_num,
                        evidence_image=matched_f.get("image_path"),
                        treatment="formula_token_mismatch",
                    )
                else:
                    verified_formulas += 1

        # 比对表格关键特征
        verified_tables = 0
        failed_tables = 0
        for exp_t in annotated_tables:
            exp_tid = exp_t.get("id") or exp_t.get("case_id")
            exp_pno = exp_t.get("page")

            # 校验标注项自身状态 (S-01)
            item_status = str(exp_t.get("status", "")).strip().lower()
            if item_status in ("draft", "unconfirmed", "rejected"):
                failed_tables += 1
                add_issue(
                    category="verification_audit",
                    severity="critical",
                    description=f"表格标注项 {exp_tid} 自身处于 '{exp_t.get('status')}' 状态，未确认",
                    page=exp_pno,
                    object_id=exp_tid,
                    treatment="reject_unconfirmed_item",
                )
                continue

            req_rowspan = exp_t.get("required_rowspan")
            if not req_rowspan and exp_t.get("spans"):
                sp = exp_t["spans"][0]
                req_rowspan = {
                    "cell": sp.get("text_snippet") or "检验方法",
                    "rowspan": sp.get("rowspan", 2)
                }
            req_indicators = exp_t.get("required_indicator_count")
            if not req_indicators:
                if exp_t.get("indicators"):
                    req_indicators = len(exp_t["indicators"])
                elif exp_t.get("row_count"):
                    req_indicators = exp_t.get("row_count")

            matched_t = None
            # 优先根据表题、表号匹配
            exp_t_title = exp_t.get("title") or exp_t.get("case_id") or ""
            exp_num_m = re.search(r"表\s*(\d+)", exp_t_title)
            exp_num = exp_num_m.group(1) if exp_num_m else ""

            for act_t in tables:
                if act_t.get("page") == exp_pno:
                    act_title = act_t.get("title") or ""
                    act_num_m = re.search(r"表\s*(\d+)", act_title)
                    act_num = act_num_m.group(1) if act_num_m else ""
                    if exp_num and act_num and exp_num == act_num:
                        matched_t = act_t
                        break
                    if exp_t_title and act_title and (exp_t_title in act_title or act_title in exp_t_title):
                        matched_t = act_t
                        break

            if not matched_t:
                for act_t in tables:
                    if act_t.get("page") == exp_pno:
                        matched_t = act_t
                        break

            if not matched_t:
                failed_tables += 1
                add_issue(
                    category="verification_audit",
                    severity="critical",
                    description=f"标注表格 {exp_tid} (第 {exp_pno} 页) 未找到匹配项",
                    page=exp_pno,
                    object_id=exp_tid,
                )
            else:
                t_ok = True
                if req_rowspan:
                    # 检查源单元格或结构中是否有对应的 rowspan
                    cells = (matched_t.get("structure") or {}).get("cells") or []
                    cell_text = req_rowspan.get("cell", "")
                    target_span = req_rowspan.get("rowspan", 1)
                    has_span = any(
                        (cell_text in c.get("text", "") or ("检验方法" in cell_text and "检验方法" in c.get("text", "")))
                        and c.get("rowspan", 1) >= target_span
                        for c in cells
                    )
                    if not has_span:
                        t_ok = False
                        add_issue(
                            category="verification_audit",
                            severity="critical",
                            description=f"表格 {exp_tid} 未恢复 {cell_text} 的 rowspan={target_span} 合并结构",
                            page=exp_pno,
                            object_id=exp_tid,
                            treatment="missing_rowspan",
                        )

                if req_indicators:
                    row_count = len(matched_t.get("rows") or [])
                    if row_count < req_indicators:
                        t_ok = False
                        add_issue(
                            category="verification_audit",
                            severity="critical",
                            description=f"表格 {exp_tid} 指标行数 ({row_count}) 小于预期 ({req_indicators})",
                            page=exp_pno,
                            object_id=exp_tid,
                            treatment="indicator_count_shortage",
                        )

                # CV-01: 表格指标明细逐项校验 (数值、操作符、检验方法)
                if exp_t.get("indicators"):
                    act_rows = matched_t.get("rows") or []
                    for ind in exp_t["indicators"]:
                        ind_idx = ind.get("index", 1)
                        ind_name = ind.get("name", "")
                        exp_val = str(ind.get("value", "")).strip()
                        exp_op = str(ind.get("op", "")).strip()
                        exp_method = str(ind.get("method", "")).strip()

                        target_row = None
                        if 1 <= ind_idx <= len(act_rows):
                            target_row = act_rows[ind_idx - 1]

                        if not target_row:
                            t_ok = False
                            add_issue(
                                category="verification_audit",
                                severity="critical",
                                description=f"表格 {exp_tid} 缺少第 {ind_idx} 项指标 '{ind_name}' 对应数据行",
                                page=exp_pno,
                                object_id=exp_tid,
                                treatment="indicator_row_missing",
                            )
                            continue

                        row_text = " ".join(str(c) for c in target_row)
                        row_cell_2 = str(target_row[2]) if len(target_row) > 2 else ""

                        mismatch_errors = []
                        # 1. 数值比对
                        if exp_val:
                            clean_exp_val = exp_val.replace(" ", "").replace("～", "~")
                            clean_row_text = row_text.replace(" ", "").replace("～", "~")
                            if clean_exp_val not in clean_row_text:
                                try:
                                    f_exp = float(clean_exp_val)
                                    row_nums = [float(x) for x in re.findall(r"\d+(?:\.\d+)?", row_text)]
                                    if not any(abs(rn - f_exp) < 1e-5 for rn in row_nums):
                                        mismatch_errors.append(f"数值错误: 预期 '{exp_val}'")
                                except ValueError:
                                    mismatch_errors.append(f"数值错误: 预期 '{exp_val}'")

                        # 2. 运算符比对（≥ 与 ≤ 互斥，严禁颠倒）
                        if exp_op:
                            if exp_op == "≥":
                                if "≤" in row_text and "≥" not in row_text:
                                    mismatch_errors.append("运算符颠倒: 预期 '≥', 实际为 '≤'")
                                elif "≥" not in row_text and ">=" not in row_text:
                                    mismatch_errors.append("缺少预期运算符 '≥'")
                            elif exp_op == "≤":
                                if "≥" in row_text and "≤" not in row_text:
                                    mismatch_errors.append("运算符颠倒: 预期 '≤', 实际为 '≥'")
                                elif "≤" not in row_text and "<=" not in row_text:
                                    mismatch_errors.append("缺少预期运算符 '≤'")

                        # 3. 检验方法比对 (如 附录A中A.4)
                        if exp_method:
                            m_meth = re.search(r"[A-Za-z]\.?\d+", exp_method)
                            clean_exp_meth = m_meth.group(0) if m_meth else exp_method
                            if clean_exp_meth not in row_text:
                                mismatch_errors.append(f"检验方法错误: 预期 '{exp_method}', 实际为 '{row_cell_2}'")

                        if mismatch_errors:
                            t_ok = False
                            add_issue(
                                category="verification_audit",
                                severity="critical",
                                description=f"表格 {exp_tid} 指标 '{ind_name}' 校验不通过: {'; '.join(mismatch_errors)}",
                                page=exp_pno,
                                object_id=exp_tid,
                                treatment="indicator_semantic_mismatch",
                            )

                if t_ok:
                    verified_tables += 1
                else:
                    failed_tables += 1

        audit_details = {
            "annotated_formula_count": len(annotated_formulas),
            "verified_formula_count": verified_formulas,
            "failed_formula_count": failed_formulas,
            "missing_formula_count": missing_formulas,
            "annotated_table_count": len(annotated_tables),
            "verified_table_count": verified_tables,
            "failed_table_count": failed_tables,
        }

        if failed_formulas > 0 or missing_formulas > 0 or failed_tables > 0:
            verif_status = "failed"
        elif verified_formulas > 0 or verified_tables > 0:
            verif_status = "passed"
        else:
            verif_status = "needs_review"

    verification_audit = {
        "status": verif_status,
        "scope": verif_scope,
        "details": audit_details,
    }

    # ==================== 汇总整体结论 ====================
    critical_issues = sum(1 for iss in issues if iss["severity"] == "critical")
    warning_issues = sum(1 for iss in issues if iss["severity"] == "warning")
    info_issues = sum(1 for iss in issues if iss["severity"] == "info")

    if critical_issues > 0 or evidence_status == "failed" or verif_status == "failed":
        overall_status = "failed"
    elif warning_issues > 0 or evidence_status == "needs_review" or recog_status == "needs_review" or struct_status == "needs_review" or verif_status == "needs_review":
        overall_status = "needs_review"
    elif verif_status == "passed":
        overall_status = "passed"
    else:
        overall_status = "not_reviewed"

    # 源清单对象数统计
    source_inv_count = None
    if annotations and "source_inventory_count" in annotations:
        source_inv_count = annotations["source_inventory_count"]

    report = {
        "report_version": "1.0",
        "generated_at": now_iso,
        "source_sha256": doc_dict.get("source_sha256", ""),
        "source_file": doc_dict.get("source_file", ""),
        "source_page_count": source_page_count,
        "requested_pages": requested_pages,
        "processed_pages": processed_pages,
        "summary": {
            "overall_status": overall_status,
            "verification_scope": verif_scope,
            "total_issues": len(issues),
            "issues_by_severity": {
                "critical": critical_issues,
                "warning": warning_issues,
                "info": info_issues,
            },
        },
        "dimensions": {
            "evidence_retention": evidence_retention,
            "recognition_quality": recognition_quality,
            "structure_integrity": structure_integrity,
            "verification_audit": verification_audit,
        },
        "object_counts": {
            "source_inventory": source_inv_count,
            "tables_detected": len(tables),
            "formulas_detected": len(formulas),
            "figures_detected": len(figures),
            "issues_count": len(issues),
        },
        "execution_meta": execution_meta or {},
        "issues": issues,
    }
    return report


def save_conversion_quality_report(report: Dict[str, Any], out_dir: str) -> str:
    """原子写入 quality_report.json 到指定输出目录。"""
    os.makedirs(out_dir, exist_ok=True)
    report_path = os.path.join(out_dir, "quality_report.json")
    tmp_path = report_path + f".tmp.{os.getpid()}_{int(time.time() * 1000)}"
    with open(tmp_path, "w", encoding="utf-8") as f:
        json.dump(report, f, ensure_ascii=False, indent=2)
        f.flush()
        os.fsync(f.fileno())
    os.replace(tmp_path, report_path)
    return report_path
