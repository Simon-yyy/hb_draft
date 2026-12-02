# -*- coding: utf-8 -*-
"""
skills/parse_standard/formula_recognition.py

公式识别适配层 (Formula Recognition Adapter):
依据《PDF完整识别升级实施方案》第 2、3 阶段要求实现：
1. 封装 PP-FormulaNet_plus-L 本地离线推理
2. 支持 --formula-mode off|auto|required 模式流转
3. 提供 LaTeX 规范化清洗（处理排版空格 \\ 、字体包裹 \\mathrm 等，不篡改数学内容）
4. 提供 ASCII 表达式派生与变量引用关联
"""
from __future__ import annotations

import os
import re
import sys
import time
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

_GLOBAL_RECOGNIZER = None


def normalize_latex(raw_latex: str) -> str:
    """对原始识别 LaTeX 进行排版等价规范化，不篡改变量名与数值 (方案 4.3)。"""
    if not raw_latex:
        return ""
    s = raw_latex.strip()

    # 1. 清理数字内的排版间断空格：如 0.032\ 07 -> 0.03207, 1\ 000 -> 1000
    while re.search(r"(\d+)\\\s+(\d+)", s):
        s = re.sub(r"(\d+)\\\s+(\d+)", r"\1\2", s)

    # 2. 清理变量名上的多余样式包裹（保留变量本身大小写与符号身份，不强改 \\varpi 或 \\mathcal{W} 为 w）(SP-01)
    s = re.sub(r"\\mathrm\{\s*~*([A-Za-z]+)\s*~*\}", r"\1", s)
    s = re.sub(r"\\textrm\{\s*([A-Za-z]+)\s*\}", r"\1", s)
    s = re.sub(r"\\mathrm\{\s*\\tiny~*(\d+)\s*\}", r"\1", s)

    # 4. 括号与间隔清理
    s = re.sub(r"\\left\(", "(", s)
    s = re.sub(r"\\right\)", ")", s)
    s = re.sub(r"\\left\[", "[", s)
    s = re.sub(r"\\right\]", "]", s)
    s = re.sub(r"\s+", " ", s).strip()

    return s


def latex_to_ascii(latex_str: str) -> str:
    """将标准 LaTeX 转换为易读的 ASCII 数学表达式 (派生视图)。"""
    if not latex_str:
        return ""
    expr = latex_str

    # \times -> *
    expr = expr.replace(r"\times", " * ")
    expr = expr.replace(r"\%", "%")

    # 递归转换 \frac{A}{B} -> (A) / (B)
    frac_re = re.compile(r"\\frac\{([^{}]+)\}\{([^{}]+)\}")
    for _ in range(5):
        if not frac_re.search(expr):
            break
        expr = frac_re.sub(r"(\1) / (\2)", expr)

    # 清理下标 braces: m_{1} -> m1 或 m_1
    expr = re.sub(r"_\{(\d+)\}", r"_\1", expr)
    expr = re.sub(r"\s+", " ", expr).strip()
    return expr


class FormulaRecognizer:
    """离线公式识别器，封装 PP-FormulaNet_plus-L。"""

    def __init__(
        self,
        mode: str = "off",
        model_dir: Optional[str] = None,
        device: str = "gpu",
    ):
        self.mode = (mode or "off").lower()
        self.model_dir = model_dir
        self.device = device
        self.model = None
        self.load_error: Optional[str] = None
        self.load_duration: float = 0.0

        if self.mode in ("auto", "required"):
            self._init_model()

    def _resolve_model_dir(self) -> Optional[str]:
        if self.model_dir and os.path.isdir(self.model_dir):
            return self.model_dir
        # 项目内置 models 路径
        proj_dir = os.path.join(
            os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))),
            "models",
            "official_models",
            "PP-FormulaNet_plus-L",
        )
        if os.path.isdir(proj_dir):
            return proj_dir
        # 用户缓存路径
        user_cache = os.path.expanduser("~/.paddlex/official_models/PP-FormulaNet_plus-L")
        if os.path.isdir(user_cache):
            return user_cache
        return None

    def _init_model(self):
        t0 = time.perf_counter()
        target_dir = self._resolve_model_dir()
        if not target_dir:
            msg = "PP-FormulaNet_plus-L 离线模型目录不存在"
            self.load_error = msg
            if self.mode == "required":
                raise RuntimeError(f"[formula_recognition] {msg}")
            print(f"[formula_recognition][warn] {msg}，自动降级为未运行状态", file=sys.stderr)
            return

        try:
            os.environ["PADDLE_PDX_DISABLE_MODEL_SOURCE_CHECK"] = "True"
            import paddle
            if self.device == "gpu" and paddle.device.is_compiled_with_cuda():
                paddle.set_device("gpu")
            else:
                paddle.set_device("cpu")

            import paddlex
            self.model = paddlex.create_model(
                model_name="PP-FormulaNet_plus-L",
                model_dir=target_dir,
            )
            self.load_duration = time.perf_counter() - t0
            print(
                f"[formula_recognition] 成功加载 PP-FormulaNet_plus-L (耗时 {self.load_duration:.2f}s, 目录: {target_dir})",
                flush=True,
            )
        except Exception as e:
            self.load_error = str(e)
            if self.mode == "required":
                raise RuntimeError(f"[formula_recognition] 模型初始化失败: {e}") from e
            print(f"[formula_recognition][warn] 模型加载异常: {e}", file=sys.stderr)

    def is_available(self) -> bool:
        return self.model is not None

    def predict(self, image_path: str) -> Dict[str, Any]:
        """识别公式图像，返回标准化公式结果字典。"""
        if not self.is_available():
            status = "failed" if self.mode == "required" else "not_run"
            return {
                "recognition_status": status,
                "latex_raw": None,
                "expression": "",
                "confidence": None,
                "recognizer": "PP-FormulaNet_plus-L",
                "error": self.load_error or "model_not_loaded",
            }

        if not os.path.isfile(image_path) or os.path.getsize(image_path) == 0:
            return {
                "recognition_status": "failed",
                "latex_raw": None,
                "expression": "",
                "confidence": None,
                "recognizer": "PP-FormulaNet_plus-L",
                "error": "image_not_found_or_empty",
            }

        try:
            t0 = time.perf_counter()
            res_gen = self.model.predict(image_path)
            res_list = list(res_gen)
            if not res_list:
                return {
                    "recognition_status": "failed",
                    "latex_raw": "",
                    "expression": "",
                    "confidence": None,
                    "recognizer": "PP-FormulaNet_plus-L",
                    "error": "empty_inference_result",
                }
            item = res_list[0]
            j = item.json if hasattr(item, "json") else {}
            inner = j.get("res") or {}
            raw_latex = inner.get("rec_formula") or ""

            norm_latex = normalize_latex(raw_latex)
            ascii_expr = latex_to_ascii(norm_latex)

            raw_score = inner.get("score") or inner.get("rec_score") or inner.get("confidence")
            conf = float(raw_score) if raw_score is not None else None

            return {
                "recognition_status": "succeeded" if norm_latex else "failed",
                "latex_raw": raw_latex,
                "expression": norm_latex or ascii_expr,
                "expression_ascii": ascii_expr,
                "confidence": conf,
                "recognizer": "PP-FormulaNet_plus-L",
                "infer_duration_s": round(time.perf_counter() - t0, 4),
            }
        except Exception as e:
            return {
                "recognition_status": "failed",
                "latex_raw": None,
                "expression": "",
                "confidence": None,
                "recognizer": "PP-FormulaNet_plus-L",
                "error": str(e),
            }


def get_formula_recognizer(
    mode: str = "off",
    model_dir: Optional[str] = None,
    device: str = "gpu",
) -> FormulaRecognizer:
    """获取单例公式识别器。"""
    global _GLOBAL_RECOGNIZER
    if _GLOBAL_RECOGNIZER is None or _GLOBAL_RECOGNIZER.mode != mode:
        _GLOBAL_RECOGNIZER = FormulaRecognizer(mode=mode, model_dir=model_dir, device=device)
    return _GLOBAL_RECOGNIZER
