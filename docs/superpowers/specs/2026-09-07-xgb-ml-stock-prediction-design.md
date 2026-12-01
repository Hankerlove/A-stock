# A-Stock XGB 短线预测 ML 子系统 — 设计文档

**日期**: 2026-09-07  
**状态**: 第一版设计，待实现计划拆解  
**范围**: 独立 ML 子系统；不接入收益回测；不接入实盘交易

---

## 1. 背景与目标

当前项目已经具备 A 股日线数据同步、技术指标计算、策略生成和回测框架。下一阶段需要新增一个独立的机器学习预测子系统，用于验证短线选股信号是否具备统计意义上的预测能力。

第一版目标不是直接证明策略赚钱，而是回答一个更基础的问题：

> 在沪深主板股票池内，使用 T 日及以前的日线数据构造因子，XGBoost 是否能有效预测某股票在 T+1 开盘买入、T+2 开盘评估时收益是否达到 3%？

每日使用目标：

1. 晚上同步完日线数据。
2. 使用已训练好的稳定模型进行预测。
3. 输出次日开盘可关注的 Top10 主板股票。
4. 为 Top10 股票提供预测概率和 SHAP 局部解释。
5. 后续根据评测结果优化训练过程、因子集合和模型参数。

第一版明确不做：

- 不计算组合收益。
- 不接入现有 `backtest` 回测引擎。
- 不自动下单。
- 不将模型包装成 `strategy`。

这些内容留到预测能力被验证之后的后续阶段。

---

## 2. 核心定义

### 2.1 样本粒度

每条样本对应：

```text
(ts_code, trade_date)
```

其中 `trade_date = T`，表示在 T 日收盘后可见的信息上构造特征。

### 2.2 交易时间假设

```text
T 日晚上：同步日线数据，构造特征，生成预测
T+1 开盘：买入候选股票
T+2 开盘：评估主目标是否命中
```

该定义符合 A 股 T+1 交易规则：买入当天不能卖出，最早在下一个交易日卖出或评估。

### 2.3 主标签

主预测目标为二分类：

```text
target_return_open_2d = open(T+2) / open(T+1) - 1
label_up_3pct_open = 1 if target_return_open_2d >= 0.03 else 0
```

模型输出：

```text
prob_up_3pct = P(label_up_3pct_open = 1)
```

每日选股按 `prob_up_3pct` 降序排序，取 Top10。

### 2.4 辅助标签

第一版同时生成但不作为主训练目标：

```text
target_high_return_2d = high(T+2) / open(T+1) - 1
label_high_up_3pct = 1 if target_high_return_2d >= 0.03 else 0
```

用途：

- 评估盘中达到 3% 的潜在止盈空间。
- 为后续止盈规则和回测接入预留数据。

### 2.5 风险标签

```text
label_down_3pct_open = 1 if target_return_open_2d <= -0.03 else 0
```

用于加权二分类训练，使模型更重视大跌负样本。

---

## 3. 股票池与过滤规则

第一版股票池为沪深主板。

### 3.1 默认保留

```text
600xxx / 601xxx / 603xxx / 605xxx
000xxx / 001xxx / 002xxx
```

### 3.2 默认过滤

```text
创业板：300xxx / 301xxx
科创板：688xxx / 689xxx
北交所：8xx / 4xx
ST / *ST
退市整理股
非正常上市状态股票
上市时间过短股票
停牌股票
T+1 开盘不可交易股票
低流动性股票
```

### 3.3 上市时长过滤

默认要求：

```text
上市满 120 个交易日
```

原因：

- 避免新股极端波动污染样本。
- 保证 60 日、120 日等滚动因子有足够历史窗口。

### 3.4 流动性过滤

第一版默认规则：

```text
T 日成交额 >= 5000 万
过去 20 日平均成交额 >= 3000 万
```

这些阈值应在配置中可调整。

---

## 4. 数据来源

第一版只读取本地数据，不直接访问 Tushare。

依赖现有表：

| 表名 | 用途 |
|---|---|
| `stock_basic` | 股票名称、上市状态、上市日期、退市日期、ST 过滤辅助 |
| `trade_cal` | 交易日序列、T/T+1/T+2 对齐 |
| `daily` | OHLCV、成交额、成交量、涨跌幅、标签生成 |
| `adj_factor` | 前复权价格计算 |
| `daily_basic` | 估值、市值、换手率、流动性因子 |
| `suspend_d` | 停牌过滤 |
| `tech_indicator` | 可选技术指标因子 |

读取方式复用现有 `DataStore` 与 DuckDB + Parquet 存储层。

---

## 5. 特征工程

第一版以稳定、可解释、无未来函数为优先级。所有特征只能使用 T 日及以前的数据。

### 5.1 价格收益类因子

基于前复权价格计算：

```text
ret_1d
ret_2d
ret_3d
ret_5d
ret_10d
ret_20d
ret_60d
ret_120d
open_to_close_1d
close_position_1d
gap_1d
amplitude_1d
```

定义示例：

```text
ret_5d = adj_close(T) / adj_close(T-5) - 1
open_to_close_1d = close(T) / open(T) - 1
gap_1d = open(T) / close(T-1) - 1
close_position_1d = (close(T) - low(T)) / (high(T) - low(T))
amplitude_1d = high(T) / low(T) - 1
```

### 5.2 成交量与成交额因子

```text
vol_ratio_5d = vol(T) / mean(vol, 5d)
vol_ratio_20d = vol(T) / mean(vol, 20d)
amount_ratio_5d = amount(T) / mean(amount, 5d)
amount_ratio_20d = amount(T) / mean(amount, 20d)
turnover_rate
turnover_rate_ratio_20d
```

短线 3% 目标对量能变化敏感，因此这类因子是第一版重点。

### 5.3 波动率与风险因子

```text
volatility_5d
volatility_10d
volatility_20d
max_drawdown_20d
atr_14d
intraday_amplitude_mean_5d
intraday_amplitude_mean_20d
```

用途：

- 识别高波动股票。
- 避免模型只学到“高波动更容易上涨 3%”，却忽略大跌风险。

### 5.4 趋势与均线因子

```text
ma5_distance = close / ma5 - 1
ma10_distance = close / ma10 - 1
ma20_distance = close / ma20 - 1
ma60_distance = close / ma60 - 1
ma5_ma20_distance = ma5 / ma20 - 1
ma20_ma60_distance = ma20 / ma60 - 1
```

### 5.5 技术指标因子

可从 `tech_indicator` 表读取，也可以在 ML 特征模块中重新计算：

```text
rsi
macd
macd_signal
macd_hist
atr
boll_position
boll_width
```

ML 特征构建逻辑应独立于现有策略因子，原因：

1. ML 样本需要严格的 T/T+1/T+2 时间对齐。
2. ML 需要保存特征版本。
3. ML 需要统一缺失值处理和横截面标准化。
4. SHAP 解释依赖稳定的特征列定义。

### 5.6 估值与市值风格因子

来自 `daily_basic`：

```text
pb
pe
pe_ttm
total_mv
circ_mv
dv_ttm
turnover_rate
```

这些因子不是短线模型核心，但有助于识别风格和风险暴露。

### 5.7 横截面排名因子

每个交易日在主板股票池内部计算 rank 特征：

```text
ret_5d_rank
ret_20d_rank
vol_ratio_20d_rank
amount_ratio_20d_rank
turnover_rate_rank
volatility_20d_rank
total_mv_rank
close_position_rank
```

原因：

- A 股市场状态变化大，绝对值分布容易漂移。
- 横截面排名更贴合“每天从股票池中选 Top10”的使用方式。

---

## 6. 样本权重

第一版使用加权二分类。

主标签仍为：

```text
label_up_3pct_open
```

默认样本权重：

| `target_return_open_2d` 区间 | 权重 | 含义 |
|---|---:|---|
| `>= 5%` | 2.0 | 强正样本 |
| `[3%, 5%)` | 1.0 | 标准正样本 |
| `(-3%, 3%)` | 0.5 | 中性负样本 |
| `<= -3%` | 2.0 | 风险负样本 |

XGBoost 的 `scale_pos_weight` 应配置化。第一版默认优先使用 `sample_weight`，是否同时启用 `scale_pos_weight` 由评测结果决定。

---

## 7. 模型训练

### 7.1 模型类型

第一版使用：

```text
XGBoostClassifier
objective = binary:logistic
```

训练输出为概率：

```text
prob_up_3pct
```

每日预测按概率排序，而不是按 0/1 分类结果筛选。

### 7.2 初始参数

默认参数建议：

```text
max_depth = 3 或 4
learning_rate = 0.03 ~ 0.05
n_estimators = 500 ~ 1000
subsample = 0.8
colsample_bytree = 0.8
min_child_weight = 50
reg_alpha = 0.0 ~ 1.0
reg_lambda = 1.0 ~ 10.0
eval_metric = aucpr
early_stopping_rounds = 50
```

训练过程中的监控指标可以使用 `aucpr`，但模型选择和调参主指标使用 `Precision@10`。

---

## 8. 时间切分

第一版使用近 5 年历史数据。

切分方式按交易日，不随机打散：

```text
前 70% 交易日：训练集
中间 15% 交易日：验证集
最后 15% 交易日：测试集
```

严禁随机切分，避免未来市场状态泄漏到训练集。

---

## 9. 评测体系

### 9.1 主评测指标

调参和模型选择主指标：

```text
Precision@10
```

定义：

1. 对测试集每个交易日的全部候选主板股票预测 `prob_up_3pct`。
2. 按概率降序取 Top10。
3. 计算 Top10 中 `label_up_3pct_open = 1` 的比例。
4. 对所有测试交易日取平均。

### 9.2 基准命中率与 Lift

同时计算：

```text
baseline_label_rate = 主板股票池自然命中率
lift_at_10 = precision_at_10 / baseline_label_rate
```

第一版最低成功标准：

```text
precision_at_10 >= baseline_label_rate * 1.5
```

较好标准：

```text
precision_at_10 >= baseline_label_rate * 2.0
```

### 9.3 辅助指标

```text
hit_day_at_10
mean_top10_target_return
median_top10_target_return
PR-AUC
ROC-AUC
LogLoss
F1
Precision
Recall
```

其中：

```text
hit_day_at_10 = Top10 中至少一只命中的交易日比例
```

第一版不做收益回测，但可以记录 Top10 的 open-to-open 平均收益，作为预测质量辅助指标。

### 9.4 概率分桶评测

按预测概率分桶：

```text
0%-10%
10%-20%
...
90%-100%
```

观察每桶真实命中率。如果模型有效，高概率桶的真实命中率应整体高于低概率桶。

### 9.5 年月与市场状态分组

报告至少包含：

```text
按年份 Precision@10
按月份 Precision@10
按市场强弱 Precision@10
```

第一版市场强弱定义：

```text
market_up_ratio = 当日主板上涨股票数 / 当日主板可交易股票数
```

分组：

```text
强市场：market_up_ratio >= 60%
中性市场：40% <= market_up_ratio < 60%
弱市场：market_up_ratio < 40%
```

---

## 10. 调参与训练优化

第一版先实现固定参数 baseline，再为后续调参保留接口。

### 10.1 Baseline 阶段

产出：

```text
baseline_label_rate
precision@10
lift@10
hit_day@10
PR-AUC
LogLoss
feature_importance
SHAP global importance
```

### 10.2 调参阶段

后续可引入 Optuna 或简单网格搜索。

主目标：

```text
maximize validation_precision_at_10
```

约束：

```text
PR-AUC 不明显低于 baseline
LogLoss 不极端恶化
测试集 Precision@10 不能显著坍塌
月度表现不能只集中在少数月份
高概率分桶真实命中率应整体更高
```

可调对象：

```text
max_depth
min_child_weight
learning_rate
n_estimators
subsample
colsample_bytree
reg_alpha
reg_lambda
sample_weight_scheme
feature_set_version
```

---

## 11. SHAP 解释

第一版支持 SHAP。

### 11.1 全局解释

训练后保存：

```text
feature_importance_gain.csv
feature_importance_weight.csv
shap_global_importance.csv
```

用途：

- 判断模型整体依赖哪些因子。
- 排查是否学习到异常或泄漏字段。
- 指导后续特征删减和新增。

### 11.2 每日 Top10 局部解释

每日预测时只对 Top10 计算 SHAP，不对全市场全量样本计算。

每只股票输出：

```text
top_positive_features:
  - feature
  - value
  - shap_value

top_negative_features:
  - feature
  - value
  - shap_value
```

示例：

```text
600000.SH
prob_up_3pct: 0.137

正贡献:
- amount_ratio_20d = 2.31, shap = +0.42
- close_position_1d = 0.91, shap = +0.28
- ret_5d_rank = 0.87, shap = +0.19

负贡献:
- volatility_20d = 0.041, shap = -0.13
- gap_1d = -0.018, shap = -0.07
```

---

## 12. 模块结构

新增独立 ML 子系统：

```text
src/astock/ml/
  __init__.py
  config.py
  universe.py
  features.py
  labels.py
  dataset.py
  weights.py
  split.py
  train.py
  evaluate.py
  predict.py
  explain.py
  model_store.py
  report.py
```

职责：

| 文件 | 职责 |
|---|---|
| `config.py` | ML 配置对象，包含窗口、股票池、标签、模型参数 |
| `universe.py` | 主板股票池、ST、停牌、流动性过滤 |
| `features.py` | 因子计算 |
| `labels.py` | T+2 open / T+1 open 标签生成 |
| `dataset.py` | 合并特征、标签、权重，生成训练样本 |
| `weights.py` | 样本权重规则 |
| `split.py` | 时间切分 |
| `train.py` | XGB 训练 |
| `evaluate.py` | Precision@10、分桶、分组评测 |
| `predict.py` | 每日推理 |
| `explain.py` | SHAP 解释 |
| `model_store.py` | 模型保存、加载、latest 指针 |
| `report.py` | CSV / Markdown 报告输出 |

CLI 新增：

```text
src/astock/cli/ml_cmd.py
```

挂载命令：

```bash
astock ml build-dataset
astock ml train
astock ml evaluate
astock ml predict
```

---

## 13. 文件产物

### 13.1 数据集产物

```text
data/ml/datasets/xgb_mainboard_3pct_open_<start>_<end>.parquet
```

字段包含：

```text
ts_code
trade_date
feature columns...
target_return_open_2d
label_up_3pct_open
target_high_return_2d
label_high_up_3pct
label_down_3pct_open
sample_weight
split
```

### 13.2 模型产物

```text
models/xgb/<timestamp>/
  model.json
  feature_columns.json
  config.yaml
  metrics.json
  feature_importance.csv
  shap_global_importance.csv
```

`latest` 指针：

```text
models/xgb/latest -> models/xgb/<timestamp>/
```

### 13.3 每日预测产物

```text
outputs/ml/predictions/<trade_date>_top10.csv
outputs/ml/predictions/<trade_date>_top10.md
outputs/ml/explanations/<trade_date>_top10_shap.json
```

---

## 14. CLI 使用流程

### 14.1 构建数据集

```bash
astock ml build-dataset \
  --years 5 \
  --universe mainboard \
  --label open-2d-3pct
```

### 14.2 训练模型

```bash
astock ml train \
  --dataset latest \
  --model-type xgb
```

### 14.3 评测模型

```bash
astock ml evaluate \
  --model latest \
  --dataset latest \
  --top-k 10
```

核心输出：

```text
baseline_label_rate
precision@10
lift@10
hit_day@10
PR-AUC
LogLoss
```

### 14.4 每日预测

```bash
astock ml predict \
  --date latest \
  --model latest \
  --top-k 10 \
  --explain
```

---

## 15. 每日运行流程

稳定后每日晚上运行：

```bash
conda activate astock
export TUSHARE_TOKEN="xxx"

astock data sync
astock ml predict --date latest --model latest --top-k 10 --explain
```

预测报告必须明确：

```text
预测基准日: T
建议买入日: T+1 open
标签评估日: T+2 open
模型版本
股票池
TopK
```

---

## 16. 训练频率

第一版采用定期训练：

```text
每日：只同步数据并预测
每周或每月：重训模型，评测通过后更新 latest
```

不采用每日自动重训。原因：

- 每日重训会导致模型版本频繁变化，不利于复盘。
- 固定模型版本更容易判断模型能力是否真实稳定。
- 定期重训更符合第一版验证阶段的可复现要求。

---

## 17. 验收标准

### 17.1 工程正确性

必须满足：

```text
样本无未来函数
标签日期严格 T / T+1 / T+2 对齐
训练/验证/测试按时间切分
每日预测只使用 T 日及以前数据
模型和特征版本可复现
```

### 17.2 预测有效性

最低通过线：

```text
测试集 precision@10 >= baseline_label_rate * 1.5
```

较好表现：

```text
测试集 precision@10 >= baseline_label_rate * 2.0
```

同时要求：

```text
hit_day@10 明显高于随机选择
高概率分桶真实命中率高于低概率分桶
按月份结果不能只靠少数月份撑起来
```

### 17.3 可解释性

每日 Top10 至少输出：

```text
预测概率
Top 正贡献 SHAP 因子
Top 负贡献 SHAP 因子
核心原始因子值
过滤说明
```

---

## 18. 后续阶段

### Phase 3B：模型优化

基于第一版评测结果优化：

```text
特征集合
样本权重
XGB 参数
正负样本定义
股票池过滤条件
调参流程
```

### Phase 3C：接入策略和回测

当预测能力被验证后，再考虑：

```text
将模型预测封装成 Strategy
接入现有 backtest 引擎
加入 T+1 买入、T+2 卖出或止盈止损规则
评估交易成本和组合收益
```

---

## 19. 明确风险

1. `label_up_3pct_open` 是低频事件，普通 accuracy 没有意义，不能作为主指标。
2. `Precision@10` 更贴近实际使用，但也容易被少数市场阶段影响，必须结合月份和市场状态分组评测。
3. SHAP 解释说明模型如何使用特征，不等于因果解释。
4. 第一版不接入收益回测，因此不能根据第一版结果直接判断真实交易收益。
5. 如果后续实盘使用，必须加入风险控制、仓位管理、交易成本和人工确认流程。
