---
name: astock-namechange-conflict
description: Use when A-Stock namechange sync or verify_data reports semantic conflicts, ann_date warnings, raw hash changes, missing namechange_clean, or when another clone needs to reproduce the training-ready namechange_clean table
---

# A-Stock namechange 冲突处理

## 核心原则

`data/namechange/namechange.parquet` 是 Tushare raw 快照，**不要直接修改**。所有人工判断写入可审计 corrections；训练只使用严格校验后的 `data/namechange_clean/namechange.parquet`。

## 触发场景

- `python tools/verify_data.py` 报 `namechange 语义冲突`、`ann_date_missing`、`namechange_clean 校验失败`
- 新机器 clone 后同步了数据，但缺少 `data/namechange_clean/namechange.parquet`
- `data/_namechange_staging/manifest.json` 的 raw hash 与 docs 中已核验 correction 不一致
- 用户要求处理、复用、核验或更新 namechange 冲突

## 标准流程

### 1. 同步 raw 并校验

```bash
astock data sync --table namechange --mode full
python tools/verify_data.py
```

完整 `astock data sync` 也会包含 `namechange`，但单独同步更便于定位问题。

### 2. 读取 manifest 与冲突报告

```bash
python - <<'PY'
import json
from pathlib import Path
m = json.loads(Path('data/_namechange_staging/manifest.json').read_text())
for k in ['status','quality_status','prepared_sha256','conflict_count','conflict_code_count','conflict_report']:
    print(k, m.get(k))
PY
```

要求：

- `status` 必须是 `completed`，或明确是 prepared 恢复状态；未完成状态不要生成训练表。
- 读取 `conflict_report`，比较 `raw_sha256`、`conflict_count`、`conflict_code_count`、`conflicts`。
- 如果 docs 中已有 correction 的 `raw_sha256` 与当前 raw hash 一致，可直接复用。

### 3. 用 docs correction 生成 clean

已核验 correction 的版本化来源在 `skills/astock-namechange-conflict/namechange-corrections-*.json`。复制到本地数据目录后生成 clean：

```bash
mkdir -p data/namechange_corrections
cp skills/astock-namechange-conflict/namechange-corrections-2026-09-09.json \
  data/namechange_corrections/namechange_corrections.json

python - <<'PY'
from pathlib import Path
from astock.data.namechange_corrections import build_namechange_clean
rows = build_namechange_clean(
    Path('data/namechange/namechange.parquet'),
    Path('data/namechange_corrections/namechange_corrections.json'),
    Path('data/namechange_clean/namechange.parquet'),
)
print(f'namechange_clean rows={rows}')
PY

python tools/verify_data.py
```

通过标准：输出包含 `namechange_clean 训练表严格校验通过`，且 `ERROR: 0`。

## 分支判断

| 情况 | 处理 |
|---|---|
| 当前 raw hash 与 docs correction 一致 | 直接用 docs correction 生成 clean，再运行 `verify_data.py` |
| raw hash 变化但旧 correction 唯一命中且无新增冲突 | 可生成 clean，但必须更新/新增 docs correction 记录新的 raw hash 与核验结果 |
| correction 生成失败：`matched 0 rows` 或多行 | 不要放宽 match；检查 raw 变化，重新核验冲突 |
| verify 仍报 namechange_clean ERROR | clean 不可训练；回到冲突报告和 correction 检查 |
| 出现新冲突且网页证据明确 | 更新 correction JSON 和冲突说明文档，重新生成 clean |
| 出现新冲突但网页证据不明确 | 暂停，向用户说明缺少哪些证据，请用户人工确认 |

## 新冲突核验要求

优先查：交易所公告、巨潮资讯、上市公司公告、东方财富/雪球公告 PDF。确认的是**证券简称实际生效日期**，不是董事会日期、工商变更日期或新闻发布日期。

每条 correction 必须包含：

```json
{
  "action": "drop 或 update",
  "match": {"ts_code": "...", "name": "...", "start_date": "...", "end_date": null, "ann_date": "...", "change_reason": "..."},
  "values": {"ann_date": "..."},
  "evidence_urls": ["https://..."],
  "evidence_summary": "证据摘要",
  "reason": "修正理由"
}
```

`match` 必须唯一命中 raw 中一行。不要用模糊匹配，不要删除整只股票历史。

## 更新 docs

若新增或改变修正：

1. 更新或新增 `skills/astock-namechange-conflict/namechange-corrections-YYYY-MM-DD.json`。
2. 更新 `skills/astock-namechange-conflict/namechange-conflicts-YYYY-MM-DD.md`：列出冲突股票、证据、生效日、clean 处理。
3. 重新生成 `data/namechange_clean/namechange.parquet`。
4. 运行：

```bash
python tools/verify_data.py
pytest tests/data/test_namechange.py tests/tools/test_verify_data.py -q
```

## 常见错误

- 直接改 raw parquet：错误，破坏上游证据和可复现性。
- 只看公告日不看生效日：错误，训练区间以证券简称实际生效日为准。
- raw hash 变化还无脑套旧 correction：错误，必须核对 match 唯一命中且无新增冲突。
- `verify_data.py` 只有 WARN 就忽略 clean：错误；训练前必须有 clean 严格通过或显式过滤冲突区间。
- 把 `data/` 产物提交到 Git：通常错误；应提交 docs 审计源，数据本地生成。
