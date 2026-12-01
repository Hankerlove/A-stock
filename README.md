# A-Stock 量化交易系统

A 股本地数据同步、选股策略和回测系统。从 [Tushare Pro](https://tushare.pro) 拉取股票数据，以 Parquet + DuckDB 本地存储，通过 CLI 执行数据管理、策略信号和中低频回测。

> **分支边界：** 本 README 描述当前检出的 `feature/quant` 分支，不代表其他工作树的未提交功能已经集成。当前分支包含 8 张数据表、名称变更同步/校验、内置策略和回测；X5 模型、每日持仓助手及主板 Top3 研究各在独立工作树，不能在当前分支直接运行 `astock advisor`、`astock research` 或 `astock ml`。相关模型仍是实验观察级，不构成可靠买入依据。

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

**日常同步注意：** `daily` 已改为**按交易日整日拉取**（`fetch_daily(trade_date=...)`）。此前的实现把股票代码拼成逗号列表分批查询，Tushare 对多 `ts_code` 组合查询会**静默返回 0 行**，导致同步实际未写入数据却被 CLI 显示为“已是最新”，本地行情一度停在旧交易日。现在若某交易日接口返回 0 行，会打印 `[daily] 警告: ... 接口返回 0 行` 明确提示，不再静默通过。仍需按 `stock_basic → trade_cal → daily → adj_factor → daily_basic → suspend_d → tech_indicator` 逐表处理，并运行 `python tools/verify_data.py` 查看完整可用日期；也不要只凭 `[OK]` 判断最新交易日已落盘（`[OK] ... 0 行` 只代表本次没有需要写入的新数据）。`namechange` 是独立快照，按需核验后同步。校验通过也不等于名称资料覆盖完整或模型具备盈利能力。

## 分支成果与目录速览

下面区分**当前分支已跟踪的文件**与**其他工作树内尚未合并的研究**。相对 `main`，本分支新增的文件由 `git diff --name-status main...HEAD` 确认；`data/`、`reports/` 等本地文件和别的工作树不能当作已进入当前分支的源码。

```text
A-Stock/
├── README.md、AGENTS.md               # 使用说明与项目约定
├── pyproject.toml、environment.yml     # Python 包与 Conda 环境
├── config_example.config              # 配置样例；config.yaml 为本地配置
├── src/astock/
│   ├── core/                           # 配置、异常、日志
│   ├── data/
│   │   ├── source/                     # Tushare 接口
│   │   ├── sync/                       # 行情同步与 namechange 独立快照同步
│   │   ├── store/                      # DuckDB + Parquet
│   │   └── indicator/                  # 技术指标
│   ├── strategy/                       # 四种内置选股策略
│   ├── backtest/                       # T+1 回测引擎
│   ├── visualization/                  # K 线图
│   └── cli/                            # 当前可运行命令入口
├── tests/                              # 对应模块测试
├── tools/                              # 数据校验、去重、查询工具
├── skills/                             # 同步校验与名称冲突处理 Skill
├── docs/                               # 设计、计划与名称修正审计记录
├── experiment/                         # 既有策略回测资料
└── data/                               # 本地行情与名称快照，不作源码提交
```

**相对 `main`，当前 `feature/quant` 新增：** `src/astock/data/namechange.py`、`src/astock/data/namechange_corrections.py`、`src/astock/data/sync/namechange.py`（名称变更采集、校验和审计修正）；`tests/data/test_namechange*.py`、`tests/cli/test_data_cmd.py`、`tests/tools/test_verify_data.py`；`skills/astock-namechange-conflict/`、`skills/astock-sync-verify/`；`docs/namechange-*` 及 `docs/superpowers/{specs,plans}/` 下的名称同步和 ML 设计/计划文档。数据 CLI、Tushare 客户端、同步管理器、校验脚本及本 README 等是**修改已有文件**，不是新增模块。`docs/superpowers/plans/2026-09-10-xgb-ml-stock-prediction.md` 是实施计划，不表示当前分支已有 `src/astock/ml/`。

**隔离工作树，尚未合并：**

| 工作树分支 | 已存在的文件和证据 | 在当前分支的状态 |
|---|---|---|
| `worktree-xgb-ml-stock-prediction` | `src/astock/ml/` 中的 X5 模型研究、`src/astock/advisor/` 每日评分与持仓事实包、`src/astock/cli/advisor_cmd.py`、`.claude/skills/astock-daily-advisor/SKILL.md`、`tests/ml/`、`tests/advisor/`；本地模型和观察报告在该工作树的 `reports/` | 大量改动仍未提交/未合并；当前分支无 `advisor` 命令。X5 是五交易日相对收益排序的实验模型，分数不是概率。 |
| `research/mainboard-daily-top3` | `src/astock/research/`、`src/astock/cli/research_cmd.py`、`tests/research/`、`docs/research/`；独立的主板日度 Top3 研究原型 | 改动仍未提交/未合并；正式可交易净收益验收为 `BLOCKED`，未取代 X5，也不能把开发期命中率当盈利能力。 |

这两个工作树都从本仓库派生，但**模型助手与新 Top3 研究目前不是同一条已集成的运行链路**。演示或复核时须在对应工作树使用其源码、模型与只读数据快照；不可把 `main` 或 `feature/quant` 的 `astock` 安装入口误当作已具备研究命令。未提交/本地产物不会因切换分支自动出现在主仓库。

## 数据表


| 表名             | 内容                                | 进度   |
| -------------- | --------------------------------- | ---- |
| stock_basic    | 股票基础信息                            | Done |
| trade_cal      | 交易日历                              | Done |
| daily          | 日线行情（未复权）                         | Done |
| adj_factor     | 复权因子                              | Done |
| daily_basic    | 每日指标（PE/PB等）                      | Done |
| suspend_d      | 停复牌记录                             | Done |
| tech_indicator | 技术指标（前复权 MACD/KDJ/RSI/MA/布林带/ATR） | Done |
| namechange     | 历史股票名称变更记录                         | Done |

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

人工核验后的训练表单独存放：`data/namechange_corrections/namechange_corrections.json` 记录每条修正的原始匹配行、修正动作、证据 URL 和理由；同内容的版本化审计源保存在 `docs/namechange-corrections-2026-09-09.json`，用于随 Git 上云留痕。`data/namechange_clean/namechange.parquet` 是在保留 raw 快照不变的前提下生成的严格训练用表。`tools/verify_data.py` 会在 clean 表存在时额外执行严格校验；clean 表若仍有区间冲突或公告日期质量告警，将作为 ERROR 报出。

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

以下为四个内置策略在统一参数下的回测对比（Top 5 持仓，T+1 执行，默认成本参数）。

**短期回测（2021-01-01 ~ 2025-12-31，5 年）**

| 策略 | 调仓频率 | 总收益 | 年化收益 | 最大回撤 | 夏普比率 | 换手率 | 交易笔数 |
| --- | --- | --- | --- | --- | --- | --- | --- |
| dividend-low-vol | 月频 | +162.6% | 22.2% | -14.4% | 1.27 | 59.2 | 428 |
| value-low-vol | 月频 | +80.3% | 13.0% | -13.2% | 0.93 | 28.7 | 338 |
| momentum-reversal | 周频 | -76.6% | -26.1% | -84.6% | -0.33 | 456.8 | 2,445 |
| volume-price-breakout | 周频 | -98.6% | -58.8% | -99.3% | -1.52 | 463.7 | 2,276 |

**长期回测（2006-01-01 ~ 2025-12-31，20 年）**

| 策略 | 调仓频率 | 总收益 | 年化收益 | 最大回撤 | 夏普比率 | 换手率 | 交易笔数 |
| --- | --- | --- | --- | --- | --- | --- | --- |
| dividend-low-vol | 月频 | +3,106% (31.1x) | 19.4% | -69.7% | 0.84 | 119.6 | 1,653 |
| value-low-vol | 月频 | +3,286% (32.9x) | 20.0% | -69.7% | 0.84 | 121.1 | 1,496 |
| momentum-reversal | 周频 | -14.5% | -0.8% | -99.3% | 0.21 | 1,714.1 | 9,449 |
| volume-price-breakout | 周频 | -99.9% | -29.1% | -99.9% | -0.43 | 1,492.0 | 5,720 |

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
| 策略参数 | 均为默认值 |

> **关键发现：** 红利低波和价值低波策略在两个时间段均表现稳健，短期回撤极小（<15%），长期年化收益约 20%。动量反转和量价突破策略因周频调仓导致极高换手率（年化 400%-1700%），交易成本严重侵蚀收益，在长期回测中几乎亏光本金。详细结果见 `experiment/` 目录。

## 项目结构

当前分支目录及两条未合并的研究工作树见上文[分支成果与目录速览](#分支成果与目录速览)。不要将工作树里的未提交代码视作已发布到当前分支。

## 开发

```bash
# 运行测试
pytest -v

# 测试覆盖率
pytest --cov=astock --cov-report=term-missing

# 数据完整性校验
python tools/verify_data.py
```

`tools/verify_data.py` 默认忽略 2000 年以前的历史质量问题，并按 ERROR/WARN 分级输出：ERROR 会导致退出码为 1，WARN 仅提示需要关注。校验内容包括主键重复、交易日缺失、表间日期对齐、完整可用日期、2000 年后核心行情字段空值/OHLC 合法性、最近 60 天股票-日期键级别对齐、技术指标可用性、异常涨跌幅样本，以及独立的 `namechange` schema/完整重复/语义冲突/覆盖/manifest/冲突报告检查。缺少 `namechange` 只记 WARN 以兼容旧 7 表数据集；存在 `namechange` 但字段缺失、必填为空、非法代码、非法日期或完整 6 列重复会记 ERROR；同键不同内容或区间冲突记 WARN。仅当 manifest 为 `completed`，或 `prepared_sha256` 明确匹配当前正式 raw 时，才把 manifest 质量字段与当前 raw 强绑定校验；`running`/`failed` 只作为同步进度提示，不用未完成 manifest 的默认 `quality_status`/计数判定旧正式 raw。新完成快照引用的 `conflict_report` 必须与实际 raw/hash/count 一致，否则记 ERROR。`namechange` 不参与行情完整可用日期计算。

## 免责声明

策略和回测模块用于研究与工程验证，不构成任何投资建议。真实使用前需要独立验证数据完整性、成本假设、股票池口径、停牌/涨跌停约束和参数稳健性。

## 许可证

MIT
