# -*- coding: utf-8 -*-
"""
标准横向对比与防伪核查技能
"""

from .comparator import (
    StandardDocument,
    export_clean_markdown,
    export_excel_summary,
    clean_markdown_table_content,
    check_ocr_health
)

__all__ = [
    "StandardDocument",
    "export_clean_markdown",
    "export_excel_summary",
    "clean_markdown_table_content",
    "check_ocr_health"
]

