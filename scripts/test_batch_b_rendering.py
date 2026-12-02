# -*- coding: utf-8 -*-
"""
scripts/test_batch_b_rendering.py

针对《国标code review文档.md》批次 B 修复内容进行单元回归测试：
1. GB-CR-05: 块类型全覆盖 (footnote, formula, caption)，图块优先使用真实 image_path；
2. GB-CR-05: 页面阅读顺序 (sort_blocks_reading_order) 顶部通栏排在双栏前；
3. GB-CR-06: 同页多表稳定 ID 与空间关联，杜绝表格乱序；
4. GB-CR-07: block_id 零坐标防碰撞，多行卡片展开，line_range 切片行号 100% 精确一致。
"""

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from corelib.source_layout import generate_block_id, sort_blocks_reading_order
from corelib.source_render import render_source_faithful_md
from skills.parse_standard.paddle_engine import page_result_to_blocks


def test_block_id_collision_prevention():
    """测试 GB-CR-07: 全 0 bbox 不再碰撞，采用唯一 index"""
    id1 = generate_block_id("sha256_sample", 1, 0, [0.0, 0.0, 0.0, 0.0])
    id2 = generate_block_id("sha256_sample", 1, 1, [0.0, 0.0, 0.0, 0.0])
    id3 = generate_block_id("sha256_sample", 1, 2, None)
    
    assert id1 != id2, f"Collision detected! id1={id1}, id2={id2}"
    assert id2 != id3, f"Collision detected! id2={id2}, id3={id3}"
    assert "idx_0000" in id1
    assert "idx_0001" in id2
    assert "idx_0002" in id3
    print("  [PASS] test_block_id_collision_prevention")


def test_two_column_top_span_order():
    """测试 GB-CR-05: 顶部通栏标题严格排在双栏左栏之前"""
    page_width = 600.0
    blocks = [
        # 顶部通栏大标题 (x: 50~550, y: 30~60)
        {"type": "heading", "text": "第1章 范围", "bbox": [50, 30, 550, 60]},
        # 左栏段落 (x: 50~280, y: 100~200)
        {"type": "paragraph", "text": "左栏第1段", "bbox": [50, 100, 280, 200]},
        {"type": "paragraph", "text": "左栏第2段", "bbox": [50, 210, 280, 300]},
        # 右栏段落 (x: 320~550, y: 100~200)
        {"type": "paragraph", "text": "右栏第1段", "bbox": [320, 100, 550, 200]},
        {"type": "paragraph", "text": "右栏第2段", "bbox": [320, 210, 550, 300]},
        # 底部通栏 (x: 50~550, y: 700~750)
        {"type": "paragraph", "text": "底部通栏说明", "bbox": [50, 700, 550, 750]},
    ]
    
    sorted_blks = sort_blocks_reading_order(blocks, page_width=page_width)
    texts = [b["text"] for b in sorted_blks]
    
    # 顶部通栏必须第一位！底部通栏必须最后一位！
    assert texts[0] == "第1章 范围", f"Top span not first! Got: {texts[0]}"
    assert texts[1] == "左栏第1段"
    assert texts[2] == "左栏第2段"
    assert texts[3] == "右栏第1段"
    assert texts[4] == "右栏第2段"
    assert texts[5] == "底部通栏说明", f"Bottom span not last! Got: {texts[-1]}"
    print("  [PASS] test_two_column_top_span_order")


def test_full_block_types_and_source_map_fidelity():
    """测试 GB-CR-05, GB-CR-07: 全块类型渲染、真实图片链接及行号切片无偏差"""
    data = {
        "source_sha256": "8f4a1234567890abcdef",
        "meta": {"standard_number": "GB/T 9999-2024", "title": "版面保真测试标准"},
        "pages": [
            {
                "page": 1,
                "blocks": [
                    {"type": "heading", "number": "1", "text": "总则", "bbox": [50, 100, 550, 130]},
                    {"type": "paragraph", "text": "本标准规定了技术参数。", "bbox": [50, 140, 550, 180]},
                    {"type": "formula", "text": "y = ax + b", "bbox": [100, 200, 300, 230]},
                    {"type": "figure", "title": "示意图1", "image_path": "images/real_fig_1.png", "bbox": [50, 250, 400, 450]},
                    {"type": "footnote", "text": "1) 测试脚注内容", "bbox": [50, 750, 400, 770]},
                ]
            }
        ]
    }
    
    md_text, sm = render_source_faithful_md(data)
    lines = md_text.splitlines()
    
    # 验证公式
    assert "$$\ny = ax + b\n$$" in md_text or "y = ax + b" in md_text
    # 验证真实图片路径保留，未退化为 page_0001_fig_0.png
    assert "images/real_fig_1.png" in md_text
    # 验证脚注保留
    assert "测试脚注内容" in md_text
    
    # 验证切片行号 100% 精确
    for el in sm["elements"]:
        rng = el["line_range"]
        blk_type = el["type"]
        assert rng is not None, f"Block {blk_type} should have line_range"
        start_l, end_l = rng
        assert 1 <= start_l <= end_l <= len(lines), f"Invalid range {rng} for len {len(lines)}"
        
        slice_lines = lines[start_l - 1:end_l]
        slice_content = "\n".join(slice_lines)
        if blk_type == "heading":
            assert "1 总则" in slice_content
        elif blk_type == "paragraph":
            assert "本标准规定了技术参数。" in slice_content
        elif blk_type == "figure":
            assert "images/real_fig_1.png" in slice_content
            
    print("  [PASS] test_full_block_types_and_source_map_fidelity")


def test_paddle_multi_table_spatial_matching():
    """测试 GB-CR-06: Paddle 多表按空间坐标而非数组顺序匹配"""
    # 构造单页返回，其中 boxes 包含两张表，table_res_list 的顺序与页面自上而下顺序相反
    r0 = {
        "layout_det_res": {
            "boxes": [
                {"label": "table", "coordinate": [50, 100, 500, 300]},  # 上方表 (y:100)
                {"label": "table", "coordinate": [50, 400, 500, 600]},  # 下方表 (y:400)
            ]
        },
        "table_res_list": [
            # 数组第 0 项是下方的表 (y:400)
            {
                "bbox": [50, 400, 500, 600],
                "res": {"pred_html": "<table><tr><th>表头</th></tr><tr><td>下方表内容</td></tr></table>"}
            },
            # 数组第 1 项是上方的表 (y:100)
            {
                "bbox": [50, 100, 500, 300],
                "res": {"pred_html": "<table><tr><th>表头</th></tr><tr><td>上方表内容</td></tr></table>"}
            }
        ]
    }
    
    blocks = page_result_to_blocks(r0, page_no=1)
    tables = [b for b in blocks if b.get("type") == "table"]
    assert len(tables) == 2
    
    # 上方的表 (y:100) 应该匹配到 "上方表内容"，而不是按数组顺序取到第0项！
    assert tables[0]["rows"][0][0] == "上方表内容", f"Spatial mismatch! Got: {tables[0]['rows']}"
    assert tables[1]["rows"][0][0] == "下方表内容", f"Spatial mismatch! Got: {tables[1]['rows']}"
    assert tables[0]["id"] == "p0001_t1"
    assert tables[1]["id"] == "p0001_t2"
    print("  [PASS] test_paddle_multi_table_spatial_matching")


if __name__ == "__main__":
    print("============================================================")
    print("运行批次 B: 页面事实、渲染保真与源映射测试套件")
    print("============================================================")
    test_block_id_collision_prevention()
    test_two_column_top_span_order()
    test_full_block_types_and_source_map_fidelity()
    test_paddle_multi_table_spatial_matching()
    print("------------------------------------------------------------")
    print("批次 B 所有渲染与版面事实单元测试全部通过！")
    print("============================================================")
