#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
生成三份节水型工业/产业园区标准的技术指标与鼓励性指标横向对比分析矩阵（精简版）
涵盖：
1. 北京市：DB11/T 936.17-2022《节水评价规范 第17部分：产业园区》
2. 安徽省：DB34/T 4699-2024《节水型工业园区评价标准》
3. 宁夏区：DB64/T 1532-2017《节水型工业园区评价标准》

遵循规范：彻底去除条款、分值权重、考核性质，只保留核心指标要求与差异分析。
无任何 <br> 标签，纯净适配 Typora 与 Excel/JSON。
"""

import json
import os
import sys

TECHNICAL_COMPARISON = [
    {
        "id": "PARK_TECH_01",
        "theme": "工业用水重复利用率",
        "dimension": "水资源循环高效利用",
        "db11_req": "工业用水量排名前三位的行业中所有工业企业单位产品取水量不大于定额通用值（达标率 100%），重点行业企业工业用水重复利用率达到先进水平。",
        "db34_req": "园区年用水量超过（含）1万立方米的高耗水行业工业企业，工业用水重复利用率均满足相关管控要求。",
        "db64_req": "园区工业用水重复利用率达到 90% 以上。",
        "analysis": "宁夏地标作为干旱缺水地区直接设定了 ≥90% 的硬性门槛；安徽地标聚焦年用水1万方以上高耗水企业管控达标；北京重点抓排名前三行业企业定额达标率 100%。"
    },
    {
        "id": "PARK_TECH_02",
        "theme": "供水管网漏损控制",
        "dimension": "管网与终端漏损控制",
        "db11_req": "现场抽检非居民用水户平均管网漏损率 ≤ 4%，公共场所用水设备设施不得检出任何漏水点。",
        "db34_req": "园区公共供水管网漏损率 ≤ 6%。",
        "db64_req": "有详细的园区供水管网图和计量器具台账，定期对公共管网检漏和维护，杜绝管网漏损与跑冒滴漏。",
        "analysis": "北京地标最为严苛，要求管网漏损率 ≤ 4% 且严禁检出漏水点；安徽地标定为 ≤ 6%；宁夏地标通过管网图与常态巡检进行制度化控漏。"
    },
    {
        "id": "PARK_TECH_03",
        "theme": "非常规水源与污水再生利用率",
        "dimension": "替代水源与污水资源化",
        "db11_req": "园区污水处理率达 100%，绿地必须使用再生水灌溉，园区再生水替代率达到 6% 以上。",
        "db34_req": "缺水城市园区污废水处理后利用比例超过（含）25%、非缺水城市利用比例超过（含）15%。",
        "db64_req": "园区污水集中处理率达到 100%，污水处理回用率达到 50% 以上，污水达标排放率 100%。",
        "analysis": "宁夏地标地处黄河流域生态红线区，对污水处理回用率要求最高（≥ 50%）；安徽按缺水城市分级管控（15%~25%）；北京重点考核绿化再生水灌溉与管网覆盖。"
    },
    {
        "id": "PARK_TECH_04",
        "theme": "万元产值/增加值用水量下降控制",
        "dimension": "用水强度与定额约束",
        "db11_req": "万元工业增加值用水量年下降率达到 1%~3%（根据与全市平均值对比分阶梯考核降幅）。",
        "db34_req": "满足所在县（区）同期“双控方案”降幅管控目标，且万元工业增加值用水量连续 3 年逐年下降。",
        "db64_req": "万元工业产值用水量近两年年均下降率达到 5% 以上。",
        "analysis": "三者均考察工业取水强度降幅。宁夏考核万元工业产值年均下降 ≥ 5%；北京按全市平均水平阶梯设定下降率；安徽要求连续 3 年持续下降。"
    },
    {
        "id": "PARK_TECH_05",
        "theme": "节水型企业创建与覆盖率",
        "dimension": "园区微观载体节水培育",
        "db11_req": "园区内节水型企业覆盖率达到 40% 以上。",
        "db34_req": "园区节水型工业企业用水总量占园区工业用水量超过（含）60%，或节水型企业数量占园区企业总数超过（含）50%。",
        "db64_req": "园区内重点工业企业节水型企业覆盖率达到 80% 以上。",
        "analysis": "宁夏指标门槛最高（要求覆盖率 ≥ 80%）；安徽地标创新引入“用水量占比（≥60%）或企业数量占比（≥50%）”双通道考核机制；北京要求覆盖率 ≥ 40%。"
    },
    {
        "id": "PARK_TECH_06",
        "theme": "园林绿化高效节水灌溉率",
        "dimension": "公共绿化用水效率",
        "db11_req": "园区内园林绿地喷灌、微灌等高效节水灌溉面积与总灌溉面积比值达到 98% 以上。",
        "db34_req": "缺水城市绿化节水灌溉率达到 30% 以上、非缺水城市达到 20% 以上（采用微灌或中水、雨水等非常规水）。",
        "db64_req": "园区绿化节水灌溉率达到 100%。",
        "analysis": "北京和宁夏均将绿化节水灌溉推至极高标准（98%~100%全覆盖）；安徽按缺水与非缺水城市实施阶梯达标。"
    }
]

ENCOURAGING_COMPARISON = [
    {
        "id": "PARK_ENC_01",
        "theme": "企业间串联用水与循环共生",
        "dimension": "工业水梯级循环利用",
        "db11_req": "推进工业用水系统串联用水，实现高耗水企业间分质供水与梯级循环利用。",
        "db34_req": "园区实现企业间串联用水，促进企业间水资源循环共生。",
        "db64_req": "推广应用工业循环水深度处理回用技术，鼓励企业间开展余热余水梯级共生利用。",
        "analysis": "安徽地标单列鼓励指标项，直接将企业间串联用水列为核心加分项；北京与宁夏将其作为工业集聚区推荐模式。"
    },
    {
        "id": "PARK_ENC_02",
        "theme": "智慧节水监控平台建设",
        "dimension": "数字化精准治水",
        "db11_req": "推动重点用水户取用水实时在线监测系统建设，完善动态感知网络。",
        "db34_req": "园区建成节水监控平台，实现对主干管网及主要用水户水量在线计量监控，具备统计、分析、预警功能，并与省级平台联通。",
        "db64_req": "园区全面实施用水在线监测，对主要工业用水户进行全天候动态监测与用水管理。",
        "analysis": "安徽地标将具备智能预警且能对接省级平台的信息化系统作为鼓励创新项；宁夏与北京将其作为规范管理与准入要求。"
    },
    {
        "id": "PARK_ENC_03",
        "theme": "水效领跑者企业培育与标杆示范",
        "dimension": "标杆引领与示范带动",
        "db11_req": "积极培育国家级与市级水效领跑者企业，发挥标杆示范引领作用。",
        "db34_req": "园区或园区企业获得国家“水效领跑者”称号。",
        "db64_req": "组织开展节水型企业与水效标杆企业创建活动，培育行业节水领跑标杆。",
        "analysis": "安徽设立明确的领跑者专项加分；三地均将国家及省市级水效领跑者作为工业园区高质量发展的关键示范指标。"
    },
    {
        "id": "PARK_ENC_04",
        "theme": "合同节水管理 (EPC) 模式",
        "dimension": "市场化机制创新",
        "db11_req": "鼓励园区及园区企业引入第三方专业节水服务机构，采用节水托管与合同节水模式。",
        "db34_req": "园区开展合同节水管理或其他具有示范引领效能的创新工作。",
        "db64_req": "引导社会化资本与专业技术团队参与园区企业节水诊断与技术改造。",
        "analysis": "安徽地标明确赋予合同节水管理创新加分；各地均鼓励园区通过第三方市场化模式推进专业节水改造。"
    },
    {
        "id": "PARK_ENC_05",
        "theme": "海绵园区建设与可渗透地面滞蓄",
        "dimension": "低影响开发与雨水滞蓄",
        "db11_req": "园区可渗透地面面积覆盖率 ≥ 40%，新建项目人行道、庭院等硬化地面透水铺装率 ≥ 70%。",
        "db34_req": "配套建设雨水集蓄利用设施与海绵型生态设施。",
        "db64_req": "因地制宜建设雨水滞蓄与集蓄利用设施，提高雨水综合利用水平。",
        "analysis": "北京地标给出了全国极具代表性的高精度海绵园区定量线（可渗透面 ≥40%，透水铺装 ≥70%）；安徽与宁夏侧重集蓄利用设施建设。"
    }
]

def generate_markdown(tech_data, enc_data, output_path):
    md_content = """# 三份节水型工业/产业园区标准技术与鼓励性指标横向对比分析报告

## 一、概述与横向对齐说明

本次对比涵盖三份节水型产业/工业园区地方标准：
1. **北京市**：`DB11/T 936.17-2022 节水评价规范 第17部分：产业园区`
2. **安徽省**：`DB34/T 4699-2024 节水型工业园区评价标准`
3. **宁夏回族自治区**：`DB64/T 1532-2017 节水型工业园区评价标准`

本分析以**“工业园区核心业务维度”**为统一中轴，**彻底去除了条款出处、分值权重与考核性质，仅保留纯粹的核心指标要求**，消除任何 HTML 换行标签，完美适配各类本地 Markdown 阅读器（如 Typora 等）。

---

## 二、节水型工业园区技术指标横向对比矩阵表 (核心维度对比)

| 序号 | 核心维度 / 主题 | 北京地标：DB11/T 936.17-2022 | 安徽地标：DB34/T 4699-2024 | 宁夏地标：DB64/T 1532-2017 | 严苛度与差异横向对比 |
|:---:|:---|:---|:---|:---|:---|
"""
    for item in tech_data:
        md_content += f"| **{item['id']}** | **{item['theme']}** | {item['db11_req']} | {item['db34_req']} | {item['db64_req']} | {item['analysis']} |\n"

    md_content += """

---

## 三、节水型工业园区鼓励性指标横向对比矩阵表 (加分项与创新维度对比)

| 序号 | 鼓励创新维度 / 主题 | 北京地标：DB11/T 936.17-2022 | 安徽地标：DB34/T 4699-2024 | 宁夏地标：DB64/T 1532-2017 | 时代特征与引导方向分析 |
|:---:|:---|:---|:---|:---|:---|
"""
    for item in enc_data:
        md_content += f"| **{item['id']}** | **{item['theme']}** | {item['db11_req']} | {item['db34_req']} | {item['db64_req']} | {item['analysis']} |\n"

    md_content += """

---

## 四、对比总结与执行建议

1. **工业水循环与污水资源化是园区最核心红线**：
   - 宁夏地标受黄河流域水资源红线约束，设立了最严苛的**工业用水重复利用率（≥90%）**和**污水处理回用率（≥50%）**底线；
   - 安徽新标（2024年发布）则细分缺水城市与非缺水城市，实行差异化回用率控制（15%~25%），更加注重分类指导。

2. **微观主体考核方式演进**：
   - 在节水型企业创建上，安徽地标打破了传统的单一企业数量比例，创新提出了**“用水总量占比（≥60%）或企业数量占比（≥50%）”**的双通道考核，抓大放小，更具工业实际操作性。

3. **数字化监控与企业间循环共生全面兴起**：
   - 智慧节水平台（管网流量在线监控与预警）以及企业间工业水梯级串联利用，在安徽地标等新标准中均已上升为重点鼓励创新加分项。
"""
    with open(output_path, "w", encoding="utf-8") as f:
        f.write(md_content)
    print(f"Generated Markdown: {output_path}")

def generate_json(tech_data, enc_data, output_path):
    out = {
        "title": "三份节水型工业园区标准技术与鼓励性指标横向对比数据集（精简版）",
        "description": "基于业务技术维度对齐的 DB11/T 936.17-2022、DB34/T 4699-2024、DB64/T 1532-2017 纯净指标要求横向对比",
        "technical_indicators_comparison": tech_data,
        "encouraging_indicators_comparison": enc_data
    }
    with open(output_path, "w", encoding="utf-8") as f:
        json.dump(out, f, ensure_ascii=False, indent=2)
    print(f"Generated JSON: {output_path}")

def generate_excel(tech_data, enc_data, excel_path):
    try:
        from openpyxl import Workbook, load_workbook
        from openpyxl.styles import Font, Alignment, PatternFill, Border, Side
        from openpyxl.utils import get_column_letter
    except ImportError:
        print("openpyxl not available, skipping excel generation")
        return

    wb = Workbook()
    wb.remove(wb.active)  # 移除默认空白 sheet

    # 1. 导入三份工业园区标准的全部提取表格
    doc_paths = [
        ("result/062_DB11T936.17-2022_产业园区/intermediate.json", "北京DB11_产业园区"),
        ("result/DB34_T 4699-2024_节水型工业园区/intermediate.json", "安徽DB34_工业园区"),
        ("result/DB64_T 1532-2017_节水型工业园区/intermediate.json", "宁夏DB64_工业园区")
    ]

    for p, sheet_name in doc_paths:
        if not os.path.isfile(p):
            continue
        with open(p, encoding='utf-8') as f:
            data = json.load(f)
        tables = data.get("tables", [])
        ws = wb.create_sheet(title=sheet_name[:28])
        cur_row = 1
        for idx, t in enumerate(tables):
            title = t.get("title") or f"表{idx+1}"
            page = t.get("page")
            cell = ws.cell(row=cur_row, column=1, value=f"【表{idx+1}】{title} (第{page}页)")
            cell.font = Font(name="微软雅黑", bold=True, size=11, color="003366")
            cur_row += 1
            
            header = t.get("header", [])
            rows = t.get("rows", [])
            if header:
                ws.append([str(c) for c in header])
                for c in ws[cur_row]:
                    c.font = Font(name="微软雅黑", bold=True, color="FFFFFF")
                    c.fill = PatternFill(start_color="4F81BD", end_color="4F81BD", fill_type="solid")
                cur_row += 1
            for r in rows:
                ws.append([str(c) for c in r])
                cur_row += 1
            cur_row += 2

    # 2. 写入对比 Sheet
    header_font = Font(name="微软雅黑", size=11, bold=True, color="FFFFFF")
    header_fill = PatternFill(start_color="1F497D", end_color="1F497D", fill_type="solid")
    enc_header_fill = PatternFill(start_color="375623", end_color="375623", fill_type="solid")
    body_font = Font(name="微软雅黑", size=10)
    bold_body_font = Font(name="微软雅黑", size=10, bold=True)
    align_center = Alignment(horizontal="center", vertical="center", wrap_text=True)
    align_left = Alignment(horizontal="left", vertical="center", wrap_text=True)
    thin_border = Border(
        left=Side(style='thin', color='D9D9D9'),
        right=Side(style='thin', color='D9D9D9'),
        top=Side(style='thin', color='D9D9D9'),
        bottom=Side(style='thin', color='D9D9D9')
    )

    def write_comparison_sheet(ws, data, is_enc=False):
        headers = [
            "序号", "核心维度/主题", "北京地标：DB11/T 936.17-2022",
            "安徽地标：DB34/T 4699-2024", "宁夏地标：DB64/T 1532-2017", "严苛度与差异横向对比"
        ]
        ws.append(headers)
        fill_to_use = enc_header_fill if is_enc else header_fill
        for col_idx in range(1, 7):
            cell = ws.cell(row=1, column=col_idx)
            cell.font = header_font
            cell.fill = fill_to_use
            cell.alignment = align_center
            cell.border = thin_border
        ws.row_dimensions[1].height = 28

        for r_idx, item in enumerate(data, start=2):
            row_vals = [
                item["id"],
                item["theme"],
                item["db11_req"],
                item["db34_req"],
                item["db64_req"],
                item["analysis"]
            ]
            ws.append(row_vals)
            ws.row_dimensions[r_idx].height = 60
            for col_idx in range(1, 7):
                cell = ws.cell(row=r_idx, column=col_idx)
                cell.font = body_font
                cell.border = thin_border
                if col_idx in (1, 2):
                    cell.alignment = align_center
                    if col_idx == 2:
                        cell.font = bold_body_font
                else:
                    cell.alignment = align_left

        col_widths = {1: 15, 2: 24, 3: 38, 4: 38, 5: 38, 6: 35}
        for col_idx, width in col_widths.items():
            ws.column_dimensions[get_column_letter(col_idx)].width = width

    ws_tech = wb.create_sheet(title="技术指标横向对比")
    write_comparison_sheet(ws_tech, tech_data, is_enc=False)

    ws_enc = wb.create_sheet(title="鼓励性指标横向对比")
    write_comparison_sheet(ws_enc, enc_data, is_enc=True)

    wb.save(excel_path)
    print(f"Generated Excel: {excel_path}")

if __name__ == "__main__":
    md_file = "result/三份工业园区标准技术与鼓励性指标横向对比分析.md"
    json_file = "result/工业园区指标横向对比表.json"
    xlsx_file = "result/工业园区节水标准全量表格与横向对比汇总.xlsx"

    generate_markdown(TECHNICAL_COMPARISON, ENCOURAGING_COMPARISON, md_file)
    generate_json(TECHNICAL_COMPARISON, ENCOURAGING_COMPARISON, json_file)
    generate_excel(TECHNICAL_COMPARISON, ENCOURAGING_COMPARISON, xlsx_file)

