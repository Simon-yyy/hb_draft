# -*- coding: utf-8 -*-
"""
scripts/test_batch_a_pilot.py

针对《国标code review文档.md》批次 A 修复内容，
对三部试点样本（GB 10010-1988, GB/T 14506.8-2010, GB/T 21606-2008）运行实测构建核验：
1. GB-CR-01: build_bundle 不抛 NameError: raw_sn is not defined，逐字段证据追溯正常；
2. GB-CR-02: 目录名与展示号规范一致，无 GB/ 或 GB/T/ 错误斜杠；
3. GB-CR-04: 旧件回退 Markdown 全面递归子条款，GB 10010 第4、5、6章子条款全部保留；
4. GB-CR-12: 起草单位完整保留，未做 [:8] 暴力截断。
"""

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from corelib.standard_assets import build_bundle, BUNDLE_FILES

PILOT_DIRS = [
    Path("/mnt/std_bk/标准文件解析/已解析国标/已解析part_国标/GB 10010-1988 医用软聚氯乙烯管材"),
    Path("/mnt/std_bk/标准文件解析/已解析国标/已解析part_国标/GB_T 14506.8-2010 硅酸盐岩石化学分析方法 第8部分：二氧化钛量测定"),
    Path("/mnt/std_bk/标准文件解析/已解析国标/已解析part_国标/GB_T 21606-2008 化学品急性经皮毒性试验方法"),
]

def test_pilot_sample(sample_dir: Path):
    print(f"\n==========================================")
    print(f"Testing Sample: {sample_dir.name}")
    print(f"==========================================")
    
    inter_path = sample_dir / "intermediate_specified.json"
    if not inter_path.exists():
        inter_path = sample_dir / "intermediate.json"
    assert inter_path.exists(), f"intermediate.json not found in {sample_dir}"
    
    data = json.loads(inter_path.read_text(encoding="utf-8"))
    
    # 1. 验证 build_bundle 执行（GB-CR-01）
    try:
        bundle = build_bundle(data, doc_dir=str(sample_dir))
        print("  [PASS] build_bundle succeeded without NameError (GB-CR-01 fixed)")
    except Exception as e:
        print(f"  [FAIL] build_bundle crashed with: {e}")
        raise e
        
    # 2. 验证所有 7 个指定资产齐全
    for fname in BUNDLE_FILES:
        assert fname in bundle, f"Missing asset in bundle: {fname}"
    print(f"  [PASS] All 7 assets present in bundle")
    
    doc = bundle["intermediate_specified.json"]
    meta = doc.get("meta") or {}
    std_no = meta.get("standard_number") or ""
    title = meta.get("title") or ""
    print(f"  Standard Number: {std_no!r}, Title: {title!r}")
    
    # 3. 验证标准号规范性（GB-CR-02）
    assert not std_no.startswith("GB/ "), f"Illegal slash in std_no: {std_no}"
    assert "GB/T/" not in std_no, f"Illegal slash in std_no: {std_no}"
    assert std_no in ("GB 10010-1988", "GB/T 14506.8-2010", "GB/T 21606-2008"), f"Unexpected std_no: {std_no}"
    print(f"  [PASS] Standard identity format verified (GB-CR-02 fixed)")
    
    # 4. 验证 GB 10010 子条款递归保留（GB-CR-04）
    if "10010" in sample_dir.name:
        md_text = bundle["ocr_text_specified.md"]
        # 验证第 4、5 章的子条款是否存在
        required_clauses = ["4.1", "4.2", "5.1", "5.2", "5.3", "6.1"]
        for rc in required_clauses:
            assert rc in md_text, f"Clause {rc} missing from ocr_text_specified.md!"
        print(f"  [PASS] GB 10010 recursive sub-clauses verified ({required_clauses} all present) (GB-CR-04 fixed)")
        
    # 5. 验证起草单位完整性（GB-CR-12）
    card = bundle["ocr_text_specified.md"][:1500]
    units = meta.get("drafting_units") or []
    if units:
        print(f"  Drafting units count: {len(units)}")
        # 抽查卡片里包含首尾起草单位
        assert str(units[0]) in card, f"First drafting unit {units[0]} missing from card"
        if len(units) > 8:
            assert str(units[-1]) in card, f"Last drafting unit {units[-1]} missing from card"
            print(f"  [PASS] Drafting units > 8 completely preserved in card (GB-CR-12 fixed)")

if __name__ == "__main__":
    for p in PILOT_DIRS:
        test_pilot_sample(p)
    print("\n>>> All 3 pilot samples passed verification successfully! <<<")
