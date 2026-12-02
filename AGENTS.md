# A-Stock Project Context

## 项目概述

A 股量化交易系统。Phase 1 数据同步 + Phase 2 策略回测已完成。

## 技术栈

- Python >= 3.11
- Conda 环境管理
- Tushare Pro (2000 积分) 数据源
- DuckDB + Parquet 本地存储
- Typer CLI
- pytest 测试
- pandas + numpy（因子计算与回测）

## 关键文件

- `config.yaml` — 配置文件（含 Tushare token，通过环境变量注入）
- `src/astock/core/` — 共享基础设施（Config, 异常体系, 日志）
- `src/astock/data/source/` — Tushare API 客户端（含指数退避重试）
- `src/astock/data/sync/` — 同步管理器（7 张行情/指标表级联依赖，namechange 独立快照同步，日期原子化保存，安全截止日期探测）
- `src/astock/data/store/` — DuckDB + Parquet 存储层（含去重，union_by_name）
- `src/astock/data/indicator/` — 技术指标计算（纯 numpy，前复权，7 类指标）
- `src/astock/strategy/` — 选股策略模块（注册表、因子库、4 个内置策略）
- `src/astock/backtest/` — 回测引擎（T+1 调仓、成本模拟、绩效指标）
- `src/astock/cli/` — Typer 命令入口（config / data / cal / strategy / backtest / chart 六组子命令）
- `tools/verify_data.py` — 数据完整性校验脚本（行情日期/键级别对齐 + namechange raw/clean 独立校验）
- `tools/backfill_delisted.py` — 退市股票历史补采（单票拉取，修复长窗口回测的幸存者偏差；可反复运行）
- `tools/deduplicate.py` — 按主键去重脚本（旧 7 表覆盖，不处理 namechange）
- `experiment/` — 各策略的最优回测结果与最优参数，说明见 `experiment/README.md`
- `skills/` — 项目自带操作 Skill；`skills/astock-namechange-conflict/` 内含名称变更人工核验审计源（corrections/report JSON+MD）

## 当前阶段

Phase 1（数据同步）+ Phase 2（策略回测）的代码已合并进 `main`。

**本仓库不包含**：机器学习模型（`src/astock/ml/`）、每日持仓助手（`src/astock/advisor/`）、主板 Top3 研究（`src/astock/research/`）。仓库中不存在 `astock ml` / `astock advisor` / `astock research` 命令；相关实验代码与结论属于仓库之外的研究分支，不要假设它们可用。`docs/` 目录已移除（设计文档与实施计划不再随仓库维护）。

### experiment/ 约定
- 只保留每个策略**最优**的一份 `equity.csv` + `trades.csv`，以及 `params.json` / `best_params.json`
- 参数扫描的候选清单、逐轮指标等中间过程不入库；`dividend-low-vol/run_experiment.py` 是可按需重新生成网格的脚本
- 汇总说明与口径见 `experiment/README.md`

### 数据表（8 张）
stock_basic, trade_cal, daily, adj_factor, daily_basic, suspend_d, tech_indicator, namechange

### 退市股票与幸存者偏差
- `stock_basic` 保存**两类记录**：在市 `list_status='L'` 与已退市 `'D'`（含 `delist_date`）。`_sync_stock_basic` 每次同步都会合并 L 与 D，不要改回只存 L
- `active_universe` 同时接受 `L` 与 `D`，再由 `delist_date` 决定某交易日是否在池；只认 `L` 会让长窗口回测退化为"今天的幸存者"
- **Tushare 按 `trade_date` 整日拉取不会返回已退市股票**，退市股日线必须用 `tools/backfill_delisted.py` 按 `ts_code` 逐只补采（幂等，可反复运行）。`adj_factor` / `daily_basic` 的整日接口**不受此限制**，通常已覆盖
- 新增退市股票的历史在其退市前已被日常同步采集，无需重新补采；补采脚本主要补齐"日常同步开始之前就已退市"的存量缺口

### namechange 边界
- `namechange` 是独立历史名称变更 raw 快照表，不参与行情完整可用日期计算，也不要求重同步其他 7 表
- `astock data sync` 的完整同步顺序包含 `namechange`；也可单独运行 `astock data sync --table namechange --mode full`
- raw 正式文件为 `data/namechange/namechange.parquet`；断点 manifest 为 `data/_namechange_staging/manifest.json`
- 表结构为 Tushare 原始 6 列：`ts_code`, `name`, `start_date`, `end_date`, `ann_date`, `change_reason`；同一股票可有多条历史名称记录
- 原始采集保留同键不同内容及区间冲突；`data/namechange_conflicts/<raw_sha256>.json` 记录冲突证据，manifest 引用报告。采集 `completed` 不代表可直接训练，严格 `validate_namechange` 仍拒绝语义冲突
- 人工核验修正写入 `data/namechange_corrections/namechange_corrections.json`；同内容版本化审计源保存在 `skills/astock-namechange-conflict/namechange-corrections-2026-09-09.json`；训练优先使用严格校验后的 `data/namechange_clean/namechange.parquet`
- `namechange` 不是完整 ST/退市状态库，`end_date` 空不等于未退市，全量成功不保证上游完整

### 同步关键设计
- **安全截止日期**: `_get_safe_today()` 通过探测 Tushare daily API（000001.SZ）确定所有表统一的同步截止日，避免 trade_cal/suspend_d 超前 daily
- **增量同步**: `_get_trade_days_since()` 对 trade_cal 的 SSE/SZSE 重复日期去重，防止每日期同步两次
- **级联依赖**: 单表同步自动检查并更新依赖表；`namechange` 是独立表，无行情依赖

## 未来阶段

- Phase 3: 更多策略（技术指标策略、多因子合成、ML/DL/LLM）
- 策略参数优化
- 实盘模拟

## 协作规范

- 使用中文回答
- 修改文件后，简要说明修改内容和目的
- 遇到功能变更需同步更新 README.md
- README.md 面向使用者，只写"怎么用"和"口径是什么"；进度、里程碑、分支/工作树状态、实验过程不写进 README
- 回测结果只保留最优解进 `experiment/`，中间调参过程不入库

## 运行方式

1. `conda activate astock`
2. `export TUSHARE_TOKEN="xxx"`
3. `astock data sync` — 同步数据
4. `astock data status` — 查看状态

## 测试与校验

```bash
# 运行测试
pytest -v
pytest --cov=astock --cov-report=term-missing

# 数据完整性校验
python tools/verify_data.py

# 去重
python tools/deduplicate.py
```

## Tushare API 已知问题

- **daily 接口不支持多 ts_code 组合查询**：把股票代码拼成逗号列表（`ts_code="000001.SZ,000002.SZ"`）无论配 `trade_date` 还是 `start_date/end_date` 都会**静默返回 0 行**（不抛异常），只有单 `ts_code` 或纯 `trade_date` 可用。因此 `_sync_daily` 已改为按交易日整日拉取（一次 5000+ 行），并对返回 0 行的交易日打印警告
- **daily 接口 ts_code 上限 1000**（非文档声明的 5000），历史上 `_sync_daily` 曾按 `min(batch_size, 1000)` 分批；改为整日拉取后该限制不再触发
- **频率限制 200次/分钟/接口**，代码中所有 API 调用后有 `time.sleep(0.4)`（约 150次/分钟）
- **`is_open` 字段返回 BIGINT (1/0)**，不是 VARCHAR，比较时需处理两种类型 `in (1, "1")`
- **`read_parquet` 需加 `union_by_name=true`**，否则不同 parquet 文件间列类型不一致时 DuckDB 报类型转换错误
- **现有 2000 积分 token 实测可用的补充接口**（补齐回测口径前可先用它们取数，尚未接入同步层）：`stock_basic(list_status='D')` 返回退市股票及 `list_date`/`delist_date`（2026-12 实测 344 只）；`dividend(ann_date=...)` 返回分红送转明细（`cash_div`/`stk_div`/`ex_date`/`record_date`）；`stk_limit(trade_date=...)` 返回真实涨跌停价（`up_limit`/`down_limit`）。三者均不支持空参数全量拉取，须按日期/代码分批
