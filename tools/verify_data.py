"""数据完整性校验脚本。检查本地数据库是否存在缺失、重复、异常等问题。"""
import hashlib
import json
import sys
from datetime import datetime, timedelta
from pathlib import Path

import duckdb

from astock.core.exceptions import StoreError
from astock.data.namechange import inspect_namechange, is_a_share, validate_namechange


DATA_DIR = Path("data")
MIN_CHECK_DATE = "20000101"
RECENT_DAYS = 60


class Reporter:
    def __init__(self) -> None:
        self.errors = 0
        self.warnings = 0

    def error(self, message: str) -> None:
        self.errors += 1
        print(f"  ERROR: {message}")

    def warn(self, message: str) -> None:
        self.warnings += 1
        print(f"  WARN: {message}")

    def info(self, message: str) -> None:
        print(f"  INFO: {message}")


TABLES = {
    "stock_basic": ("ts_code", None),
    "trade_cal": ("cal_date, exchange", "cal_date"),
    "daily": ("ts_code, trade_date", "trade_date"),
    "adj_factor": ("ts_code, trade_date", "trade_date"),
    "daily_basic": ("ts_code, trade_date", "trade_date"),
    "suspend_d": ("ts_code, trade_date, suspend_type", "trade_date"),
    "tech_indicator": ("ts_code, trade_date", "trade_date"),
    "namechange": ("ts_code, name, start_date, end_date, ann_date, change_reason", None),
}

NAMECHANGE_COLUMNS = ("ts_code", "name", "start_date", "end_date", "ann_date", "change_reason")
NAMECHANGE_TABLE = DATA_DIR / "namechange" / "namechange.parquet"
NAMECHANGE_CLEAN_TABLE = DATA_DIR / "namechange_clean" / "namechange.parquet"
NAMECHANGE_STAGING = DATA_DIR / "_namechange_staging"
NAMECHANGE_MANIFEST = NAMECHANGE_STAGING / "manifest.json"


def pq(table: str) -> str:
    return f"read_parquet('{DATA_DIR / table}/*.parquet', union_by_name=true)"


def _query_scalar(conn, query: str):
    row = conn.execute(query).fetchone()
    return row[0] if row else None


def _print_samples(conn, query: str, limit: int = 10) -> None:
    rows = conn.execute(query).fetchmany(limit)
    for row in rows:
        print(f"    {row}")


def _date_range_start(latest_str: str | None) -> tuple[str, str]:
    if not latest_str:
        return MIN_CHECK_DATE, "全部"
    latest_dt = datetime.strptime(latest_str, "%Y%m%d")
    recent_start = (latest_dt - timedelta(days=RECENT_DAYS)).strftime("%Y%m%d")
    start_date = max(MIN_CHECK_DATE, recent_start)
    return start_date, f"{start_date} ~ {latest_str}"


def _open_day_ranges(days: list[str]) -> list[tuple[str, str]]:
    if not days:
        return []
    ranges: list[tuple[str, str]] = []
    start = prev = days[0]
    for day in days[1:]:
        prev_dt = datetime.strptime(prev, "%Y%m%d")
        day_dt = datetime.strptime(day, "%Y%m%d")
        if (day_dt - prev_dt).days > 4:
            ranges.append((start, prev))
            start = day
        prev = day
    ranges.append((start, prev))
    return ranges


def _describe_columns(conn, table: str) -> set[str]:
    try:
        return {row[0] for row in conn.execute(f"DESCRIBE SELECT * FROM {pq(table)} LIMIT 1").fetchall()}
    except Exception:
        return set()


def _table_exists(table: str) -> bool:
    table_dir = DATA_DIR / table
    return table_dir.exists() and any(table_dir.glob("*.parquet"))


def _namechange_exists() -> bool:
    return NAMECHANGE_TABLE.exists() or _table_exists("namechange")


def _sample(items: list[str], limit: int = 5) -> str:
    return ", ".join(items[:limit]) if items else "-"


def _sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _local_a_share_codes(conn) -> set[str]:
    codes: set[str] = set()
    for table in ("stock_basic", "daily"):
        try:
            rows = conn.execute(f"SELECT DISTINCT ts_code FROM {pq(table)}").fetchall()
        except Exception:
            continue
        codes.update(str(row[0]) for row in rows if row[0] is not None and is_a_share(str(row[0])))
    return codes


def _report_namechange_manifest(reporter: Reporter) -> dict | None:
    if not NAMECHANGE_MANIFEST.exists():
        print("  namechange manifest: 不存在")
        return None
    try:
        with open(NAMECHANGE_MANIFEST, encoding="utf-8") as f:
            manifest = json.load(f)
    except Exception as e:
        reporter.warn(f"namechange manifest 读取失败: {e}")
        return None

    target_codes = manifest.get("target_codes") or []
    completed = manifest.get("completed") or []
    total_codes = manifest.get("total_codes", len(target_codes))
    status = manifest.get("status", "unknown")
    rows = manifest.get("rows", 0)
    as_of = manifest.get("as_of", "-")
    quality = manifest.get("quality_status")
    conflict_count = manifest.get("conflict_count")
    conflict_report = manifest.get("conflict_report")
    quality_text = ""
    if quality is not None:
        quality_text = f" quality={quality} conflicts={conflict_count} report={conflict_report or '-'}"
    print(
        "  namechange manifest: "
        f"status={status} as_of={as_of} completed={len(completed)}/{total_codes} rows={rows}{quality_text}"
    )
    for warning in manifest.get("warnings") or []:
        reporter.info(f"namechange manifest warning: {warning}")
    if status == "prepared":
        prepared_sha = manifest.get("prepared_sha256")
        prepared_rows = manifest.get("prepared_rows")
        prepared_as_of = manifest.get("prepared_as_of")
        print(
            "    prepared: "
            f"as_of={prepared_as_of} rows={prepared_rows} sha256={prepared_sha or '-'}"
        )
    return manifest


def _manifest_binds_current_namechange_raw(manifest: dict | None) -> bool:
    if not manifest:
        return False
    status = manifest.get("status")
    if status == "completed":
        return True
    expected_sha = manifest.get("prepared_sha256")
    return bool(status == "prepared" and expected_sha and NAMECHANGE_TABLE.exists() and _sha256_file(NAMECHANGE_TABLE) == expected_sha)


def _load_namechange_conflict_report(manifest: dict | None, reporter: Reporter) -> dict | None:
    if not manifest:
        return None
    report_ref = manifest.get("conflict_report")
    if not report_ref:
        return None
    report_path = DATA_DIR / str(report_ref)
    if not report_path.exists():
        if _manifest_binds_current_namechange_raw(manifest):
            reporter.error(f"namechange conflict_report 缺失: {report_ref}")
        else:
            reporter.warn(f"namechange 未完成 manifest 的 conflict_report 暂不可用: {report_ref}")
        return None
    try:
        with open(report_path, encoding="utf-8") as f:
            return json.load(f)
    except Exception as e:
        if _manifest_binds_current_namechange_raw(manifest):
            reporter.error(f"namechange conflict_report 读取失败: {e}")
        else:
            reporter.warn(f"namechange 未完成 manifest 的 conflict_report 读取失败: {e}")
        return None


def _check_namechange_conflict_report(
    manifest: dict | None,
    report: dict | None,
    normalized_rows: int,
    conflicts: list[dict],
    reporter: Reporter,
) -> None:
    conflict_count = len(conflicts)
    conflict_code_count = len({str(item.get("ts_code")) for item in conflicts})
    actual_sha = _sha256_file(NAMECHANGE_TABLE) if NAMECHANGE_TABLE.exists() else None
    manifest_binds_current_raw = _manifest_binds_current_namechange_raw(manifest)

    if manifest_binds_current_raw:
        if manifest.get("conflict_count") is not None and int(manifest["conflict_count"]) != conflict_count:
            reporter.error(f"namechange manifest conflict_count={manifest['conflict_count']} 与实际 {conflict_count} 不一致")
        if manifest.get("conflict_code_count") is not None and int(manifest["conflict_code_count"]) != conflict_code_count:
            reporter.error(
                f"namechange manifest conflict_code_count={manifest['conflict_code_count']} 与实际 {conflict_code_count} 不一致"
            )
        expected_quality = "conflicts" if conflict_count else "clean"
        if manifest.get("quality_status") and manifest.get("quality_status") != expected_quality:
            reporter.error(f"namechange manifest quality_status={manifest.get('quality_status')} 与实际 {expected_quality} 不一致")

    if report is None:
        if manifest and manifest.get("conflict_report"):
            return
        if manifest_binds_current_raw and any(
            key in manifest for key in ("quality_status", "conflict_count", "conflict_code_count")
        ):
            reporter.error("namechange completed/prepared manifest 缺少 conflict_report")
        elif conflict_count:
            reporter.warn("namechange 发现语义冲突但未附 conflict_report；旧 raw 表需补采或人工登记")
        elif not manifest:
            reporter.warn("namechange 无 manifest/conflict_report；legacy raw 表无法核对冲突报告")
        return

    if report.get("schema_version") != 1:
        reporter.error("namechange conflict_report schema_version 不支持")
    if int(report.get("rows", -1)) != normalized_rows:
        reporter.error(f"namechange conflict_report rows={report.get('rows')} 与正式表 rows={normalized_rows} 不一致")
    if int(report.get("conflict_count", -1)) != conflict_count:
        reporter.error(f"namechange conflict_report conflict_count={report.get('conflict_count')} 与实际 {conflict_count} 不一致")
    if int(report.get("conflict_code_count", -1)) != conflict_code_count:
        reporter.error(
            f"namechange conflict_report conflict_code_count={report.get('conflict_code_count')} 与实际 {conflict_code_count} 不一致"
        )
    if report.get("conflicts") != conflicts:
        reporter.error("namechange conflict_report conflicts 与实际 inspect 结果不一致")
    if actual_sha and report.get("raw_sha256") != actual_sha:
        reporter.error("namechange conflict_report raw_sha256 与正式 raw parquet 不一致")


def _check_namechange_manifest_consistency(
    manifest: dict | None,
    normalized_rows: int | None,
    normalized_codes: set[str] | None,
    reporter: Reporter,
) -> None:
    if not manifest:
        return
    status = manifest.get("status")
    target_codes = set(manifest.get("target_codes") or [])
    completed = set(manifest.get("completed") or [])
    if status != "completed":
        if normalized_rows is None:
            reporter.warn(f"namechange manifest status={status}，正式表缺失，暂存未完成不视为正式表完成")
        else:
            reporter.warn(f"namechange manifest status={status}，正式表存在但摘要未完成，请确认同步状态")
        return

    if normalized_rows is None:
        reporter.error("namechange manifest 已 completed 但正式表缺失")
        return
    expected_rows = manifest.get("rows")
    if expected_rows is not None and int(expected_rows) != normalized_rows:
        reporter.error(f"namechange manifest rows={expected_rows} 与正式表 rows={normalized_rows} 不一致")
    if target_codes and normalized_codes is not None:
        missing = sorted(target_codes - normalized_codes)
        if missing:
            reporter.error(f"namechange 缺失 manifest 目标代码 {len(missing)} 个: {_sample(missing)}")
    if target_codes and completed != target_codes:
        reporter.warn("namechange manifest completed 与 target_codes 不一致")
    expected_sha = manifest.get("prepared_sha256")
    if expected_sha:
        if not NAMECHANGE_TABLE.exists():
            reporter.warn("namechange manifest 含 prepared_sha256，但正式单文件缺失，无法核对 hash")
        else:
            actual_sha = _sha256_file(NAMECHANGE_TABLE)
            if actual_sha != expected_sha:
                reporter.error("namechange 正式表 hash 与 manifest prepared_sha256 不一致")


def _verify_namechange_clean(conn, reporter: Reporter) -> None:
    if not _table_exists("namechange_clean"):
        return
    try:
        frame = conn.execute(f"SELECT * FROM {pq('namechange_clean')}").df()
        clean, warnings = validate_namechange(frame)
        if warnings:
            reporter.error(f"namechange_clean 校验失败: {'; '.join(warnings)}")
            return
        print(f"  namechange_clean 训练表严格校验通过 ✓ 行数: {len(clean):,}")
    except StoreError as e:
        reporter.error(f"namechange_clean 校验失败: {e}")
    except Exception as e:
        reporter.error(f"namechange_clean 读取或校验失败: {e}")


def _verify_namechange(conn, reporter: Reporter) -> None:
    print()
    print("=" * 60)
    print("10. namechange 名称变更检查")
    print("=" * 60)
    manifest = _report_namechange_manifest(reporter)

    if not _namechange_exists():
        reporter.warn("namechange 正式表缺失；旧 7 表仍可继续校验")
        _verify_namechange_clean(conn, reporter)
        _check_namechange_manifest_consistency(manifest, None, None, reporter)
        return

    try:
        total = _query_scalar(conn, f"SELECT COUNT(*) FROM {pq('namechange')}")
        unique = _query_scalar(
            conn,
            f"SELECT COUNT(DISTINCT (ts_code, name, start_date, end_date, ann_date, change_reason)) FROM {pq('namechange')}",
        )
        dupes = total - unique
        print(f"  namechange        {total:>10,} 行  完整重复: {dupes:>8,}")
        if dupes > 0:
            reporter.error(f"namechange 完整重复 {dupes:,} 行")
            _print_samples(conn, f"""
                SELECT ts_code, name, start_date, end_date, ann_date, change_reason, COUNT(*) AS n
                FROM {pq('namechange')}
                GROUP BY ts_code, name, start_date, end_date, ann_date, change_reason
                HAVING COUNT(*) > 1
                ORDER BY n DESC, ts_code, start_date
            """)

        frame = conn.execute(f"SELECT * FROM {pq('namechange')}").df()
        normalized, warnings, conflicts = inspect_namechange(frame)
        normalized_codes = set(normalized["ts_code"].dropna().astype(str).tolist())
        print(f"  namechange schema/基础格式合法 ✓ 原始行数: {len(normalized):,}")
        for warning in warnings:
            reporter.warn(f"namechange {warning}")
        if conflicts:
            conflict_codes = sorted({str(item.get("ts_code")) for item in conflicts})
            conflict_types = sorted({str(item.get("type")) for item in conflicts})
            reporter.warn(
                "namechange 语义冲突 "
                f"{len(conflicts)} 个，涉及 {len(conflict_codes)} 只股票，"
                f"types={','.join(conflict_types)}；原始采集可完成，但冲突区间不能直接用于训练: {_sample(conflict_codes)}"
            )
        else:
            print("  namechange 语义冲突: 0 ✓")

        report = _load_namechange_conflict_report(manifest, reporter)
        _check_namechange_conflict_report(manifest, report, len(normalized), conflicts, reporter)

        local_codes = _local_a_share_codes(conn)
        missing_codes = sorted(local_codes - normalized_codes)
        if missing_codes:
            reporter.warn(f"namechange 未覆盖本地 A 股代码 {len(missing_codes)} 个: {_sample(missing_codes)}")
        else:
            print("  namechange 覆盖本地 stock_basic/daily A 股代码 ✓")

        _verify_namechange_clean(conn, reporter)
        _check_namechange_manifest_consistency(manifest, len(normalized), normalized_codes, reporter)
    except StoreError as e:
        reporter.error(f"namechange 校验失败: {e}")
    except Exception as e:
        reporter.error(f"namechange 读取或校验失败: {e}")


def verify(conn):
    reporter = Reporter()

    # ---- 1. 各表行数与日期范围 ----
    print("=" * 60)
    print("1. 各表概览")
    print("=" * 60)
    for tbl, (keys, date_col) in TABLES.items():
        try:
            if tbl == "namechange" and not _namechange_exists():
                print(f"  {tbl:<16} 正式表缺失（WARN，兼容旧 7 表）")
                continue
            total = _query_scalar(conn, f"SELECT COUNT(*) FROM {pq(tbl)}")
            unique = _query_scalar(conn, f"SELECT COUNT(DISTINCT ({keys})) FROM {pq(tbl)}")
            dupes = total - unique
            dup_flag = " ⚠️ 重复!" if dupes > 0 else ""
            date_info = ""
            if date_col:
                mn, mx = conn.execute(f"SELECT MIN({date_col}), MAX({date_col}) FROM {pq(tbl)}").fetchone()
                date_info = f" 日期范围: {mn} ~ {mx}"
            print(f"  {tbl:<16} {unique:>10,} 行  重复: {dupes:>8,}{dup_flag}{date_info}")
            if dupes > 0:
                reporter.error(f"{tbl} 主键重复 {dupes:,} 行")
        except Exception as e:
            print(f"  {tbl:<16} 读取失败: {e}")
            reporter.error(f"{tbl} 读取失败")

    # ---- 2. 检查 daily 日期连续性（与 trade_cal 对比） ----
    print()
    print("=" * 60)
    print("2. daily 日期连续性（与 trade_cal 对比）")
    print("=" * 60)
    try:
        missing = conn.execute(f"""
            SELECT DISTINCT c.cal_date
            FROM {pq('trade_cal')} c
            WHERE CAST(c.is_open AS VARCHAR) = '1'
              AND c.cal_date >= '{MIN_CHECK_DATE}'
              AND c.cal_date NOT IN (
                SELECT DISTINCT trade_date FROM {pq('daily')}
              )
            ORDER BY c.cal_date
        """).fetchall()
        if missing:
            dates = [r[0] for r in missing]
            print(f"  缺失交易日: {len(dates)} 个")
            print(f"  最近缺失: {dates[-20:]}")
            ranges = _open_day_ranges(dates)
            large_ranges = [(s, e) for s, e in ranges if s != e]
            if large_ranges:
                print("  大段缺失区间 (起始~结束):")
                for s, e in large_ranges[:5]:
                    print(f"    {s} ~ {e}")
            reporter.error(f"daily 缺失交易日 {len(dates)} 个")
        else:
            print("  无缺失交易日 ✓")
    except Exception as e:
        print(f"  检查失败: {e}")
        reporter.error("daily 日期连续性检查失败")

    # ---- 3. 检查每日股票数量是否合理 ----
    print()
    print("=" * 60)
    print("3. daily 每日股票数量抽样")
    print("=" * 60)
    latest_str = None
    try:
        samples = conn.execute(f"""
            SELECT trade_date, COUNT(DISTINCT ts_code) as n
            FROM {pq('daily')}
            WHERE trade_date >= '{MIN_CHECK_DATE}'
            GROUP BY trade_date
            ORDER BY trade_date
        """).fetchall()
        if samples:
            yearly = {}
            for d, n in samples:
                year = d[:4]
                if year not in yearly:
                    yearly[year] = (d, n)
            print(f"  {'年份':<6} {'日期':<12} {'股票数':>8}")
            for year in sorted(yearly.keys()):
                d, n = yearly[year]
                print(f"  {year:<6} {d:<12} {n:>8}")
            latest_date, latest_n = samples[-1]
            latest_str = latest_date
            print(f"  最新日期: {latest_date}, 股票数: {latest_n}")
            recent = samples[-6:-1]
            if len(recent) >= 3:
                avg_n = sum(n for _, n in recent) / len(recent)
                if latest_n < avg_n * 0.8:
                    reporter.error(f"最新日期股票数 ({latest_n:,}) 明显低于近 5 日均值 ({avg_n:,.0f})")
                elif latest_n < avg_n * 0.95:
                    reporter.warn(f"最新日期股票数 ({latest_n:,}) 略低于近 5 日均值 ({avg_n:,.0f})")
            else:
                reporter.info("近 5 日数据不足，无法做趋势对比")
    except Exception as e:
        print(f"  检查失败: {e}")
        reporter.error("daily 每日股票数量检查失败")

    if latest_str is None:
        try:
            latest_str = _query_scalar(conn, f"SELECT MAX(trade_date) FROM {pq('daily')}")
        except Exception:
            latest_str = None
    start_date, range_label = _date_range_start(latest_str)

    # ---- 4. 检查 adj_factor / daily_basic / tech_indicator 是否与 daily 日期对齐 ----
    print()
    print("=" * 60)
    print(f"4. 其他表与 daily 日期对齐检查（{range_label}）")
    print("=" * 60)
    for tbl in ["adj_factor", "daily_basic", "tech_indicator"]:
        try:
            missing = conn.execute(f"""
                SELECT d.trade_date
                FROM (SELECT DISTINCT trade_date FROM {pq('daily')}) d
                WHERE d.trade_date >= '{start_date}'
                  AND d.trade_date NOT IN (
                    SELECT DISTINCT trade_date FROM {pq(tbl)}
                  )
                ORDER BY d.trade_date
            """).fetchall()
            if missing:
                dates = [r[0] for r in missing]
                print(f"  {tbl}: 缺失 {len(missing)} 个日期: {dates}")
                reporter.error(f"{tbl} 缺失 daily 中的 {len(missing)} 个日期")
            else:
                print(f"  {tbl}: 与 daily 对齐 ✓")
            extra = conn.execute(f"""
                SELECT t.trade_date
                FROM (SELECT DISTINCT trade_date FROM {pq(tbl)}) t
                WHERE t.trade_date >= '{start_date}'
                  AND t.trade_date NOT IN (
                    SELECT DISTINCT trade_date FROM {pq('daily')}
                  )
                ORDER BY t.trade_date
            """).fetchall()
            if extra:
                extra_dates = [r[0] for r in extra]
                print(f"    ↳ 反向: {tbl} 多出 {len(extra)} 个 daily 没有的日期: {extra_dates}")
                reporter.error(f"{tbl} 多出 daily 中不存在的 {len(extra)} 个日期")
        except Exception as e:
            print(f"  {tbl}: 检查失败: {e}")
            reporter.error(f"{tbl} 日期对齐检查失败")

    # ---- 5. 业务完整可用日期 ----
    print()
    print("=" * 60)
    print("5. 完整可用日期")
    print("=" * 60)
    try:
        usable = _query_scalar(conn, f"""
            WITH d AS (SELECT DISTINCT trade_date FROM {pq('daily')} WHERE trade_date >= '{MIN_CHECK_DATE}'),
                 a AS (SELECT DISTINCT trade_date FROM {pq('adj_factor')} WHERE trade_date >= '{MIN_CHECK_DATE}'),
                 b AS (SELECT DISTINCT trade_date FROM {pq('daily_basic')} WHERE trade_date >= '{MIN_CHECK_DATE}'),
                 t AS (SELECT DISTINCT trade_date FROM {pq('tech_indicator')} WHERE trade_date >= '{MIN_CHECK_DATE}')
            SELECT MAX(d.trade_date)
            FROM d
            JOIN a USING(trade_date)
            JOIN b USING(trade_date)
            JOIN t USING(trade_date)
        """)
        if usable:
            print(f"  完整可用日期: {usable}")
        else:
            reporter.error("无法找到 daily/adj_factor/daily_basic/tech_indicator 共同可用日期")
    except Exception as e:
        print(f"  检查失败: {e}")
        reporter.error("完整可用日期检查失败")

    # ---- 6. 核心字段空值与 OHLC 合法性 ----
    print()
    print("=" * 60)
    print(f"6. 核心字段空值与 OHLC 检查（{MIN_CHECK_DATE} 以后）")
    print("=" * 60)
    try:
        daily_nulls = _query_scalar(conn, f"""
            SELECT COUNT(*)
            FROM {pq('daily')}
            WHERE trade_date >= '{MIN_CHECK_DATE}'
              AND (
                ts_code IS NULL OR trade_date IS NULL OR open IS NULL OR high IS NULL
                OR low IS NULL OR close IS NULL OR vol IS NULL OR amount IS NULL
              )
        """)
        if daily_nulls:
            reporter.error(f"daily 核心字段空值 {daily_nulls:,} 行")
            _print_samples(conn, f"""
                SELECT ts_code, trade_date, open, high, low, close, vol, amount
                FROM {pq('daily')}
                WHERE trade_date >= '{MIN_CHECK_DATE}'
                  AND (
                    ts_code IS NULL OR trade_date IS NULL OR open IS NULL OR high IS NULL
                    OR low IS NULL OR close IS NULL OR vol IS NULL OR amount IS NULL
                  )
                ORDER BY trade_date DESC, ts_code
            """)
        else:
            print("  daily 核心字段无空值 ✓")

        bad_ohlc = _query_scalar(conn, f"""
            SELECT COUNT(*)
            FROM {pq('daily')}
            WHERE trade_date >= '{MIN_CHECK_DATE}'
              AND (
                high < low OR open < low OR open > high OR close < low OR close > high
                OR open <= 0 OR high <= 0 OR low <= 0 OR close <= 0
              )
        """)
        if bad_ohlc:
            reporter.error(f"daily OHLC 异常 {bad_ohlc:,} 行")
            _print_samples(conn, f"""
                SELECT ts_code, trade_date, open, high, low, close
                FROM {pq('daily')}
                WHERE trade_date >= '{MIN_CHECK_DATE}'
                  AND (
                    high < low OR open < low OR open > high OR close < low OR close > high
                    OR open <= 0 OR high <= 0 OR low <= 0 OR close <= 0
                  )
                ORDER BY trade_date DESC, ts_code
            """)
        else:
            print("  daily OHLC 合法 ✓")

        adj_bad = _query_scalar(conn, f"""
            SELECT COUNT(*)
            FROM {pq('adj_factor')}
            WHERE trade_date >= '{MIN_CHECK_DATE}'
              AND (ts_code IS NULL OR trade_date IS NULL OR adj_factor IS NULL OR adj_factor <= 0)
        """)
        if adj_bad:
            reporter.error(f"adj_factor 空值或非正复权因子 {adj_bad:,} 行")
        else:
            print("  adj_factor 复权因子合法 ✓")

        for tbl in ["daily_basic", "tech_indicator"]:
            bad_keys = _query_scalar(conn, f"""
                SELECT COUNT(*)
                FROM {pq(tbl)}
                WHERE trade_date >= '{MIN_CHECK_DATE}'
                  AND (ts_code IS NULL OR trade_date IS NULL)
            """)
            if bad_keys:
                reporter.error(f"{tbl} 主键空值 {bad_keys:,} 行")
            else:
                print(f"  {tbl} 主键无空值 ✓")
    except Exception as e:
        print(f"  检查失败: {e}")
        reporter.error("核心字段质量检查失败")

    # ---- 7. 最近窗口内键级别对齐 ----
    print()
    print("=" * 60)
    print(f"7. 股票-日期键级别对齐检查（{range_label}）")
    print("=" * 60)
    key_checks = [
        ("adj_factor", "ERROR"),
        ("daily_basic", "ERROR"),
        ("tech_indicator", "WARN"),
    ]
    for tbl, level in key_checks:
        try:
            missing = _query_scalar(conn, f"""
                SELECT COUNT(*)
                FROM {pq('daily')} d
                LEFT JOIN {pq(tbl)} t
                  ON d.ts_code = t.ts_code
                 AND d.trade_date = t.trade_date
                WHERE d.trade_date >= '{start_date}'
                  AND t.ts_code IS NULL
            """)
            if missing:
                message = f"daily -> {tbl} 缺失键 {missing:,} 个"
                if level == "ERROR":
                    reporter.error(message)
                else:
                    reporter.warn(message)
                _print_samples(conn, f"""
                    SELECT d.ts_code, d.trade_date
                    FROM {pq('daily')} d
                    LEFT JOIN {pq(tbl)} t
                      ON d.ts_code = t.ts_code
                     AND d.trade_date = t.trade_date
                    WHERE d.trade_date >= '{start_date}'
                      AND t.ts_code IS NULL
                    ORDER BY d.trade_date DESC, d.ts_code
                """)
            else:
                print(f"  daily -> {tbl}: 键级别对齐 ✓")
        except Exception as e:
            print(f"  daily -> {tbl}: 检查失败: {e}")
            reporter.error(f"daily -> {tbl} 键级别对齐检查失败")

    # ---- 8. 技术指标质量 ----
    print()
    print("=" * 60)
    print(f"8. 技术指标质量检查（{range_label}）")
    print("=" * 60)
    try:
        cols = _describe_columns(conn, "tech_indicator")
        for col in ["rsi6", "rsi14", "rsi24"]:
            if col in cols:
                cnt = _query_scalar(conn, f"""
                    SELECT COUNT(*)
                    FROM {pq('tech_indicator')}
                    WHERE trade_date >= '{start_date}'
                      AND ({col} < 0 OR {col} > 100)
                """)
                if cnt:
                    reporter.error(f"{col} 越界 {cnt:,} 行")
        if "atr14" in cols:
            cnt = _query_scalar(conn, f"""
                SELECT COUNT(*)
                FROM {pq('tech_indicator')}
                WHERE trade_date >= '{start_date}'
                  AND atr14 < 0
            """)
            if cnt:
                reporter.error(f"atr14 为负 {cnt:,} 行")
        core = [c for c in ["ma5", "ma10", "ma20", "ma60", "dif", "dea", "macd_hist", "rsi6", "rsi14", "rsi24", "atr14"] if c in cols]
        if core:
            cond = " AND ".join(f"{c} IS NULL" for c in core)
            all_null = _query_scalar(conn, f"""
                SELECT COUNT(*)
                FROM {pq('tech_indicator')}
                WHERE trade_date >= '{start_date}'
                  AND {cond}
            """)
            if all_null:
                reporter.warn(f"tech_indicator 核心指标全空 {all_null:,} 行")
                _print_samples(conn, f"""
                    SELECT ts_code, trade_date
                    FROM {pq('tech_indicator')}
                    WHERE trade_date >= '{start_date}'
                      AND {cond}
                    ORDER BY trade_date DESC, ts_code
                """)
            else:
                print("  tech_indicator 核心指标无全空行 ✓")
    except Exception as e:
        print(f"  检查失败: {e}")
        reporter.error("技术指标质量检查失败")

    # ---- 9. 检查异常涨跌幅（作为 WARN，不直接判失败） ----
    print()
    print("=" * 60)
    print(f"9. 异常涨跌幅检查（{range_label}）")
    print("=" * 60)
    try:
        anomalies = conn.execute(f"""
            SELECT ts_code, trade_date, pct_chg
            FROM {pq('daily')}
            WHERE trade_date >= '{start_date}'
              AND (
                (SUBSTR(ts_code, 1, 2) IN ('60', '00') AND ABS(pct_chg) > 10.5)
                OR
                (SUBSTR(ts_code, 1, 2) IN ('30', '68') AND ABS(pct_chg) > 20.5)
              )
            ORDER BY trade_date DESC
            LIMIT 20
        """).fetchall()
        if anomalies:
            reporter.warn(f"异常涨跌幅样本 {len(anomalies)} 条（可能含新股/复牌/除权）")
            for ts_code, trade_date, pct_chg in anomalies[:10]:
                print(f"    {trade_date} {ts_code} pct_chg={pct_chg}%")
        else:
            print("  无异常涨跌幅 ✓")
    except Exception as e:
        print(f"  检查失败: {e}")
        reporter.warn("异常涨跌幅检查失败")

    # ---- 10. namechange 独立检查 ----
    _verify_namechange(conn, reporter)

    # ---- 总结 ----
    print()
    print("=" * 60)
    print("校验总结")
    print("=" * 60)
    print(f"  ERROR: {reporter.errors}")
    print(f"  WARN : {reporter.warnings}")
    if reporter.errors == 0:
        if reporter.warnings == 0:
            print("✅ 数据校验通过，未发现 ERROR/WARN")
        else:
            print("✅ 数据校验通过，但存在 WARN，建议关注")
        return True
    print("❌ 数据校验未通过，存在 ERROR，建议处理")
    return False


if __name__ == "__main__":
    db_path = Path(sys.argv[1]) if len(sys.argv) > 1 else Path("data/astock.duckdb")
    conn = duckdb.connect(str(db_path))
    try:
        ok = verify(conn)
        sys.exit(0 if ok else 1)
    finally:
        conn.close()
