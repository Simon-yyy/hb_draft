# -*- coding: utf-8 -*-
"""
scripts/regen_rules/json_rules.py

T3 子线：JSON AST 树投影与元数据同步规则
- RuleJsonAstSync (R-JSON-01): 保障 JSON AST 树键路径 100% 完整性，元数据投影规范化
"""

import copy
from typing import Dict, List, Any
from .rulebook import BaseRule, RuleContext


class RuleJsonAstSync(BaseRule):
    """【R-JSON-01】JSON AST 树投影与元数据规范同步"""
    rule_id = "R-JSON-01"
    name = "JSON AST Tree Projection & Sync"
    category = "json"
    priority = 100

    def apply(self, ctx: RuleContext) -> None:
        # 深拷贝原始 JSON，确保不破坏原始内存对象
        new_json = copy.deepcopy(ctx.raw_intermediate)

        # 1. 投影更新元数据
        if "meta" not in new_json or not isinstance(new_json["meta"], dict):
            new_json["meta"] = {}

        for k, v in ctx.canonical_meta.items():
            new_json["meta"][k] = v

        # 2. 投影规范排版后的章节树
        cleaned_secs = []
        for s in ctx.processed_sections:
            s_copy = dict(s)
            # 移除排序内部临时字段
            s_copy.pop("_orig_idx", None)
            cleaned_secs.append(s_copy)

        new_json["sections"] = cleaned_secs

        # 3. 投影表格列表
        if ctx.processed_tables:
            new_json["tables"] = ctx.processed_tables

        new_json["source_evidence_version"] = 1
        ctx.out_intermediate_json = new_json
