# A-Stock 量化交易系统

A 股本地数据同步、选股策略和回测系统。从 [Tushare Pro](https://tushare.pro) 拉取股票数据，以 Parquet + DuckDB 本地存储，通过 CLI 执行数据管理、策略信号和中低频回测。

> **范围：** 本版本提供数据同步、技术指标、四个内置选股策略与 T+1 回测。机器学习模型、每日持仓助手和主板 Top3 研究尚未纳入本仓库，仓库中不存在 `astock ml`、`astock advisor`、`astock research` 命令；任何历史实验结论都不构成买入依据。

## 环境准备

```bash
# 1. 安装 conda 环境
conda env create -f environment.yml
conda activate astock

# 2. 安装 astock 包
pip install -e .

# 3. 创建本地配置并设置 Tushare Token（需在 https://tushare.pro 注册获取）
cp config_example.config config.yaml
export TUSHARE_TOKEN="your_token_here"

# 4. 验证
astock --help
```

## 快速开始

```bash
# 首次全量同步；日常更新建议按表同步并核对校验结果
astock data sync

# 查看数据状态
astock data status

# 查询股票列表
astock data query stock_basic --limit 20

# 生成交互式 K 线图（默认当前交易日前两年）
astock chart kline 000001
astock chart kline 平安银行 --start 20240101 --end 20240630 --output charts/pingan.html

# 查看交易日历
astock cal show 20240102

# 列出内置策略
astock strategy list

# 查看策略参数
astock strategy explain dividend-low-vol
astock strategy explain momentum-reversal
astock strategy explain value-low-vol
astock strategy explain volume-price-breakout

# 生成某日策略目标权重（输出包含代码、名称、权重）
astock strategy signals --strategy dividend-low-vol --date 20240131
astock strategy signals --strategy momentum-reversal --date 20240131 --momentum-window 60 --reversal-window 5
astock strategy signals --strategy volume-price-breakout --date 20240131 --breakout-window 20 --volume-multiplier 2.0

# 运行 T+1 回测
astock backtest run \
  --strategy dividend-low-vol \
  --start 20200101 \
  --end 20231231 \
  --initial-cash 1000000 \
  --commission-rate 0.0003 \
  --stamp-duty-rate 0.0005 \
  --slippage-rate 0.0005 \
  --rebalance-frequency monthly

# 查看配置
astock config show
```

**日常同步注意：** `daily` 按交易日整日拉取（`fetch_daily(trade_date=...)`），单个交易日一次请求即可取回全市场行情。若某交易日接口返回 0 行，命令会打印 `[daily] 警告: ... 接口返回 0 行`，此时应人工确认该日上游是否已更新，不要仅凭 `[OK] ... 0 行` 判断最新交易日已落盘（它只代表本次没有需要写入的新数据）。

推荐按依赖顺序逐表同步，避免连续调用触发 Tushare 频控：

```bash
for t in stock_basic trade_cal daily adj_factor daily_basic suspend_d tech_indicator; do
  astock data sync --table $t
done
python tools/verify_data.py   # 用“完整可用日期”确认数据真正落地
```

`namechange` 是独立快照表，按需核验后单独同步。注意校验通过仅代表行情口径自洽，不代表名称资料覆盖完整。

**退市股票与幸存者偏差：** `stock_basic` 同时保存在市（`list_status='L'`）与已退市（`'D'`，含 `delist_date`）两类记录，选股与回测按交易日取"当日仍在市"的股票池。若只保留在市名单，长窗口回测的股票池就只剩"今天的幸存者"，收益会被系统性高估。

Tushare 按交易日整日拉取时**不会返回已退市的股票**，因此退市股的日线需要单独补采（单票接口可以取到完整历史）：

```bash
python tools/backfill_delisted.py            # 只补缺失的，可反复运行
python tools/backfill_delisted.py --force    # 全部重拉
python tools/backfill_delisted.py --limit 20 # 试跑前 20 只
```

补采只影响历史覆盖范围，不会改写已有行情。

## 目录结构

```text
A-Stock/
├── README.md、AGENTS.md                # 使用说明与项目约定
├── pyproject.toml、environment.yml      # Python 包与 Conda 环境
├── config_example.config               # 配置样例；config.yaml 为本地配置（不入库）
├── src/astock/
│   ├── core/                            # 配置、异常、日志
│   ├── data/
│   │   ├── source/                      # Tushare 接口客户端（重试与频控）
│   │   ├── sync/                        # 行情同步、namechange 独立快照同步
│   │   ├── store/                       # DuckDB + Parquet 存储
│   │   ├── indicator/                   # 技术指标计算
│   │   └── namechange*.py               # 名称变更校验与 clean 训练表
│   ├── strategy/                        # 策略注册表、因子库、四个内置策略
│   ├── backtest/                        # T+1 回测引擎
│   ├── visualization/                   # 交互式 K 线图
│   └── cli/                             # Typer 命令入口
├── tests/                               # 单元测试
├── tools/                               # 数据校验、去重、查询脚本
├── skills/                              # 数据同步校验与名称冲突处理 Skill，含人工核验审计源
├── experiment/                          # 各策略的最优回测结果与最优参数
└── data/                                # 本地行情与名称快照（不入库）
```

| 目录 | 说明 |
| --- | --- |
| `src/astock/data/` | 数据层：Tushare 采集、同步编排、DuckDB + Parquet 存储、技术指标 |
| `src/astock/strategy/` | 策略层：注册表机制、因子计算、四个内置策略 |
| `src/astock/backtest/` | 回测层：T+1 执行、成本模拟、绩效指标 |
| `src/astock/cli/` | 命令行：`config` / `data` / `cal` / `strategy` / `backtest` / `chart` |
| `experiment/` | 每个策略只保留最优结果与最优参数，说明见 `experiment/README.md` |
| `skills/` | 本项目自带的操作 Skill 与名称变更人工核验审计源 |

数据流：`Tushare → TushareClient → SyncManager → DataStore(Parquet/DuckDB) → 技术指标 → 策略信号 → 回测引擎`。

## 数据表

| 表名 | 内容 | 主键 |
| -------------- | --------------------------------- | --- |
| stock_basic | 股票基础信息（在市 `L` + 已退市 `D`，含退市日） | `ts_code` |
| trade_cal | 交易日历 | `cal_date` + `exchange` |
| daily | 日线行情（未复权） | `ts_code` + `trade_date` |
| adj_factor | 复权因子 | `ts_code` + `trade_date` |
| daily_basic | 每日指标（PE/PB/市值/换手率等） | `ts_code` + `trade_date` |
| suspend_d | 停复牌记录 | `ts_code` + `trade_date` + `suspend_type` |
| tech_indicator | 技术指标（前复权 MACD/KDJ/RSI/MA/布林带/ATR） | `ts_code` + `trade_date` |
| namechange | 历史股票名称变更记录 | `ts_code` + `start_date`（可一对多） |

### namechange 名称变更表

`namechange` 是独立的历史名称变更快照表，不依赖其他 7 张行情/指标表，也不要求重同步其他 7 表。常用操作：

```bash
astock data sync --table namechange --mode full
astock data status
astock data query namechange --filter ts_code=000005.SZ --limit 20
python tools/verify_data.py
```

表结构采用 Tushare 原始 6 列：`ts_code`、`name`、`start_date`、`end_date`、`ann_date`、`change_reason`。同一股票可以有多条历史名称记录（一对多）；为保留上游证据，`ts_code + start_date` 不再保证唯一，同键不同内容、区间重叠、开放结束区间夹在中间、`end_date < start_date` 等语义冲突不会在采集阶段丢行或自动修正。`--mode inc` 对该表仍按全量快照刷新处理，不做逐日增量；同步成功后再次运行会重新向上游获取数据并生成新快照。

断点与提交语义：同步过程会写入 `data/_namechange_staging/manifest.json` 和分股票检查点，正式 raw 文件为 `data/namechange/namechange.parquet`。同日失败可直接用原命令续跑，已完成股票不会重复请求，最终仍会聚合所有 checkpoint 重新扫描冲突并生成完整报告；`running` / `failed` 暂存跨日会拒绝续跑。若断点状态未知或过期，先确认没有正在运行的 `namechange` 同步进程，再把 `data/_namechange_staging/` 移动到备份位置（例如同级改名为 `_namechange_staging.bak.<日期>`），然后重新开始同步，不要直接删除以免丢失排障证据。正式提交以 `os.replace` 为唯一提交点：提交前失败时旧正式表不变；提交后如果摘要写入失败，会明确提示“正式表已提交，摘要待恢复”，下次联网同步前会优先通过 prepared/hash 恢复摘要状态。

每次成功快照都会生成独立语义冲突 JSON：`data/namechange_conflicts/<raw_sha256>.json`，其中包含 `schema_version`、`as_of`、`raw_sha256`、`total_codes`、`rows`、`conflict_count`、`conflict_code_count`、`conflicts`。报告按 raw parquet 内容 hash 寻址；如果后续同步生成完全相同 raw hash，会复用已存在报告并保留报告内首次采集的 `as_of`，不会因当前 manifest 日期不同而覆盖旧报告。即使 `conflict_count=0` 也会生成报告；manifest 中的 `quality_status` 只表示 `clean` 或 `conflicts`，`status=completed` 只表示采集和 raw 提交完成，不等于冲突区间可直接用于训练。训练侧应按冲突报告剔除或人工核验受影响区间，而不是整股历史一刀切删除。

人工核验后的训练表单独存放：`data/namechange_corrections/namechange_corrections.json` 记录每条修正的原始匹配行、修正动作、证据 URL 和理由；同内容的版本化审计源保存在 `skills/astock-namechange-conflict/namechange-corrections-2026-09-09.json`，用于随 Git 上云留痕。`data/namechange_clean/namechange.parquet` 是在保留 raw 快照不变的前提下生成的严格训练用表。`tools/verify_data.py` 会在 clean 表存在时额外执行严格校验；clean 表若仍有区间冲突或公告日期质量告警，将作为 ERROR 报出。

边界说明：`namechange` 是 raw 原始表，不是完整 ST 状态库或退市状态库，不会因为股票当前 ST 而删除历史记录；`end_date` 为空只表示该名称区间未在上游记录结束日期，不等同于股票未退市；全量成功只代表本地成功拉取并校验了当前目标代码集合，不保证 Tushare 上游历史完全无缺漏。旧的 `tools/deduplicate.py` 仍只覆盖原 7 表，不处理 `namechange`。


## 可视化图表

`astock chart kline <股票代码或名称>` 会从本地 `stock_basic`、`trade_cal` 和 `daily` 表读取数据，生成自包含的交互式 HTML K 线图。未传 `--start/--end` 时，默认使用本地交易日历中不晚于今天的最近开市日作为结束日期，并向前回看两年；同时指定 `--start` 和 `--end` 时完全按输入区间读取。图表支持左右拖拽、滚轮缩放、悬停查看单日开高低收和成交量，并在图中用箭头标注当前可视区间最高价和最低价。

示例：

```bash
# 默认读取当前交易日前两年，会通过 stock_basic 解析 6 位股票代码为 ts_code
astock chart kline 000001

# 使用股票名称并指定日期范围
astock chart kline 平安银行 --start 20240101 --end 20240630

# 指定输出文件并生成后打开浏览器
astock chart kline 000001.SZ --output charts/pingan.html --open
```

常用参数：

| CLI 参数        | 默认值                    | 说明                              |
| ------------- | ---------------------- | ------------------------------- |
| `<股票代码或名称>` | 必填                     | 支持 `000001.SZ`、`000001` 或股票名称。 |
| `--start`     | 当前交易日前两年               | 开始日期，格式 `YYYYMMDD`。            |
| `--end`       | 当前交易日                  | 结束日期，格式 `YYYYMMDD`。            |
| `--limit`     | `500`                  | 最多绘制最近 N 条 K 线；`<=0` 表示不限制。  |
| `--output`    | `charts/kline_<代码>_<区间>.html` | 输出 HTML 文件路径；`charts/` 默认不纳入 Git。 |
| `--config`    | `config.yaml`          | 配置文件路径。                         |
| `--open`      | `False`                | 生成后使用系统默认浏览器打开。               |


## 策略与回测

### 策略列表


| 策略    | 名称                    | 核心口径                |
| ----- | --------------------- | ------------------- |
| 红利低波  | dividend-low-vol      | 高股息、低波动、成交额过滤       |
| 价值低波  | value-low-vol         | 低 PB、低 PE、低波动、成交额过滤 |
| 动量/反转 | momentum-reversal     | 中期趋势、短期回调、成交额过滤     |
| 量价突破  | volume-price-breakout | 价格突破前高、成交量放大、涨幅确认   |


`astock strategy explain <策略名>` 会输出每个策略参数的默认值和中文解释。
策略参数也可以在 `astock strategy signals` 和 `astock backtest run` 中通过同名 CLI 选项传入。CLI 会根据当前 `--strategy` 自动筛选该策略支持的参数；没有显式传入的策略参数使用策略类中的默认值。

### 通用策略参数

这些参数在多个策略中复用：


| CLI 参数                   | 中文名称    | 默认值   | 说明                    |
| ------------------------ | ------- | ----- | --------------------- |
| `--top-n`                | 持仓股票数量  | 策略默认值 | 按综合得分从高到低选取前 N 只股票。   |
| `--min-amount`           | 成交额过滤下限 | 策略默认值 | 低于该成交额的股票不参与打分。       |
| `--max-weight-per-stock` | 单票权重上限  | 空     | 限制单只股票最大目标权重；为空表示不限制。 |


### 红利低波策略参数

策略名：`dividend-low-vol`


| CLI 参数                   | 中文名称     | 默认值   | 说明              |
| ------------------------ | -------- | ----- | --------------- |
| `--top-n`                | 持仓股票数量   | `5`       | 按综合得分从高到低选取。    |
| `--lookback-days`        | 波动率回看窗口  | `120`     | 使用前复权收盘价计算收益波动。 |
| `--min-amount`           | 成交额过滤下限  | `50000.0` | 过滤流动性不足的股票。     |
| `--dividend-weight`      | 股息率因子权重  | `0.6`     | 越高越偏好高股息股票。     |
| `--volatility-weight`    | 波动率惩罚权重  | `0.3`     | 越高越严格惩罚高波动股票。   |
| `--value-weight`         | 估值辅助因子权重 | `0.1`     | 使用 PB 低估值排名。    |
| `--max-weight-per-stock` | 单票权重上限   | 空     | 为空表示不限制。        |


示例：

```bash
astock backtest run \
  --strategy dividend-low-vol \
  --start 20200101 \
  --end 20231231
```

### 价值低波策略参数

策略名：`value-low-vol`


| CLI 参数                   | 中文名称      | 默认值    | 说明                        |
| ------------------------ | --------- | ------ | ------------------------- |
| `--top-n`                | 持仓股票数量    | `20`   | 按综合得分从高到低选取。              |
| `--lookback-days`        | 波动率回看窗口   | `60`   | 使用前复权收盘价计算收益波动。           |
| `--min-amount`           | 成交额过滤下限   | `0.0`  | 过滤流动性不足的股票。               |
| `--pb-weight`            | 低 PB 因子权重 | `0.45` | 越高越偏好 PB 更低的股票。           |
| `--pe-weight`            | 低 PE 因子权重 | `0.35` | 优先使用 `pe_ttm`，缺失时使用 `pe`。 |
| `--volatility-weight`    | 波动率惩罚权重   | `0.2`  | 越高越严格惩罚高波动股票。             |
| `--market-cap-weight`    | 小市值倾斜权重   | `0.0`  | 使用 `total_mv` 低市值排名。      |
| `--max-weight-per-stock` | 单票权重上限    | 空      | 为空表示不限制。                  |


示例：

```bash
astock backtest run \
  --strategy value-low-vol \
  --start 20200101 \
  --end 20231231 \
  --pb-weight 0.45 \
  --pe-weight 0.35 \
  --volatility-weight 0.2
```

### 动量/反转策略参数

策略名：`momentum-reversal`


| CLI 参数                   | 中文名称    | 默认值   | 说明                            |
| ------------------------ | ------- | ----- | ----------------------------- |
| `--top-n`                | 持仓股票数量  | `20`  | 按综合得分从高到低选取。                  |
| `--momentum-window`      | 中期动量窗口  | `60`  | 计算短期反转窗口之前的前复权收益。             |
| `--reversal-window`      | 短期反转窗口  | `5`   | 近期跌幅越大，反转得分越高。                |
| `--skip-days`            | 跳过交易日数量 | `0`   | 动量窗口与当前日期之间跳过的交易日数量，用于降低短期噪声。 |
| `--min-amount`           | 成交额过滤下限 | `0.0` | 过滤流动性不足的股票。                   |
| `--momentum-weight`      | 中期动量权重  | `0.7` | 越高越偏好过去中期走势更强的股票。             |
| `--reversal-weight`      | 短期反转权重  | `0.3` | 越高越偏好近期回撤后的修复机会。              |
| `--volatility-weight`    | 波动率惩罚权重 | `0.0` | 越高越严格惩罚高波动股票。                 |
| `--max-weight-per-stock` | 单票权重上限  | 空     | 为空表示不限制。                      |


示例：

```bash
astock backtest run \
  --strategy momentum-reversal \
  --start 20200101 \
  --end 20231231 \
  --momentum-window 60 \
  --reversal-window 5 \
  --momentum-weight 0.7 \
  --reversal-weight 0.3
```

### 量价突破策略参数

策略名：`volume-price-breakout`


| CLI 参数                     | 中文名称      | 默认值   | 说明                |
| -------------------------- | --------- | ----- | ----------------- |
| `--top-n`                  | 持仓股票数量    | `20`  | 按综合得分从高到低选取。      |
| `--breakout-window`        | 价格突破窗口    | `20`  | 当前前复权收盘价需突破窗口内前高。 |
| `--volume-window`          | 成交量均值窗口   | `5`   | 用于计算当前成交量放大倍数。    |
| `--volume-multiplier`      | 成交量放大阈值   | `2.0` | 当前成交量需达到过去均量的倍数。  |
| `--min-pct-chg`            | 当日最小涨跌幅   | `0.0` | 过滤无价格确认的放量。       |
| `--min-amount`             | 成交额过滤下限   | `0.0` | 过滤流动性不足的股票。       |
| `--price-breakout-weight`  | 价格突破强度权重  | `0.6` | 越高越偏好突破幅度更大的股票。   |
| `--volume-breakout-weight` | 成交量放大强度权重 | `0.4` | 越高越偏好量能确认更强的股票。   |
| `--max-weight-per-stock`   | 单票权重上限    | 空     | 为空表示不限制。          |


示例：

```bash
astock backtest run \
  --strategy volume-price-breakout \
  --start 20200101 \
  --end 20231231 \
  --breakout-window 20 \
  --volume-window 5 \
  --volume-multiplier 2.0 \
  --price-breakout-weight 0.6 \
  --volume-breakout-weight 0.4
```

### 回测参数

回测口径：

- T 日收盘后生成信号，T+1 交易日开盘执行。
- 使用前复权价格估值；持仓股票在交易日缺少当日行情时，按上一可用前复权收盘价结转估值，不把持仓市值临时计为 0。
- 交易成本通过参数传入：`commission_rate`、`stamp_duty_rate`、`slippage_rate`、`min_commission`、`lot_size`。
- 默认阻止停牌交易，并按 T+1 开盘价相对昨收价近似阻止涨停买入、跌停卖出。
- 策略只生成目标权重，回测引擎负责成本、可交易性和绩效指标。
- `--initial-cash` 是回测账户初始资金，也是 `total_return` 的分母；在存在整手约束、最低佣金和现金不足约束时，初始资金不只是缩放参数，可能影响实际成交股数和最终收益。

回测命令的基本结构：

```bash
astock backtest run \
  --strategy <策略名> \
  --start <开始日期> \
  --end <结束日期> \
  [策略参数] \
  [回测参数]
```

回测通用参数：


| CLI 参数                                       | 中文名称     | 默认值                | 说明                             |
| -------------------------------------------- | -------- | ------------------ | ------------------------------ |
| `--strategy` / `-s`                          | 策略名称     | `dividend-low-vol` | 指定要回测的策略；一次命令回测一个策略。           |
| `--start`                                    | 开始日期     | 必填                 | 回测开始日期，格式 `YYYYMMDD`。          |
| `--end`                                      | 结束日期     | 必填                 | 回测结束日期，格式 `YYYYMMDD`。          |
| `--initial-cash`                             | 初始资金     | `1000000`          | 回测初始现金。                        |
| `--rebalance-frequency`                      | 换仓频率     | `monthly`          | 可选 `daily`、`weekly`、`monthly`。 |
| `--commission-rate`                          | 佣金费率     | `0.0003`           | 买入和卖出都计入。                      |
| `--stamp-duty-rate`                          | 卖出印花税率   | `0.0005`           | 仅卖出时计入。                        |
| `--slippage-rate`                            | 滑点率      | `0.0005`           | 买入按更高成交价、卖出按更低成交价估算。           |
| `--min-commission`                           | 最低佣金     | `5.0`              | 单笔交易最低佣金。                      |
| `--lot-size`                                 | 交易手数     | `100`              | 买入和卖出按手数取整。                    |
| `--enforce-suspend` / `--no-enforce-suspend` | 停牌约束     | 开启                 | 开启时阻止停牌股票成交。                   |
| `--enforce-limit` / `--no-enforce-limit`     | 涨跌停约束    | 开启                 | 开启时近似阻止涨停买入、跌停卖出。              |
| `--config` / `-c`                            | 配置文件路径   | `config.yaml`      | 读取本地数据存储配置。                    |
| `--output-equity`                            | 权益曲线导出路径 | 空                  | 传入后导出权益曲线 CSV。                 |
| `--output-trades`                            | 交易明细导出路径 | 空                  | 传入后导出交易明细 CSV。                 |


策略参数同名导入示例：

```bash
# 生成某天目标权重
astock strategy signals \
  --strategy volume-price-breakout \
  --date 20260601 \
  --breakout-window 20 \
  --volume-window 5 \
  --volume-multiplier 2.0

# 使用同一组策略参数做回测
astock backtest run \
  --strategy volume-price-breakout \
  --start 20200101 \
  --end 20231231 \
  --breakout-window 20 \
  --volume-window 5 \
  --volume-multiplier 2.0 \
  --rebalance-frequency weekly \
  --initial-cash 1000000
```

### 回测结果指标

回测完成后终端会输出以下 6 项绩效指标：

| 指标               | 英文名           | 公式                                                                                | 含义                                                                                                                               |
| ------------------ | ---------------- | ----------------------------------------------------------------------------------- | ---------------------------------------------------------------------------------------------------------------------------------- |
| 总收益率           | `total_return`   | $\frac{\text{Equity}_{end}}{\text{Cash}_{initial}} - 1$                             | 回测期间权益从初始资金到最终权益的总涨跌幅度。正数表示盈利，负数表示亏损。                                                          |
| 年化收益率         | `annual_return`  | $(1 + R_{total})^{\frac{252}{N}} - 1$                                               | 将总收益率按复利折算为年化口径，便于不同回测时长的横向比较。其中 $N$ 为回测区间内的交易日数，252 为年度交易日近似值。                |
| 最大回撤           | `max_drawdown`   | $\min\left(\frac{\text{Equity}_t}{\max_{s \le t} \text{Equity}_s} - 1\right)$       | 权益曲线从历史最高点到后续最低点的最大跌幅百分比。衡量策略在不利时期可能承受的最大亏损，是风控的核心指标。值越小（越接近 0）越好。    |
| 夏普比率           | `sharpe`         | $\frac{\bar{r}_{daily}}{\sigma_{daily}} \times \sqrt{252}$                          | 年化风险调整后收益。分子为日均收益率，分母为日收益率标准差，乘以 $\sqrt{252}$ 年化。衡量每承担一单位波动风险所获得的超额回报。     |
| 换手率             | `turnover`       | $\frac{\sum \vert \text{GrossAmount} \vert}{\text{mean(Equity)}}$                   | 回测期间所有交易的总成交金额（买入+卖出绝对值）除以平均权益。衡量资金周转频率：换手率越高表示调仓越频繁，交易成本影响越大。          |
| 交易笔数           | `trade_count`    | $\text{len(trades)}$                                                                | 回测期间实际执行的交易总笔数（每笔买入或卖出记为 1 笔）。                                                                           |

> **如何解读这些指标**：
> - 最直观看**总收益率**和**最大回撤**：收益率高但回撤也大，说明策略波动大、风险高。
> - **夏普比率**综合了收益和风险：> 1 较好，> 2 优秀，< 0.5 说明收益不足以覆盖波动。
> - **换手率**帮助判断交易频率是否合理：例如月频调仓策略换手率通常在个位数，如果显著偏高需要检查参数。
> - 所有指标应结合回测区间和市场环境综合判断，单看任何一个都有局限性。

### 回测实验结果

下表是每个策略在**保留配置**下的最优结果（同一策略的其它窗口与参数组合已精简，完整口径、被淘汰窗口的成绩和复现命令见 [`experiment/README.md`](experiment/README.md)）。

| 策略 | 调仓频率 | 区间 | 总收益 | 年化收益 | 最大回撤 | 夏普比率 |
| --- | --- | --- | ---: | ---: | ---: | ---: |
| `dividend-low-vol` | 月频 | 2021-01-04 ~ 2025-12-31 | +197.2% | 25.4% | -11.7% | 1.68 |
| `value-low-vol` | 月频 | 2021-01-04 ~ 2025-12-31 | +81.2% | 13.2% | -13.5% | 0.94 |
| `momentum-reversal` | 周频 | 2006-01-04 ~ 2025-12-31 | -14.6% | -0.8% | -99.3% | 0.22 |
| `volume-price-breakout` | 周频 | 2006-01-04 ~ 2025-12-31 | -99.9% | -28.2% | -99.9% | -0.43 |

**回测参数：**

| 参数 | 值 |
| --- | --- |
| 持仓数量 (`--top-n`) | 5 |
| 初始资金 (`--initial-cash`) | 1,000,000 |
| 佣金费率 (`--commission-rate`) | 0.03% |
| 印花税率 (`--stamp-duty-rate`) | 0.05%（卖出） |
| 滑点率 (`--slippage-rate`) | 0.05% |
| 最低佣金 (`--min-commission`) | 5.0 |
| 交易手数 (`--lot-size`) | 100 |
| 停牌/涨跌停约束 | 开启 |
| 策略参数 | 除 `--top-n 5` 外均为默认值；`dividend-low-vol` 另有参数寻优结果 |

> **结论：**
> - `dividend-low-vol` 是唯一在短区间内同时具备高收益、可控回撤与高夏普的策略，可优先使用；`value-low-vol` 次之。
> - 对照等权全市场基准（2021-2025 年化 12.8%、最大回撤 -32.2%）：红利低波年化超额约 **+12.6pp**、回撤只有基准 1/3；价值低波年化超额仅 +0.3pp，**基本等于市场 beta**。分年拆解、信息比与口径说明见 [`experiment/README.md`](experiment/README.md)。
> - `momentum-reversal` 与 `volume-price-breakout` 因周频调仓换手过高（年均 1,500%+），交易成本吞掉全部收益，不适合直接使用。
> - `dividend-low-vol` 与 `value-low-vol` 两行已包含退市股票池（补采 344 只退市股后重跑）；两条 20 年周频结果产生于补采之前，含轻微幸存者偏差。
> - 涨跌停为近似判定（未区分 ST 的 ±5%、北交所 ±30%）；长期窗口穿越多轮制度变化，长期数字不宜直接采信。

## 开发

```bash
# 运行测试
pytest -v

# 测试覆盖率
pytest --cov=astock --cov-report=term-missing

# 数据完整性校验
python tools/verify_data.py

# 补采退市股票历史（修复长窗口回测的幸存者偏差）
python tools/backfill_delisted.py
```

`tools/verify_data.py` 默认忽略 2000 年以前的历史质量问题，并按 ERROR/WARN 分级输出：ERROR 会导致退出码为 1，WARN 仅提示需要关注。校验内容包括主键重复、交易日缺失、表间日期对齐、完整可用日期、2000 年后核心行情字段空值/OHLC 合法性、最近 60 天股票-日期键级别对齐、技术指标可用性、异常涨跌幅样本，以及独立的 `namechange` schema/完整重复/语义冲突/覆盖/manifest/冲突报告检查。缺少 `namechange` 只记 WARN 以兼容旧 7 表数据集；存在 `namechange` 但字段缺失、必填为空、非法代码、非法日期或完整 6 列重复会记 ERROR；同键不同内容或区间冲突记 WARN。仅当 manifest 为 `completed`，或 `prepared_sha256` 明确匹配当前正式 raw 时，才把 manifest 质量字段与当前 raw 强绑定校验；`running`/`failed` 只作为同步进度提示，不用未完成 manifest 的默认 `quality_status`/计数判定旧正式 raw。新完成快照引用的 `conflict_report` 必须与实际 raw/hash/count 一致，否则记 ERROR。`namechange` 不参与行情完整可用日期计算。

## 免责声明

策略和回测模块用于研究与工程验证，不构成任何投资建议。真实使用前需要独立验证数据完整性、成本假设、股票池口径、停牌/涨跌停约束和参数稳健性。

## 许可证

MIT
