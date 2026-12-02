"""补采退市股票历史行情，修复长窗口回测的幸存者偏差。

问题：Tushare 的 daily / adj_factor / daily_basic 按 trade_date 整日拉取时，
只返回查询时点仍在市的股票，历史上已经退市的股票不会出现。因此本地行情里
缺少 2006-2025 期间退市的数百只股票，回测股票池实际只剩"今天的幸存者"。

本脚本按 ts_code 逐只补采（单票接口能返回退市股的完整历史），并把退市股写入
stock_basic（list_status='D'，含 delist_date），使 active_universe 能在其上市
期间正常把这类股票纳入候选池。

已经存在且覆盖到退市日的股票会被跳过，可反复运行。今后新退市的股票在退市前
已被日常同步采集过历史，无需重新补采；本脚本主要用于补齐"日常同步开始之前
就已退市"的存量缺口。

用法：
    python tools/backfill_delisted.py                # 只补缺失的（推荐）
    python tools/backfill_delisted.py --force        # 全部重拉
    python tools/backfill_delisted.py --limit 20     # 试跑前 20 只
    python tools/backfill_delisted.py --skip-suspend # 不补停复牌记录
"""

from __future__ import annotations

import argparse
import json
import time
from pathlib import Path
import sys

import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT / "src") not in sys.path:
    sys.path.insert(0, str(ROOT / "src"))

from astock.core.config import Config  # noqa: E402
from astock.data.source.client import TushareClient  # noqa: E402
from astock.data.store.db import DataStore  # noqa: E402

DEFAULT_START = "19901219"
SLEEP_SECONDS = 0.45
CHUNK_SIZE = 25


def _p(msg: str) -> None:
    print(msg, flush=True)


def _coverage(store: DataStore, table: str) -> dict[str, str]:
    """一次性取回该表每只股票的最新交易日，用于判定缺口。"""
    table_dir = store.data_dir / table
    if not any(table_dir.glob("*.parquet")):
        return {}
    query = (
        f"SELECT ts_code, max(trade_date) FROM "
        f"read_parquet('{table_dir / '*.parquet'}', union_by_name=true) GROUP BY ts_code"
    )
    return {str(code): str(last or "") for code, last in store._conn.execute(query).fetchall()}


def _merge_delisted_into_stock_basic(
    store: DataStore, delisted: pd.DataFrame, client: TushareClient
) -> None:
    """把退市名单并入 stock_basic（保留原有在市记录）。"""
    if store.table_exists("stock_basic"):
        current = store.load("stock_basic")
    else:
        current = client.fetch_stock_basic(list_status="L")
    merged = pd.concat([current, delisted], ignore_index=True)
    merged = merged.drop_duplicates(subset=["ts_code"], keep="last")
    store.save("stock_basic", merged, mode="replace")
    n_listed = int((merged["list_status"] == "L").sum())
    _p(f"  stock_basic 已更新：{len(merged)} 条（L={n_listed}，D={len(merged) - n_listed}）")


def _fetch_one(
    client: TushareClient, ts_code: str, start: str, end: str, needed: list[str]
) -> dict[str, pd.DataFrame]:
    fetchers = {
        "daily": client.fetch_daily,
        "adj_factor": client.fetch_adj_factor,
        "daily_basic": client.fetch_daily_basic,
        "suspend_d": client.fetch_suspend_d,
    }
    out: dict[str, pd.DataFrame] = {}
    for name in needed:
        try:
            df = fetchers[name](ts_code=ts_code, start_date=start, end_date=end)
            out[name] = df if df is not None else pd.DataFrame()
        except Exception as exc:
            _p(f"    ! {ts_code} {name} 失败: {str(exc)[:120]}")
            out[name] = pd.DataFrame()
        time.sleep(SLEEP_SECONDS)
    return out


def main() -> int:
    parser = argparse.ArgumentParser(description="补采退市股票历史行情")
    parser.add_argument("--force", action="store_true", help="忽略已覆盖判断，全部重拉")
    parser.add_argument("--limit", type=int, default=0, help="只处理前 N 只（试跑）")
    parser.add_argument(
        "--tables", default="daily",
        help="要补的表，逗号分隔（默认 daily；adj_factor/daily_basic 通常已覆盖）",
    )
    args = parser.parse_args()
    tables = [t.strip() for t in args.tables.split(",") if t.strip()]

    cfg = Config.from_yaml(str(ROOT / "config.yaml"))
    client = TushareClient(cfg.tushare.token)
    store = DataStore(cfg.storage.db_path, cfg.storage.data_dir)

    _p("[1/3] 拉取退市股票名单 ...")
    delisted = client.fetch_stock_basic(list_status="D")
    if delisted.empty:
        _p("  未取到退市名单，退出")
        return 1
    delisted = delisted.dropna(subset=["delist_date"]).copy()
    delisted["delist_date"] = delisted["delist_date"].astype(str)
    delisted["list_date"] = delisted["list_date"].fillna(DEFAULT_START).astype(str)
    _p(f"  官方退市股票 {len(delisted)} 只，退市日 {delisted['delist_date'].min()} ~ {delisted['delist_date'].max()}")

    _p("[2/3] 并入 stock_basic（L + D）...")
    _merge_delisted_into_stock_basic(store, delisted, client)

    targets = delisted.set_index("ts_code")
    if args.limit:
        targets = targets.head(args.limit)

    _p("[3/3] 计算各表缺口 ...")
    coverage = {t: _coverage(store, t) for t in tables}
    # 退市日当天通常没有成交（daily 无该日行），判定覆盖时留 15 个自然日容差。
    delist_cutoff = (
        pd.to_datetime(targets["delist_date"], format="%Y%m%d") - pd.Timedelta(days=15)
    ).dt.strftime("%Y%m%d")
    targets = targets.assign(delist_cutoff=delist_cutoff)
    # 有些股票在退市日前早已停止交易（长期停牌后才摘牌），按行情判断永远"不够"，
    # 因此再维护一份已处理清单，保证可反复运行且不重复请求。
    state_dir = store.data_dir / "_backfill_delisted"
    state_dir.mkdir(parents=True, exist_ok=True)
    state_path = state_dir / "state.json"
    state: dict[str, list[str]] = {}
    if state_path.exists() and not args.force:
        state = json.loads(state_path.read_text(encoding="utf-8"))

    def _done(table: str, code: str, row) -> bool:
        if args.force:
            return False
        return coverage[table].get(code, "") >= row["delist_cutoff"] or code in state.get(table, [])

    for t in tables:
        covered = sum(1 for c in targets.index if _done(t, c, targets.loc[c]))
        _p(f"  {t}: 已覆盖 {covered}/{len(targets)} 只")

    _p(f"逐只补采（{len(targets)} 只，可中断续跑）...")
    buffers: dict[str, list[pd.DataFrame]] = {t: [] for t in tables}
    stats = {t: 0 for t in tables}
    skipped = fetched = 0

    def flush() -> None:
        for table, frames in buffers.items():
            if not frames:
                continue
            merged = pd.concat(frames, ignore_index=True)
            store.save(table, merged, mode="append")
            stats[table] += len(merged)
            frames.clear()

    for idx, (ts_code, row) in enumerate(targets.iterrows(), start=1):
        end = row["delist_date"]
        start = row["list_date"] if row["list_date"] >= DEFAULT_START else DEFAULT_START
        needed = [t for t in tables if not _done(t, ts_code, row)]
        if not needed:
            skipped += 1
            continue
        frames = _fetch_one(client, ts_code, start, end, needed)
        for table, df in frames.items():
            if df is not None and not df.empty:
                buffers[table].append(df)
                coverage[table][ts_code] = str(df["trade_date"].max())
            state.setdefault(table, []).append(ts_code)
        fetched += 1
        if fetched % CHUNK_SIZE == 0:
            flush()
            _p(f"  进度 {idx}/{len(targets)}  已补 {fetched} 只（跳过 {skipped}）  "
               + "  ".join(f"{t}={stats[t]:,}" for t in tables))
        elif idx % 10 == 0:
            _p(f"  ... {idx}/{len(targets)}")
    flush()

    _p("  去重 ...")
    for table, keys in (
        ("daily", ["ts_code", "trade_date"]),
        ("adj_factor", ["ts_code", "trade_date"]),
        ("daily_basic", ["ts_code", "trade_date"]),
        ("suspend_d", ["ts_code", "trade_date", "suspend_type"]),
    ):
        if stats.get(table):
            removed = store.deduplicate(table, keys)
            _p(f"  {table}: 新增 {stats[table]:,} 行，去重删除 {removed:,} 行")

    state_path.write_text(
        json.dumps({k: sorted(set(v)) for k, v in state.items()}, ensure_ascii=False, indent=1),
        encoding="utf-8",
    )
    _p(f"完成：补采 {fetched} 只，跳过（已覆盖）{skipped} 只")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
