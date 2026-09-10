# A-Stock XGB ML Stock Prediction Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Build an independent XGBoost-based short-term prediction subsystem that creates leakage-safe T/T+1/T+2 datasets, trains a baseline model, evaluates Precision@10, and produces daily Top10 predictions.

**Architecture:** Add `src/astock/ml/` as a focused subsystem with config, universe filtering, feature engineering, label/weight generation, dataset persistence, training, evaluation, prediction, explanations, and reports. The subsystem reads only local DuckDB/Parquet data through existing `DataStore`, keeps ML artifacts under `data/ml/`, `models/xgb/`, and `outputs/ml/`, and exposes commands through a new `astock ml` Typer group. Dataset construction is the first deliverable and is intentionally independent from the existing `strategy` and `backtest` modules.

**Tech Stack:** Python >=3.11, pandas, numpy, DuckDB/Parquet, Typer, pytest, xgboost, scikit-learn, shap.

**Spec:** `docs/superpowers/specs/2026-09-07-xgb-ml-stock-prediction-design.md`

## Global Constraints

- First version is an independent ML subsystem; do not integrate with `backtest`, do not place trades, and do not wrap predictions as a `strategy`.
- Read only local data; do not call Tushare from ML code.
- Main target: `label_up_3pct_open = 1 if open(T+2) / open(T+1) - 1 >= 0.03 else 0`.
- Auxiliary labels: `target_high_return_2d`, `label_high_up_3pct`, `label_down_3pct_open`.
- All features must use data available at T close or earlier; labels may use T+1/T+2 only after feature rows are fixed.
- Use time-based splits: first 70% trading dates train, next 15% validation, last 15% test.
- Default universe is沪深主板: `600/601/603/605`, `000/001/002`; filter创业板、科创板、北交所、ST/*ST、非正常上市状态、上市不足120个交易日、停牌、T+1开盘不可交易、低流动性。
- Use `data/namechange_clean/namechange.parquet` for historical ST/name filtering when present; if raw `namechange` has conflicts and clean is absent, dataset building must fail with an actionable error.
- Dataset artifacts: `data/ml/datasets/xgb_mainboard_3pct_open_<start>_<end>.parquet` plus a `latest.json` pointer.
- Model artifacts: `models/xgb/<timestamp>/model.json`, `feature_columns.json`, `config.yaml`, `metrics.json`, `feature_importance.csv`, optional `shap_global_importance.csv`, and `models/xgb/latest` pointer.
- Prediction artifacts: `outputs/ml/predictions/<trade_date>_top10.csv`, `<trade_date>_top10.md`, optional `outputs/ml/explanations/<trade_date>_top10_shap.json`.
- Tests must use small synthetic DataFrames and temporary directories; no network and no real Tushare token.
- Update README whenever CLI behavior or user workflow changes.

---

## File Structure

| File | Responsibility |
|---|---|
| `environment.yml` | Add ML runtime/test dependencies: `scikit-learn`, `xgboost`, `shap` under pip. |
| `src/astock/ml/__init__.py` | Export stable ML public types/functions. |
| `src/astock/ml/config.py` | Dataclasses for dataset/model/evaluation configuration and defaults. |
| `src/astock/ml/io.py` | Artifact path helpers, latest pointer read/write, atomic parquet/json/csv writes. |
| `src/astock/ml/data_loader.py` | Load local tables from `DataStore` for requested date range plus lookback horizon. |
| `src/astock/ml/universe.py` | Mainboard, listing age, ST/namechange_clean, suspend, liquidity, and T+1 open tradability filters. |
| `src/astock/ml/labels.py` | T/T+1/T+2 label generation with strict trading-date alignment. |
| `src/astock/ml/features.py` | Leakage-safe factor calculation and daily cross-sectional rank features. |
| `src/astock/ml/weights.py` | Sample weight calculation. |
| `src/astock/ml/split.py` | Time-based train/validation/test split assignment. |
| `src/astock/ml/dataset.py` | Orchestrate loading, universe, features, labels, weights, split, and dataset persistence. |
| `src/astock/ml/train.py` | XGBoost baseline training and artifact persistence. |
| `src/astock/ml/evaluate.py` | Precision@10, baseline rate, lift, hit day, PR-AUC, LogLoss, probability buckets, year/month/market groups. |
| `src/astock/ml/predict.py` | Load model/dataset/latest local rows and generate TopK predictions. |
| `src/astock/ml/explain.py` | SHAP global and TopK local explanations. |
| `src/astock/ml/report.py` | Markdown/CSV report formatting helpers. |
| `src/astock/cli/ml_cmd.py` | Typer commands: `build-dataset`, `train`, `evaluate`, `predict`. |
| `src/astock/cli/main.py` | Mount `ml` command group. |
| `tests/ml/` | Unit tests for every ML module. |
| `tests/cli/test_ml_cmd.py` | CLI integration tests with mocks/temp data. |
| `README.md` | Document ML workflow and warnings. |

---

### Task 1: ML Config, Artifact IO, and CLI Skeleton

**Files:**
- Create: `src/astock/ml/__init__.py`
- Create: `src/astock/ml/config.py`
- Create: `src/astock/ml/io.py`
- Create: `src/astock/cli/ml_cmd.py`
- Modify: `src/astock/cli/main.py`
- Modify: `environment.yml`
- Create: `tests/ml/test_config_io.py`
- Create: `tests/cli/test_ml_cmd.py`

**Interfaces:**
- Produces: `MLDatasetConfig`, `MLModelConfig`, `MLEvaluationConfig`, `default_dataset_config()`, `write_latest_pointer(path: Path, target: Path) -> None`, `read_latest_pointer(path: Path) -> Path`, `atomic_write_json(path: Path, payload: dict) -> None`, `atomic_write_parquet(path: Path, frame: pd.DataFrame) -> None`.
- Produces CLI group placeholder: `astock ml build-dataset`, `astock ml train`, `astock ml evaluate`, `astock ml predict` returning clear “not implemented yet” messages until later tasks replace behavior.

- [ ] **Step 1: Write failing config/io tests**

```python
# tests/ml/test_config_io.py
from pathlib import Path
import json
import pandas as pd

from astock.ml.config import default_dataset_config, MLModelConfig
from astock.ml.io import atomic_write_json, atomic_write_parquet, write_latest_pointer, read_latest_pointer


def test_default_dataset_config_matches_first_version_contract():
    cfg = default_dataset_config()
    assert cfg.universe == "mainboard"
    assert cfg.label == "open-2d-3pct"
    assert cfg.years == 5
    assert cfg.min_listed_days == 120
    assert cfg.min_amount_t == 50_000.0
    assert cfg.min_avg_amount_20d == 30_000.0
    assert cfg.require_namechange_clean is True


def test_model_config_defaults_are_conservative_baseline():
    cfg = MLModelConfig()
    assert cfg.model_type == "xgb"
    assert cfg.objective == "binary:logistic"
    assert cfg.eval_metric == "aucpr"
    assert cfg.max_depth in (3, 4)
    assert cfg.early_stopping_rounds == 50


def test_latest_pointer_and_atomic_writes(tmp_path):
    target = tmp_path / "data/ml/datasets/demo.parquet"
    atomic_write_parquet(target, pd.DataFrame({"x": [1]}))
    pointer = tmp_path / "data/ml/datasets/latest.json"
    write_latest_pointer(pointer, target)
    assert read_latest_pointer(pointer) == target
    payload_path = tmp_path / "models/xgb/run/metrics.json"
    atomic_write_json(payload_path, {"precision_at_10": 0.2})
    assert json.loads(payload_path.read_text())["precision_at_10"] == 0.2
```

- [ ] **Step 2: Verify RED**

Run: `/home/hongao/miniconda3/envs/astock/bin/python -m pytest tests/ml/test_config_io.py -q`

Expected: FAIL with `ModuleNotFoundError: No module named 'astock.ml'`.

- [ ] **Step 3: Implement config and IO**

```python
# src/astock/ml/config.py
from __future__ import annotations
from dataclasses import dataclass, field


@dataclass(frozen=True)
class MLDatasetConfig:
    years: int = 5
    universe: str = "mainboard"
    label: str = "open-2d-3pct"
    min_listed_days: int = 120
    min_amount_t: float = 50_000.0
    min_avg_amount_20d: float = 30_000.0
    require_namechange_clean: bool = True
    feature_version: str = "v1"
    train_ratio: float = 0.70
    valid_ratio: float = 0.15
    test_ratio: float = 0.15


@dataclass(frozen=True)
class MLModelConfig:
    model_type: str = "xgb"
    objective: str = "binary:logistic"
    eval_metric: str = "aucpr"
    max_depth: int = 3
    learning_rate: float = 0.05
    n_estimators: int = 800
    subsample: float = 0.8
    colsample_bytree: float = 0.8
    min_child_weight: int = 50
    reg_alpha: float = 0.0
    reg_lambda: float = 5.0
    early_stopping_rounds: int = 50
    random_state: int = 42


@dataclass(frozen=True)
class MLEvaluationConfig:
    top_k: int = 10
    probability_buckets: int = 10


def default_dataset_config() -> MLDatasetConfig:
    return MLDatasetConfig()
```

```python
# src/astock/ml/io.py
from __future__ import annotations
import json
import os
from pathlib import Path
import pandas as pd


def atomic_write_json(path: Path, payload: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f".{path.name}.tmp")
    tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(tmp, path)


def atomic_write_parquet(path: Path, frame: pd.DataFrame) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f".{path.name}.tmp")
    frame.to_parquet(tmp, index=False)
    os.replace(tmp, path)


def write_latest_pointer(path: Path, target: Path) -> None:
    atomic_write_json(path, {"path": str(target)})


def read_latest_pointer(path: Path) -> Path:
    payload = json.loads(path.read_text(encoding="utf-8"))
    return Path(payload["path"])
```

- [ ] **Step 4: Add CLI skeleton tests**

```python
# tests/cli/test_ml_cmd.py
from typer.testing import CliRunner
from astock.cli.main import app

runner = CliRunner()


def test_ml_group_is_mounted():
    result = runner.invoke(app, ["ml", "--help"])
    assert result.exit_code == 0
    assert "build-dataset" in result.output
    assert "train" in result.output
    assert "evaluate" in result.output
    assert "predict" in result.output
```

- [ ] **Step 5: Implement CLI skeleton and mount it**

```python
# src/astock/cli/ml_cmd.py
import typer

app = typer.Typer(help="机器学习预测命令")


@app.command("build-dataset")
def build_dataset():
    """构建 ML 训练数据集。"""
    typer.echo("ML dataset builder is not implemented yet.")


@app.command("train")
def train():
    """训练 ML 模型。"""
    typer.echo("ML training is not implemented yet.")


@app.command("evaluate")
def evaluate():
    """评估 ML 模型。"""
    typer.echo("ML evaluation is not implemented yet.")


@app.command("predict")
def predict():
    """生成每日 TopK 预测。"""
    typer.echo("ML prediction is not implemented yet.")
```

Modify `src/astock/cli/main.py`:

```python
from astock.cli import config_cmd, data_cmd, cal_cmd, strategy_cmd, backtest_cmd, chart_cmd, ml_cmd
...
app.add_typer(ml_cmd.app, name="ml")
```

- [ ] **Step 6: Add dependencies**

Modify `environment.yml` pip dependencies:

```yaml
      - scikit-learn
      - xgboost
      - shap
```

- [ ] **Step 7: Verify GREEN**

Run: `/home/hongao/miniconda3/envs/astock/bin/python -m pytest tests/ml/test_config_io.py tests/cli/test_ml_cmd.py -q`

Expected: PASS.

- [ ] **Step 8: Commit**

```bash
git add environment.yml src/astock/ml src/astock/cli/ml_cmd.py src/astock/cli/main.py tests/ml/test_config_io.py tests/cli/test_ml_cmd.py
git commit -m "feat: add ml config and cli skeleton"
```

---

### Task 2: Local ML Data Loader and Trading Calendar Utilities

**Files:**
- Create: `src/astock/ml/data_loader.py`
- Create: `tests/ml/test_data_loader.py`

**Interfaces:**
- Consumes: `DataStore` from `astock.data.store.db`.
- Produces: `MLRawData` dataclass with fields `stock_basic`, `trade_cal`, `daily`, `adj_factor`, `daily_basic`, `suspend_d`, `tech_indicator`, `namechange_clean`.
- Produces: `load_ml_raw_data(store: DataStore, start: str, end: str, history_start: str | None = None, require_namechange_clean: bool = True) -> MLRawData`.
- Produces: `open_trade_dates(trade_cal: pd.DataFrame, start: str, end: str) -> list[str]`.
- Produces: `shift_trade_date(open_dates: list[str], trade_date: str, offset: int) -> str | None`.

- [ ] **Step 1: Write failing tests**

```python
# tests/ml/test_data_loader.py
import pandas as pd
import pytest

from astock.data.store.db import DataStore
from astock.ml.data_loader import load_ml_raw_data, open_trade_dates, shift_trade_date


def _store(tmp_path):
    return DataStore(db_path=str(tmp_path / "data/test.duckdb"), data_dir=str(tmp_path / "data"))


def test_open_trade_dates_deduplicates_exchanges_and_sorts():
    cal = pd.DataFrame([
        {"exchange": "SSE", "cal_date": "20240102", "is_open": 1},
        {"exchange": "SZSE", "cal_date": "20240102", "is_open": "1"},
        {"exchange": "SSE", "cal_date": "20240103", "is_open": 0},
        {"exchange": "SSE", "cal_date": "20240104", "is_open": 1},
    ])
    dates = open_trade_dates(cal, "20240101", "20240131")
    assert dates == ["20240102", "20240104"]
    assert shift_trade_date(dates, "20240102", 1) == "20240104"
    assert shift_trade_date(dates, "20240104", 1) is None


def test_load_raw_data_requires_namechange_clean_when_raw_conflicts_exist(tmp_path):
    store = _store(tmp_path)
    store.save("stock_basic", pd.DataFrame({"ts_code": ["600000.SH"], "name": ["浦发银行"]}), mode="append")
    store.save("trade_cal", pd.DataFrame({"exchange": ["SSE"], "cal_date": ["20240102"], "is_open": [1]}), mode="append")
    store.save("daily", pd.DataFrame({"ts_code": ["600000.SH"], "trade_date": ["20240102"], "open": [10.0], "high": [10.2], "low": [9.9], "close": [10.1], "amount": [100000.0]}), mode="append")
    store.save("adj_factor", pd.DataFrame({"ts_code": ["600000.SH"], "trade_date": ["20240102"], "adj_factor": [1.0]}), mode="append")
    store.save("daily_basic", pd.DataFrame({"ts_code": ["600000.SH"], "trade_date": ["20240102"], "turnover_rate": [1.0]}), mode="append")
    store.save("suspend_d", pd.DataFrame({"ts_code": ["600000.SH"], "trade_date": ["20240102"], "suspend_type": ["S"]}), mode="append")
    store.save("tech_indicator", pd.DataFrame({"ts_code": ["600000.SH"], "trade_date": ["20240102"], "rsi6": [50.0]}), mode="append")
    store.save("namechange", pd.DataFrame([
        {"ts_code": "600000.SH", "name": "甲", "start_date": "20200101", "end_date": "20210101", "ann_date": "20191231", "change_reason": "其他"},
        {"ts_code": "600000.SH", "name": "乙", "start_date": "20201231", "end_date": None, "ann_date": "20201230", "change_reason": "其他"},
    ]), mode="append")

    with pytest.raises(ValueError, match="namechange_clean"):
        load_ml_raw_data(store, "20240102", "20240102", require_namechange_clean=True)
```

- [ ] **Step 2: Verify RED**

Run: `/home/hongao/miniconda3/envs/astock/bin/python -m pytest tests/ml/test_data_loader.py -q`

Expected: FAIL with missing module/functions.

- [ ] **Step 3: Implement loader**

```python
# src/astock/ml/data_loader.py
from __future__ import annotations
from dataclasses import dataclass
import pandas as pd

from astock.data.namechange import inspect_namechange, validate_namechange
from astock.data.store.db import DataStore


@dataclass(frozen=True)
class MLRawData:
    stock_basic: pd.DataFrame
    trade_cal: pd.DataFrame
    daily: pd.DataFrame
    adj_factor: pd.DataFrame
    daily_basic: pd.DataFrame
    suspend_d: pd.DataFrame
    tech_indicator: pd.DataFrame
    namechange_clean: pd.DataFrame


def open_trade_dates(trade_cal: pd.DataFrame, start: str, end: str) -> list[str]:
    if trade_cal.empty:
        return []
    eligible = trade_cal[
        (trade_cal["cal_date"].astype(str) >= start)
        & (trade_cal["cal_date"].astype(str) <= end)
        & (trade_cal["is_open"].astype(str) == "1")
    ]
    return sorted(eligible["cal_date"].astype(str).drop_duplicates().tolist())


def shift_trade_date(open_dates: list[str], trade_date: str, offset: int) -> str | None:
    if trade_date not in open_dates:
        return None
    index = open_dates.index(trade_date) + offset
    if index < 0 or index >= len(open_dates):
        return None
    return open_dates[index]


def _load_table(store: DataStore, table: str) -> pd.DataFrame:
    return store.load(table) if store.table_exists(table) else pd.DataFrame()


def load_ml_raw_data(
    store: DataStore,
    start: str,
    end: str,
    history_start: str | None = None,
    require_namechange_clean: bool = True,
) -> MLRawData:
    window_start = history_start or start
    stock_basic = _load_table(store, "stock_basic")
    trade_cal = _load_table(store, "trade_cal")
    daily = _load_table(store, "daily")
    adj_factor = _load_table(store, "adj_factor")
    daily_basic = _load_table(store, "daily_basic")
    suspend_d = _load_table(store, "suspend_d")
    tech_indicator = _load_table(store, "tech_indicator")

    for name, frame in [("daily", daily), ("adj_factor", adj_factor), ("daily_basic", daily_basic), ("tech_indicator", tech_indicator)]:
        if not frame.empty and "trade_date" in frame.columns:
            locals()[name] = frame[(frame["trade_date"] >= window_start) & (frame["trade_date"] <= end)].copy()

    if store.table_exists("namechange_clean"):
        namechange_clean, warnings = validate_namechange(store.load("namechange_clean"))
        if warnings:
            raise ValueError(f"namechange_clean has warnings: {warnings}")
    elif require_namechange_clean and store.table_exists("namechange"):
        _, _, conflicts = inspect_namechange(store.load("namechange"))
        if conflicts:
            raise ValueError("namechange raw has semantic conflicts; build data/namechange_clean/namechange.parquet first")
        namechange_clean, warnings = validate_namechange(store.load("namechange"))
        if warnings:
            raise ValueError(f"namechange raw has warnings; build namechange_clean first: {warnings}")
    else:
        namechange_clean = pd.DataFrame()

    return MLRawData(stock_basic, trade_cal, daily, adj_factor, daily_basic, suspend_d, tech_indicator, namechange_clean)
```

- [ ] **Step 4: Verify GREEN**

Run: `/home/hongao/miniconda3/envs/astock/bin/python -m pytest tests/ml/test_data_loader.py -q`

Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add src/astock/ml/data_loader.py tests/ml/test_data_loader.py
git commit -m "feat: add ml local data loader"
```

---

### Task 3: Universe Filtering with namechange_clean, Liquidity, and Tradability

**Files:**
- Create: `src/astock/ml/universe.py`
- Create: `tests/ml/test_universe.py`

**Interfaces:**
- Consumes: `MLDatasetConfig`, local raw DataFrames.
- Produces: `is_mainboard_code(ts_code: str) -> bool`.
- Produces: `historical_name_on(namechange_clean: pd.DataFrame, trade_date: str) -> pd.DataFrame`.
- Produces: `build_universe_mask(daily: pd.DataFrame, daily_basic: pd.DataFrame, stock_basic: pd.DataFrame, suspend_d: pd.DataFrame, namechange_clean: pd.DataFrame, trade_dates: list[str], cfg: MLDatasetConfig) -> pd.Series` indexed like `daily`, True for eligible `(ts_code, trade_date)` rows.

- [ ] **Step 1: Write failing tests**

```python
# tests/ml/test_universe.py
import pandas as pd
from astock.ml.config import MLDatasetConfig
from astock.ml.universe import is_mainboard_code, historical_name_on, build_universe_mask


def test_mainboard_code_filter():
    assert is_mainboard_code("600000.SH")
    assert is_mainboard_code("001234.SZ")
    assert is_mainboard_code("002001.SZ")
    assert not is_mainboard_code("300001.SZ")
    assert not is_mainboard_code("688001.SH")
    assert not is_mainboard_code("920001.BJ")


def test_historical_name_on_uses_effective_interval():
    nc = pd.DataFrame([
        {"ts_code": "600000.SH", "name": "浦发银行", "start_date": "20000101", "end_date": "20240103", "ann_date": "19991231", "change_reason": "其他"},
        {"ts_code": "600000.SH", "name": "ST浦发", "start_date": "20240104", "end_date": None, "ann_date": "20240103", "change_reason": "ST"},
    ])
    assert historical_name_on(nc, "20240102").iloc[0]["name"] == "浦发银行"
    assert historical_name_on(nc, "20240104").iloc[0]["name"] == "ST浦发"


def test_universe_filters_st_new_stock_suspend_and_liquidity():
    trade_dates = [f"202401{i:02d}" for i in range(1, 6)]
    daily = pd.DataFrame([
        {"ts_code": "600000.SH", "trade_date": d, "amount": 60_000.0, "open": 10.0, "pre_close": 10.0} for d in trade_dates
    ] + [
        {"ts_code": "300001.SZ", "trade_date": d, "amount": 60_000.0, "open": 10.0, "pre_close": 10.0} for d in trade_dates
    ] + [
        {"ts_code": "600001.SH", "trade_date": d, "amount": 10_000.0, "open": 10.0, "pre_close": 10.0} for d in trade_dates
    ])
    stock_basic = pd.DataFrame([
        {"ts_code": "600000.SH", "list_status": "L", "list_date": "20230101"},
        {"ts_code": "300001.SZ", "list_status": "L", "list_date": "20230101"},
        {"ts_code": "600001.SH", "list_status": "L", "list_date": "20230101"},
    ])
    daily_basic = daily[["ts_code", "trade_date"]].assign(turnover_rate=1.0)
    suspend_d = pd.DataFrame([{"ts_code": "600000.SH", "trade_date": "20240103", "suspend_type": "S"}])
    namechange = pd.DataFrame([
        {"ts_code": "600000.SH", "name": "浦发银行", "start_date": "20200101", "end_date": None, "ann_date": "20191231", "change_reason": "其他"},
        {"ts_code": "600001.SH", "name": "低流动", "start_date": "20200101", "end_date": None, "ann_date": "20191231", "change_reason": "其他"},
    ])
    cfg = MLDatasetConfig(min_listed_days=1, min_amount_t=50_000.0, min_avg_amount_20d=30_000.0)
    mask = build_universe_mask(daily, daily_basic, stock_basic, suspend_d, namechange, trade_dates, cfg)
    selected = daily.loc[mask, ["ts_code", "trade_date"]].values.tolist()
    assert ["600000.SH", "20240101"] in selected
    assert ["600000.SH", "20240103"] not in selected
    assert all(code != "300001.SZ" for code, _ in selected)
    assert all(code != "600001.SH" for code, _ in selected)
```

- [ ] **Step 2: Verify RED**

Run: `/home/hongao/miniconda3/envs/astock/bin/python -m pytest tests/ml/test_universe.py -q`

Expected: FAIL with missing functions.

- [ ] **Step 3: Implement universe filters**

Key implementation details:

```python
MAINBOARD_SH_PREFIXES = ("600", "601", "603", "605")
MAINBOARD_SZ_PREFIXES = ("000", "001", "002")


def is_mainboard_code(ts_code: str) -> bool:
    code, _, suffix = ts_code.partition(".")
    return (suffix == "SH" and code.startswith(MAINBOARD_SH_PREFIXES)) or (suffix == "SZ" and code.startswith(MAINBOARD_SZ_PREFIXES))
```

For ST filtering, join the effective historical name for each `(ts_code, trade_date)`; mark names containing `ST` or `*ST` as ineligible.

For liquidity, compute per-stock rolling 20-row average on `amount`, using only rows up to T. Require `amount(T) >= cfg.min_amount_t` and `amount_20d_avg >= cfg.min_avg_amount_20d`.

For T+1 open tradability, identify next trade date from `trade_dates`; require T+1 row exists, not suspended, and approximate limit-up exclusion: `open(T+1) / pre_close(T+1) - 1 < 0.095` for mainboard. If T+1 is missing, mark T ineligible because it cannot be bought next open.

- [ ] **Step 4: Verify GREEN**

Run: `/home/hongao/miniconda3/envs/astock/bin/python -m pytest tests/ml/test_universe.py -q`

Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add src/astock/ml/universe.py tests/ml/test_universe.py
git commit -m "feat: add ml universe filters"
```

---

### Task 4: Labels, Sample Weights, and Time Splits

**Files:**
- Create: `src/astock/ml/labels.py`
- Create: `src/astock/ml/weights.py`
- Create: `src/astock/ml/split.py`
- Create: `tests/ml/test_labels_weights_split.py`

**Interfaces:**
- Produces: `build_open_2d_labels(daily: pd.DataFrame, trade_dates: list[str]) -> pd.DataFrame` with columns `ts_code`, `trade_date`, `target_return_open_2d`, `label_up_3pct_open`, `target_high_return_2d`, `label_high_up_3pct`, `label_down_3pct_open`.
- Produces: `sample_weights(target_return_open_2d: pd.Series) -> pd.Series`.
- Produces: `assign_time_splits(frame: pd.DataFrame, train_ratio: float, valid_ratio: float, test_ratio: float) -> pd.Series`.

- [ ] **Step 1: Write failing tests**

```python
# tests/ml/test_labels_weights_split.py
import pandas as pd
from astock.ml.labels import build_open_2d_labels
from astock.ml.weights import sample_weights
from astock.ml.split import assign_time_splits


def test_open_2d_labels_use_t_plus_1_and_t_plus_2_open():
    dates = ["20240102", "20240103", "20240104"]
    daily = pd.DataFrame([
        {"ts_code": "600000.SH", "trade_date": "20240102", "open": 10.0, "high": 11.0},
        {"ts_code": "600000.SH", "trade_date": "20240103", "open": 10.0, "high": 10.5},
        {"ts_code": "600000.SH", "trade_date": "20240104", "open": 10.4, "high": 10.6},
    ])
    labels = build_open_2d_labels(daily, dates)
    row = labels.iloc[0]
    assert row["trade_date"] == "20240102"
    assert round(row["target_return_open_2d"], 6) == 0.04
    assert row["label_up_3pct_open"] == 1
    assert round(row["target_high_return_2d"], 6) == 0.06
    assert row["label_high_up_3pct"] == 1
    assert row["label_down_3pct_open"] == 0
    assert "20240103" not in labels["trade_date"].tolist()


def test_sample_weights_follow_spec_bins():
    returns = pd.Series([0.06, 0.03, 0.0, -0.031])
    assert sample_weights(returns).tolist() == [2.0, 1.0, 0.5, 2.0]


def test_time_splits_are_by_trade_date_not_random_rows():
    frame = pd.DataFrame({"trade_date": ["d1", "d1", "d2", "d3", "d4", "d5", "d6", "d7", "d8", "d9"]})
    split = assign_time_splits(frame, 0.7, 0.15, 0.15)
    assert set(split[frame["trade_date"].isin(["d1", "d2", "d3", "d4", "d5", "d6"])] ) == {"train"}
    assert "valid" in set(split)
    assert "test" in set(split)
```

- [ ] **Step 2: Verify RED**

Run: `/home/hongao/miniconda3/envs/astock/bin/python -m pytest tests/ml/test_labels_weights_split.py -q`

Expected: FAIL with missing modules.

- [ ] **Step 3: Implement labels/weights/split**

Implementation must build labels by mapping each T to T+1 and T+2 using `trade_dates`, then joining `daily` open/high by `(ts_code, future_date)`. Drop rows without both future dates.

Sample weight bins:

```python
weights = pd.Series(0.5, index=returns.index, dtype=float)
weights[returns >= 0.05] = 2.0
weights[(returns >= 0.03) & (returns < 0.05)] = 1.0
weights[returns <= -0.03] = 2.0
```

Split algorithm: sort unique dates, compute integer cutoffs with at least one date in valid/test when there are 3+ unique dates, and map every row by its date.

- [ ] **Step 4: Verify GREEN**

Run: `/home/hongao/miniconda3/envs/astock/bin/python -m pytest tests/ml/test_labels_weights_split.py -q`

Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add src/astock/ml/labels.py src/astock/ml/weights.py src/astock/ml/split.py tests/ml/test_labels_weights_split.py
git commit -m "feat: add ml labels weights and splits"
```

---

### Task 5: Leakage-Safe Feature Engineering

**Files:**
- Create: `src/astock/ml/features.py`
- Create: `tests/ml/test_features.py`

**Interfaces:**
- Consumes: `daily`, `adj_factor`, `daily_basic`, optional `tech_indicator`.
- Produces: `FEATURE_COLUMNS_V1: tuple[str, ...]`.
- Produces: `build_features(daily: pd.DataFrame, adj_factor: pd.DataFrame, daily_basic: pd.DataFrame, tech_indicator: pd.DataFrame) -> pd.DataFrame` with one row per `(ts_code, trade_date)` and feature columns.

- [ ] **Step 1: Write failing tests**

```python
# tests/ml/test_features.py
import pandas as pd
from astock.ml.features import build_features, FEATURE_COLUMNS_V1


def test_features_use_only_current_and_past_rows():
    daily = pd.DataFrame([
        {"ts_code": "600000.SH", "trade_date": "20240101", "open": 10.0, "high": 10.5, "low": 9.5, "close": 10.0, "vol": 100.0, "amount": 1000.0},
        {"ts_code": "600000.SH", "trade_date": "20240102", "open": 10.0, "high": 11.0, "low": 9.8, "close": 10.5, "vol": 200.0, "amount": 2200.0},
        {"ts_code": "600000.SH", "trade_date": "20240103", "open": 10.5, "high": 11.5, "low": 10.0, "close": 11.0, "vol": 400.0, "amount": 4400.0},
    ])
    adj = daily[["ts_code", "trade_date"]].assign(adj_factor=1.0)
    basic = daily[["ts_code", "trade_date"]].assign(pb=1.0, pe_ttm=10.0, total_mv=100.0, circ_mv=80.0, turnover_rate=1.0, dv_ttm=0.5)
    tech = daily[["ts_code", "trade_date"]].assign(rsi6=50.0, rsi14=50.0, rsi24=50.0, dif=0.1, dea=0.1, macd_hist=0.0, atr14=1.0, boll_upper=12.0, boll_mid=10.0, boll_lower=8.0)
    features = build_features(daily, adj, basic, tech)
    row = features[features["trade_date"].eq("20240103")].iloc[0]
    assert round(row["ret_1d"], 6) == round(11.0 / 10.5 - 1, 6)
    assert row["vol_ratio_2d"] == 400.0 / 300.0
    assert set(FEATURE_COLUMNS_V1).issubset(features.columns)


def test_cross_sectional_rank_features_are_per_trade_date():
    daily = pd.DataFrame([
        {"ts_code": "600000.SH", "trade_date": "20240101", "open": 10.0, "high": 10.0, "low": 10.0, "close": 10.0, "vol": 100.0, "amount": 1000.0},
        {"ts_code": "600001.SH", "trade_date": "20240101", "open": 10.0, "high": 10.0, "low": 10.0, "close": 12.0, "vol": 100.0, "amount": 1000.0},
        {"ts_code": "600000.SH", "trade_date": "20240102", "open": 10.0, "high": 10.0, "low": 10.0, "close": 11.0, "vol": 100.0, "amount": 1000.0},
        {"ts_code": "600001.SH", "trade_date": "20240102", "open": 12.0, "high": 12.0, "low": 12.0, "close": 12.0, "vol": 100.0, "amount": 1000.0},
    ])
    adj = daily[["ts_code", "trade_date"]].assign(adj_factor=1.0)
    basic = daily[["ts_code", "trade_date"]].assign(pb=1.0, pe_ttm=10.0, total_mv=[100, 200, 100, 200], circ_mv=80.0, turnover_rate=1.0, dv_ttm=0.5)
    tech = pd.DataFrame(columns=["ts_code", "trade_date"])
    features = build_features(daily, adj, basic, tech)
    day2 = features[features["trade_date"].eq("20240102")].sort_values("ts_code")
    assert day2["ret_1d_rank"].tolist()[0] > day2["ret_1d_rank"].tolist()[1]
```

- [ ] **Step 2: Verify RED**

Run: `/home/hongao/miniconda3/envs/astock/bin/python -m pytest tests/ml/test_features.py -q`

Expected: FAIL with missing module.

- [ ] **Step 3: Implement features**

Feature set v1 must include these columns:

```python
FEATURE_COLUMNS_V1 = (
    "ret_1d", "ret_2d", "ret_3d", "ret_5d", "ret_10d", "ret_20d", "ret_60d", "ret_120d",
    "open_to_close_1d", "gap_1d", "close_position_1d", "amplitude_1d",
    "vol_ratio_2d", "vol_ratio_5d", "vol_ratio_20d",
    "amount_ratio_2d", "amount_ratio_5d", "amount_ratio_20d",
    "turnover_rate", "turnover_rate_ratio_20d",
    "volatility_5d", "volatility_10d", "volatility_20d", "max_drawdown_20d",
    "ma5_distance", "ma10_distance", "ma20_distance", "ma60_distance",
    "ma5_ma20_distance", "ma20_ma60_distance",
    "pb", "pe_ttm", "total_mv", "circ_mv", "dv_ttm",
    "rsi6", "rsi14", "rsi24", "dif", "dea", "macd_hist", "atr14", "boll_position", "boll_width",
    "ret_5d_rank", "ret_20d_rank", "amount_ratio_20d_rank", "turnover_rate_rank", "volatility_20d_rank", "total_mv_rank", "close_position_1d_rank",
)
```

Use existing `astock.strategy.factors.adjusted_prices()` for adjusted OHLC. All rolling calculations must sort by `ts_code, trade_date` and use pandas `groupby("ts_code")` rolling/shift so T row never sees future rows.

- [ ] **Step 4: Verify GREEN**

Run: `/home/hongao/miniconda3/envs/astock/bin/python -m pytest tests/ml/test_features.py -q`

Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add src/astock/ml/features.py tests/ml/test_features.py
git commit -m "feat: add ml feature engineering"
```

---

### Task 6: Dataset Builder and `astock ml build-dataset`

**Files:**
- Create: `src/astock/ml/dataset.py`
- Modify: `src/astock/cli/ml_cmd.py`
- Create: `tests/ml/test_dataset.py`
- Modify: `tests/cli/test_ml_cmd.py`

**Interfaces:**
- Consumes: Tasks 1-5.
- Produces: `build_dataset(store: DataStore, start: str, end: str, cfg: MLDatasetConfig, output_dir: Path) -> Path`.
- Produces dataset parquet with columns: `ts_code`, `trade_date`, feature columns, target columns, `sample_weight`, `split`.

- [ ] **Step 1: Write failing dataset test**

```python
# tests/ml/test_dataset.py
import pandas as pd
from astock.data.store.db import DataStore
from astock.ml.config import MLDatasetConfig
from astock.ml.dataset import build_dataset


def test_build_dataset_writes_expected_columns_and_latest_pointer(tmp_path):
    store = DataStore(db_path=str(tmp_path / "data/test.duckdb"), data_dir=str(tmp_path / "data"))
    dates = [f"202401{i:02d}" for i in range(1, 9)]
    store.save("trade_cal", pd.DataFrame({"exchange": ["SSE"] * len(dates), "cal_date": dates, "is_open": [1] * len(dates)}), mode="append")
    store.save("stock_basic", pd.DataFrame({"ts_code": ["600000.SH"], "list_status": ["L"], "list_date": ["20200101"], "name": ["浦发银行"]}), mode="append")
    daily = pd.DataFrame([{"ts_code": "600000.SH", "trade_date": d, "open": 10.0 + i, "high": 10.5 + i, "low": 9.8 + i, "close": 10.2 + i, "pre_close": 9.9 + i, "vol": 100.0 + i, "amount": 100000.0} for i, d in enumerate(dates)])
    store.save("daily", daily, mode="append")
    store.save("adj_factor", daily[["ts_code", "trade_date"]].assign(adj_factor=1.0), mode="append")
    store.save("daily_basic", daily[["ts_code", "trade_date"]].assign(pb=1.0, pe_ttm=10.0, total_mv=100.0, circ_mv=80.0, turnover_rate=1.0, dv_ttm=0.5), mode="append")
    store.save("suspend_d", pd.DataFrame({"ts_code": ["600001.SH"], "trade_date": [dates[0]], "suspend_type": ["S"]}), mode="append")
    store.save("tech_indicator", daily[["ts_code", "trade_date"]].assign(rsi6=50.0, rsi14=50.0, rsi24=50.0, dif=0.1, dea=0.1, macd_hist=0.0, atr14=1.0, boll_upper=12.0, boll_mid=10.0, boll_lower=8.0), mode="append")
    store.save("namechange_clean", pd.DataFrame([{"ts_code": "600000.SH", "name": "浦发银行", "start_date": "20200101", "end_date": None, "ann_date": "20191231", "change_reason": "其他"}]), mode="append")

    out = build_dataset(store, dates[0], dates[-1], MLDatasetConfig(min_listed_days=1), tmp_path / "data/ml/datasets")
    dataset = pd.read_parquet(out)
    assert {"ts_code", "trade_date", "target_return_open_2d", "label_up_3pct_open", "sample_weight", "split"}.issubset(dataset.columns)
    assert (tmp_path / "data/ml/datasets/latest.json").exists()
    assert dataset["trade_date"].max() <= dates[-3]
```

- [ ] **Step 2: Verify RED**

Run: `/home/hongao/miniconda3/envs/astock/bin/python -m pytest tests/ml/test_dataset.py -q`

Expected: FAIL with missing `build_dataset`.

- [ ] **Step 3: Implement dataset builder**

Pipeline inside `build_dataset`:

1. Compute `history_start` as calendar start minus enough buffer for 120 trading rows; for this task use all loaded rows when test data is small.
2. Load raw data with `load_ml_raw_data()`.
3. Get open trade dates from `trade_cal`.
4. Build features for all rows.
5. Build labels.
6. Merge features + labels on `ts_code, trade_date`.
7. Apply universe mask using raw daily rows, then inner-join to merged sample rows.
8. Fill feature inf values with NaN; do not impute labels.
9. Add sample weights.
10. Add split.
11. Persist to `xgb_mainboard_3pct_open_<start>_<end>.parquet` and update `latest.json`.

- [ ] **Step 4: Replace CLI skeleton for build-dataset**

`astock ml build-dataset` options:

```python
start: str | None = typer.Option(None, "--start")
end: str | None = typer.Option(None, "--end")
years: int = typer.Option(5, "--years")
universe: str = typer.Option("mainboard", "--universe")
label: str = typer.Option("open-2d-3pct", "--label")
config: Path = typer.Option(Path("config.yaml"), "--config", "-c")
```

If `start/end` omitted, derive `end` from `store.get_latest_date("daily")`; derive `start` by subtracting approximately `years * 370` calendar days.

- [ ] **Step 5: Add CLI test**

Patch `astock.cli.ml_cmd.build_dataset` or use a temp store as in dataset test. Minimum test:

```python
def test_ml_build_dataset_command_calls_builder(monkeypatch, tmp_path):
    from astock.cli import ml_cmd
    called = {}
    def fake_build_dataset(store, start, end, cfg, output_dir):
        called["args"] = (start, end, cfg.universe, output_dir)
        path = tmp_path / "dataset.parquet"
        path.write_text("x")
        return path
    monkeypatch.setattr(ml_cmd, "build_ml_dataset", fake_build_dataset)
    result = runner.invoke(app, ["ml", "build-dataset", "--start", "20240101", "--end", "20240131"])
    assert result.exit_code == 0
    assert "dataset.parquet" in result.output
```

- [ ] **Step 6: Verify GREEN**

Run: `/home/hongao/miniconda3/envs/astock/bin/python -m pytest tests/ml/test_dataset.py tests/cli/test_ml_cmd.py -q`

Expected: PASS.

- [ ] **Step 7: Commit**

```bash
git add src/astock/ml/dataset.py src/astock/cli/ml_cmd.py tests/ml/test_dataset.py tests/cli/test_ml_cmd.py
git commit -m "feat: add ml dataset builder"
```

---

### Task 7: XGBoost Training and Model Artifacts

**Files:**
- Create: `src/astock/ml/train.py`
- Create: `tests/ml/test_train.py`
- Modify: `src/astock/cli/ml_cmd.py`
- Modify: `tests/cli/test_ml_cmd.py`

**Interfaces:**
- Produces: `train_xgb(dataset_path: Path, output_root: Path, cfg: MLModelConfig) -> Path` returning model directory.
- Model directory contains `model.json`, `feature_columns.json`, `config.yaml`, `metrics.json`, `feature_importance.csv`.

- [ ] **Step 1: Write failing train test**

```python
# tests/ml/test_train.py
import json
import pandas as pd
from astock.ml.config import MLModelConfig
from astock.ml.train import train_xgb


def test_train_xgb_writes_model_artifacts(tmp_path):
    rows = []
    for i in range(40):
        split = "train" if i < 24 else "valid" if i < 32 else "test"
        rows.append({"ts_code": f"600{i%3:03d}.SH", "trade_date": f"202401{i+1:02d}", "ret_1d": float(i % 5), "amount_ratio_20d": float(i % 7), "target_return_open_2d": 0.04 if i % 4 == 0 else 0.0, "label_up_3pct_open": 1 if i % 4 == 0 else 0, "sample_weight": 1.0, "split": split})
    dataset_path = tmp_path / "dataset.parquet"
    pd.DataFrame(rows).to_parquet(dataset_path, index=False)
    model_dir = train_xgb(dataset_path, tmp_path / "models/xgb", MLModelConfig(n_estimators=10, early_stopping_rounds=3, min_child_weight=1))
    assert (model_dir / "model.json").exists()
    assert (model_dir / "feature_columns.json").exists()
    assert (model_dir / "metrics.json").exists()
    assert json.loads((model_dir / "feature_columns.json").read_text()) == ["ret_1d", "amount_ratio_20d"]
```

- [ ] **Step 2: Verify RED**

Run: `/home/hongao/miniconda3/envs/astock/bin/python -m pytest tests/ml/test_train.py -q`

Expected: FAIL with missing module or dependency if xgboost not installed. If dependency missing, install/update environment before continuing.

- [ ] **Step 3: Implement train_xgb**

Use:

```python
from xgboost import XGBClassifier
```

Feature column rule: exclude identifier/target/split/weight columns:

```python
NON_FEATURE_COLUMNS = {
    "ts_code", "trade_date", "target_return_open_2d", "label_up_3pct_open",
    "target_high_return_2d", "label_high_up_3pct", "label_down_3pct_open",
    "sample_weight", "split",
}
```

Fit using train split, early stopping against validation split when validation has both classes; otherwise fit without early stopping and record warning in metrics.

- [ ] **Step 4: Implement CLI `train`**

Options:

```python
dataset: str = typer.Option("latest", "--dataset")
model_type: str = typer.Option("xgb", "--model-type")
config: Path = typer.Option(Path("config.yaml"), "--config", "-c")
```

Resolve `latest` through `data/ml/datasets/latest.json`; write under `models/xgb/`.

- [ ] **Step 5: Verify GREEN**

Run: `/home/hongao/miniconda3/envs/astock/bin/python -m pytest tests/ml/test_train.py tests/cli/test_ml_cmd.py -q`

Expected: PASS.

- [ ] **Step 6: Commit**

```bash
git add src/astock/ml/train.py src/astock/cli/ml_cmd.py tests/ml/test_train.py tests/cli/test_ml_cmd.py
git commit -m "feat: add xgb training"
```

---

### Task 8: Evaluation Metrics and Reports

**Files:**
- Create: `src/astock/ml/evaluate.py`
- Create: `src/astock/ml/report.py`
- Create: `tests/ml/test_evaluate.py`
- Modify: `src/astock/cli/ml_cmd.py`

**Interfaces:**
- Produces: `evaluate_predictions(frame: pd.DataFrame, prob_col: str = "prob_up_3pct", top_k: int = 10) -> dict`.
- Produces: `evaluate_model(model_dir: Path, dataset_path: Path, top_k: int = 10) -> dict`.
- Produces: `write_evaluation_report(metrics: dict, output_path: Path) -> None`.

- [ ] **Step 1: Write failing metrics test**

```python
# tests/ml/test_evaluate.py
import pandas as pd
from astock.ml.evaluate import evaluate_predictions


def test_precision_at_10_and_lift_are_daily_topk():
    frame = pd.DataFrame([
        {"trade_date": "d1", "ts_code": "a", "prob_up_3pct": 0.9, "label_up_3pct_open": 1, "target_return_open_2d": 0.04},
        {"trade_date": "d1", "ts_code": "b", "prob_up_3pct": 0.8, "label_up_3pct_open": 0, "target_return_open_2d": 0.00},
        {"trade_date": "d2", "ts_code": "c", "prob_up_3pct": 0.9, "label_up_3pct_open": 0, "target_return_open_2d": -0.01},
        {"trade_date": "d2", "ts_code": "d", "prob_up_3pct": 0.8, "label_up_3pct_open": 1, "target_return_open_2d": 0.05},
    ])
    metrics = evaluate_predictions(frame, top_k=1)
    assert metrics["precision_at_1"] == 0.5
    assert metrics["hit_day_at_1"] == 0.5
    assert metrics["baseline_label_rate"] == 0.5
    assert metrics["lift_at_1"] == 1.0
```

- [ ] **Step 2: Verify RED**

Run: `/home/hongao/miniconda3/envs/astock/bin/python -m pytest tests/ml/test_evaluate.py -q`

Expected: FAIL with missing module.

- [ ] **Step 3: Implement evaluation**

Metrics required:

- `baseline_label_rate`
- `precision_at_<k>`
- `lift_at_<k>`
- `hit_day_at_<k>`
- `mean_top<k>_target_return`
- `median_top<k>_target_return`
- `pr_auc` when both classes exist
- `roc_auc` when both classes exist
- `log_loss` when both classes exist
- probability bucket table under key `probability_buckets`
- yearly/monthly precision dictionaries
- market state precision groups using `market_up_ratio` if present

- [ ] **Step 4: Implement CLI `evaluate`**

Options:

```python
model: str = typer.Option("latest", "--model")
dataset: str = typer.Option("latest", "--dataset")
top_k: int = typer.Option(10, "--top-k")
output: Path | None = typer.Option(None, "--output")
```

- [ ] **Step 5: Verify GREEN**

Run: `/home/hongao/miniconda3/envs/astock/bin/python -m pytest tests/ml/test_evaluate.py tests/cli/test_ml_cmd.py -q`

Expected: PASS.

- [ ] **Step 6: Commit**

```bash
git add src/astock/ml/evaluate.py src/astock/ml/report.py src/astock/cli/ml_cmd.py tests/ml/test_evaluate.py tests/cli/test_ml_cmd.py
git commit -m "feat: add ml evaluation metrics"
```

---

### Task 9: Daily Prediction and SHAP Explanations

**Files:**
- Create: `src/astock/ml/predict.py`
- Create: `src/astock/ml/explain.py`
- Create: `tests/ml/test_predict.py`
- Modify: `src/astock/cli/ml_cmd.py`

**Interfaces:**
- Produces: `predict_topk(model_dir: Path, feature_frame: pd.DataFrame, top_k: int = 10) -> pd.DataFrame` with `ts_code`, `trade_date`, `prob_up_3pct`, rank, feature values.
- Produces: `predict_from_dataset(model_dir: Path, dataset_path: Path, trade_date: str, top_k: int = 10) -> pd.DataFrame`.
- Produces: `explain_topk(model_dir: Path, topk: pd.DataFrame) -> list[dict]`.

- [ ] **Step 1: Write failing prediction test**

```python
# tests/ml/test_predict.py
import json
import pandas as pd
from xgboost import XGBClassifier
from astock.ml.predict import predict_topk


def test_predict_topk_sorts_probability_descending(tmp_path):
    model = XGBClassifier(n_estimators=5, max_depth=2, eval_metric="aucpr", random_state=1)
    train = pd.DataFrame({"f1": [0, 1, 2, 3], "f2": [0, 0, 1, 1]})
    y = [0, 0, 1, 1]
    model.fit(train, y)
    model_dir = tmp_path / "models/xgb/run"
    model_dir.mkdir(parents=True)
    model.save_model(model_dir / "model.json")
    (model_dir / "feature_columns.json").write_text(json.dumps(["f1", "f2"]), encoding="utf-8")
    features = pd.DataFrame({"ts_code": ["600000.SH", "600001.SH"], "trade_date": ["20240131", "20240131"], "f1": [0, 3], "f2": [0, 1]})
    top = predict_topk(model_dir, features, top_k=1)
    assert len(top) == 1
    assert top.iloc[0]["rank"] == 1
    assert top.iloc[0]["prob_up_3pct"] >= 0.0
```

- [ ] **Step 2: Verify RED**

Run: `/home/hongao/miniconda3/envs/astock/bin/python -m pytest tests/ml/test_predict.py -q`

Expected: FAIL with missing module.

- [ ] **Step 3: Implement prediction**

Load XGB model from `model.json`, load feature columns from `feature_columns.json`, call `predict_proba`, sort descending by `prob_up_3pct`, tie-break by `ts_code`, assign `rank` from 1.

- [ ] **Step 4: Implement SHAP explanations**

`explain_topk()` should:

- Return empty list if `shap` import fails and include warning in CLI output.
- For each TopK row, return top 5 positive and top 5 negative feature contributions.
- Never run SHAP on all market rows by default; only TopK.

- [ ] **Step 5: Implement CLI `predict`**

Options:

```python
date: str = typer.Option("latest", "--date")
model: str = typer.Option("latest", "--model")
top_k: int = typer.Option(10, "--top-k")
explain: bool = typer.Option(False, "--explain")
dataset: str = typer.Option("latest", "--dataset")
```

First version may predict from latest built dataset rather than rebuilding features live. If `date=latest`, use max `trade_date` in dataset where labels may be absent or present; for daily production, later tasks can add live feature-only build.

- [ ] **Step 6: Verify GREEN**

Run: `/home/hongao/miniconda3/envs/astock/bin/python -m pytest tests/ml/test_predict.py tests/cli/test_ml_cmd.py -q`

Expected: PASS.

- [ ] **Step 7: Commit**

```bash
git add src/astock/ml/predict.py src/astock/ml/explain.py src/astock/cli/ml_cmd.py tests/ml/test_predict.py tests/cli/test_ml_cmd.py
git commit -m "feat: add ml prediction and explanations"
```

---

### Task 10: End-to-End Smoke, README, and Guardrails

**Files:**
- Modify: `README.md`
- Create: `tests/ml/test_end_to_end.py`
- Modify: `docs/superpowers/specs/2026-09-07-xgb-ml-stock-prediction-design.md` only if implementation intentionally narrows scope.

**Interfaces:**
- Consumes all previous tasks.
- Produces an end-to-end test proving dataset -> train -> evaluate -> predict on synthetic local data.

- [ ] **Step 1: Write end-to-end smoke test**

```python
# tests/ml/test_end_to_end.py
import pandas as pd
from astock.data.store.db import DataStore
from astock.ml.config import MLDatasetConfig, MLModelConfig
from astock.ml.dataset import build_dataset
from astock.ml.train import train_xgb
from astock.ml.evaluate import evaluate_model
from astock.ml.predict import predict_from_dataset


def test_ml_pipeline_end_to_end_on_synthetic_local_data(tmp_path):
    store = DataStore(db_path=str(tmp_path / "data/test.duckdb"), data_dir=str(tmp_path / "data"))
    dates = [f"202401{i:02d}" for i in range(1, 31)]
    codes = ["600000.SH", "600001.SH", "000001.SZ"]
    store.save("trade_cal", pd.DataFrame({"exchange": ["SSE"] * len(dates), "cal_date": dates, "is_open": [1] * len(dates)}), mode="append")
    store.save("stock_basic", pd.DataFrame({"ts_code": codes, "list_status": ["L"] * 3, "list_date": ["20200101"] * 3, "name": codes}), mode="append")
    rows = []
    for i, d in enumerate(dates):
        for j, code in enumerate(codes):
            price = 10 + i * 0.1 + j
            rows.append({"ts_code": code, "trade_date": d, "open": price, "high": price * 1.04, "low": price * 0.99, "close": price * (1.01 if j == 0 else 1.0), "pre_close": price, "vol": 1000 + i, "amount": 100000.0 + i * 100})
    daily = pd.DataFrame(rows)
    store.save("daily", daily, mode="append")
    store.save("adj_factor", daily[["ts_code", "trade_date"]].assign(adj_factor=1.0), mode="append")
    store.save("daily_basic", daily[["ts_code", "trade_date"]].assign(pb=1.0, pe_ttm=10.0, total_mv=100.0, circ_mv=80.0, turnover_rate=1.0, dv_ttm=0.5), mode="append")
    store.save("suspend_d", pd.DataFrame({"ts_code": ["600999.SH"], "trade_date": [dates[0]], "suspend_type": ["S"]}), mode="append")
    store.save("tech_indicator", daily[["ts_code", "trade_date"]].assign(rsi6=50.0, rsi14=50.0, rsi24=50.0, dif=0.1, dea=0.1, macd_hist=0.0, atr14=1.0, boll_upper=12.0, boll_mid=10.0, boll_lower=8.0), mode="append")
    store.save("namechange_clean", pd.DataFrame([{"ts_code": c, "name": c, "start_date": "20200101", "end_date": None, "ann_date": "20191231", "change_reason": "其他"} for c in codes]), mode="append")

    dataset = build_dataset(store, dates[0], dates[-1], MLDatasetConfig(min_listed_days=1), tmp_path / "data/ml/datasets")
    model_dir = train_xgb(dataset, tmp_path / "models/xgb", MLModelConfig(n_estimators=10, early_stopping_rounds=3, min_child_weight=1))
    metrics = evaluate_model(model_dir, dataset, top_k=2)
    top = predict_from_dataset(model_dir, dataset, trade_date="latest", top_k=2)
    assert "precision_at_2" in metrics
    assert len(top) <= 2
    assert "prob_up_3pct" in top.columns
```

- [ ] **Step 2: Verify RED if any previous task skipped integration behavior**

Run: `/home/hongao/miniconda3/envs/astock/bin/python -m pytest tests/ml/test_end_to_end.py -q`

Expected before all previous tasks: FAIL. Expected after previous tasks: PASS.

- [ ] **Step 3: Update README ML section**

Add this workflow:

```markdown
## 机器学习预测（XGB 第一版）

```bash
astock data sync
python tools/verify_data.py
astock ml build-dataset --years 5 --universe mainboard --label open-2d-3pct
astock ml train --dataset latest --model-type xgb
astock ml evaluate --model latest --dataset latest --top-k 10
astock ml predict --date latest --model latest --top-k 10 --explain
```

第一版 ML 只验证预测能力，不接入回测、不自动交易。训练前必须确认 `namechange_clean 训练表严格校验通过`，否则历史 ST/name 过滤可能不可靠。
```

- [ ] **Step 4: Run final verification**

```bash
/home/hongao/miniconda3/envs/astock/bin/python -m pytest -q
/home/hongao/miniconda3/envs/astock/bin/python tools/verify_data.py
git diff --check
```

Expected: pytest PASS; `verify_data.py` reports `ERROR: 0`; diff check has no output.

- [ ] **Step 5: Commit**

```bash
git add README.md tests/ml/test_end_to_end.py
git commit -m "docs: add ml workflow and smoke coverage"
```

---

## Self-Review

### Spec Coverage

- 样本粒度 `(ts_code, trade_date)`：Tasks 4, 6.
- T/T+1/T+2 标签：Task 4.
- 主板股票池和过滤：Task 3.
- 本地数据读取、不访问 Tushare：Task 2 and all ML tasks use `DataStore`.
- 特征工程 v1：Task 5.
- 样本权重：Task 4.
- 时间切分：Task 4.
- XGBoost baseline：Task 7.
- Precision@10 和辅助评估：Task 8.
- SHAP Top10 解释：Task 9.
- CLI 流程：Tasks 1, 6, 7, 8, 9.
- 文件产物：Tasks 1, 6, 7, 8, 9.
- namechange_clean 训练边界：Tasks 2, 3, 6, 10.

### Intentional Scope Boundaries

- First prediction implementation reads from built dataset for `predict`; live feature-only daily prediction can be a follow-up task after baseline evaluation is working.
- First SHAP implementation is optional at runtime and only applies to TopK rows.
- No backtest/strategy integration appears in this plan.

### Placeholder Scan

No `TBD`, `TODO`, “fill in details”, or unspecified edge-handling placeholders remain. Every task defines files, interfaces, tests, expected failures, implementation direction, verification, and commit command.

### Type Consistency

Function names and signatures are stable across tasks: `build_dataset`, `train_xgb`, `evaluate_model`, `predict_topk`, `predict_from_dataset`, `build_namechange_clean`.
