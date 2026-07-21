# -*- coding: utf-8 -*-
"""
视觉解析 prompt 库 —— 把"看页面图→结构化JSON"的指令固化。
确定性指令优先，保证不同页面、多次调用结果可复现（体检场景要求稳定）。

每页输出统一 schema（parse_one_page 的返回）：
{
  "page": 16,
  "blocks": [
    {"type": "heading", "number": "5.1", "text": "技术要求", "level": 2},
    {"type": "paragraph", "text": "..."},
    {"type": "table", "title": "表1  理化指标", "header": [...], "rows": [[...]],
     "is_continued": false},
    {"type": "figure", "title": "图2  ...", "caption": "..."}
  ],
  "is_toc": false,
  "is_cover": false
}
"""

PAGE_SCHEMA_DESC = """\
请识别本页内容并按如下结构输出 JSON：
{
  "page": <本页页码>,
  "is_cover": <是否封面页 true/false>,
  "is_toc": <是否目录页 true/false>,
  "blocks": [
    // 按页面从上到下的阅读顺序输出每个内容块，type 取以下之一：
    {"type": "heading", "number": "<章节号,如 5 / 5.1 / 5.1.2,无则空串>", "text": "<标题文字>", "level": <1=一级章,2=二级,依此类推>},
    {"type": "paragraph", "text": "<正文段落>"},
    {"type": "table", "title": "<表题,如 表1 理化指标;无表题则空串>", "header": ["<列头1>", "..."], "rows": [["<单元格>", "..."]], "is_continued": <本表是否从上一页延续来 true/false>},
    {"type": "figure", "title": "<图题,如图2 ...;无图题则空串>", "caption": "<图题或周边说明文字>"}
  ]
}"""

PAGE_RULES = """\
识别规则（务必严格遵守）：
1. 章节号(number)只填标准编号体系中的数字层级(如 4、4.1、4.1.2)，不要把列表项序号(如 1) 2)) 或 a) b)) 当成章节号。
2. heading 的 level = number 中"."的个数 + 1；没有 number 的标题(如"前言""参考文献") level 填 1，number 填空串。
3. 表格：把整张表的列头放 header，数据行放 rows，保持行列对齐；合并单元格的内容在每个跨格单元格重复填写。若本页表格是上一页表格的延续(无重复表头)，is_continued=true。
4. 图片：只记录"图"类对象(示意图/流程图/曲线图等)及其图题；不要把表格当图。
5. 忽略页眉、页脚、页码、水印。
6. 数字、单位、符号(≥ ≤ ± ℃ MPa % 等)必须原样保留，不得改写。
7. 只输出 JSON，不要任何解释。"""

PROMPT_PARSE_PAGE = PAGE_SCHEMA_DESC + "\n\n" + PAGE_RULES
