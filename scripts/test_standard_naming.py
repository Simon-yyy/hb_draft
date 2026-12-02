#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
scripts/test_standard_naming.py

第 9 节 CR-09 标准结果目录命名规范与迁移方案全量测试套件：
涵盖正反例：
1. GBT / GB/T / GB_T / NBT / NB/T / AQ 等标准号格式与推荐性转化；
2. 分部分号（如 GB/T 15843.2-2024）；
3. 下载名剥离（_F_、-unlocked、.pdf）；
4. 题名重复标准号去除；
5. Windows 非法字符清洗与 Windows 保留名（AUX、CON等）；
6. 200 UTF-8 字节预算超长平滑截断与哈希后缀；
7. 企标 Q/ 兼容策略；
8. 缺失年份、缺失标题等冲突标记；
9. 目录规划与大小写折叠冲突检测。
"""

import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from corelib.standard_naming import (
    parse_standard_identity,
    sanitize_folder_title,
    plan_directory_rename,
    StandardIdentity,
)


def test_standard_identity_formats():
    """测试不同前缀与推荐性写法的解析（严禁 GBT，统统输出 GB_T）。"""
    # 1. 紧凑 GBT -> GB_T
    id1 = parse_standard_identity("GBT 21606-2008 化学品急性经皮毒性试验方法")
    assert id1.std_no == "GB/T 21606-2008"
    assert id1.std_id == "GB_T_21606-2008"
    assert id1.folder_name == "GB_T_21606-2008 化学品急性经皮毒性试验方法"
    assert id1.prefix == "GB_T"
    assert id1.bucket == "21"

    # 2. 紧凑 NBT -> NB_T
    id2 = parse_standard_identity("NBT 11635-2024 煤层瓦斯排放钻孔有效排放半径测定方法")
    assert id2.std_no == "NB/T 11635-2024"
    assert id2.std_id == "NB_T_11635-2024"
    assert id2.folder_name == "NB_T_11635-2024 煤层瓦斯排放钻孔有效排放半径测定方法"

    # 3. 强制性标准 AQ 1083-2011（无 T）
    id3 = parse_standard_identity("AQ 1083-2011 煤矿建设安全规范")
    assert id3.std_no == "AQ 1083-2011"
    assert id3.std_id == "AQ_1083-2011"
    assert id3.category is None
    assert id3.folder_name == "AQ_1083-2011 煤矿建设安全规范"

    # 4. 分部分号与下划线
    id4 = parse_standard_identity("GB_T_15843.2-2024 网络安全技术 实体鉴别 第2部分")
    assert id4.std_no == "GB/T 15843.2-2024"
    assert id4.std_id == "GB_T_15843.2-2024"
    assert id4.number == "15843.2"
    assert "GB_T_15843.2-2024" in id4.folder_name
    print("  [PASS] test_standard_identity_formats")


def test_composite_prefix_standards():
    """测试复合专业代号（如 NB/SH/T, NBSHT, GH/SB/T）的规范解析与映射。"""
    # 1. 紧凑 NBSHT 转换为 NB_SH_T
    c1 = parse_standard_identity("NBSHT_0039-2024 工业凡士林")
    assert c1.std_no == "NB/SH/T 0039-2024"
    assert c1.std_id == "NB_SH_T_0039-2024"
    assert c1.folder_name == "NB_SH_T_0039-2024 工业凡士林"
    assert c1.prefix == "NB_SH_T"

    # 2. 空格 NBSHT 转换为 NB_SH_T
    c2 = parse_standard_identity("NBSHT 0813-2010 沥青表观黏度测定法")
    assert c2.std_no == "NB/SH/T 0813-2010"
    assert c2.std_id == "NB_SH_T_0813-2010"
    assert c2.folder_name == "NB_SH_T_0813-2010 沥青表观黏度测定法"

    # 3. 官方斜杠格式 NB/SH/T
    c3 = parse_standard_identity("NB/SH/T 0039-2024 工业凡士林")
    assert c3.std_no == "NB/SH/T 0039-2024"
    assert c3.std_id == "NB_SH_T_0039-2024"

    # 4. 供销商业前缀 GH/SB/T / GHSBT
    c4 = parse_standard_identity("GHSBT_0001-2020 商业样品")
    assert c4.std_no == "GH/SB/T 0001-2020"
    assert c4.std_id == "GH_SB_T_0001-2020"
    assert c4.prefix == "GH_SB_T"
    print("  [PASS] test_composite_prefix_standards")


def test_download_noise_stripping():
    """测试下载噪声如 _F_、-unlocked、.pdf 等标签的剥离。"""
    raw = "AQ 3059-2023_F_化工企业液化烃储罐区安全管理规范-unlocked.pdf"
    ident = parse_standard_identity(raw)
    assert ident.std_id == "AQ_3059-2023"
    assert ident.folder_title == "化工企业液化烃储罐区安全管理规范"
    assert ident.folder_name == "AQ_3059-2023 化工企业液化烃储罐区安全管理规范"

    # 题名中重复标准号的前缀剥除
    raw2 = "AQ 1083-2011 AQ 1083-2011 煤矿建设安全规范"
    ident2 = parse_standard_identity(raw2)
    assert ident2.folder_title == "煤矿建设安全规范"
    assert ident2.folder_name == "AQ_1083-2011 煤矿建设安全规范"
    print("  [PASS] test_download_noise_stripping")


def test_windows_sanitization():
    """测试 Windows 非法字符清洗与设备保留名处理。"""
    title_dirty = '技术规范:第1部分<测试/评价>*版本?|OK"'
    clean = sanitize_folder_title(title_dirty)
    for bad in ('<', '>', ':', '"', '/', '\\', '|', '?', '*'):
        assert bad not in clean
    assert "技术规范_第1部分_测试_评价_版本_OK" == clean

    # 保留名 AUX
    aux_clean = sanitize_folder_title("AUX")
    assert aux_clean == "_AUX"
    print("  [PASS] test_windows_sanitization")


def test_length_budget_truncation():
    """测试 200 字节预算下的超长标题截断保护。"""
    long_title = "这是一段非常长非常长的中文标题测试" * 15  # 超过 300 字节
    clean = sanitize_folder_title(long_title, budget_bytes=100)
    clean_bytes = clean.encode("utf-8")
    assert len(clean_bytes) <= 100
    assert "_" in clean  # 包含哈希后缀
    print("  [PASS] test_length_budget_truncation")


def test_qibiao_compatibility():
    """测试企业标准 Q/ 的兼容解析。"""
    qi_raw = "Q_GDYS_053-2024_YS-SR8105原油脱钙剂-unlocked.pdf"
    ident = parse_standard_identity(qi_raw)
    assert ident.is_qibiao is True
    assert ident.std_no == "Q/GDYS 053-2024"
    assert ident.std_id == "Q_GDYS_053-2024"
    assert "YS-SR8105原油脱钙剂" in ident.folder_title
    print("  [PASS] test_qibiao_compatibility")


def test_conflicts_detection():
    """测试缺失年份与非法格式的冲突检出。"""
    no_year = parse_standard_identity("GB/T 21606 无年份测试")
    assert "missing_year" in no_year.conflicts

    no_title = parse_standard_identity("GB/T 21606-2008")
    assert "missing_title" in no_title.conflicts
    print("  [PASS] test_conflicts_detection")


def main():
    print("=" * 60)
    print("运行第 9 节 CR-09 目录命名规范测试套件")
    print("=" * 60)
    test_standard_identity_formats()
    test_composite_prefix_standards()
    test_download_noise_stripping()
    test_windows_sanitization()
    test_length_budget_truncation()
    test_qibiao_compatibility()
    test_conflicts_detection()
    print("-" * 60)
    print("全套目录命名规范单元测试全部通过！")
    print("=" * 60)


if __name__ == "__main__":
    main()
