# -*- coding: utf-8 -*-
"""
水印 / 页眉页脚 标注器（打标签，不删除）。

核心思想：水印、页眉、页脚的共同可识别特征是【跨页重复 + 位置固定】，
这与正文（每页不同）形成本质区别。这是最鲁棒的检测信号，不依赖具体水印内容。

【策略：打标签而非删除】
  删除有误伤风险（封面标准编号、引用文件里的关键信息可能被误判为水印）。
  改为给嫌疑内容打 is_watermark=true 标签，原文保留，人工复核时一目了然。
  下游 Skill（指标/规范性体检）可据此选择"忽略"或"参考"。

两层检测：
  层1（页内即时）：方向角异常（倾斜水印，如45°"样本"）→ 标记。
  层2（跨页聚合）：同样文本、位置在页眉/页脚/水印固定带、在 ≥50% 页出现 → 标记。

被 parse.py 在 assemble 前调用。
"""
from collections import defaultdict


# ---- 层1：倾斜水印（方向角异常） ----
# 正常文字方向角接近 0 或 180；水印常是 45/90/135 等倾斜。
TILT_ANGLE_THRESHOLD = 15.0   # 偏离 0/180 超过此值视为倾斜


def _is_tilted(angle):
    """方向角是否异常（倾斜水印信号）。"""
    a = abs(angle) % 180
    return a > TILT_ANGLE_THRESHOLD and a < (180 - TILT_ANGLE_THRESHOLD)


# ---- 层2：跨页重复检测 ----
# 位置约束：水印/页眉页脚只出现在固定区域，而非任意位置。
#   页眉带：cy < 页高*0.12；页脚带：cy > 页高*0.88；水印：中央带(0.3~0.7) 且文本较长
# 这样避免把"内容恰好相同的连续正文页"误判为水印。
HEADER_RATIO = 0.12
FOOTER_RATIO = 0.88
WATERMARK_TOP = 0.30
WATERMARK_BOT = 0.70


def _in_fixed_zone(cy, page_height):
    """是否落在页眉/页脚/水印固定带。无 page_height 时放宽（兼容旧数据）。"""
    if not page_height:
        return True
    r = cy / page_height
    return r <= HEADER_RATIO or r >= FOOTER_RATIO or (WATERMARK_TOP <= r <= WATERMARK_BOT)


def detect_signatures(page_results, *, min_freq_ratio=0.5, pos_tolerance=40):
    """从多页 raw_ocr_boxes 检测水印/页眉页脚签名。

    返回 signatures: list of {text, approx_cy, angle, pages:[...]}
    每个 signature 代表一个"跨页重复的固定文本"。
    增加位置约束：只在页眉/页脚/水印带内检测，防止误杀正文。
    """
    if not page_results:
        return []

    n_pages = len(page_results)
    min_freq = max(2, int(n_pages * min_freq_ratio))

    # 估算页高（取首页 OCR 框最大 cy）
    all_cys = [b.get("cy", 0) for pr in page_results for b in pr.get("raw_ocr_boxes", [])]
    page_height = max(all_cys) * 1.05 if all_cys else 0

    # 聚合：(归一化文本, 位置桶) -> [出现页]
    bucket_hits = defaultdict(lambda: {"pages": set(), "angles": [], "cys": [], "in_zone": 0})

    for pr in page_results:
        pno = pr.get("page", 0)
        for box in pr.get("raw_ocr_boxes", []):
            t = _norm_text(box.get("text", ""))
            if not t or len(t) > 30:
                continue
            cy = box.get("cy", 0)
            if not _in_fixed_zone(cy, page_height):
                continue   # 不在固定带，跳过（正文区域不参与水印检测）
            cy_bucket = round(cy / pos_tolerance) * pos_tolerance
            key = (t, cy_bucket)
            bucket_hits[key]["pages"].add(pno)
            bucket_hits[key]["angles"].append(box.get("angle", 0))
            bucket_hits[key]["cys"].append(cy)

    signatures = []
    for (t, cy_bucket), info in bucket_hits.items():
        if len(info["pages"]) >= min_freq:
            import statistics
            signatures.append({
                "text": t,
                "approx_cy": round(statistics.median(info["cys"]), 1) if info["cys"] else cy_bucket,
                "angle": round(statistics.median(info["angles"]), 1) if info["angles"] else 0,
                "pages": sorted(info["pages"]),
                "freq": len(info["pages"]),
            })
    signatures.sort(key=lambda s: -s["freq"])
    return signatures


def _norm_text(t):
    """文本归一化：去空格/标点，便于跨页比对。"""
    import re
    return re.sub(r"[\s，。、；：·]", "", t).strip()


def is_watermark_box(box, signatures, *, pos_tolerance=40):
    """判断单个 OCR 框是否属于水印/页眉页脚。"""
    t = _norm_text(box.get("text", ""))
    cy = box.get("cy", 0)
    for sig in signatures:
        if t == _norm_text(sig["text"]) and abs(cy - sig["approx_cy"]) <= pos_tolerance * 2:
            return True, "cross_page_repeat"   # 跨页重复
    # 层1：倾斜水印
    if _is_tilted(box.get("angle", 0)):
        return True, "tilted"
    return False, ""


def apply_filter(page_results, signatures):
    """给水印/页眉页脚嫌疑内容打标签（is_watermark + watermark_reason），【不删除】。

    返回统计。原文保留，下游可据此忽略或复核。
    """
    stats = {"tagged_boxes": 0, "tagged_blocks": 0}
    for pr in page_results:
        for box in pr.get("raw_ocr_boxes", []):
            is_wm, reason = is_watermark_box(box, signatures)
            if is_wm:
                box["is_watermark"] = True
                box["watermark_reason"] = reason
                stats["tagged_boxes"] += 1
            else:
                box["is_watermark"] = False

        # blocks 打标签：文本命中水印签名 → 标记（保留原文）
        for b in pr.get("blocks", []):
            btext = _norm_text(b.get("text", "") or b.get("title", ""))
            tagged = False
            reason = ""
            if btext:
                for sig in signatures:
                    if btext == _norm_text(sig["text"]) or _norm_text(sig["text"]) in btext:
                        tagged = True; reason = "cross_page_repeat"; break
            if not tagged:
                # 倾斜水印（block 层面较少见，但兜底）
                pass
            if tagged:
                b["is_watermark"] = True
                b["watermark_reason"] = reason
                stats["tagged_blocks"] += 1
            else:
                b["is_watermark"] = False
    return stats
