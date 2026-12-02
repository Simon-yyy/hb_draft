# -*- coding: utf-8 -*-
from __future__ import annotations

from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


CASES = {
    "验证_GBT20994": {
        "doc_id": "验证_GBT20994",
        "source_pdf": ".archive/ocr_baseline/source/GBT 20994-2007 高压直流输电系统用并联电容器及交流滤波电容器.pdf",
        "baseline_dir": ".archive/ocr_baseline/baseline/验证_GBT20994",
        "out_dir": "output/验证_GBT20994",
        "expected_pdf_type": "scanned",
        "expected_scanned_pages": 25,
        "key_tables": [
            {
                "case_id": "GBT20994_table2",
                "title_contains": "表2",
                "expected_status": "pass",
                "expected_rows": [["A", "40"], ["B", "45"], ["C", "50"], ["D", "55"]],
            },
            {
                "case_id": "GBT20994_table3",
                "title_contains": "表3",
                "expected_status": "pass",
                "forbidden_flags": ["possible_row_shift"],
                "expected_rows": [["M16", "30", "15"], ["M20", "52", "26"]],
            },
            {
                "case_id": "GBT20994_table4",
                "title_contains": "表4",
                "expected_status": "pass",
                "min_rows": 5,
            },
        ],
        "baseline_conclusion": "ocr_ok",
    },
    "验证_GBT15843": {
        "doc_id": "验证_GBT15843",
        "source_pdf": ".archive/ocr_baseline/source/（高清版）GB∕T 15843.2-2024 网络安全技术　实体鉴别　第2部分：采用鉴别式加密的机制.pdf",
        "baseline_dir": ".archive/ocr_baseline/baseline/验证_GBT15843",
        "out_dir": "output/验证_GBT15843",
        "expected_pdf_type": "scanned",
        "expected_scanned_pages": 20,
        "expected_fallback_pages": [2, 6, 18, 19],
        "key_tables": [
            {
                "case_id": "GBT15843_tableD1",
                "title_contains": "表",
                "expected_status": "pass",
                "min_rows": 1,
            }
        ],
        "baseline_conclusion": "ocr_borderline",
    },
    "验证_丝绸内裤": {
        "doc_id": "验证_丝绸内裤",
        "source_pdf": ".archive/ocr_baseline/source/丝绸内裤-unlocked.pdf",
        "baseline_dir": ".archive/ocr_baseline/baseline/验证_丝绸内裤",
        "out_dir": "output/验证_丝绸内裤",
        "expected_pdf_type": "born_digital",
        "expected_scanned_pages": 0,
        "key_tables": [
            {
                "case_id": "silk_underwear_table1",
                "title_contains": "",
                "expected_status": "warn",
                "required_flags": ["ocr_text_anomaly"],
            }
        ],
        "baseline_conclusion": "ocr_not_enough",
    },
    "验证_连衣裙": {
        "doc_id": "验证_连衣裙",
        "source_pdf": ".archive/ocr_baseline/source/连衣裙-unlocked.pdf",
        "baseline_dir": ".archive/ocr_baseline/baseline/验证_连衣裙",
        "out_dir": "output/验证_连衣裙",
        "expected_pdf_type": "born_digital",
        "expected_scanned_pages": 0,
        "key_tables": [
            {
                "case_id": "dress_table1",
                "title_contains": "表1",
                "expected_status": "pass",
                "min_rows": 1,
            }
        ],
        "baseline_conclusion": "ocr_ok",
    },
    "GB_1886.4-2020": {
        "doc_id": "GB_1886.4-2020",
        "kind": "acceptance",
        "source_pdf": ".archive/ocr_acceptance/GB_1886.4-2020/source.pdf",
        "acceptance_dir": ".archive/ocr_acceptance/GB_1886.4-2020",
        "out_dir": "output/GB_1886.4-2020",
        "expected_pdf_type": "born_digital",
        "expected_scanned_pages": 0,
        "key_tables": [
            {
                "case_id": "GB1886_table1",
                "title_contains": "表1",
                "expected_status": "pass",
                "min_rows": 2,
                "expected_rows": [
                    ["色泽", "无色透明或白色", "取适量试样置于50mL烧杯中，在自然光下观察色泽和状态"],
                    ["状态", "玻璃态片状、粒状或粉状", "取适量试样置于50mL烧杯中，在自然光下观察色泽和状态"],
                ],
            },
            {
                "case_id": "GB1886_table2",
                "title_contains": "表2",
                "expected_status": "pass",
                "min_rows": 10,
                "expected_rows": [
                    ["总磷酸盐", "67.0"],
                    ["非活性磷酸盐", "7.5"],
                    ["pH", "5.0"],
                    ["水不溶物", "0.06"],
                ],
            },
        ],
        "key_formulas": [
            {"formula_num": "A.1", "page": 5, "must_contain": ["0.03207", "50", "m_2"]},
            {"formula_num": "A.2", "page": 6, "must_contain": ["0.03207", "20", "m_2"]},
            {"formula_num": "A.3", "page": 7, "must_contain": ["m_4", "m_5", "m_6"]},
            {"formula_num": "A.4", "page": 8, "must_contain": ["m_7", "m_8", "1000", "10", "m_9"]},
            {"formula_num": "A.5", "page": 9, "must_contain": ["m_10", "m_11", "1000"]},
            {"formula_num": "A.6", "page": 10, "must_contain": ["m_12", "m_13", "m_14"]},
        ],
        "baseline_conclusion": "ocr_ok",
    },
}


def case_by_output_id(doc_id: str) -> dict:
    return CASES[doc_id]


def iter_cases():
    return CASES.values()


def resolve_case_path(case: dict, key: str) -> Path:
    return ROOT / case[key]
