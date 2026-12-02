# -*- coding: utf-8 -*-
"""
scripts/regen_rules/rulebook.py

规则注册中心、执行上下文与未命中打标机制 (Rulebook & Registry)
遵循原则：
1. 事实源只读：原始 intermediate.json / markdown 为只读输入；
2. 守恒不删减：规则只调整排版，不删减技术内容；
3. 未命中打标：未能归类或识别的异常节点，原样保留并打标 <!-- RULE-MISS: id:reason -->。
"""

import sys
import re
from dataclasses import dataclass, field
from typing import Dict, List, Any, Optional, Type, Callable


@dataclass
class RuleMiss:
    """未命中规则的异常节点记录"""
    rule_id: str
    target_id: str
    snippet: str
    reason: str

    def to_markdown_tag(self) -> str:
        safe_snippet = re.sub(r'[\r\n]+', ' ', self.snippet)[:80]
        return f"<!-- RULE-MISS: [{self.rule_id}] node='{self.target_id}' reason='{self.reason}' snippet='{safe_snippet}' -->"


@dataclass
class RuleContext:
    """重生成执行上下文，在各个规则之间流转"""
    doc_dir: str
    dir_name: str
    raw_intermediate: Dict[str, Any]
    raw_ocr_text: str = ""
    raw_tables_text: str = ""

    # 规范化后的元数据
    canonical_std_no: str = ""
    canonical_title: str = ""
    canonical_meta: Dict[str, Any] = field(default_factory=dict)

    # 处理后的数据
    processed_sections: List[Dict[str, Any]] = field(default_factory=list)
    processed_tables: List[Dict[str, Any]] = field(default_factory=list)

    # 渲染输出文本
    out_ocr_text_md: str = ""
    out_tables_md: str = ""
    out_intermediate_json: Dict[str, Any] = field(default_factory=dict)

    # 规则执行统计与未命中记录
    applied_rules: List[str] = field(default_factory=list)
    rule_misses: List[RuleMiss] = field(default_factory=list)
    warnings: List[str] = field(default_factory=list)
    errors: List[str] = field(default_factory=list)
    source_faithful: bool = True

    def __post_init__(self):
        # 事实源深度拷贝隔离，防止规则执行过程中就地篡改事实真值
        import copy
        self.raw_intermediate = copy.deepcopy(self.raw_intermediate)

    def is_successful(self) -> bool:
        return len(self.errors) == 0


class BaseRule:
    """规则基类"""
    rule_id: str = "BASE-00"
    name: str = "Base Rule"
    category: str = "general"  # meta, noise, structure, table, json
    priority: int = 100        # 数字越小越先执行

    def apply(self, ctx: RuleContext) -> None:
        raise NotImplementedError


class RuleRegistry:
    """规则注册与调度器"""
    def __init__(self):
        self._rules: List[BaseRule] = []

    def register(self, rule_cls: Type[BaseRule]) -> None:
        inst = rule_cls()
        self._rules.append(inst)
        self._rules.sort(key=lambda r: r.priority)

    def execute_all(self, ctx: RuleContext) -> None:
        for rule in self._rules:
            try:
                rule.apply(ctx)
                ctx.applied_rules.append(rule.rule_id)
            except Exception as e:
                err_msg = f"Rule {rule.rule_id} ({rule.name}) execution error: {str(e)}"
                ctx.errors.append(err_msg)
                ctx.warnings.append(err_msg)

    def get_registered_rules(self) -> List[Dict[str, Any]]:
        return [
            {
                "rule_id": r.rule_id,
                "name": r.name,
                "category": r.category,
                "priority": r.priority
            }
            for r in self._rules
        ]


default_registry = RuleRegistry()
