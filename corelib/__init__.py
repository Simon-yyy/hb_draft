"""核心库：跨层共享的基础设施模块（LLM 客户端 / PDF 渲染 / 图像预处理 / 文本导出）。

从 scripts/ 提取的底层库（后续项 B），让依赖方向归正：
  corelib（底层）← skills / scripts（上层），单向无环。

内容：
  - llm_client：LLM 网关（OpenAI 兼容协议）
  - pdf_render：PDF→PNG 渲染
  - pdf_profile：PDF 画像与文档类型分类
  - preprocess：水印/图像预处理（策略化）
  - export_text：intermediate.json → ocr_text.md
"""
