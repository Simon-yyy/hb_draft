# -*- coding: utf-8 -*-
"""
intermediate.json 的类型契约（pydantic 模型）。

候选②「最小契约版」范围：只强类型化 quality 子系统（5 个模块读写的最危险契约），
其余顶层 key 声明但值用 dict（待后续候选全量类型化）。

设计要点：
  - TableQuality.status / flags 是 Enum（闭集），load 时校验合法性 → 消灭静默失败
  - Table.quality: Optional（旧样本 Q_* 无 quality → None，行为不变，O1）
  - Table.should_skip_for_extraction() 集中 extract.py:274-281 的跳过判断（局部性↑）
  - IntermediateDocument 顶层薄壳声明全部 13 个 key（含无文档的 schema_version/parse_profile/pages/page_count）

依赖方向：skills 和 scripts 共同依赖本包（星形 skills → contracts ← scripts）。
"""
from enum import Enum
from typing import Optional

from pydantic import BaseModel, field_validator


# ---------- Enum：quality.status 的 4 个合法值 ----------
class TableQualityStatus(str, Enum):
    """表格质量状态（table_repair.score_quality 产出，extract/parse/run_all 消费）。"""
    PASS = "pass"                      # score >= 85
    WARN = "warn"                      # score 70-84，或 ocr_text_anomaly 强制降级
    FAIL = "fail"                      # score < 70 且无 possible_row_shift
    NEEDS_REVIEW = "needs_review"      # score < 70 且有 possible_row_shift，或 repair_error


# ---------- Enum：quality.flags 的 10 个合法值 ----------
class TableQualityFlag(str, Enum):
    """表格质量标记（score_quality 与 parse 错误路径产出）。"""
    MISSING_HEADER = "missing_header"
    INCOMPLETE_HEADER = "incomplete_header"
    EMPTY_TABLE = "empty_table"
    HIGH_EMPTY_RATIO = "high_empty_ratio"
    RAGGED_ROWS = "ragged_rows"
    MULTI_LEVEL_HEADER = "multi_level_header"
    MERGED_CELLS = "merged_cells"
    POSSIBLE_ROW_SHIFT = "possible_row_shift"   # 关键：驱动 extract 跳过
    OCR_TEXT_ANOMALY = "ocr_text_anomaly"
    REPAIR_ERROR = "repair_error"               # 仅 parse.py:457 错误路径


# ---------- TableQuality：4 字段 ----------
class TableQuality(BaseModel):
    """表格质量评估（由 table_repair.score_quality 构造，驱动 extract 跳过 + 报告渲染）。"""
    status: TableQualityStatus
    flags: list[TableQualityFlag] = []
    score: int = 0
    evidence: list[str] = []


# ---------- Enum：structure.source 的合法值（后续项 D）----------
class StructureSource(str, Enum):
    """表格结构来源（paddle_engine / vision_fallback 产出）。"""
    PADDLE_TABLE_RECOGNITION = "paddle_table_recognition"
    VISION_TABLE_ONLY = "vision_table_only"


# ---------- Enum：structure.repair_applied 的合法值（后续项 D）----------
class RepairAction(str, Enum):
    """表格修复动作（table_repair 产出，run_all/regression 消费）。"""
    MULTI_HEADER_FLATTEN = "multi_header_flatten"
    EMPTY_ROW_DROP = "empty_row_drop"
    EMPTY_COL_DROP = "empty_col_drop"
    ROW_WIDTH_NORMALIZE = "row_width_normalize"
    ROWSPAN_MERGE = "rowspan_merge"
    ROWSPAN_EXPAND = "rowspan_expand"
    GEOMETRY_RECONSTRUCT = "geometry_reconstruct"
    RESCUE_DROPPED_SUBHEADER = "rescue_dropped_subheader"
    FIX_INVERTED_TWOROW = "fix_inverted_tworow"
    LIFT_SUBMERGED_HEADER = "lift_submerged_header"
    TRUNCATE_OVERFLOW_ROWSPAN = "truncate_overflow_rowspan"
    TRUNCATE_ROWS = "truncate_rows"


# ---------- TableStructure：表格结构（后续项 D）----------
class TableStructure(BaseModel):
    """intermediate.json 中 table.structure 的类型契约。

    cells 内部结构复杂（row/col/rowspan/colspan/text/bbox/confidence/is_header），
    暂留 dict（全量类型化 cell 是更后续的事）。repair_applied/source 是 Enum（闭集校验）。
    extra=allow：容忍 table_bbox 等额外字段（assemble._run_table_fallback 读取）。
    """
    cells: list[dict] = []
    row_count: int = 0
    col_count: int = 0
    source: Optional[StructureSource] = None
    repair_applied: list[RepairAction] = []
    table_bbox: Optional[list[float]] = None
    page: int = 0
    fragments: list[dict] = []
    render_html: Optional[str] = None
    model_config = {"extra": "allow"}

    @field_validator("repair_applied", mode="before")
    @classmethod
    def _normalize_repair_actions(cls, v):
        if isinstance(v, list):
            res = []
            for x in v:
                if isinstance(x, str):
                    if x.startswith("truncate_overflow_rowspan"):
                        res.append(RepairAction.TRUNCATE_OVERFLOW_ROWSPAN)
                    elif x.startswith("truncate_rows"):
                        res.append(RepairAction.TRUNCATE_ROWS)
                    else:
                        res.append(x)
                else:
                    res.append(x)
            return res
        return v


# ---------- TableFallback：表格兜底元数据（后续项 D）----------
class TableFallback(BaseModel):
    """intermediate.json 中 table.fallback 的类型契约（仅 fail/needs_review/warn+anomaly 表有）。

    attempts 是开放集合（含动态字符串如 crop_failed:{e}、paddle_{dpi}dpi），不做 Enum。
    selected 多为 None 或 "vision_table_only"，开放。
    """
    attempts: list[str] = []
    selected: Optional[str] = None
    crop_image: str = ""
    model_config = {"extra": "allow"}


# ---------- Table：含 quality + structure + fallback + 跳过方法 ----------
class Table(BaseModel):
    """intermediate.json 中的表格项。

    quality: Optional —— 旧样本（Q_*）无此字段 → None（O1，行为不变）。
    structure: TableStructure —— 旧样本无此字段 → 默认空（兼容）。
    fallback: Optional —— 仅失败表有，旧样本/正常表 → None。
    """
    id: str = ""
    title: str = ""
    page: int = 0
    section_id: str = ""
    header: list = []
    rows: list = []
    raw_html: str = ""
    render_html: str = ""
    notes: Optional[str] = ""
    quality: Optional[TableQuality] = None
    structure: TableStructure = TableStructure()
    fallback: Optional[TableFallback] = None

    # 允许传入额外字段（intermediate.json 实际 table 可能含未来字段，宽容处理）
    model_config = {"extra": "allow"}

    def should_skip_for_extraction(self) -> bool:
        """集中 extract.py:274-281 的跳过判断。

        行为契约（必须与 extract 原逻辑严格等价）：
          - quality is None（旧样本）→ 不跳过
          - status in (FAIL, NEEDS_REVIEW) → 跳过
          - POSSIBLE_ROW_SHIFT in flags → 跳过（独立于 status）
          - 其余（PASS/WARN 且无 row_shift）→ 不跳过
        """
        if self.quality is None:
            return False
        if self.quality.status in (TableQualityStatus.FAIL, TableQualityStatus.NEEDS_REVIEW):
            return True
        if TableQualityFlag.POSSIBLE_ROW_SHIFT in self.quality.flags:
            return True
        return False


# ---------- Enum：Formula 相关合法枚举值（升级方案 5.1）----------
class FormulaKind(str, Enum):
    """公式类别：独立展示公式、行内数学、表格内数学。"""
    DISPLAY = "display"
    INLINE = "inline"
    TABLE = "table"


class FormulaRecognitionStatus(str, Enum):
    """公式识别状态。"""
    NOT_RUN = "not_run"
    SUCCEEDED = "succeeded"
    NEEDS_REVIEW = "needs_review"
    FAILED = "failed"


class FormulaVerificationStatus(str, Enum):
    """公式核验状态。"""
    NOT_REVIEWED = "not_reviewed"
    VERIFIED = "verified"
    REJECTED = "rejected"


# ---------- Formula：公式结构化契约（升级方案 5.1）----------
class Formula(BaseModel):
    """intermediate.json 中的公式项契约。

    保持现有 id/page/bbox/text/expression/formula_num/image_path/status 字段兼容，
    新增字段提供默认值以支持历史样本平滑读取。
    """
    id: str = ""
    page: int = 1
    bbox: list[float] = []
    text: str = ""
    expression: str = ""
    latex_raw: Optional[str] = None
    formula_num: str = ""
    kind: FormulaKind = FormulaKind.DISPLAY
    image_path: str = ""
    status: str = "pending_review"  # 保持旧 status 兼容
    recognition_status: FormulaRecognitionStatus = FormulaRecognitionStatus.NOT_RUN
    verification_status: FormulaVerificationStatus = FormulaVerificationStatus.NOT_REVIEWED
    variable_refs: list[str] = []
    recognizer: Optional[str] = None
    model_fingerprint: Optional[str] = None
    confidence: Optional[float] = None
    source_image: Optional[str] = None
    source_dpi: Optional[int] = None
    source_transform: Optional[dict] = None
    image_crop_failed: Optional[bool] = False

    model_config = {"extra": "allow"}


# ---------- IntermediateDocument：顶层薄壳（T1，13 个 key 全声明）----------
class IntermediateDocument(BaseModel):
    """intermediate.json 顶层契约（薄壳）。

    候选②只强类型化 tables（挂 quality）；其余顶层 key 声明但值用 dict/list[dict]
    （未建模，待后续候选全量类型化）。声明全部 13 个 key 让顶层改名被拦 + IDE 可补全。
    """
    schema_version: Optional[str] = None     # 无文档但 parse 写 "2.0"
    source_evidence_version: int = 1         # 新版证据契约
    source_sha256: Optional[str] = None      # 源 PDF SHA-256
    doc_id: str = ""
    source_file: str = ""
    parsed_at: str = ""
    meta: dict = {}                          # 未建模
    sections: list[dict] = []                # 未建模
    tables: list[Table] = []                 # 强类型（含 quality）
    figures: list[dict] = []                 # 未建模
    formulas: list[Formula] = []             # 强类型公式契约 (CR-05 + 方案 5.1)
    references: dict = {}                    # 未建模（对象 {list, section_id}）
    full_text: str = ""
    parse_profile: dict = {}                 # 无文档但声明 key（立案）
    pages: list[dict] = []                   # 无文档但声明 key（立案）
    page_count: int = 0                      # 无文档但 parse 写
    source_page_count: int = 0               # 源 PDF 物理总页数 (CR-02)
    requested_pages: list[int] = []          # 请求处理的页集合 (CR-02)
    processed_pages: list[int] = []          # 实际处理的页集合 (CR-02)
    successful_pages: list[int] = []         # 成功含有内容块的页集合 (CR-02)
    failed_pages: list[int] = []             # 解析失败页集合 (CR-02)
    blank_pages: list[int] = []              # 确认为物理空白的页集合 (CR-02)
    fidelity_mode: Optional[str] = None      # source_faithful / partial_unverified / legacy_unverified
    quality_report: Optional[dict] = None    # 转换质量汇总报告 (方案 5.3)

    model_config = {"extra": "allow"}
