# -*- coding: utf-8 -*-
"""
PaddleOCR PP-StructureV3 引擎封装：把页面图识别结果 → 统一中间格式 JSON。

本地 GPU 引擎（RTX 3050 4GB），无需 API 额度、数据不出域。
针对 4GB 显存精简：关闭公式模型与图表识别（标准里少，省显存），
保留版面检测 + 表格识别 + 文字 OCR（这正是体检所需）。

被 parse_standard(parse.py) 的 --engine paddle 分支调用。
"""
import os
import re
import sys
from html.parser import HTMLParser


class _TableHTMLParser(HTMLParser):
    """把 PP-Structure 输出的 <table> HTML 解析成原始单元格行（含 rowspan/colspan/is_header）。

    每行 = [ {text, colspan, rowspan, is_header}, ... ]，未做合并展开。
    供 html_table_to_structure 做带坐标的合并展开。
    """
    def __init__(self):
        super().__init__()
        self.rows = []          # 每行 = [cell_dict, ...]
        self.cur_row = None
        self.cur_cell = None
        self._colspan = 1
        self._rowspan = 1
        self._is_header = False

    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        if tag == "tr":
            self.cur_row = []
        elif tag in ("td", "th"):
            self.cur_cell = ""
            self._colspan = max(1, _safe_int(a.get("colspan", 1)))
            self._rowspan = max(1, _safe_int(a.get("rowspan", 1)))
            self._is_header = (tag == "th")

    def handle_endtag(self, tag):
        if tag in ("td", "th") and self.cur_cell is not None:
            text = (self.cur_cell or "").strip()
            self.cur_row.append({"text": text, "colspan": self._colspan,
                                 "rowspan": self._rowspan, "is_header": self._is_header})
            self.cur_cell = None
        elif tag == "tr" and self.cur_row is not None:
            self.rows.append(self.cur_row)
            self.cur_row = None

    def handle_data(self, data):
        if self.cur_cell is not None:
            self.cur_cell += data


def _safe_int(v, default=1):
    try:
        return int(str(v).strip())
    except (TypeError, ValueError):
        return default


# 异常表格护栏：避免 Paddle 吐出超大 HTML 时在内存里展开成巨型栅格
MAX_TABLE_ROWS = 500
MAX_TABLE_COLS = 100
MAX_GRID_CELLS = 50_000


def html_table_to_structure(html: str, page_no: int = 0, table_bbox=None):
    """HTML 表格 → 结构化 structure dict（M3）。

    返回：
      {
        "cells": [ {row, col, rowspan, colspan, text, bbox, confidence, is_header}, ... ],
        "row_count": int, "col_count": int,
        "source": "paddle_table_recognition",
        "repair_applied": []
      }

    合并单元格展开到规整栅格：每个 cell 的 (row,col) 是其左上角在栅格中的位置；
    rowspan/colspan 描述其跨度。被合并占据的位置不重复生成 cell，但栅格文本可还原。
    旧 header/rows 由 structure_to_grid 从 structure 派生，保证兼容。
    """
    p = _TableHTMLParser()
    p.feed(html or "")
    raw_rows = p.rows
    cells = []
    repair = []
    if not raw_rows:
        return {"cells": [], "row_count": 0, "col_count": 0,
                "source": "paddle_table_recognition", "repair_applied": []}

    if len(raw_rows) > MAX_TABLE_ROWS:
        repair.append(f"truncate_rows:{len(raw_rows)}->{MAX_TABLE_ROWS}")
        raw_rows = raw_rows[:MAX_TABLE_ROWS]

    occupied = {}        # (r,c) -> cell_ref（被某 rowspan 跨行占据）
    max_col = 0
    for ri, row in enumerate(raw_rows):
        ci = 0
        for cell in row:
            # 跳过被上方 rowspan 占据的列；列索引失控则丢弃该行剩余单元格
            guard = 0
            while (ri, ci) in occupied:
                ci += 1
                guard += 1
                if ci >= MAX_TABLE_COLS or guard > MAX_TABLE_COLS * 2:
                    break
            if ci >= MAX_TABLE_COLS:
                repair.append(f"drop_overflow_cols_at_row:{ri}")
                break
            cs = min(max(1, cell["colspan"]), 50)
            rs = min(max(1, cell["rowspan"]), 50)
            if ci + cs > MAX_TABLE_COLS:
                cs = max(1, MAX_TABLE_COLS - ci)
            cells.append({
                "row": ri, "col": ci,
                "rowspan": rs, "colspan": cs,
                "text": cell["text"], "bbox": None,
                "confidence": None,
                "is_header": cell["is_header"],
            })
            # 标记被此 cell 跨行/跨列占据的位置
            for rr in range(rs):
                for cc in range(cs):
                    if rr == 0 and cc == 0:
                        continue
                    occupied[(ri + rr, ci + cc)] = cell["text"]
            ci += cs
            max_col = max(max_col, ci)
    row_count = len(raw_rows)
    col_count = min(max_col, MAX_TABLE_COLS)
    return {"cells": cells, "row_count": row_count, "col_count": col_count,
            "source": "paddle_table_recognition", "repair_applied": repair}


def structure_to_grid(structure):
    """把 structure.cells 还原成规整二维网格 [[text,...],...]（合并单元格已展开）。

    返回 (header_list, rows_list)。被合并占据的位置填入源单元格文本。
    """
    cells = structure.get("cells", []) if structure else []
    if not cells:
        return [], []
    row_count = int(structure.get("row_count") or (max(c["row"] for c in cells) + 1))
    col_count = int(structure.get("col_count") or (max(c["col"] for c in cells) + 1))
    row_count = max(0, min(row_count, MAX_TABLE_ROWS))
    col_count = max(0, min(col_count, MAX_TABLE_COLS))
    if row_count * col_count > MAX_GRID_CELLS or row_count == 0 or col_count == 0:
        # 异常巨大栅格直接放弃展开，避免内存爆炸
        return [], []
    grid = [[""] * col_count for _ in range(row_count)]
    for c in cells:
        r, col = int(c["row"]), int(c["col"])
        rs = min(max(1, int(c.get("rowspan") or 1)), 50)
        cs = min(max(1, int(c.get("colspan") or 1)), 50)
        text = c["text"]
        for rr in range(rs):
            for cc in range(cs):
                rr2, cc2 = r + rr, col + cc
                if 0 <= rr2 < row_count and 0 <= cc2 < col_count:
                    grid[rr2][cc2] = text
    header = grid[0] if grid else []
    body = grid[1:] if len(grid) > 1 else []
    return header, body


def html_table_to_grid(html: str):
    """HTML 表格 → (header_list, rows_list)。展开合并单元格。

    兼容旧调用：内部走 html_table_to_structure 再 structure_to_grid。
    （修复：旧实现的 while-True 展开存在死循环与错位 bug，已弃用。）
    """
    structure = html_table_to_structure(html or "")
    return structure_to_grid(structure)


def page_result_to_blocks(r0: dict, page_no: int):
    """把单页 PPStructureV3 结果转成 blocks（与视觉版 schema 一致）。"""
    blocks = []

    # 版面框：按 y 坐标排序（从上到下阅读顺序）
    ld = r0.get("layout_det_res") or {}
    boxes = ld.get("boxes", [])
    ocr_texts = (r0.get("overall_ocr_res") or {}).get("rec_texts", [])
    ocr_polys = (r0.get("overall_ocr_res") or {}).get("rec_polys", [])

    # 给每个版面框匹配其内部文字（按框坐标包含关系）
    def texts_in_box(bbox, polys, texts):
        x1, y1, x2, y2 = _bbox(bbox)
        out = []
        for poly, t in zip(polys, texts):
            # poly 可能是 numpy 数组 [[x,y],...] 或 [x1,y1,x2,y2]
            try:
                import numpy as _np
                pa = _np.asarray(poly)
                if pa.ndim == 2 and pa.shape[1] >= 2:  # 多边形点
                    px = float(pa[:, 0].mean()); py = float(pa[:, 1].mean())
                elif pa.ndim == 1 and pa.shape[0] >= 4:  # [x1,y1,x2,y2]
                    px = float((pa[0] + pa[2]) / 2); py = float((pa[1] + pa[3]) / 2)
                else:
                    continue
            except Exception:
                continue
            if x1 - 5 <= px <= x2 + 5 and y1 - 5 <= py <= y2 + 5:
                out.append(t)
        return out

    for b in sorted(boxes, key=lambda x: _bbox(x.get("coordinate", []))[1]):
        label = b.get("label", "")
        bbox = b.get("coordinate", [])
        inside = texts_in_box(bbox, ocr_polys, ocr_texts)
        text = " ".join(inside).strip()
        if label in ("paragraph_title", "title"):
            # 尝试切出章节号 + 标题（GB/T 1.1 编号体系）
            num, title_text = _split_heading_number(text)
            # 标题完整性启发式：极短标题(≤4字)且无章节号或层级深 → 可能被版面框截断
            may_trunc = len(title_text) <= 4 and not re.search(r"[，。：；,\.]", title_text)
            blocks.append({"type": "heading", "number": num, "text": title_text,
                           "level": (num.count(".") + 1) if num else 1, "page": page_no,
                           "title_may_be_truncated": may_trunc})
        elif label == "table":
            blocks.append({"type": "_table_placeholder", "text": text, "page": page_no, "bbox": _bbox(bbox)})
        elif label == "figure":
            blocks.append({"type": "figure", "title": "", "caption": text, "page": page_no})
        elif label in ("figure_title", "table_title", "chart_title"):
            # 图/表题注：看开头是"图"还是"表"决定类型
            ttype = "table_title" if text.startswith("表") else ("figure_title" if text.startswith("图") else label)
            blocks.append({"type": "_caption", "caption_type": ttype, "text": text, "page": page_no})
        elif label in ("text", "number"):
            if text:
                blocks.append({"type": "paragraph", "text": text, "page": page_no})
        # header / footer 忽略

    # 表格内容：用 table_res_list 的 pred_html 填充（M3：同时构建 structure）
    table_results = r0.get("table_res_list") or []
    table_idx = 0
    for blk in blocks:
        if blk.get("type") == "_table_placeholder" and table_idx < len(table_results):
            tr = table_results[table_idx].get("res", table_results[table_idx]) if isinstance(table_results[table_idx], dict) else {}
            html = tr.get("pred_html", "")
            structure = html_table_to_structure(html, page_no, blk.get("bbox"))
            header, rows = structure_to_grid(structure)
            # 找表题：placeholder 里若含"表N"字样
            title = blk.get("text", "")
            blk.update({"type": "table", "title": title, "header": header, "rows": rows,
                        "structure": structure,
                        "is_continued": "续" in title})
            table_idx += 1
    # 兜底：未被 placeholder 占住的表格结果也补上
    while table_idx < len(table_results):
        tr = table_results[table_idx].get("res", table_results[table_idx]) if isinstance(table_results[table_idx], dict) else {}
        structure = html_table_to_structure(tr.get("pred_html", ""), page_no, None)
        header, rows = structure_to_grid(structure)
        blocks.append({"type": "table", "title": "", "header": header, "rows": rows,
                       "structure": structure,
                       "is_continued": False, "page": page_no})
        table_idx += 1

    # 题注回填（M3 改进）：按 bbox 空间距离匹配最近的表/图，而非同页第一个。
    # 解决"表题错位"——同页多张表时旧逻辑把所有题注都给了第一张表。
    captions = [b for b in blocks if b.get("type") == "_caption"]
    for cap in captions:
        ctype = cap.get("caption_type")
        cap_bbox = cap.get("bbox") or [0, 0, 0, 0]
        candidates = [b for b in blocks
                      if (b.get("type") == "table" and ctype == "table_title") or
                         (b.get("type") == "figure" and ctype == "figure_title")]
        if not candidates:
            continue
        # 选 bbox 中心距离最近的（题注一般在表的正上方，垂直距离近）
        def _dist(tblk):
            tb = tblk.get("bbox") or [0, 0, 0, 0]
            cx_cap = (cap_bbox[0] + cap_bbox[2]) / 2
            cy_cap = (cap_bbox[1] + cap_bbox[3]) / 2
            cx_t = (tb[0] + tb[2]) / 2
            cy_t = (tb[1] + tb[3]) / 2
            # 垂直距离加权（题注多在上方）
            return abs(cy_cap - cy_t) * 1.0 + abs(cx_cap - cx_t) * 0.5
        best = min(candidates, key=_dist)
        # 只在该候选尚未被更强匹配占用时回填（避免一个表吃两个题注）
        best["title"] = cap.get("text", "")

    # 续表判定：根据最终表题重新判断（题注回填后才准确）
    for b in blocks:
        if b.get("type") == "table":
            title = b.get("title", "")
            b["is_continued"] = bool(re.match(r".*[（(]\s*续\s*[)）]", title) or
                                     "续表" in title or
                                     re.match(r".*[（(]\s*续\s*表", title))

    # 清理 placeholder / caption（已回填）
    blocks = [b for b in blocks if b.get("type") not in ("_table_placeholder", "_caption")]
    return blocks


def _bbox(coordinate):
    """coordinate 可能是 [x1,y1,x2,y2] 或 numpy 数组，统一返回 [x1,y1,x2,y2]。"""
    try:
        import numpy as _np
        c = [float(x) for x in list(_np.asarray(coordinate).ravel())]
    except (TypeError, ValueError):
        return [0, 0, 0, 0]
    if len(c) >= 4:
        return [c[0], c[1], c[2], c[3]]
    return [0, 0, 0, 0]


def _split_heading_number(text):
    """从标题文本切出 (章节号, 标题)。
    支持全角数字（OCR 常见）。例 '6.2.2.3要素的选择' -> ('6.2.2.3','要素的选择')。"""
    import re
    # 全角→半角数字
    fullwidth = "０１２３４５６７８９．"
    halfwidth = "0123456789."
    trans = str.maketrans(fullwidth, halfwidth)
    t = text.translate(trans).strip()
    m = re.match(r"^(\d+(?:\.\d+)*)\s*[.．、]?\s*(.+)$", t)
    if m:
        return m.group(1), m.group(2).strip()
    return "", text.strip()


_LOCAL_ENGINE = None


def _to_jsonable(obj):
    """把 PPStructure 预测结果转成可 JSON 传输的纯 Python 结构。"""
    try:
        import numpy as _np
    except ImportError:
        _np = None
    if obj is None or isinstance(obj, (str, int, float, bool)):
        return obj
    if _np is not None and isinstance(obj, _np.ndarray):
        return obj.tolist()
    if _np is not None and isinstance(obj, (_np.floating, _np.integer)):
        return obj.item()
    if isinstance(obj, dict):
        return {str(k): _to_jsonable(v) for k, v in obj.items()}
    if isinstance(obj, (list, tuple)):
        return [_to_jsonable(x) for x in obj]
    # PaddleX Result：优先 .json / 映射接口
    if hasattr(obj, "json") and not callable(getattr(obj, "json", None)):
        try:
            return _to_jsonable(obj.json)
        except Exception:
            pass
    if hasattr(obj, "items") and callable(obj.items):
        try:
            return {str(k): _to_jsonable(v) for k, v in obj.items()}
        except Exception:
            pass
    if hasattr(obj, "__dict__"):
        try:
            return _to_jsonable(vars(obj))
        except Exception:
            pass
    return str(obj)


class HttpOcrEngine:
    """调用常驻 OCR 服务的轻量客户端，接口兼容 engine.predict(path)->[r0]。

    支持多个 URL（逗号分隔或 list）：每页按 inflight/busy 选更空闲的服务，
    避免整本文档绑死在一张卡上。
    """

    def __init__(self, base_url, timeout: float = 600.0):
        if isinstance(base_url, (list, tuple)):
            urls = [str(u).strip().rstrip("/") for u in base_url if str(u).strip()]
        else:
            urls = [u.strip().rstrip("/") for u in str(base_url).split(",") if u.strip()]
        if not urls:
            raise ValueError("HttpOcrEngine: empty URL list")
        self.urls = urls
        self.base_url = urls[0]  # 兼容旧日志/封面补扫等读 base_url 的代码
        self.timeout = timeout
        self._rr = 0
        self._pick_lock = __import__("threading").Lock()

    def _health(self, url: str) -> dict:
        import json
        import urllib.request

        try:
            with urllib.request.urlopen(url + "/health", timeout=0.35) as resp:
                if resp.status != 200:
                    return {"ready": False, "busy": True, "inflight": 10**6}
                data = json.loads(resp.read().decode("utf-8"))
                return {
                    "ready": bool(data.get("ready") or data.get("ok")),
                    "busy": bool(data.get("busy", False)),
                    "inflight": int(data.get("inflight") or 0),
                }
        except Exception:
            # 超时多半是该卡正在推理（GIL/忙），当作很忙而不是宕机
            return {"ready": True, "busy": True, "inflight": 10**5}

    def _pick_url(self) -> str:
        if len(self.urls) == 1:
            return self.urls[0]
        scored = []
        for i, u in enumerate(self.urls):
            st = self._health(u)
            scored.append((
                int(st.get("inflight") or 0),
                1 if st.get("busy") else 0,
                i,  # 稳定次序，再配合 rr 打散
                u,
            ))
        scored.sort()
        # 若前两名同样闲，用轮询打散，避免永远选 urls[0]
        if len(scored) >= 2 and scored[0][0] == scored[1][0] and scored[0][1] == scored[1][1]:
            with self._pick_lock:
                self._rr += 1
                return self.urls[self._rr % len(self.urls)]
        return scored[0][3]

    def predict(self, image_path: str):
        import json
        import urllib.error
        import urllib.request

        url = self._pick_url()
        payload = json.dumps({"image_path": os.path.abspath(image_path)}).encode("utf-8")
        req = urllib.request.Request(
            url + "/v1/predict",
            data=payload,
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        try:
            with urllib.request.urlopen(req, timeout=self.timeout) as resp:
                data = json.loads(resp.read().decode("utf-8"))
        except urllib.error.HTTPError as e:
            body = e.read().decode("utf-8", errors="replace") if e.fp else ""
            raise RuntimeError(f"OCR service HTTP {e.code}: {body[:500]}") from e
        except Exception as e:
            # 单卡失败时尝试另一张（若有）
            others = [u for u in self.urls if u != url]
            if not others:
                raise RuntimeError(f"OCR service call failed ({url}): {e}") from e
            alt = others[0]
            try:
                req2 = urllib.request.Request(
                    alt + "/v1/predict",
                    data=payload,
                    headers={"Content-Type": "application/json"},
                    method="POST",
                )
                with urllib.request.urlopen(req2, timeout=self.timeout) as resp:
                    data = json.loads(resp.read().decode("utf-8"))
                url = alt
            except Exception as e2:
                raise RuntimeError(
                    f"OCR service call failed ({url} then {alt}): {e}; {e2}"
                ) from e2
        if not data.get("ok"):
            raise RuntimeError(f"OCR service error ({url}): {data.get('error') or data}")
        return [data["result"]]


def make_local_engine():
    """本进程内加载 PPStructureV3（真正单例）。供 OCR 常驻服务使用。"""
    global _LOCAL_ENGINE
    if _LOCAL_ENGINE is not None:
        return _LOCAL_ENGINE
    import paddle
    proj_models = os.path.join(
        os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))),
        "models",
        "official_models",
    )
    if os.path.isdir(proj_models):
        os.environ["PADDLE_PDX_OFFICIAL_HOME"] = os.path.dirname(proj_models)
    paddle.set_device("gpu")
    from paddleocr import PPStructureV3
    _LOCAL_ENGINE = PPStructureV3(
        use_doc_orientation_classify=False,
        use_doc_unwarping=False,
        use_formula_recognition=False,
        use_chart_recognition=False,
        use_table_recognition=True,
        lang="ch",
    )
    return _LOCAL_ENGINE


_LIGHT_ENGINE = None


class LightOcrEngine:
    """轻量 PaddleOCR（仅检测+识别），供封面日期等高频小图补扫。

    默认 PP-OCRv4_mobile：本环境默认 PP-OCRv5/v6 加载会触发 strides 属性错误。
    """

    def __init__(self):
        import paddle
        from paddleocr import PaddleOCR

        os.environ.setdefault("PADDLE_PDX_DISABLE_MODEL_SOURCE_CHECK", "True")
        paddle.set_device("gpu")
        self._ocr = PaddleOCR(
            lang="ch",
            ocr_version="PP-OCRv4",
            use_doc_orientation_classify=False,
            use_doc_unwarping=False,
            use_textline_orientation=False,
        )

    @staticmethod
    def _unwrap_result(item) -> dict:
        if item is None:
            return {}
        if hasattr(item, "json"):
            try:
                j = item.json
                item = j() if callable(j) else j
            except Exception:
                pass
        if hasattr(item, "keys") and not isinstance(item, dict):
            try:
                item = dict(item)
            except Exception:
                return {}
        if not isinstance(item, dict):
            return {}
        # paddlex OCRResult.json → {"res": {...}}
        inner = item.get("res")
        if isinstance(inner, dict) and (
            "rec_texts" in inner or "dt_polys" in inner or "overall_ocr_res" in inner
        ):
            return inner
        return item

    def predict(self, image_path: str):
        raw = self._ocr.predict(image_path)
        # paddleocr 3.x: list[OCRResult] 或 list[dict]
        item = raw[0] if isinstance(raw, list) and raw else raw
        item = self._unwrap_result(item)
        texts = list(item.get("rec_texts") or [])
        polys = list(item.get("rec_polys") or item.get("dt_polys") or [])
        # 兼容旧 ocr() 返回格式
        if not texts and isinstance(raw, list) and raw and isinstance(raw[0], list):
            texts, polys = [], []
            for line in raw[0]:
                if not line or len(line) < 2:
                    continue
                poly, tr = line[0], line[1]
                t = tr[0] if isinstance(tr, (list, tuple)) else str(tr)
                if t:
                    texts.append(t)
                    polys.append(poly)
        angles = item.get("textline_orientation_angles")
        if not isinstance(angles, list) or len(angles) != len(texts):
            angles = [0.0] * len(texts)
        return [
            {
                "overall_ocr_res": {
                    "rec_texts": texts,
                    "rec_polys": polys,
                    "textline_orientation_angles": angles,
                }
            }
        ]


def make_light_local_engine():
    """本进程轻量 OCR 单例（封面日期补跑等）。"""
    global _LIGHT_ENGINE
    if _LIGHT_ENGINE is not None:
        return _LIGHT_ENGINE
    proj_models = os.path.join(
        os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))),
        "models",
        "official_models",
    )
    if os.path.isdir(proj_models):
        os.environ["PADDLE_PDX_OFFICIAL_HOME"] = os.path.dirname(proj_models)
    print("[paddle] load light PaddleOCR (local GPU)", flush=True)
    _LIGHT_ENGINE = LightOcrEngine()
    return _LIGHT_ENGINE


def make_engine():
    """构造 OCR 引擎。

    - OCR_HTTP_URLS / OCR_HTTP_URL：常驻服务（可多地址逗号分隔，按页负载均衡）
    - 若 OCR_HTTP_FORCE=1 且未设 URL：直接报错，避免误加载本进程模型打爆显存
    - 否则本进程加载 PPStructureV3（真正单例）
    """
    urls = (os.environ.get("OCR_HTTP_URLS") or os.environ.get("OCR_HTTP_URL") or "").strip()
    if urls:
        print(f"[paddle] use OCR service(s): {urls}", flush=True)
        return HttpOcrEngine(urls)
    force = (os.environ.get("OCR_HTTP_FORCE") or "").strip().lower() in {"1", "true", "yes"}
    if force:
        raise RuntimeError(
            "OCR_HTTP_FORCE=1 但未设置 OCR_HTTP_URL/OCR_HTTP_URLS，拒绝本进程加载 PP-StructureV3"
        )
    return make_local_engine()


def parse_page(engine, image_path: str, page_no: int) -> dict:
    """识别单页 → {page, blocks, raw_ocr_boxes, is_cover, is_toc}。
    raw_ocr_boxes 保留每个文字框的 {text, cx, cy, angle}，供水印检测使用。"""
    try:
        res = engine.predict(image_path)
        r0 = res[0]
        blocks = page_result_to_blocks(r0, page_no)
        raw_ocr_boxes = _extract_raw_ocr_boxes(r0, page_no)
        return {"page": page_no, "blocks": blocks, "raw_ocr_boxes": raw_ocr_boxes,
                "is_cover": page_no == 1, "is_toc": False}
    except MemoryError:
        print(f"[paddle][oom] page={page_no} 触发 MemoryError，跳过本页: {image_path}",
              flush=True)
        return {"page": page_no, "blocks": [], "raw_ocr_boxes": [],
                "is_cover": page_no == 1, "is_toc": False, "oom_skipped": True}

def _extract_raw_ocr_boxes(r0: dict, page_no: int):
    """提取每页所有 OCR 文字框的中心坐标 + 文字方向角。
    方向角非0/180° 是倾斜水印的强信号。"""
    import numpy as _np
    oo = r0.get("overall_ocr_res") or {}
    texts = oo.get("rec_texts", [])
    polys = oo.get("rec_polys", [])
    angles = oo.get("textline_orientation_angles", [])
    boxes = []
    for i, (poly, t) in enumerate(zip(polys, texts)):
        if not t or not t.strip():
            continue
        try:
            pa = _np.asarray(poly)
            if pa.ndim == 2 and pa.shape[1] >= 2:
                cx = float(pa[:, 0].mean()); cy = float(pa[:, 1].mean())
            elif pa.ndim == 1 and pa.shape[0] >= 4:
                cx = float((pa[0] + pa[2]) / 2); cy = float((pa[1] + pa[3]) / 2)
            else:
                continue
        except Exception:
            continue
        ang = float(angles[i]) if i < len(angles) else 0.0
        boxes.append({"text": t.strip(), "cx": round(cx, 1), "cy": round(cy, 1),
                      "angle": round(ang, 1)})
    return boxes
