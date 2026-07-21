# -*- coding: utf-8 -*-
from __future__ import annotations

from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


CASES = {
    "验证_GBT20994": {
        "doc_id": "验证_GBT20994",
        "source_pdf": "问题总结/测试/GBT 20994-2007 高压直流输电系统用并联电容器及交流滤波电容器.pdf",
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
        "source_pdf": "问题总结/测试/（高清版）GB∕T 15843.2-2024 网络安全技术　实体鉴别　第2部分：采用鉴别式加密的机制.pdf",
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
        "source_pdf": "问题总结/测试/丝绸内裤-unlocked.pdf",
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
        "source_pdf": "问题总结/测试/连衣裙-unlocked.pdf",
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
}


def case_by_output_id(doc_id: str) -> dict:
    return CASES[doc_id]


def iter_cases():
    return CASES.values()


def resolve_case_path(case: dict, key: str) -> Path:
    return ROOT / case[key]
