# -*- coding: utf-8 -*-
"""
公共视觉 LLM 客户端 —— 所有需要"看图/语义判断"的 Skill 共用。

采用 OpenAI 兼容协议，可接：
  - 智谱 GLM-4V / GLM-4.5V  (base_url=https://open.bigmodel.cn/api/paas/v4)
  - 通义千问 VL            (base_url=https://dashscope.aliyuncs.com/compatible-mode/v1)
  - OpenAI gpt-4o 等        (base_url 留空用默认)
  - 任意 OpenAI 兼容网关

配置（按优先级）：
  环境变量 VISION_LLM_API_KEY / VISION_LLM_BASE_URL / VISION_LLM_MODEL
  或同级 .env 文件（自动加载）
  或调用时显式传参

设计：确定性逻辑放在各 Skill，本客户端只负责"把图+prompt发给模型、拿回JSON"。
"""
import base64
import json
import os
import sys
from pathlib import Path

try:
    from openai import OpenAI
except ImportError:
    print("[error] 缺少 openai 库：pip install openai", file=sys.stderr); raise


def _load_dotenv():
    """简单加载脚本同级 / 项目根的 .env（无 python-dotenv 依赖）。"""
    for p in (Path(__file__).parent / ".env", Path(__file__).parent.parent / ".env"):
        if p.exists():
            for line in p.read_text(encoding="utf-8").splitlines():
                line = line.strip()
                if not line or line.startswith("#") or "=" not in line:
                    continue
                k, v = line.split("=", 1)
                os.environ.setdefault(k.strip(), v.strip().strip('"').strip("'"))
            return


_load_dotenv()


def get_client(api_key=None, base_url=None):
    api_key = api_key or os.environ.get("VISION_LLM_API_KEY") or os.environ.get("OPENAI_API_KEY")
    base_url = base_url or os.environ.get("VISION_LLM_BASE_URL") or os.environ.get("OPENAI_BASE_URL")
    if not api_key:
        raise RuntimeError(
            "未配置 API Key。请设置环境变量 VISION_LLM_API_KEY（或在 scripts/.env 中配置）。\n"
            "示例 .env：\n"
            "  VISION_LLM_API_KEY=your_key\n"
            "  VISION_LLM_BASE_URL=https://open.bigmodel.cn/api/paas/v4\n"
            "  VISION_LLM_MODEL=glm-4.5v\n"
        )
    return OpenAI(api_key=api_key, base_url=base_url)


def get_model(default="glm-4.5v"):
    return os.environ.get("VISION_LLM_MODEL") or default


def encode_image(path: str) -> str:
    """图片转 base64 data URL。"""
    with open(path, "rb") as f:
        b64 = base64.b64encode(f.read()).decode()
    ext = os.path.splitext(path)[1].lower().lstrip(".") or "png"
    if ext == "jpg":
        ext = "jpeg"
    return f"data:image/{ext};base64,{b64}"


def _parse_model_json(raw):
    """把 LLM 不可靠的文本输出解析成 dict（vision_json / vision_json_with_text / text_json 共用）。

    单一错误出口 ValueError：
      - content=None / 空字符串 → ValueError("模型返回为空（content=None，可能是 max_tokens 截断或内容审核拦截）")
      - 截断 / 非法 JSON    → ValueError("模型返回非合法 JSON：\\n{raw[:500]}")

    覆盖 5 类真实输入形态（适配器）：
      干净 JSON / ```json 代码块包裹 / 对话型寒暄含 {...} / max_tokens 截断 / None 或空。
    """
    if not raw:  # None 或空字符串
        raise ValueError("模型返回为空（content=None，可能是 max_tokens 截断或内容审核拦截）")
    raw = raw.strip()

    # 清理可能的 ```json 代码块包裹
    if raw.startswith("```"):
        parts = raw.split("```", 2)
        if len(parts) >= 3:
            inner = parts[1]
            if inner.lower().startswith("json"):
                inner = inner[4:]
            raw = inner.strip()

    try:
        return json.loads(raw)
    except json.JSONDecodeError:
        # 尝试截取第一个 { 到最后一个 }（应对对话型寒暄 "好的：{...}。" 之类）
        s = raw.find("{"); e = raw.rfind("}")
        if s != -1 and e != -1 and e > s:
            return json.loads(raw[s:e+1])
        raise ValueError(f"模型返回非合法 JSON：\n{raw[:500]}")


def vision_json(image_path: str, prompt: str, *, model=None,
                max_tokens=4096, temperature=0.1, api_key=None, base_url=None) -> dict:
    """
    发送一张图 + prompt，要求模型返回严格 JSON，解析后返回 dict。
    - temperature=0.1：降低随机性，提升可复现性（体检场景要求稳定）。
    - 自动剥离 ```json 代码块包裹与前后多余文本。
    - 解析失败时抛 ValueError 并附带原始返回，便于定位。
    """
    client = get_client(api_key, base_url)
    model = model or get_model()
    data_url = encode_image(image_path)

    messages = [
        {
            "role": "user",
            "content": [
                {"type": "image_url", "image_url": {"url": data_url}},
                {"type": "text", "text": prompt + "\n\n请严格只输出一个 JSON 对象，不要任何解释文字、不要 markdown 代码块。"},
            ],
        }
    ]
    resp = client.chat.completions.create(
        model=model, messages=messages,
        max_tokens=max_tokens, temperature=temperature,
    )
    return _parse_model_json(resp.choices[0].message.content)


def vision_json_with_text(image_path: str, text_blocks, prompt: str, *,
                           model=None, max_tokens=4096, temperature=0.1,
                           api_key=None, base_url=None) -> dict:
    """发送 [图片 + 一段或多段文本 + 审核指令] → 严格JSON。

    用于审核Agent：把"页面原图 + 该页OCR结果文本"一起发给视觉模型比对。
    text_blocks: str 或 list[str]。str 当作单块；list 每项作为独立 text 块。
    content 数组顺序：[image_url, text...（OCR文本块）, text（审核指令）]。
    """
    client = get_client(api_key, base_url)
    model = model or get_model()
    data_url = encode_image(image_path)

    content = [{"type": "image_url", "image_url": {"url": data_url}}]
    if isinstance(text_blocks, str):
        text_blocks = [text_blocks]
    for tb in text_blocks:
        content.append({"type": "text", "text": tb})
    content.append({"type": "text",
                    "text": prompt + "\n\n请严格只输出一个 JSON 对象，不要任何解释文字、不要 markdown 代码块。"})

    messages = [{"role": "user", "content": content}]
    resp = client.chat.completions.create(
        model=model, messages=messages,
        max_tokens=max_tokens, temperature=temperature,
    )
    return _parse_model_json(resp.choices[0].message.content)


def text_json(prompt: str, *, model=None, max_tokens=4096,
              temperature=0.1, api_key=None, base_url=None) -> dict:
    """纯文本 prompt → JSON（用于规范性体检等不需要看图的语义判断）。"""
    client = get_client(api_key, base_url)
    model = model or os.environ.get("TEXT_LLM_MODEL") or get_model()
    messages = [
        {"role": "user",
         "content": prompt + "\n\n请严格只输出一个 JSON 对象，不要任何解释文字、不要 markdown 代码块。"},
    ]
    resp = client.chat.completions.create(
        model=model, messages=messages,
        max_tokens=max_tokens, temperature=temperature,
    )
    return _parse_model_json(resp.choices[0].message.content)


if __name__ == "__main__":
    # 自检：需要一个 .env 配置
    print("model =", get_model())
    try:
        c = get_client()
        print("client ok, base_url =", c.base_url)
    except RuntimeError as e:
        print(str(e))
