# Skill: store_indicators（指标入库）

把 `extract_indicators` 产出的 `indicators.json` 写入 SQLite 指标库。
原型期用 SQLite，便于本地查看与迭代。

仅当存在与当前 `indicators.json` 相匹配且结论为 `accepted` 的提取准入证据时，才允许入库；无审核或仍为 `needs_review` 的提取结果不得入库。

受支持的上游入口是 `scripts/stage2_extract.py`：它负责提取、审核和生成准入证据后再条件入库。不得将原始 `extract.py` 的输出直接交给本 Skill，因为该输出没有经审核的匹配准入证据。

## 用法
```bash
python skills/store_indicators/store.py output/<doc_id>/indicators.json
# 写入 db/indicators.db
```

## 表结构 `indicators`
- id, doc_id, indicator_name, value, unit, op, lower, upper,
  test_method, section, source_type, source_loc, created_at
- 索引：doc_id, indicator_name

## 查询
```bash
python skills/store_indicators/store.py --list --doc-id <id>     # 列某标准的所有指标
python skills/store_indicators/store.py --search 抗拉            # 按名称模糊搜
```
