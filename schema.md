# 统一中间 JSON 数据契约（intermediate.json）

所有 Skill 共享的唯一数据契约。`parse_standard` 产出它，所有下游 Skill（指标抽取/规范性体检/入库）只消费它。
这是原型期"单 Agent + Skills" 与未来"多智能体"之间的关键解耦点：拆分 Agent 无需改动数据流。

## 顶层结构

```jsonc
{
  "doc_id": "QXXX-2024-001",          // 标准编号或自定义 ID（用于入库关联）
  "source_file": "samples/xxx.pdf",   // 原始文件相对路径
  "parsed_at": "2026-06-24T12:00:00", // 解析时间
  "meta": {                           // 封面/元信息
    "standard_number": "Q/XXX 001-2024",
    "title": "...",
    "issuing_org": "...",
    "publish_date": "2024-...",
    "implement_date": "..."
  },
  "sections": [ /* 章节树，见下 */ ],
  "tables":   [ /* 所有表格，见下 */ ],
  "figures":  [ /* 所有图清单，见下 */ ],
  "references": { /* 规范性引用文件对象 {list, section_id}，见下（check_compliance / extract 都用）*/ },
  "full_text": "...",                // 纯文本全文（按阅读顺序拼接，供 LLM 语义判断兜底）
  "schema_version": "2.0",           // schema 版本（v2.0 新增 parse_profile/pages/quality 等）
  "parse_profile": { /* 文档画像，见下 */ },
  "pages": [ /* 每页证据清单，见下 */ ],
  "page_count": 30                   // 总页数
}
```

## sections（章节树）—— 递归结构，支持多级标题
```jsonc
{
  "id": "s5",                  // 段内唯一
  "number": "5",               // 章节号，如 "5"、"5.1"、"5.1.2"
  "title": "技术要求",          // 标题文本
  "level": 1,                  // 层级（1=一级章）
  "text": "...",               // 该节正文（不含子节）
  "page": 12,                  // 起始页码（便于定位）
  "children": [ /* 子节，递归 */ ],
  "is_watermark": false,       // 是否为水印/页眉页脚（v2.0，watermark_filter 打标签）
  "watermark_reason": "",      // 水印原因（倾斜/跨页重复等）
  "title_may_be_truncated": false  // 标题是否疑似被 OCR 截断（paddle_engine 标记）
}
```

## tables（表格）—— 指标抽取的主战场
```jsonc
{
  "id": "t1",
  "title": "表1  理化指标",     // 表题（可为空）
  "page": 12,
  "section_id": "s5.2",        // 所属章节（语义关联）
  "header": ["项目", "指标", "试验方法"],
  "rows": [ ["...", "...", "..."] ],
  "raw_html": "<table>...</table>",  // 原始 HTML，备用
  "structure": {                      // 表格结构（v2.0，cells/row_count/col_count/repair_applied）
    "cells": [{"row":0,"col":0,"rowspan":1,"colspan":1,"text":"...","bbox":[...],"is_header":true}],
    "row_count": 5, "col_count": 3,
    "repair_applied": ["multi_header_flatten", "empty_row_drop"]  // 修复动作清单
  },
  "quality": {                        // 质量评估（v2.0，table_repair 产出，extract 据此跳过坏表）
    "status": "pass",                 // pass | warn | fail | needs_review（Enum，见 contracts/intermediate.py）
    "score": 95,                      // 0-100
    "flags": ["ocr_text_anomaly"],    // 质量标记清单（Enum：missing_header/possible_row_shift/...）
    "evidence": ["..."]               // 人类可读证据
  },
  "fallback": {                       // 兜底元数据（v2.0，仅 fail/needs_review/warn+ocr_anomaly 表有）
    "attempts": ["page_level_hd_or_first_pass", "full_page_crop"],
    "selected": null,                 // 选中的兜底策略（如 "vision_table_only"）
    "crop_image": "pages/table_crops/t1_p0005.png"  // 裁剪证据图（相对路径）
  }
}
```

## parse_profile（文档画像）—— v2.0 新增，run_all 报告用
```jsonc
{
  "pdf_type": "scanned",        // born_digital | scanned | hybrid
  "default_dpi": 180, "fallback_dpi": 260,
  "engine": "paddle",           // paddle | vision
  "quality_gate_enabled": true,
  "page_count": 25, "scanned_page_count": 25
}
```

## pages（每页证据清单）—— v2.0 新增，解析质量报告用
```jsonc
{
  "page": 1,
  "raw_image": "pages/raw/page_0001.png",     // 相对 out_dir
  "clean_image": "pages/clean/page_0001.png",
  "ocr_input_image": "pages/ocr_input/page_0001.png",
  "pdf_text_length": 0, "image_count": 1, "is_full_page_image": true,
  "watermark_score": 1.0, "text_sharpness_score": 0.66, "line_integrity_score": 0.005, "noise_score": 0.72,
  "preprocess_strategy": "binarize",           // none | binarize | legacy_threshold
  "strategy_reason": "watermark_score(1.00)>=0.7",
  "ocr_quality": {},                           // 占位（M4 由表格质量反算）
  "fallback_attempts": []                      // 页级 HD 兜底记录
}
```

## figures（图清单）—— 原型期先登记+关联，不强求理解图内含义
```jsonc
{
  "id": "f1",
  "title": "图1  工艺流程图",
  "page": 8,
  "section_id": "s4.1",
  "image_path": "output/<doc_id>/images/f1_p8.png",  // 抽取出的图片文件
  "caption_context": "..."  // 图题周边正文片段，辅助理解
}
```

## references（规范性引用文件）—— check_compliance 与 extract 都用
```jsonc
{
  "list": [
    { "raw": "GB/T 1.1—2020 标准化工作导则 第1部分：标准化文件的结构和起草规则",
      "number": "GB/T 1.1—2020", "title": "..." }
  ],
  "section_id": "s2"           // 通常在第2章"规范性引用文件"
}
```

## 设计原则
1. **sections/tables/figures 通过 `section_id` 互相关联**，保证"指标来自哪节、表属于哪章"可追溯。
2. **full_text 兜底**：结构化字段抽取失败时，LLM 可在全文上做语义兜底。
3. **加字段不加结构**：原型演进时优先扩展现有对象字段，保持顶层 6 个数组稳定。
