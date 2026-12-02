# -*- coding: utf-8 -*-
"""
scripts/regen_rules package

格式化重生成规则库与引擎：
- rulebook: 规则注册中心、BaseRule 基类与未命中打标机制
- text_rules: T1 文本与章节结构规则 (R-META-*, R-NOISE-*, R-SEC-*, R-APP-*)
- table_rules: T2 表格规则 (R-TBL-*)
- json_rules: T3 JSON AST 树与元数据投影规则
"""

from .rulebook import RuleRegistry, BaseRule, RuleContext, RuleMiss
from .text_rules import (
    RuleMetaCard,
    RuleMetaTitleAnchor,
    RuleNoiseStripDump,
    RuleNoisePageNumbers,
    RuleNoiseCjkSpaces,
    RuleSectionOrdering,
    RuleAppendixOrdering,
)
from .table_rules import RuleTableEmbed, RuleTableStandalone
from .json_rules import RuleJsonAstSync

def build_default_registry() -> RuleRegistry:
    reg = RuleRegistry()
    reg.register(RuleMetaTitleAnchor)
    reg.register(RuleMetaCard)
    reg.register(RuleNoiseStripDump)
    reg.register(RuleNoisePageNumbers)
    reg.register(RuleNoiseCjkSpaces)
    reg.register(RuleSectionOrdering)
    reg.register(RuleAppendixOrdering)
    reg.register(RuleTableEmbed)
    reg.register(RuleTableStandalone)
    reg.register(RuleJsonAstSync)
    return reg

default_registry = build_default_registry()

__all__ = [
    "RuleRegistry",
    "BaseRule",
    "RuleContext",
    "RuleMiss",
    "RuleMetaCard",
    "RuleMetaTitleAnchor",
    "RuleNoiseStripDump",
    "RuleNoisePageNumbers",
    "RuleNoiseCjkSpaces",
    "RuleSectionOrdering",
    "RuleAppendixOrdering",
    "RuleTableEmbed",
    "RuleTableStandalone",
    "RuleJsonAstSync",
    "build_default_registry",
    "default_registry",
]

