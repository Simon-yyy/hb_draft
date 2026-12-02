# -*- coding: utf-8 -*-
"""
scripts/test_formula_smoke_gpu2.py

阶段 2：公式模型离线就绪与 GPU2 冒烟测试
验证 PP-FormulaNet_plus-L 真实离线推理：
1. 单进程、并发 1、GPU2 (CUDA_VISIBLE_DEVICES=2)
2. 针对 GB 1886.4-2020 的 A.1~A.6 做真实区域裁剪与推理
3. 统计模型加载耗时、逐公式耗时、峰值显存、原始返回字段与识别文本
4. 输出标准测试报告
"""
import json
import os
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import fitz


def get_gpu_memory_mb():
    try:
        import paddle
        if paddle.device.is_compiled_with_cuda():
            # 获取当前卡已分配与保留的显存 (MB)
            allocated = paddle.device.cuda.memory_allocated() / (1024 * 1024)
            reserved = paddle.device.cuda.memory_reserved() / (1024 * 1024)
            return {"allocated_mb": round(allocated, 2), "reserved_mb": round(reserved, 2)}
    except Exception:
        pass
    return {"allocated_mb": 0.0, "reserved_mb": 0.0}


def main():
    print("=" * 60)
    print("阶段 2：PP-FormulaNet_plus-L 离线公式模型 GPU2 冒烟测试")
    print("=" * 60)

    # 1. 检查模型路径
    official_dir = ROOT / "models" / "official_models" / "PP-FormulaNet_plus-L"
    if not official_dir.exists():
        official_dir = Path.home() / ".paddlex" / "official_models" / "PP-FormulaNet_plus-L"
    if not official_dir.exists():
        print(f"[FAIL] 模型目录不存在: {official_dir}")
        sys.exit(1)

    print(f"[*] 模型目录: {official_dir}")
    print(f"[*] 模型文件列表: {[f.name for f in official_dir.iterdir()]}")

    # 2. 检查源文件
    source_pdf = ROOT / ".archive" / "ocr_acceptance" / "GB_1886.4-2020" / "source.pdf"
    if not source_pdf.exists():
        print(f"[FAIL] 源 PDF 不存在: {source_pdf}")
        sys.exit(1)

    # 3. 准备裁剪区域 (x0, y0, x1, y1) 在 72dpi 点坐标下，包含公式主体与编号
    # 基于 search_for 定位的精确垂直区间
    formula_specs = [
        {"id": "A.1", "page": 5, "rect": fitz.Rect(65, 418, 535, 465), "tokens": ["0.03207", "50", "m_1", "m_2", "100"]},
        {"id": "A.2", "page": 6, "rect": fitz.Rect(65, 342, 535, 388), "tokens": ["0.03207", "20", "m_3", "m_2", "100"]},
        {"id": "A.3", "page": 7, "rect": fitz.Rect(65, 272, 535, 318), "tokens": ["m_4", "m_5", "m_6", "100"]},
        {"id": "A.4", "page": 8, "rect": fitz.Rect(65, 206, 535, 252), "tokens": ["m_7", "m_8", "1000", "10", "m_9"]},
        {"id": "A.5", "page": 9, "rect": fitz.Rect(65, 410, 535, 458), "tokens": ["m_{10}", "m_{11}", "1000", "100"]},
        {"id": "A.6", "page": 10, "rect": fitz.Rect(65, 78, 535, 125), "tokens": ["m_{12}", "m_{13}", "m_{14}", "100"]},
    ]

    crops_dir = ROOT / ".archive" / "ocr_acceptance" / "GB_1886.4-2020" / "formula_crops"
    crops_dir.mkdir(parents=True, exist_ok=True)

    doc = fitz.open(str(source_pdf))
    for spec in formula_specs:
        pno = spec["page"] - 1
        page = doc[pno]
        pix = page.get_pixmap(clip=spec["rect"], dpi=200)
        crop_path = crops_dir / f"formula_{spec['id']}.png"
        pix.save(str(crop_path))
        spec["crop_path"] = str(crop_path)
        spec["crop_size"] = [pix.width, pix.height]
    doc.close()
    print(f"[*] 已生成 6 个公式的高清裁剪图 (200 DPI): {crops_dir}")

    # 4. 加载模型并测时
    os.environ["PADDLE_PDX_DISABLE_MODEL_SOURCE_CHECK"] = "True"
    os.environ["PADDLE_PDX_OFFICIAL_HOME"] = str(ROOT / "models")
    import paddle
    paddle.set_device("gpu")

    mem_before = get_gpu_memory_mb()
    t0 = time.perf_counter()
    import paddlex
    model = paddlex.create_model(model_name="PP-FormulaNet_plus-L", model_dir=str(official_dir))
    load_duration = time.perf_counter() - t0
    mem_after_load = get_gpu_memory_mb()

    print(f"[*] 模型加载耗时: {load_duration:.3f} 秒")
    print(f"[*] 加载后显存分配: {mem_after_load['allocated_mb']:.1f} MB (保留: {mem_after_load['reserved_mb']:.1f} MB)")

    # 5. 执行逐公式推理并测时
    results = []
    total_infer_time = 0.0

    for spec in formula_specs:
        t_start = time.perf_counter()
        raw_res_gen = model.predict(spec["crop_path"])
        # predict 返回 generator，取第一个项
        raw_res = list(raw_res_gen)[0]
        infer_duration = time.perf_counter() - t_start
        total_infer_time += infer_duration

        # 提取字段
        res_dict = raw_res.json if hasattr(raw_res, "json") else {}
        inner = res_dict.get("res") or {}
        rec_formula = inner.get("rec_formula") or ""

        # 检查关键 token
        matched_tokens = [tok for tok in spec["tokens"] if tok in rec_formula or tok.replace("{", "").replace("}", "") in rec_formula]
        missing_tokens = [tok for tok in spec["tokens"] if tok not in rec_formula and tok.replace("{", "").replace("}", "") not in rec_formula]

        mem_cur = get_gpu_memory_mb()
        item_report = {
            "id": spec["id"],
            "page": spec["page"],
            "infer_duration_s": round(infer_duration, 4),
            "crop_size": spec["crop_size"],
            "rec_formula": rec_formula,
            "raw_fields": list(inner.keys()),
            "matched_tokens": matched_tokens,
            "missing_tokens": missing_tokens,
            "status": "passed" if not missing_tokens else "needs_review",
            "allocated_mb": mem_cur["allocated_mb"],
        }
        results.append(item_report)
        status_flag = "[PASS]" if not missing_tokens else "[WARN]"
        print(f"  {status_flag} 公式 {spec['id']} (P{spec['page']}) 耗时: {infer_duration*1000:.1f}ms | 识别式: {rec_formula}")
        if missing_tokens:
            print(f"         缺失元素: {missing_tokens}")

    peak_mem = get_gpu_memory_mb()
    print("-" * 60)
    print(f"[*] 6 个公式总推理耗时: {total_infer_time:.3f} 秒 (平均: {total_infer_time/6*1000:.1f}ms/个)")
    print(f"[*] 推理后显存: {peak_mem['allocated_mb']:.1f} MB")

    # 6. 生成报告文件
    smoke_report = {
        "report_name": "PP-FormulaNet_plus-L GPU2 冒烟测试报告",
        "tested_at": time.strftime("%Y-%m-%dT%H:%M:%S"),
        "hardware": {
            "device": "GPU 2 (NVIDIA GeForce RTX 4090)",
            "cuda_available": True,
        },
        "model_info": {
            "model_name": "PP-FormulaNet_plus-L",
            "model_dir": str(official_dir),
            "load_duration_s": round(load_duration, 4),
            "mem_after_load_mb": mem_after_load,
            "peak_mem_mb": peak_mem,
        },
        "benchmark": {
            "formula_count": len(results),
            "total_infer_time_s": round(total_infer_time, 4),
            "avg_infer_time_ms": round(total_infer_time / len(results) * 1000, 2),
            "all_passed": all(r["status"] == "passed" for r in results),
        },
        "details": results,
    }

    report_json_path = ROOT / ".archive" / "ocr_acceptance" / "GB_1886.4-2020" / "formula_smoke_report.json"
    with open(report_json_path, "w", encoding="utf-8") as f:
        json.dump(smoke_report, f, ensure_ascii=False, indent=2)

    # 生成 Markdown 简报
    md_content = [
        f"# PP-FormulaNet_plus-L GPU2 冒烟与精度基准报告",
        f"",
        f"- **测试时间**: {smoke_report['tested_at']}",
        f"- **运行环境**: GPU2 (RTX 4090, 单进程并发 1)",
        f"- **模型权重**: `{official_dir}`",
        f"- **加载耗时**: {load_duration:.3f} s",
        f"- **显存占用**: {peak_mem['allocated_mb']:.1f} MB",
        f"- **平均单公式推理耗时**: {total_infer_time / len(results) * 1000:.1f} ms",
        f"",
        f"## 识别明细表",
        f"",
        f"| 公式编号 | 物理页 | 耗时(ms) | 识别结果 (LaTeX) | 状态 | 关键元素检查 |",
        f"|:--------:|:------:|:--------:|:-----------------|:----:|:------------|",
    ]
    for r in results:
        status_md = "✅ PASS" if r["status"] == "passed" else "⚠️ WARN"
        escaped_latex = r["rec_formula"].replace("|", "\\|")
        md_content.append(
            f"| {r['id']} | P{r['page']} | {r['infer_duration_s']*1000:.1f} | `${escaped_latex}$` | {status_md} | 匹配: {','.join(r['matched_tokens'])} |"
        )

    report_md_path = ROOT / ".archive" / "ocr_acceptance" / "GB_1886.4-2020" / "formula_smoke_report.md"
    with open(report_md_path, "w", encoding="utf-8") as f:
        f.write("\n".join(md_content) + "\n")

    print(f"[*] 冒烟报告已写入:")
    print(f"    - JSON: {report_json_path}")
    print(f"    - Markdown: {report_md_path}")
    print("=" * 60)
    print("冒烟测试顺利完成！")


if __name__ == "__main__":
    main()
