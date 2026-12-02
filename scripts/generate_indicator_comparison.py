#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
生成三份节水标准的技术指标与鼓励性指标横向对比分析矩阵（精简版）
去除条款、分值权重、考核性质，只保留核心指标要求与差异分析。
彻底消除 <br> 标签，纯净适配 Typora 与 Excel/JSON。
"""

import json
import os
import sys

# 精简对比数据结构定义（纯净指标要求，无条款、无分值、无考核性质）
TECHNICAL_COMPARISON = [
    {
        "id": "TECH_01",
        "theme": "节水型器具普及率",
        "dimension": "基础节水器具",
        "gbt_26922_req": "餐饮、洗浴、水上项目、客房、洗衣房、洗车等重点环节节水型器具普及率均应达到 100%（涵盖水嘴、洗碗机、洗菜机、淋浴器、便器冲水阀、喷头等）。",
        "db13_5652_1_req": "节水器具配备符合 GB/T 31436，强制使用 2 级及以上水效等级用水器具，节水器具普及率应达到 100%。",
        "db3301_0283_req": "节水器具普及率应达到 100%（计算公式：节水器具数量 ÷ 总用水器具数量 × 100%）。",
        "analysis": "三者均强制要求 100% 普及；国标分服务业态考察；河北明确要求 2 级以上水效；杭州给出定量计算公式。"
    },
    {
        "id": "TECH_02",
        "theme": "用水器具及设备漏损控制",
        "dimension": "管网与终端漏损",
        "gbt_26922_req": "用水器具漏失率不大于 2%。",
        "db13_5652_1_req": "定期对设施设备检漏维修，杜绝跑冒滴漏；管网漏损率满足先进节水型单位要求（≤ 2%）。",
        "db3301_0283_req": "用水器具（设备）漏失率 ≤ 2%（计算公式：漏水件数 ÷ 总件数 × 100%）。",
        "analysis": "国标与杭州地标均将漏失率上限锚定为 ≤2%，杭州按公式严格核算。"
    },
    {
        "id": "TECH_03",
        "theme": "水计量器具配备率与计量率",
        "dimension": "水计量监测",
        "gbt_26922_req": "水计量器具的配备和管理应达到 GB 24789 的要求。",
        "db13_5652_1_req": "水计量器具配备率符合 GB/T 24789 规定；有两类以上水源、不同用途实施分类分级计量（一级100%、二级≥95%）。",
        "db3301_0283_req": "二级水表计量率 ≥ 95%（计算公式：二级水表水量之和 ÷ 一级水表水量 × 100%）。",
        "analysis": "国标和河北要求器具配备率符合 GB 24789；杭州独创要求二级水表水量占比达到 95%。"
    },
    {
        "id": "TECH_04",
        "theme": "冷却水循环利用与补水控制",
        "dimension": "循环冷却用水",
        "gbt_26922_req": "空调设备冷却水应循环利用，严禁直流排放。",
        "db13_5652_1_req": "循环冷却水系统应配备水处理及旁滤设施，提高浓缩倍数，严禁直排。",
        "db3301_0283_req": "中央空调冷却补水率 ≤ 1%（计算公式：冷却塔补水量 ÷ 冷却塔总循环量 × 100%）。",
        "analysis": "国标定性要求循环利用；河北注重系统循环与防直排；杭州给出具体补水率 ≤1% 的精密控制线。"
    },
    {
        "id": "TECH_05",
        "theme": "直饮水产水率与浓水回收",
        "dimension": "特色高耗水专项",
        "gbt_26922_req": "管道直饮水系统的净化水设备产水率应不低于 70%，浓水应全部回收利用。",
        "db13_5652_1_req": "主要制水设备实施水效提升与尾水回用改造。",
        "db3301_0283_req": "制水设备管理良好且运行正常，鼓励尾水再利用。",
        "analysis": "国标针对服务业明确设定了 ≥70% 产水率底线和浓水必须回用；地方标准统筹纳入技改要求。"
    },
    {
        "id": "TECH_06",
        "theme": "用水定额与人均取水量",
        "dimension": "用水效率水平",
        "gbt_26922_req": "客房用水量应符合本地区相应等级客房定额要求。",
        "db13_5652_1_req": "年用水总量不大于计划总量；单位产出取水量符合 DB13/T 5450.2 先进值要求。",
        "db3301_0283_req": "人均综合取水量达到杭州市行业用水定额标准（计算公式：单位取水量 ÷ (人数 × 365)）。",
        "analysis": "三者均将定额作为效率基准；河北考察计划总量与先进定额，杭州考察人均取水量。"
    }
]

ENCOURAGING_COMPARISON = [
    {
        "id": "ENC_01",
        "theme": "非常规水资源利用",
        "dimension": "替代水源开发",
        "gbt_26922_req": "使用再生水、雨水等非常规水资源用于冲厕、绿化、洗车等。",
        "db13_5652_1_req": "有效利用再生水、集蓄雨水、微咸水、淡化海水、矿坑水等，配套海绵集雨设施。",
        "db3301_0283_req": "有非常规水资源利用措施，且非常规水资源利用率 ≥ 6%（计算公式：利用量 ÷ (取水总量 + 利用量)）。",
        "analysis": "杭州地标将非常规水利用量化为 ≥6%；河北扩展涵盖微咸水与淡化海水；国标鼓励使用再生水与雨水。"
    },
    {
        "id": "ENC_02",
        "theme": "智慧节水管理与数字化监控",
        "dimension": "数字化节水治理",
        "gbt_26922_req": "—（2011年制定发布，未涉及数字化平台）",
        "db13_5652_1_req": "建有用水智慧管理平台，实现用水信息采集、实时监测、运行管理、异常预警等全流程功能。",
        "db3301_0283_req": "建有节水管理计算机信息平台，平台数据准确且保持及时更新。",
        "analysis": "地标全面将“智慧物联网平台与异常预警”列为核心创新鼓励项。"
    },
    {
        "id": "ENC_03",
        "theme": "合同节水管理 (EPC) 模式",
        "dimension": "市场化机制创新",
        "gbt_26922_req": "—（制定时国内尚未推行合同节水管理）",
        "db13_5652_1_req": "明确鼓励采用合同节水管理方式，引入专业化节水服务。",
        "db3301_0283_req": "鼓励采用合同节水管理模式，引入专业节水企业实施改造托管。",
        "analysis": "河北地标（2023年发布）紧密衔接国家顶层政策，正式将其确立为评价创新加分项。"
    },
    {
        "id": "ENC_04",
        "theme": "蒸汽冷凝水深度回收利用",
        "dimension": "工业及服务业余水利用",
        "gbt_26922_req": "锅炉冷凝水应回收利用；洗衣房应使用蒸汽熨烫冷凝水回收装置。",
        "db13_5652_1_req": "供热与蒸汽系统推行凝结水闭式回收技术，提升水热资源利用率。",
        "db3301_0283_req": "蒸汽冷凝水回收率 ≥ 60%（计算公式：年冷凝水回收量 ÷ 年发气量 × 100%）。",
        "analysis": "国标视冷凝水回收为常规技术要求；杭州地标作为量化鼓励加分项，并给出 ≥60% 的精准回收门槛。"
    },
    {
        "id": "ENC_05",
        "theme": "特色工艺与节水技术创新",
        "dimension": "行业专用特色创新",
        "gbt_26922_req": "大型公共浴室采用高位冷热水箱重力流供水；洗车环节采用无水洗车、微水洗车等先进技术。",
        "db13_5652_1_req": "发挥自身优势自主开展节水技术、节水产品创新研发；节水新技术、新产品在行业的应用及推广。",
        "db3301_0283_req": "使用微喷灌、滴灌等高效节水方式进行绿化灌溉。",
        "analysis": "国标针对洗浴中心与汽车清洗两大服务业特定场景；杭州侧重绿化微灌；河北强调自主技术研发与专利转化。"
    }
]

def generate_markdown(tech_data, enc_data, output_path):
    md_content = """# 三份节水评价标准技术指标与鼓励性指标横向对比分析报告

## 一、概述与横向对齐说明

针对三份标准（国家标准 GB/T 26922-2011、河北地标 DB13/T 5652.1-2023、杭州地标 DB3301/T 0283-2019）的技术体系差异，本分析以**“业务技术核心维度”**作为统一锚点，**去除了冗余的条款出处、分值权重与考核性质，仅保留纯粹的核心指标要求**，消除任何 HTML 换行标签，完美适配各类本地 Markdown 阅读器（如 Typora 等）。

---

## 二、技术指标横向对比矩阵表 (核心维度对比)

| 序号 | 核心维度 / 主题 | 国标：GB/T 26922-2011 | 河北地标：DB13/T 5652.1-2023 | 杭州地标：DB3301/T 0283-2019 | 严苛度与差异横向对比 |
|:---:|:---|:---|:---|:---|:---|
"""
    for item in tech_data:
        md_content += f"| **{item['id']}** | **{item['theme']}** | {item['gbt_26922_req']} | {item['db13_5652_1_req']} | {item['db3301_0283_req']} | {item['analysis']} |\n"

    md_content += """

---

## 三、鼓励性指标横向对比矩阵表 (加分项与创新维度对比)

| 序号 | 鼓励创新维度 / 主题 | 国标：GB/T 26922-2011 | 河北地标：DB13/T 5652.1-2023 | 杭州地标：DB3301/T 0283-2019 | 时代特征与引导方向分析 |
|:---:|:---|:---|:---|:---|:---|
"""
    for item in enc_data:
        md_content += f"| **{item['id']}** | **{item['theme']}** | {item['gbt_26922_req']} | {item['db13_5652_1_req']} | {item['db3301_0283_req']} | {item['analysis']} |\n"

    md_content += """

---

## 四、对比总结与执行建议

1. **从定性检查到定量计算的演进**：
   - **国标 (2011)** 偏重服务业现场行为规范（如“不应存在过水洗菜”、“保证洗碗机满负荷运行”），适合用于现场排查；
   - **地方标准 (2019/2023)** 全面转向公式化计算（漏失率、计量率、冷却补水率、利用率均附带标准计算式），更易实施量化考核。

2. **强制标准与水效等级的结合**：
   - 河北地标特别强调了**“2级及以上水效等级”**的硬性准入，标志着节水型单位评价已全面对接国家《水效标识管理办法》。

3. **数字化与市场化创新成为标配**：
   - 智慧节水平台（实时在线监测与预警）以及合同节水管理在近年来的地方标准中均已成为重要的鼓励性加分支撑点。
"""
    with open(output_path, "w", encoding="utf-8") as f:
        f.write(md_content)
    print(f"Generated Markdown: {output_path}")

def generate_json(tech_data, enc_data, output_path):
    out = {
        "title": "三份节水标准技术与鼓励性指标横向对比数据集（精简版）",
        "description": "基于业务技术维度对齐的 GB/T 26922-2011、DB13/T 5652.1-2023、DB3301/T 0283-2019 纯净指标要求横向对比",
        "technical_indicators_comparison": tech_data,
        "encouraging_indicators_comparison": enc_data
    }
    with open(output_path, "w", encoding="utf-8") as f:
        json.dump(out, f, ensure_ascii=False, indent=2)
    print(f"Generated JSON: {output_path}")

def append_to_excel(tech_data, enc_data, excel_path):
    try:
        from openpyxl import load_workbook
        from openpyxl.styles import Font, Alignment, PatternFill, Border, Side
        from openpyxl.utils import get_column_letter
    except ImportError:
        print("openpyxl not available in current python env, skipping excel update")
        return

    wb = load_workbook(excel_path)
    
    # 样式配置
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

    def write_sheet(ws, data, is_enc=False):
        headers = [
            "序号", "核心维度/主题", "国标：GB/T 26922-2011",
            "河北地标：DB13/T 5652.1-2023", "杭州地标：DB3301/T 0283-2019", "严苛度与差异横向对比"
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
                item["gbt_26922_req"],
                item["db13_5652_1_req"],
                item["db3301_0283_req"],
                item["analysis"]
            ]
            ws.append(row_vals)
            ws.row_dimensions[r_idx].height = 55  # 精简后高度适中
            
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
        
        # 调整列宽
        col_widths = {1: 12, 2: 24, 3: 38, 4: 38, 5: 38, 6: 35}
        for col_idx, width in col_widths.items():
            ws.column_dimensions[get_column_letter(col_idx)].width = width

    # 1. 技术指标横向对比
    if "技术指标横向对比" in wb.sheetnames:
        del wb["技术指标横向对比"]
    ws_tech = wb.create_sheet(title="技术指标横向对比")
    write_sheet(ws_tech, tech_data, is_enc=False)

    # 2. 鼓励性指标横向对比
    if "鼓励性指标横向对比" in wb.sheetnames:
        del wb["鼓励性指标横向对比"]
    ws_enc = wb.create_sheet(title="鼓励性指标横向对比")
    write_sheet(ws_enc, enc_data, is_enc=True)

    wb.save(excel_path)
    print(f"Updated Excel with simplified comparison sheets: {excel_path}")

if __name__ == "__main__":
    md_file = "result/三份标准技术与鼓励性指标横向对比分析.md"
    json_file = "result/三份标准指标横向对比表.json"
    xlsx_file = "result/三份文件全量表格汇总.xlsx"
    
    generate_markdown(TECHNICAL_COMPARISON, ENCOURAGING_COMPARISON, md_file)
    generate_json(TECHNICAL_COMPARISON, ENCOURAGING_COMPARISON, json_file)
    append_to_excel(TECHNICAL_COMPARISON, ENCOURAGING_COMPARISON, xlsx_file)
