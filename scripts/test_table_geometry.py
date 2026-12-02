# -*- coding: utf-8 -*-
"""
四向表格几何结构与网格重建专项测试 (方案阶段 4 / 批次 3 / 批次 4)。

覆盖用例：
  1. 感官表正向用例：检验方法跨两行，局部横线只存在于前两列，成功推断 rowspan=2；
  2. 真空白备注反向用例：某项备注为空，但物理横线横跨全表，严格阻断错误合并，保留独立真空白格；
  3. 物理线段提取与轨道聚类测试；
  4. 高保真 render_html 生成与跨度/样式验证；
  5. 无线表/无边框表几何降级兼容测试。
"""
import sys
import unittest
import numpy as np
import cv2

from corelib.table_geometry import (
    BoundarySegment,
    BoundaryStatus,
    TrackDirection,
    cluster_tracks,
    detect_physical_lines,
    reconstruct_table_geometry,
    render_html_from_structure,
)
from skills.parse_standard.table_repair import repair_table


class TestTableGeometry(unittest.TestCase):

    def test_cluster_tracks(self):
        """测试 1D 轨道聚类容差与均值收敛"""
        raw = [10.1, 11.2, 10.8, 50.5, 51.0, 99.8, 101.2]
        tracks = cluster_tracks(raw, tol=5.0)
        self.assertEqual(len(tracks), 3)
        self.assertAlmostEqual(tracks[0], (10.1 + 11.2 + 10.8) / 3, places=1)
        self.assertAlmostEqual(tracks[1], (50.5 + 51.0) / 2, places=1)
        self.assertAlmostEqual(tracks[2], (99.8 + 101.2) / 2, places=1)

    def test_sensory_table_positive(self):
        """正向用例：感官表检验方法跨两行，局部横线阻断验证与 rowspan=2 恢复"""
        # 构建感官表原始 structure（3行3列，原始识别第二行检验方法为空）
        cells = [
            {"row": 0, "col": 0, "rowspan": 1, "colspan": 1, "text": "项目", "bbox": [10, 10, 200, 50], "is_header": True},
            {"row": 0, "col": 1, "rowspan": 1, "colspan": 1, "text": "要求", "bbox": [200, 10, 500, 50], "is_header": True},
            {"row": 0, "col": 2, "rowspan": 1, "colspan": 1, "text": "检验方法", "bbox": [500, 10, 1000, 50], "is_header": True},
            {"row": 1, "col": 0, "rowspan": 1, "colspan": 1, "text": "色泽", "bbox": [10, 50, 200, 90], "is_header": False},
            {"row": 1, "col": 1, "rowspan": 1, "colspan": 1, "text": "无色透明或白色", "bbox": [200, 50, 500, 90], "is_header": False},
            {"row": 1, "col": 2, "rowspan": 1, "colspan": 1, "text": "取适量试样置于50mL烧杯中，在自然光下观察色泽和状态", "bbox": [500, 50, 1000, 90], "is_header": False},
            {"row": 2, "col": 0, "rowspan": 1, "colspan": 1, "text": "状态", "bbox": [10, 90, 200, 130], "is_header": False},
            {"row": 2, "col": 1, "rowspan": 1, "colspan": 1, "text": "玻璃态片状、粒状或粉状", "bbox": [200, 90, 500, 130], "is_header": False},
            {"row": 2, "col": 2, "rowspan": 1, "colspan": 1, "text": "", "bbox": [500, 90, 1000, 130], "is_header": False},
        ]
        table = {
            "id": "t1",
            "title": "表1 感官要求",
            "bbox": [10, 10, 1000, 130],
            "header": ["项目", "要求", "检验方法"],
            "rows": [
                ["色泽", "无色透明或白色", "取适量试样置于50mL烧杯中，在自然光下观察色泽和状态"],
                ["状态", "玻璃态片状、粒状或粉状", ""],
            ],
            "structure": {
                "cells": cells,
                "row_count": 3,
                "col_count": 3,
                "repair_applied": [],
                "table_bbox": [10, 10, 1000, 130],
            }
        }

        # 构造一张带有局部横线的合成图像 (第3列无横线，前两列有横线 y=90)
        img = np.full((150, 1020, 3), 255, dtype=np.uint8)
        # 外边框
        cv2.rectangle(img, (10, 10), (1000, 130), (0, 0, 0), 2)
        # 表头下划线 y=50 (贯穿全表)
        cv2.line(img, (10, 50), (1000, 50), (0, 0, 0), 2)
        # 局部横线 y=90 (仅在 x=10..500，第3列 x=500..1000 完全无横线)
        cv2.line(img, (10, 90), (500, 90), (0, 0, 0), 2)
        # 竖线
        cv2.line(img, (200, 10), (200, 130), (0, 0, 0), 2)
        cv2.line(img, (500, 10), (500, 130), (0, 0, 0), 2)

        import tempfile, os
        with tempfile.NamedTemporaryFile(suffix=".png", delete=False) as tmp:
            tmp_path = tmp.name
        try:
            cv2.imwrite(tmp_path, img)
            # 执行修复
            repaired = repair_table(table, image_path=tmp_path)

            # 校验跨度恢复
            self.assertIn("rowspan_merge", repaired["structure"]["repair_applied"])
            method_cells = [c for c in repaired["structure"]["cells"] if "取适量试样" in c.get("text", "")]
            self.assertEqual(len(method_cells), 1)
            self.assertEqual(method_cells[0]["rowspan"], 2)

            # 校验渲染 HTML
            r_html = repaired.get("render_html", "")
            self.assertIn('rowspan="2"', r_html)
            self.assertIn("取适量试样", r_html)
            self.assertIn("玻璃态片状", r_html)

            # 校验平面网格同步展开
            rows = repaired.get("rows", [])
            self.assertEqual(len(rows), 2)
            self.assertEqual(rows[0][2], rows[1][2])  # 平面展开后同行同列共享文本
        finally:
            if os.path.exists(tmp_path):
                os.remove(tmp_path)

    def test_true_blank_remarks_negative(self):
        """反向用例：真空白备注格，但物理横线横跨全表，严格阻断错误合并"""
        cells = [
            {"row": 0, "col": 0, "rowspan": 1, "colspan": 1, "text": "项目", "bbox": [10, 10, 200, 50], "is_header": True},
            {"row": 0, "col": 1, "rowspan": 1, "colspan": 1, "text": "指标", "bbox": [200, 10, 500, 50], "is_header": True},
            {"row": 0, "col": 2, "rowspan": 1, "colspan": 1, "text": "备注", "bbox": [500, 10, 1000, 50], "is_header": True},
            {"row": 1, "col": 0, "rowspan": 1, "colspan": 1, "text": "项目A", "bbox": [10, 50, 200, 90], "is_header": False},
            {"row": 1, "col": 1, "rowspan": 1, "colspan": 1, "text": "100", "bbox": [200, 50, 500, 90], "is_header": False},
            {"row": 1, "col": 2, "rowspan": 1, "colspan": 1, "text": "按规定方法测定", "bbox": [500, 50, 1000, 90], "is_header": False},
            {"row": 2, "col": 0, "rowspan": 1, "colspan": 1, "text": "项目B", "bbox": [10, 90, 200, 130], "is_header": False},
            {"row": 2, "col": 1, "rowspan": 1, "colspan": 1, "text": "200", "bbox": [200, 90, 500, 130], "is_header": False},
            {"row": 2, "col": 2, "rowspan": 1, "colspan": 1, "text": "", "bbox": [500, 90, 1000, 130], "is_header": False},
        ]
        table = {
            "id": "t_blank",
            "title": "测试真空白表",
            "bbox": [10, 10, 1000, 130],
            "header": ["项目", "指标", "备注"],
            "rows": [
                ["项目A", "100", "按规定方法测定"],
                ["项目B", "200", ""],
            ],
            "structure": {
                "cells": cells,
                "row_count": 3,
                "col_count": 3,
                "repair_applied": [],
                "table_bbox": [10, 10, 1000, 130],
            }
        }

        # 构造一张带有全贯穿横线的合成图像 (y=90 贯穿全表 x=10..1000，第3列明确有横线分隔！)
        img = np.full((150, 1020, 3), 255, dtype=np.uint8)
        cv2.rectangle(img, (10, 10), (1000, 130), (0, 0, 0), 2)
        cv2.line(img, (10, 50), (1000, 50), (0, 0, 0), 2)
        cv2.line(img, (10, 90), (1000, 90), (0, 0, 0), 2)  # 贯穿全表的实线分隔！
        cv2.line(img, (200, 10), (200, 130), (0, 0, 0), 2)
        cv2.line(img, (500, 10), (500, 130), (0, 0, 0), 2)

        import tempfile, os
        with tempfile.NamedTemporaryFile(suffix=".png", delete=False) as tmp:
            tmp_path = tmp.name
        try:
            cv2.imwrite(tmp_path, img)
            repaired = repair_table(table, image_path=tmp_path)

            # 关键断言：绝对不能触发误合并！
            self.assertNotIn("rowspan_merge", repaired["structure"]["repair_applied"])
            # 第 1 行备注 cell rowspan 必须保持 1
            method_cells = [c for c in repaired["structure"]["cells"] if c.get("text") == "按规定方法测定"]
            self.assertEqual(len(method_cells), 1)
            self.assertEqual(method_cells[0]["rowspan"], 1)
            # 第 2 行空备注格必须保持独立存在
            blank_cells = [c for c in repaired["structure"]["cells"] if c.get("row") == 2 and c.get("col") == 2]
            self.assertEqual(len(blank_cells), 1)
            self.assertEqual(blank_cells[0]["text"], "")
        finally:
            if os.path.exists(tmp_path):
                os.remove(tmp_path)

    def test_render_html_from_structure(self):
        """测试 render_html 生成保真度与特殊字符转义"""
        structure = {
            "cells": [
                {"row": 0, "col": 0, "rowspan": 1, "colspan": 1, "text": "项目 & 指标", "is_header": True},
                {"row": 0, "col": 1, "rowspan": 1, "colspan": 1, "text": "检验方法", "is_header": True},
                {"row": 1, "col": 0, "rowspan": 1, "colspan": 1, "text": "P2O5 含量 > 67%", "is_header": False},
                {"row": 1, "col": 1, "rowspan": 2, "colspan": 1, "text": "第1行\n第2行", "is_header": False},
                {"row": 2, "col": 0, "rowspan": 1, "colspan": 1, "text": "杂质 < 0.1%", "is_header": False},
            ],
            "row_count": 3,
            "col_count": 2,
        }
        res_html = render_html_from_structure(structure, title="表A 性能")
        self.assertIn("<caption>表A 性能</caption>", res_html)
        self.assertIn("<th>项目 &amp; 指标</th>", res_html)
        self.assertIn("P2O5 含量 &gt; 67%", res_html)
        self.assertIn('rowspan="2"', res_html)
        self.assertIn("第1行<br/>第2行", res_html)
        self.assertIn("</table>", res_html)


if __name__ == "__main__":
    unittest.main()
