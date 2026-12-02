# -*- coding: utf-8 -*-
"""
run_all：一键全流程编排（单 Agent 串联所有 Skill）。

流程：
  1. parse_standard   解析 → intermediate.json
  2. extract_indicators 抽指标 → indicators.json
  3. store_indicators  入库
  4. check_compliance  规范性体检 → compliance_report.json
  5. report            汇总 → 体检报告 Markdown

用法：
  python scripts/run_all.py <pdf> [--doc-id ID] [--pages 1-30] [--engine paddle]
"""
import argparse
import json
import os
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
SKILLS = ROOT / "skills"

# 继承 batch 下发的地址空间上限，防止 OCR 子进程把整机吃光
try:
    from corelib.mem_limit import apply_address_space_limit_gb
    _mem = apply_address_space_limit_gb()
    if _mem:
        print(f"[mem-limit] run_all RLIMIT_AS≤{_mem:g}GiB", flush=True)
except Exception:
    pass


def run(cmd):
    print(f"\n$ {' '.join(str(c) for c in cmd)}", flush=True)
    env = os.environ.copy()
    existing_pp = env.get("PYTHONPATH", "")
    env["PYTHONPATH"] = f"{ROOT}:{existing_pp}" if existing_pp else str(ROOT)
    r = subprocess.run([sys.executable] + [str(c) for c in cmd],
                       cwd=str(ROOT), env=env, capture_output=False)
    return r.returncode


def parse_pages_range(s):
    """'1-30' -> (1,30)；单数 '5' -> (5,5)。"""
    if not s:
        return None, None
    if "-" in s:
        a, b = s.split("-", 1); return int(a), int(b)
    v = int(s); return v, v


def _build_parse_quality_section(inter):
    """生成"解析质量"报告章节（M6）。返回 markdown 行列表；无证据时返回 []。"""
    profile = inter.get("parse_profile") or {}
    pages = inter.get("pages") or []
    tables = inter.get("tables") or []
    if not profile and not pages and not tables:
        return []

    out = ["## 二、解析质量（解析层证据链）", ""]
    # 文档画像
    out.append(f"- 文档类型：**{profile.get('pdf_type','未知')}** ｜ "
               f"默认 {profile.get('default_dpi','?')}dpi / 兜底 {profile.get('fallback_dpi','?')}dpi ｜ "
               f"引擎 {profile.get('engine','?')}")
    out.append(f"- 总页数：{profile.get('page_count', len(pages))} ｜ "
               f"扫描页：{profile.get('scanned_page_count', 0)} ｜ "
               f"质量门控：{'开启' if profile.get('quality_gate_enabled') else '关闭'}")

    # 预处理策略摘要
    from collections import Counter
    strat = Counter(p.get("preprocess_strategy") for p in pages if p.get("preprocess_strategy"))
    if strat:
        strat_str = "、".join(f"{k}×{v}" for k, v in strat.items())
        out.append(f"- 预处理策略分布：{strat_str}")

    # 回退（高DPI/视觉）触发统计
    fb_pages = [p for p in pages if p.get("fallback_attempts")]
    if fb_pages:
        out.append(f"- 触发页级兜底（高DPI等）的页：{[p['page'] for p in fb_pages[:20]]}")

    # 低质量页
    low_pages = []
    for p in pages:
        oq = p.get("ocr_quality") or {}
        flags = oq.get("flags") or []
        if flags or (isinstance(oq.get("overall"), (int, float)) and oq["overall"] < 70):
            low_pages.append((p.get("page"), oq.get("overall"), flags))
    if low_pages:
        out.append("")
        out.append("**低质量页**：")
        for pno, ov, flags in low_pages[:20]:
            out.append(f"- p{pno}：overall={ov} flags={flags}")
    out.append("")

    # 表格质量
    if tables:
        tq = [((t.get("quality") or {}), t) for t in tables]
        n_pass = sum(1 for q, _ in tq if q.get("status") == "pass")
        n_warn = sum(1 for q, _ in tq if q.get("status") == "warn")
        n_fail = sum(1 for q, _ in tq if q.get("status") in ("fail", "needs_review"))
        out.append(f"- 表格质量：✓pass {n_pass} / ⚠warn {n_warn} / ✗fail+待核 {n_fail}（共 {len(tables)} 张）")
        # 修复动作汇总
        from contracts.intermediate import Table
        all_repairs = Counter()
        for t in tables:
            tbl = Table.model_validate(t)
            for a in tbl.structure.repair_applied:
                all_repairs[a.value] += 1
        if all_repairs:
            out.append(f"- 表格修复动作：{dict(all_repairs)}")
        # 兜底尝试汇总
        all_fb = Counter()
        for t in tables:
            tbl = Table.model_validate(t)
            if tbl.fallback:
                for a in tbl.fallback.attempts:
                    all_fb[str(a)] += 1
        if all_fb:
            out.append(f"- 兜底尝试：{dict(all_fb)}")

        # 失败/待核表格清单
        bad = [(t.get("id"), t.get("title", "")[:24], t.get("page"),
                (t.get("quality") or {}).get("score"),
                (t.get("quality") or {}).get("status"),
                (t.get("quality") or {}).get("flags"),
                (t.get("quality") or {}).get("evidence"))
               for t in tables if (t.get("quality") or {}).get("status") in ("fail", "needs_review", "warn")]
        if bad:
            out.append("")
            out.append("**需关注表格**（warn/fail/待核，按质量排序）：")
            out.append("")
            out.append("| 表 | 表题 | 页 | 分数 | 状态 | flags | 证据 |")
            out.append("|----|------|----|----|------|-------|------|")
            for tid, ttl, pg, sc, st, fl, ev in sorted(bad, key=lambda x: x[3] or 0):
                ev_str = "；".join(ev[:2]) if ev else ""
                out.append(f"| {tid} | {ttl} | p{pg} | {sc} | {st} | {','.join(fl or [])} | {ev_str} |")
            out.append("")

        # 人工复核建议
        review = [t for t in tables if (t.get("quality") or {}).get("status") == "needs_review"]
        if review:
            out.append("**人工复核建议**：以下表格无法可靠自动修复，已标记 needs_review，"
                       "未进入指标抽取，请人工核对原图后回填：")
            for t in review[:20]:
                q = t.get("quality") or {}
                out.append(f"- {t.get('id')} {t.get('title','')[:30]} （p{t.get('page','')}，"
                           f"flags={q.get('flags')}）")
            out.append("")
    out.append("")
    return out


def _build_ocr_baseline_section(out_dir):
    path = os.path.join(out_dir, "ocr_baseline.json")
    if not os.path.exists(path):
        return []
    data = json.load(open(path, encoding="utf-8"))
    lines = ["## 三、OCR 能力基线", ""]
    lines.append(f"- 结论：`{data.get('conclusion')}`")
    lines.append(f"- 期望结论：`{data.get('expected_conclusion', '')}`")
    lines.append(f"- 页面证据完整：`{data.get('page_artifacts_ok')}`")
    if data.get("fallback_pages"):
        lines.append(f"- 页级兜底页：{data.get('fallback_pages')}")
    cases = data.get("cases") or []
    if cases:
        lines += ["", "| case | 状态 | 分数 | 关键单元格 | flags |", "|------|------|------|------------|-------|"]
        for item in cases:
            lines.append(
                f"| {item.get('case_id')} | {item.get('status')} | {item.get('score')} | "
                f"{item.get('key_cells_ok')} | {','.join(item.get('flags') or [])} |"
            )
    lines.append("")
    return lines


def build_report(doc_id, out_dir):
    """汇总各 JSON → Markdown 体检报告。"""
    indicators = json.load(open(os.path.join(out_dir, "indicators.json"), encoding="utf-8"))
    compliance = json.load(open(os.path.join(out_dir, "compliance_report.json"), encoding="utf-8"))
    inter_path = os.path.join(out_dir, "intermediate.json")
    admission_path = os.path.join(out_dir, "extraction_admission.json")
    admission = None
    admission_evidence_invalid = False
    if os.path.exists(admission_path):
        try:
            with open(admission_path, encoding="utf-8") as handle:
                admission = json.load(handle)
            if not isinstance(admission, dict):
                admission = None
                admission_evidence_invalid = True
            else:
                decision = admission.get("decision")
                storage = admission.get("storage")
                reasons = decision.get("reasons") if isinstance(decision, dict) else None
                storage_count = storage.get("count") if isinstance(storage, dict) else None
                if (
                    not isinstance(decision, dict)
                    or not isinstance(decision.get("status"), str)
                    or not isinstance(reasons, list)
                    or not all(isinstance(reason, str) for reason in reasons)
                    or not isinstance(storage, dict)
                    or not isinstance(storage.get("state"), str)
                    or isinstance(storage_count, bool)
                    or not isinstance(storage_count, int)
                ):
                    admission = None
                    admission_evidence_invalid = True
        except (OSError, UnicodeDecodeError, json.JSONDecodeError):
            admission_evidence_invalid = True

    lines = [f"# 企业标准体检报告", "", f"**标准编号**：{doc_id}  ",
             f"**体检时间**：{compliance.get('checked_at','')}  ", ""]

    inter = None
    if os.path.exists(inter_path):
        inter = json.load(open(inter_path, encoding="utf-8"))
        from skills.parse_standard.cover_meta import enrich_intermediate_cover
        inter = enrich_intermediate_cover(inter, out_dir)
        meta = inter.get("meta") or {}
        cover_lines = []
        if meta.get("standard_number"):
            cover_lines.append(f"**封面标准号**：{meta['standard_number']}")
        if meta.get("ics"):
            cover_lines.append(f"**ICS**：{meta['ics']}")
        if meta.get("ccs"):
            cover_lines.append(f"**CCS**：{meta['ccs']}")
        if meta.get("title"):
            cover_lines.append(f"**标准名称**：{meta['title']}")
        if meta.get("issuing_org"):
            cover_lines.append(f"**发布单位**：{meta['issuing_org']}")
        dates = []
        if meta.get("publish_date"):
            dates.append(f"发布 {meta['publish_date']}")
        if meta.get("implement_date"):
            dates.append(f"实施 {meta['implement_date']}")
        if dates:
            cover_lines.append(f"**日期**：{' ｜ '.join(dates)}")
        if cover_lines:
            lines += ["## 封面信息", ""] + cover_lines + [""]

    # 规范性体检
    summary = compliance.get("summary", {})
    lines += ["## 一、规范性体检", "",
              f"结果统计：✓通过 {summary.get('pass',0)} · ⚠警告 {summary.get('warn',0)} · "
              f"✗不通过 {summary.get('fail',0)} · ?待人工核 {summary.get('needs_review',0)}", ""]
    lines += ["| 规则 | 结果 | 说明 |", "|------|------|------|"]
    for r in compliance["results"]:
        flag = {"pass": "✓通过", "warn": "⚠警告", "fail": "✗不通过", "needs_review": "?待核"}[r["status"]]
        lines.append(f"| {r['rule_id']} | {flag} | {r['message']} |")
    lines.append("")

    # 解析质量（M6）：读 intermediate.json 的 parse_profile / pages / tables[].quality
    if inter is not None:
        pq_lines = _build_parse_quality_section(inter)
        if pq_lines:
            lines += pq_lines

        baseline_lines = _build_ocr_baseline_section(out_dir)
        if baseline_lines:
            lines += baseline_lines

    # 指标体检
    inds = indicators.get("indicators", [])
    if admission_evidence_invalid:
        indicator_summary = f"共抽取 **{len(inds)}** 条指标；准入证据无效，入库记录：`unknown`（? 条）。"
    elif admission is None:
        indicator_summary = f"共抽取 **{len(inds)}** 条指标；入库记录：`legacy_unrecorded`（未知）。"
    else:
        storage = admission.get("storage") or {}
        indicator_summary = (f"共抽取 **{len(inds)}** 条指标；已记录入库结果："
                             f"`{storage.get('state', '未知')}`（{storage.get('count', '?')} 条）。")
    lines += ["## 二、指标体检（已抽取技术指标）", "", indicator_summary, ""]
    if inds:
        lines += ["| 指标名 | 值 | 单位 | 比较符 | 下限 | 上限 | 试验方法 | 来源 | 章节 |",
                  "|--------|----|------|--------|------|------|----------|------|------|"]
        for i in inds:
            lines.append(f"| {i['indicator_name']} | {i['value']} | {i['unit']} | {i['op']} | "
                         f"{i['lower']} | {i.get('upper','')} | {i.get('test_method','')} | "
                         f"{i['source_type']} | {i.get('section','')} |")
    lines.append("")

    if admission_evidence_invalid:
        lines += ["## 指标入库准入", "",
                  "- 决定：`evidence_invalid`",
                  "- 已记录入库结果：`unknown`（? 条）",
                  "- 原因：`evidence_invalid`",
                  f"- 证据：`{os.path.relpath(admission_path, out_dir)}`", ""]
    elif admission is not None:
        decision = admission.get("decision") or {}
        storage = admission.get("storage") or {}
        reasons = decision.get("reasons") or []
        lines += ["## 指标入库准入", "",
                  f"- 决定：`{decision.get('status', '未知')}`",
                  f"- 已记录入库结果：`{storage.get('state', '未知')}`（{storage.get('count', '?')} 条）",
                  f"- 原因：{', '.join(f'`{reason}`' for reason in reasons) or '无'}",
                  f"- 证据：`{os.path.relpath(admission_path, out_dir)}`", ""]

    # 需人工复核项
    review = [r for r in compliance["results"] if r["status"] in ("fail", "warn", "needs_review")]
    if review:
        lines += ["## 三、需人工复核项", ""]
        for r in review:
            lines.append(f"- **{r['rule_id']}** {r['message']}")
        lines.append("")

    # 水印/页眉页脚标注（打标签，未删除原文）
    wm_path = os.path.join(out_dir, "watermarks.json")
    wm_secs = []
    trunc_secs = []
    if inter is not None:
        def _walk(ns):
            for n in ns:
                if n.get("is_watermark"):
                    wm_secs.append(n)
                if n.get("title_may_be_truncated"):
                    trunc_secs.append(n)
                _walk(n.get("children", []))
        _walk(inter.get("sections", []))
    if os.path.exists(wm_path) or wm_secs:
        lines += ["## 四、水印 / 页眉页脚标注（已标记，原文保留）", ""]
        lines += ["> 以下内容被识别为水印或页眉页脚嫌疑，已打 `is_watermark` 标签但**未删除**，"
                  "供人工确认。下游体检默认忽略标记项。", ""]
        if os.path.exists(wm_path):
            sigs = json.load(open(wm_path, encoding="utf-8"))
            lines += [f"检测到 **{len(sigs)}** 个跨页重复签名：", "",
                      "| 嫌疑文本 | 出现页数 | 纵向位置 | 倾斜角 |", "|----------|----------|----------|--------|"]
            for s in sigs:
                tilt = f"{s.get('angle',0)}°" if abs(s.get('angle', 0)) > 5 else "无"
                lines.append(f"| {s['text']} | {s.get('freq','')} 页 | y≈{s.get('approx_cy','')} | {tilt} |")
            lines.append("")
        if wm_secs:
            lines += ["被标记为水印的章节/段落：", ""]
            for n in wm_secs[:20]:
                lines.append(f"- §{n.get('number','-')} {n.get('title','')[:40]} （原因：{n.get('watermark_reason','')}）")
            lines.append("")

    # 标题完整性核对（可能被版面框截断的短标题）
    if trunc_secs:
        lines += ["## 五、标题完整性核对（疑似截断，请人工确认）", ""]
        lines += ["> 以下标题过短，可能因版面分割被截断。请对照原文核对完整标题。", ""]
        for n in trunc_secs[:20]:
            lines.append(f"- §{n.get('number','-')} 「{n.get('title','')}」 （p{n.get('page','')}）")
        lines.append("")

    # OCR审核结果（审核Agent①，视觉逐页）
    ocr_audit_path = os.path.join(out_dir, "ocr_audit.json")
    if os.path.exists(ocr_audit_path):
        oa = json.load(open(ocr_audit_path, encoding="utf-8"))
        s = oa.get("summary", {})
        lines += [f"## 六、OCR审核结果（审核Agent①·视觉逐页）", "",
                  f"平均一致性：**{s.get('avg_consistency','?')}/100** ｜ "
                  f"通过 {s.get('pass_pages',0)}/{s.get('total_pages',0)} 页", ""]
        low = s.get("low_quality_pages", [])
        if low:
            lines += [f"⚠ 低质量页（需人工复核）：{low}", ""]
        # 列出有 fail 项的页
        fail_pages = []
        for pg in oa.get("pages", []):
            fails = [it for it in pg.get("items", []) if it.get("status") == "fail"]
            if fails:
                fail_pages.append((pg.get("page"), fails))
        if fail_pages:
            lines += ["**有问题页明细**：", ""]
            for pno, fails in fail_pages[:10]:
                lines.append(f"- **p{pno}**：" + "；".join(f"{f.get('check')}({f.get('evidence','')[:30]})" for f in fails))
            lines.append("")

    # 提取审核结果（审核Agent②，文本模型）
    ext_audit_path = os.path.join(out_dir, "extract_audit.json")
    if os.path.exists(ext_audit_path):
        ea = json.load(open(ext_audit_path, encoding="utf-8"))
        res = ea.get("result", {})
        lines += [f"## 七、提取审核结果（审核Agent②·文本模型）", "",
                  f"提取质量评分：**{res.get('overall_quality','?')}/100**", ""]
        for it in res.get("items", []):
            flag = {"pass": "✓", "warn": "⚠", "fail": "✗", "na": "-"}.get(it.get("status"), "?")
            lines.append(f"- {flag} **{it.get('check')}**：{it.get('evidence','')[:60]}")
        missing = res.get("missing_indicators", [])
        wrong = res.get("wrong_indicators", [])
        if missing:
            lines.append(f"\n**漏抽指标**：{missing[:10]}")
        if wrong:
            lines.append(f"**误抽项**：{wrong[:10]}")
        lines.append("")

    report_path = os.path.join(out_dir, "体检报告.md")
    with open(report_path, "w", encoding="utf-8") as f:
        f.write("\n".join(lines))
    return report_path


def build_parser():
    ap = argparse.ArgumentParser(description="企业标准体检 一键全流程（双段双审）")
    ap.add_argument("pdf", nargs="?", help="PDF 文件路径（stage2可省略）")
    ap.add_argument("--doc-id", default="")
    ap.add_argument("--out", default="")
    ap.add_argument("--pages", default="", help="页范围，如 1-30")
    ap.add_argument("--engine", choices=["paddle", "vision"], default="paddle")
    ap.add_argument("--extract-engine", choices=["llm", "regex"], default="regex",
                    help="第②段提取引擎：llm=大模型读md / regex=正则读json(默认)")
    ap.add_argument("--stage", choices=["1", "2", "all"], default="all",
                    help="运行阶段：1=OCR+审核① / 2=提取+审核② / all=两段串(默认)")
    ap.add_argument("--task", choices=["all", "convert"], default="all",
                    help="任务模式：convert=仅执行PDF转写 / all=转写+提取体检入库全流程(默认)")
    ap.add_argument("--no-audit", action="store_true", help="跳过两个审核Agent")
    ap.add_argument("--strict-audit", action="store_true", help="严格审核模式：审核未通过直接失败中断")
    ap.add_argument("--strict", action="store_true", help="严格保真模式：导出降级或排版失败时直接中断")
    ap.add_argument("--formula-mode", choices=["off", "auto", "required"], default="auto",
                    help="公式识别模式: off=关闭 / auto=自动(有模型则启用) / required=必须启用")
    ap.add_argument("--formula-model-dir", default=None, help="公式识别模型本地权重目录")
    ap.add_argument("--annotations", default=None, help="人工确认标注文件路径")
    ap.add_argument("--require-verified", action="store_true", help="要求必须达到已核验(verified)状态，否则返回退出码 2")
    return ap


def _failure_return_code(result):
    return result if isinstance(result, int) and not isinstance(result, bool) and result != 0 else 1


def main(argv=None, *, run_command=run):
    args = build_parser().parse_args(argv)

    if args.task == "convert" and args.stage == "2":
        print("[error] 参数冲突：--task convert 为 PDF 转写模式，不能指定为仅执行指标提取的 --stage 2", file=sys.stderr)
        return 2

    should_run_stage1 = args.stage in ("1", "all")
    should_run_stage2 = (args.stage in ("2", "all")) and (args.task != "convert")

    from corelib.standard_naming import parse_standard_identity

    # 解析文档身份与输出目录
    ident_source = args.pdf if (args.pdf and not args.doc_id) else (args.doc_id or (args.pdf or ""))
    ident = parse_standard_identity(ident_source)
    doc_id = args.doc_id or ident.std_id
    out_dir = args.out or os.path.join("output", ident.folder_name)

    if should_run_stage1:
        if not args.pdf:
            print("[error] stage1/all 需要 pdf 参数", file=sys.stderr)
            return 1
        os.makedirs(out_dir, exist_ok=True)
        cmd = [str(ROOT / "scripts" / "stage1_ocr.py"), args.pdf,
               "--doc-id", doc_id, "--out", out_dir, "--engine", args.engine]
        if args.pages: cmd += ["--pages", args.pages]
        if args.no_audit: cmd += ["--no-audit"]
        if getattr(args, "strict_audit", False): cmd += ["--strict-audit"]
        if getattr(args, "strict", False): cmd += ["--strict"]
        if getattr(args, "formula_mode", None): cmd += ["--formula-mode", args.formula_mode]
        if getattr(args, "formula_model_dir", None): cmd += ["--formula-model-dir", args.formula_model_dir]
        if getattr(args, "annotations", None): cmd += ["--annotations", args.annotations]
        if getattr(args, "require_verified", False): cmd += ["--require-verified"]
        stage1_returncode = run_command(cmd)
        if stage1_returncode != 0:
            print("[error] stage1 failed; stage2 was not run")
            return _failure_return_code(stage1_returncode)

    if should_run_stage2:
        if not os.path.exists(out_dir):
            print(f"[error] stage2 输出目录不存在: {out_dir}", file=sys.stderr)
            return 1
        cmd = [str(ROOT / "scripts" / "stage2_extract.py"), out_dir,
               "--doc-id", doc_id,
               "--engine", args.extract_engine]
        if args.no_audit: cmd += ["--no-audit"]
        stage2_returncode = run_command(cmd)
        if stage2_returncode != 0:
            print("[error] stage2 failed")
            return _failure_return_code(stage2_returncode)

    if args.stage == "all" and args.task != "convert":
        print(f"\n========== 双段双审全流程完成 ==========")
        print(f"体检报告：{os.path.join(out_dir, '体检报告.md')}")
    elif args.task == "convert" or args.stage == "1":
        print(f"\n========== PDF 转写完成 ==========")
        print(f"Markdown 结果：{os.path.join(out_dir, 'ocr_text.md')}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
