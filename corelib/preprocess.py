# -*- coding: utf-8 -*-
"""
水印/扫描图像预处理（策略化）。

替代旧的 scripts/watermark_remove.py 的固定阈值二值化。核心改进：
  1. 每页先打分（水印强度 / 文字锐度 / 线条完整度 / 噪声）。
  2. 按分选择策略：none / mild_enhance / binarize，并在清洗降质时回退 raw。
  3. 永不覆盖原始渲染图（raw 由 pdf_render 写入 pages/raw/）；
     本模块只产出 pages/clean/ 与 pages/ocr_input/。

打分均为启发式（无监督），数值归一化到 0~1，仅用于策略选择与报告证据，
不追求绝对精度。设计目标：能稳定区分"明显有水印"与"基本无水印"，
并对"二值化会让小字变糊"做出回退决策。
"""
from __future__ import annotations

import os
import numpy as np
from PIL import Image, ImageFilter, ImageOps


# ---------------------------- 彩色水印抑制 ----------------------------

def wipe_pink_watermark(img: Image.Image) -> Image.Image:
    """抹掉浅红/粉红网纹水印（如 std.miit.gov.cn），尽量保留近黑正文。

    在转灰度/二值化之前调用：粉红转灰后会变成浅灰噪声，与笔画缠绕后难再分离。
    判定基于 HSV：色相接近红/品红、有一定饱和度、亮度不太低。
    """
    rgb = img.convert("RGB")
    arr = np.asarray(rgb, dtype=np.uint8)
    r = arr[:, :, 0].astype(np.float32)
    g = arr[:, :, 1].astype(np.float32)
    b = arr[:, :, 2].astype(np.float32)
    mx = np.maximum(np.maximum(r, g), b)
    mn = np.minimum(np.minimum(r, g), b)
    diff = np.maximum(mx - mn, 1.0)
    # Hue in degrees [0, 360)
    h = np.zeros_like(mx)
    r_is = mx == r
    g_is = (~r_is) & (mx == g)
    b_is = (~r_is) & (~g_is)
    h[r_is] = (60.0 * ((g - b) / diff)[r_is]) % 360.0
    h[g_is] = (60.0 * (2.0 + (b - r) / diff))[g_is]
    h[b_is] = (60.0 * (4.0 + (r - g) / diff))[b_is]
    s = np.where(mx > 1.0, diff / np.maximum(mx, 1.0), 0.0)
    v = mx / 255.0

    # 浅粉水印（白底上的 std.miit.gov.cn）
    light = ((h <= 18.0) | (h >= 342.0)) & (s >= 0.06) & (s <= 0.55) & (v >= 0.55)
    # 粉线穿过黑字形成的偏红过渡像素
    blend = (
        ((h <= 22.0) | (h >= 338.0))
        & (s >= 0.08)
        & (s <= 0.70)
        & (v >= 0.22)
        & (v < 0.55)
        & (r > g + 6)
        & (r > b + 6)
    )
    # 兜底 RGB：高亮且明显偏红（常见 255,205,205）
    rgb_pink = (
        (r >= 140)
        & (r - g >= 20)
        & (r - b >= 20)
        & (g >= 80)
        & (b >= 80)
        & ((r + g + b) / 3.0 < 250)
    )
    mask = light | blend | rgb_pink
    # 保护近黑正文（低饱和深色）
    dark_text = (v < 0.28) & (s < 0.18)
    mask = mask & ~dark_text
    if not mask.any():
        return rgb
    out = arr.copy()
    out[mask] = (255, 255, 255)
    return Image.fromarray(out)


def wipe_trial_yellow_stamp(img: Image.Image) -> Image.Image:
    """去除 PDF 试用水印常见的黄色图章区域。"""
    arr = np.asarray(img.convert("RGB"), dtype=np.uint8)
    r = arr[:, :, 0].astype(np.int16)
    g = arr[:, :, 1].astype(np.int16)
    b = arr[:, :, 2].astype(np.int16)
    yellow = (r > 170) & (g > 130) & (b < 130)
    if not yellow.any():
        return img.convert("RGB")
    out = arr.copy()
    out[yellow] = (255, 255, 255)
    return Image.fromarray(out)


def wipe_blue_stamp_watermark(img: Image.Image) -> Image.Image:
    """抹掉浅蓝/青章水印（信息公开、浏览专用等），尽量保留近黑正文。"""
    rgb = img.convert("RGB")
    arr = np.asarray(rgb, dtype=np.uint8)
    r = arr[:, :, 0].astype(np.float32)
    g = arr[:, :, 1].astype(np.float32)
    b = arr[:, :, 2].astype(np.float32)
    mx = np.maximum(np.maximum(r, g), b)
    mn = np.minimum(np.minimum(r, g), b)
    diff = np.maximum(mx - mn, 1.0)
    h = np.zeros_like(mx)
    r_is = mx == r
    g_is = (~r_is) & (mx == g)
    b_is = (~r_is) & (~g_is)
    h[r_is] = (60.0 * ((g - b) / diff)[r_is]) % 360.0
    h[g_is] = (60.0 * (2.0 + (b - r) / diff))[g_is]
    h[b_is] = (60.0 * (4.0 + (r - g) / diff))[b_is]
    s = np.where(mx > 1.0, diff / np.maximum(mx, 1.0), 0.0)
    v = mx / 255.0

    # 浅蓝/青戳
    cool = (
        (h >= 175.0)
        & (h <= 265.0)
        & (s >= 0.06)
        & (s <= 0.55)
        & (v >= 0.42)
        & (v <= 0.95)
        & (b >= g - 5)
        & (b >= r + 8)
    )
    # 灰蓝过渡（低饱和偏蓝）
    gray_blue = (
        (h >= 180.0)
        & (h <= 250.0)
        & (s >= 0.04)
        & (s <= 0.18)
        & (v >= 0.55)
        & (v <= 0.90)
        & (b > r + 4)
        & (b > g)
    )
    mask = cool | gray_blue
    dark_text = (v < 0.28) & (s < 0.18)
    mask = mask & ~dark_text
    if not mask.any():
        return rgb
    out = arr.copy()
    out[mask] = (255, 255, 255)
    return Image.fromarray(out)


def suppress_color_watermarks(img: Image.Image) -> Image.Image:
    """彩色水印抑制入口：粉底网纹 + 黄色试用章 + 浅蓝公开戳。"""
    return wipe_blue_stamp_watermark(
        wipe_pink_watermark(wipe_trial_yellow_stamp(img))
    )


# ---------------------------- 打分 ----------------------------

def _to_gray(png_path):
    """读图为灰度 numpy 数组。"""
    img = Image.open(png_path).convert("L")
    return np.asarray(img, dtype=np.float32)


def score_watermark(gray) -> float:
    """水印强度估计（0~1，越大越像有浅色覆盖水印）。

    启发式：浅灰(160~225)像素占比 —— 正文是深色(<100)，背景是接近白(>240)，
    水印常落在中浅灰带。再叠加"局部低对比平坦区"占比（水印区域纹理单一）。
    """
    arr = gray
    total = arr.size
    if total == 0:
        return 0.0
    light_gray = np.sum((arr >= 160) & (arr <= 225)) / total
    # 局部平坦度：下采样后看相邻像素差小的块占比（水印区域纹理单一）
    small = arr[::8, ::8]
    d0 = np.abs(np.diff(small, axis=0))
    d1 = np.abs(np.diff(small, axis=1))
    flat_ratio = (np.sum(d0 < 3) + np.sum(d1 < 3)) / max(d0.size + d1.size, 1)
    score = 0.6 * float(light_gray) + 0.4 * float(flat_ratio) * 4.0
    return float(min(max(score, 0.0), 1.0))


def score_sharpness(gray) -> float:
    """文字锐度估计（0~1，越大越清晰）。

    拉普拉斯方差（variance of Laplacian）是经典的模糊检测指标。
    这里做 sigmoid 归一化到 0~1，便于跨页/跨策略比较。
    """
    arr = gray
    # 3x3 拉普拉斯核
    lap = np.array([[0, 1, 0], [1, -4, 1], [0, 1, 0]], dtype=np.float32)
    from scipy.ndimage import convolve
    lap_resp = convolve(arr, lap, mode="reflect")
    var = float(lap_resp.var())
    # 经验：扫描文档 var 常落在 50~2000；用 sigmoid 把 200 映射到 ~0.7
    score = var / (var + 200.0)
    return float(min(max(score, 0.0), 1.0))


def score_line_integrity(gray) -> float:
    """表格线完整度（0~1，越大线条越明显）。

    水平/垂直暗线(<80)投影：统计"长暗线行/列"占比。
    """
    arr = gray
    h, w = arr.shape
    if h == 0 or w == 0:
        return 0.0
    dark = arr < 80
    # 水平线：某一行暗像素占比高
    row_dark_ratio = dark.sum(axis=1) / w
    horiz_lines = np.sum(row_dark_ratio > 0.5) / h
    # 垂直线
    col_dark_ratio = dark.sum(axis=0) / h
    vert_lines = np.sum(col_dark_ratio > 0.5) / w
    score = (horiz_lines + vert_lines) * 10.0
    return float(min(max(score, 0.0), 1.0))


def score_noise(gray) -> float:
    """扫描噪声强度（0~1，越大越噪）。高频残差能量占比。"""
    arr = gray
    from scipy.ndimage import uniform_filter
    smooth = uniform_filter(arr, size=5, mode="reflect")
    resid = arr - smooth
    energy = float(np.mean(resid ** 2))
    score = energy / (energy + 60.0)
    return float(min(max(score, 0.0), 1.0))


# ---------------------------- 策略 ----------------------------

def choose_strategy(scores, *, wm_low=0.3, wm_high=0.7) -> tuple:
    """根据评分选择预处理策略。

    返回 (strategy, reason)。strategy ∈ {none, mild_enhance, binarize}。
    回退到 fallback_raw 由 process_page 在比较清洗前后锐度后决定。
    """
    wm = scores["watermark_score"]
    if wm < wm_low:
        return "none", f"watermark_score({wm:.2f})<{wm_low}"
    if wm < wm_high:
        return "mild_enhance", f"watermark_score({wm:.2f})∈[{wm_low},{wm_high})"
    return "binarize", f"watermark_score({wm:.2f})>={wm_high}"


def apply_strategy(raw_png, out_png, strategy):
    """按策略生成清洗图。none=仅彩色水印抑制；不在此处决定 fallback。

    任意策略（含 none）都会先做彩色水印抑制，避免粉底网纹在转灰后变成笔画噪声。
    """
    color = suppress_color_watermarks(Image.open(raw_png).convert("RGB"))

    if strategy == "none":
        color.save(out_png)
        return out_png

    arr = np.array(color.convert("L"))

    if strategy == "mild_enhance":
        # 轻度增强：去噪 + 对比度拉伸 + 直方图均衡，保留灰度（不二值化）。
        # 目的：弱化浅色水印但不让小字变糊。
        den = Image.fromarray(arr).filter(ImageFilter.MedianFilter(size=3))
        # 对比度拉伸（按 2%~98% 分位）
        a = np.asarray(den, dtype=np.float32)
        lo, hi = np.percentile(a, [2, 98])
        if hi - lo < 10:
            out = a
        else:
            out = np.clip((a - lo) / (hi - lo) * 255.0, 0, 255)
        out_img = Image.fromarray(out.astype(np.uint8))
        out_img = ImageOps.autocontrast(out_img, cutoff=1)
        out_img.convert("RGB").save(out_png)
        return out_png

    if strategy == "binarize":
        # 自适应阈值（局部均值 - c），比固定 110 阈值更鲁棒，对光照不均友好。
        from scipy.ndimage import uniform_filter
        local_mean = uniform_filter(arr.astype(np.float32), size=25, mode="reflect")
        out = np.where(arr > (local_mean - 10), 255, 0).astype(np.uint8)
        Image.fromarray(out).convert("RGB").save(out_png)
        return out_png

    # 未知策略 → 仍保留已去色水印的图
    color.save(out_png)
    return out_png


# ---------------------------- 主入口 ----------------------------

def process_page(raw_png, clean_png, ocr_input_png):
    """处理单页：彩色水印抑制 → 打分 → 选策略 → 生成 clean → 比较锐度决定 ocr_input。

    返回 artifacts dict（相对/绝对路径 + 评分 + 策略 + 回退原因）。
    规则：若清洗后锐度下降超过阈值（clean < raw*0.85），则 ocr_input 用「仅去色水印」图，
    clean 仍保留供审计与对照。
    """
    os.makedirs(os.path.dirname(os.path.abspath(clean_png)), exist_ok=True)
    os.makedirs(os.path.dirname(os.path.abspath(ocr_input_png)), exist_ok=True)

    # 先抹粉底/黄章，再打分选策略，避免粉红转灰后被当成强水印而过度二值化
    wiped = suppress_color_watermarks(Image.open(raw_png).convert("RGB"))
    wiped_tmp = clean_png + ".wiped_tmp.png"
    os.makedirs(os.path.dirname(os.path.abspath(wiped_tmp)), exist_ok=True)
    wiped.save(wiped_tmp)
    try:
        gray = _to_gray(wiped_tmp)
        scores = {
            "watermark_score": score_watermark(gray),
            "text_sharpness_score": score_sharpness(gray),
            "line_integrity_score": score_line_integrity(gray),
            "noise_score": score_noise(gray),
        }
        strategy, reason = choose_strategy(scores)

        # apply_strategy 内部会再做一次 suppress（幂等）；输入用已去色临时图亦可
        apply_strategy(wiped_tmp, clean_png, strategy)

        raw_sharp = scores["text_sharpness_score"]
        clean_gray = _to_gray(clean_png)
        clean_sharp = score_sharpness(clean_gray)
        fell_back = False
        fb_reason = ""
        if strategy != "none" and clean_sharp < raw_sharp * 0.85:
            import shutil
            shutil.copy(wiped_tmp, ocr_input_png)
            fell_back = True
            fb_reason = (
                f"clean_sharp({clean_sharp:.2f})<raw_sharp({raw_sharp:.2f})*0.85 "
                f"after {strategy}; fallback to color-wm-suppressed"
            )
            final_strategy = "fallback_color_wipe"
        else:
            import shutil
            shutil.copy(clean_png, ocr_input_png)
            final_strategy = strategy
    finally:
        try:
            if os.path.exists(wiped_tmp):
                os.remove(wiped_tmp)
        except OSError:
            pass

    return {
        "clean_image": clean_png,
        "ocr_input_image": ocr_input_png,
        "preprocess_strategy": final_strategy,
        "strategy_reason": fb_reason if fell_back else reason,
        "watermark_score": round(scores["watermark_score"], 3),
        "text_sharpness_score": round(scores["text_sharpness_score"], 3),
        "line_integrity_score": round(scores["line_integrity_score"], 3),
        "noise_score": round(scores["noise_score"], 3),
        "clean_text_sharpness_score": round(clean_sharp, 3),
        "fell_back": fell_back,
    }
