# -*- coding: utf-8 -*-
"""
标准横向对比与防伪核查核心引擎 (Standard Comparator Engine)
"""

import os
import re
import sys
import json
import urllib.request
from pathlib import Path

# 正则表达式用于数值提取与回溯
NUM_PATTERNS = re.compile(r"(\d+(?:\.\d+)?%)|([≥≤><=±]\s*\d+(?:\.\d+)?%?)|(\d+(?:\.\d+)?\s*(?:MPa|L/min|m³|m3|L/次|分))")

def check_ocr_health(port=9102):
    try:
        url = f"http://127.0.0.1:{port}/health"
        req = urllib.request.Request(url, headers={"Content-Type": "application/json"})
        with urllib.request.urlopen(req, timeout=3) as resp:
            data = json.loads(resp.read().decode())
            return data.get("ok", False)
    except Exception:
        return False

def ocr_page(img_path, port=9102):
    url = f"http://127.0.0.1:{port}/v1/predict"
    payload = json.dumps({"image_path": img_path}).encode("utf-8")
    req = urllib.request.Request(url, data=payload, headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=30) as resp:
        res = json.loads(resp.read().decode("utf-8"))
    return res.get("result", {})

def clean_text(val):
    if val is None:
        return ""
    txt = " ".join(str(val).split())
    txt = re.sub(r"<[^>]+>", "", txt)
    return txt.strip()

class StandardDocument:
    """单个标准 PDF 文档解析与语料管理"""
    def __init__(self, pdf_path):
        self.path = pdf_path
        self.filename = os.path.basename(pdf_path)
        self.doc_code = self._extract_code(self.filename)
        self.is_vector = False
        self.pages_text = {}
        self.tables = []
        self.all_text_corpus = ""

    def _extract_code(self, fname):
        m = re.search(r"([A-Z]{2,4}[/_]?[A-Z]?\s*\d+(?:\.\d+)?(?:[-—]\d+)?)", fname)
        if m:
            return m.group(1).replace("_", "/")
        return os.path.splitext(fname)[0]

    def extract_full(self, ocr_port=9102):
        # 1. 优先尝试从已有的 intermediate.json 缓存加载完整数据
        cache_dirs = [Path("result"), Path("output")]
        stem = Path(self.filename).stem
        for cdir in cache_dirs:
            if not cdir.exists():
                continue
            for sub in cdir.iterdir():
                if sub.is_dir() and (stem in sub.name or (self.doc_code and self.doc_code.replace('/', '_') in sub.name)):
                    inter_file = sub / "intermediate.json"
                    if inter_file.exists():
                        try:
                            with open(inter_file, "r", encoding="utf-8") as f:
                                d = json.load(f)
                            self.all_text_corpus = d.get("full_text", "")
                            self.pages_text = {p.get("page_num", i): p.get("text", "") for i, p in enumerate(d.get("pages", []), 1)}
                            # 载入表格
                            for t in d.get("tables", []):
                                rows = t.get("rows", [])
                                if rows:
                                    self.tables.append({
                                        "page": t.get("page_num", 1),
                                        "title": t.get("caption") or f"第 {t.get('page_num', 1)} 页 表格",
                                        "rows": [[clean_text(c) for c in r] for r in rows]
                                    })
                            if self.all_text_corpus:
                                self.is_vector = True
                                print(f"      [CACHE HIT] 从中间数据快速载入: {inter_file.parent.name} (含 {len(self.tables)} 个表格)")
                                return
                        except Exception:
                            pass

        import fitz
        doc = fitz.open(self.path)
        page_lens = [len(p.get_text().strip()) for p in doc]
        self.is_vector = any(l > 100 for l in page_lens)

        if self.is_vector:
            import pdfplumber
            with pdfplumber.open(self.path) as pdf:
                for pno, page in enumerate(pdf.pages, start=1):
                    p_text = clean_text(page.extract_text() or "")
                    self.pages_text[pno] = p_text
                    
                    tbls = page.extract_tables() or []
                    for t_idx, tbl in enumerate(tbls, start=1):
                        if len(tbl) >= 2 and len(tbl[0]) >= 2:
                            c_tbl = [[clean_text(c) for c in r] for r in tbl if any(r)]
                            if len(c_tbl) >= 2:
                                self.tables.append({
                                    "page": pno,
                                    "title": f"第 {pno} 页 表格（{len(c_tbl)}行 x {len(c_tbl[0])}列）",
                                    "rows": c_tbl
                                })
        else:
            ocr_ready = check_ocr_health(ocr_port)
            tmp_dir = Path("/tmp/std_compare_ocr")
            tmp_dir.mkdir(parents=True, exist_ok=True)
            for pno, page in enumerate(doc, start=1):
                img_path = str(tmp_dir / f"{self.filename}_p{pno}.png")
                pix = page.get_pixmap(dpi=150)
                pix.save(img_path)
                
                if ocr_ready:
                    res = ocr_page(img_path, port=ocr_port)
                    txts = res.get("overall_ocr_res", {}).get("rec_texts", [])
                    self.pages_text[pno] = " ".join(txts)
                    
                    tbl_res = res.get("table_res_list", [])
                    for t in tbl_res:
                        html = t.get("pred_html", t.get("html", ""))
                        if html:
                            from bs4 import BeautifulSoup
                            soup = BeautifulSoup(html, "html.parser")
                            rows = []
                            for tr in soup.find_all("tr"):
                                r = [clean_text(td.get_text()) for td in tr.find_all(["td", "th"])]
                                if any(r):
                                    rows.append(r)
                            if len(rows) >= 2:
                                self.tables.append({
                                    "page": pno,
                                    "title": f"第 {pno} 页 OCR 还原表格（{len(rows)}行 x {len(rows[0])}列）",
                                    "rows": rows
                                })
                else:
                    self.pages_text[pno] = ""

        self.all_text_corpus = " ".join(self.pages_text.values())

    def verify_grounding(self, cell_text):
        """校验单元格内的数值在 PDF 原文中是否能找到物理出处"""
        matches = NUM_PATTERNS.findall(cell_text)
        found_tokens = []
        for m in matches:
            tok = next(t for t in m if t).strip()
            pure_tok = re.sub(r"[≥≤><=±\s]", "", tok)
            if pure_tok and len(pure_tok) > 1:
                found_tokens.append(pure_tok)

        audit_result = {"valid": True, "missing_tokens": []}
        for tok in found_tokens:
            if tok not in self.all_text_corpus:
                # 容错：有些百分比在原文中写作小数或中文，如 95% -> 0.95 或 95
                num_only = re.sub(r"[%分MPaL/minm³m3L/次]", "", tok)
                if num_only and num_only not in self.all_text_corpus:
                    audit_result["valid"] = False
                    audit_result["missing_tokens"].append(tok)
        return audit_result


def clean_markdown_table_content(md_text):
    """排版硬契约：清除 <br> 标签，清除冗余字段前缀"""
    md_text = re.sub(r"<br\s*/?>", " ", md_text, flags=re.IGNORECASE)
    md_text = re.sub(r"【(?:条款|分值权重|考核性质)】", "", md_text)
    return md_text


def export_clean_markdown(title, tech_matrix, enc_matrix, output_path):
    """导出纯净 Typora 原生 Markdown 对比看板"""
    md = f"# {title}\n\n"
    md += "## 一、技术指标横向对比矩阵 (核心维度)\n\n"
    if tech_matrix and "headers" in tech_matrix:
        headers = tech_matrix["headers"]
        md += "| " + " | ".join(headers) + " |\n"
        md += "| " + " | ".join([":---:" if i == 0 else ":---" for i in range(len(headers))]) + " |\n"
        for row in tech_matrix["rows"]:
            c_row = [clean_markdown_table_content(c) for c in row]
            md += "| " + " | ".join(c_row) + " |\n"
    
    md += "\n---\n\n## 二、鼓励性与创新指标横向对比矩阵 (加分项与标杆导向)\n\n"
    if enc_matrix and "headers" in enc_matrix:
        headers = enc_matrix["headers"]
        md += "| " + " | ".join(headers) + " |\n"
        md += "| " + " | ".join([":---:" if i == 0 else ":---" for i in range(len(headers))]) + " |\n"
        for row in enc_matrix["rows"]:
            c_row = [clean_markdown_table_content(c) for c in row]
            md += "| " + " | ".join(c_row) + " |\n"

    # 全局二次净化确保绝对 0 <br>
    md = clean_markdown_table_content(md)
    with open(output_path, "w", encoding="utf-8") as f:
        f.write(md)
    print(f"[OK] Generated Clean Markdown: {output_path}")


def export_excel_summary(standards, tech_matrix, enc_matrix, output_path):
    """导出多工作表全量 Excel (原生表 + 对比表)"""
    from openpyxl import Workbook
    from openpyxl.styles import Font, Alignment, PatternFill, Border, Side
    from openpyxl.utils import get_column_letter

    wb = Workbook()
    wb.remove(wb.active)

    header_font = Font(name="微软雅黑", size=11, bold=True, color="FFFFFF")
    sub_title_font = Font(name="微软雅黑", size=11, bold=True, color="003366")
    body_font = Font(name="微软雅黑", size=10)
    bold_body_font = Font(name="微软雅黑", size=10, bold=True)
    table_header_fill = PatternFill(start_color="4F81BD", end_color="4F81BD", fill_type="solid")
    tech_header_fill = PatternFill(start_color="1F497D", end_color="1F497D", fill_type="solid")
    enc_header_fill = PatternFill(start_color="375623", end_color="375623", fill_type="solid")
    align_center = Alignment(horizontal="center", vertical="center", wrap_text=True)
    align_left = Alignment(horizontal="left", vertical="center", wrap_text=True)
    thin_border = Border(
        left=Side(style='thin', color='D9D9D9'),
        right=Side(style='thin', color='D9D9D9'),
        top=Side(style='thin', color='D9D9D9'),
        bottom=Side(style='thin', color='D9D9D9')
    )

    # 1. 写入各标准独立 PDF 原始表格 Sheet
    for std in standards:
        s_title = std.doc_code[:28].replace("/", "_").replace(" ", "_")
        ws = wb.create_sheet(title=s_title)
        cur_row = 1
        
        ws.cell(row=cur_row, column=1, value=f"【{std.filename}】全量原始表格提取 (共 {len(std.tables)} 个表格)").font = Font(name="微软雅黑", size=12, bold=True, color="003366")
        cur_row += 2

        for t in std.tables:
            ws.cell(row=cur_row, column=1, value=f"▶ {t['title']}").font = sub_title_font
            cur_row += 1
            for r_i, row in enumerate(t["rows"]):
                ws.append(row)
                for c_i, val in enumerate(row, start=1):
                    c = ws.cell(row=cur_row, column=c_i)
                    c.font = body_font
                    c.border = thin_border
                    c.alignment = align_left
                    if r_i == 0:
                        c.font = header_font
                        c.fill = table_header_fill
                        c.alignment = align_center
                cur_row += 1
            cur_row += 2

        for col in ws.columns:
            max_len = max(len(str(cell.value or '')) for cell in col[:30])
            col_letter = get_column_letter(col[0].column)
            ws.column_dimensions[col_letter].width = max(14, min(max_len * 2 + 2, 50))

    # 2. 写入横向对比 Sheet
    def write_matrix(ws, matrix, is_enc=False):
        if not matrix or "headers" not in matrix:
            return
        ws.append(matrix["headers"])
        fill = enc_header_fill if is_enc else tech_header_fill
        for c_i in range(1, len(matrix["headers"]) + 1):
            c = ws.cell(row=1, column=c_i)
            c.font = header_font
            c.fill = fill
            c.alignment = align_center
            c.border = thin_border
        ws.row_dimensions[1].height = 28

        for r_idx, r in enumerate(matrix["rows"], start=2):
            ws.append(r)
            ws.row_dimensions[r_idx].height = 65
            for c_i in range(1, len(r) + 1):
                c = ws.cell(row=r_idx, column=c_i)
                c.font = body_font
                c.border = thin_border
                c.alignment = align_center if c_i <= 2 else align_left
                if c_i == 2:
                    c.font = bold_body_font

        for col in ws.columns:
            col_letter = get_column_letter(col[0].column)
            ws.column_dimensions[col_letter].width = 30
        ws.column_dimensions['A'].width = 15
        ws.column_dimensions['B'].width = 24

    ws_t = wb.create_sheet(title="技术指标横向对比")
    write_matrix(ws_t, tech_matrix, is_enc=False)

    ws_e = wb.create_sheet(title="鼓励性指标横向对比")
    write_matrix(ws_e, enc_matrix, is_enc=True)

    wb.save(output_path)
    print(f"[OK] Generated Excel: {output_path}")

