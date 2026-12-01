from __future__ import annotations

import re
from datetime import datetime, timedelta

import pandas as pd

from astock.core.exceptions import StoreError


NAMECHANGE_COLUMNS: tuple[str, ...] = (
    "ts_code",
    "name",
    "start_date",
    "end_date",
    "ann_date",
    "change_reason",
)

_TS_CODE_RE = re.compile(r"^(\d{6})\.(SH|SZ|BJ)$")
_DATE_COLUMNS = ("start_date", "end_date", "ann_date")


def is_a_share(ts_code: str) -> bool:
    """Return whether ts_code is a safe A-share code supported by this project."""
    if not isinstance(ts_code, str):
        return False
    match = _TS_CODE_RE.fullmatch(ts_code)
    if not match:
        return False
    digits, suffix = match.groups()
    if suffix == "SH":
        return digits.startswith(("60", "68"))
    if suffix == "SZ":
        return digits.startswith(("00", "30"))
    if suffix == "BJ":
        return digits.startswith(("4", "8", "92"))
    return False


def inspect_namechange(df: pd.DataFrame) -> tuple[pd.DataFrame, list[str], list[dict]]:
    """Normalize namechange history and report semantic conflicts without dropping evidence.

    Hard format errors still raise StoreError because the raw table cannot be
    safely stored. Business semantic issues are returned as structured conflicts
    so full raw collection can continue and downstream consumers can decide how
    to handle affected intervals.
    """
    missing = [col for col in NAMECHANGE_COLUMNS if col not in df.columns]
    if missing:
        raise StoreError(f"namechange missing columns: {', '.join(missing)}")

    result = df.loc[:, NAMECHANGE_COLUMNS].copy()
    for col in NAMECHANGE_COLUMNS:
        result[col] = _normalize_string_series(result[col])

    _reject_missing_name(result)
    _reject_invalid_ts_codes(result)
    _reject_invalid_dates(result)

    result = result.drop_duplicates(ignore_index=True)
    result = result.sort_values(["ts_code", "start_date"], na_position="last").reset_index(drop=True)
    warnings, conflicts = _inspect_intervals_and_collect_warnings(result)

    return result, warnings, conflicts


def validate_namechange(df: pd.DataFrame) -> tuple[pd.DataFrame, list[str]]:
    """Validate and normalize Tushare namechange history strictly.

    This strict public contract rejects semantic conflicts so future consumers
    do not accidentally use ambiguous name intervals as training-ready data.
    Collection code should call inspect_namechange() when it intentionally wants
    to preserve raw conflicting evidence.
    """
    result, warnings, conflicts = inspect_namechange(df)
    if conflicts:
        display = {"open_ended_middle": "open-ended middle", "end_before_start": "end before start"}
        types = ", ".join(
            pd.Series([display.get(str(item.get("type")), str(item.get("type"))) for item in conflicts])
            .drop_duplicates()
            .head(5)
            .tolist()
        )
        codes = ", ".join(pd.Series([str(item.get("ts_code")) for item in conflicts]).drop_duplicates().head(5).tolist())
        raise StoreError(f"namechange semantic conflicts: {len(conflicts)} issues [{types}] codes [{codes}]")
    return result, warnings


def _normalize_string_series(series: pd.Series) -> pd.Series:
    normalized = series.astype("string")
    normalized = normalized.str.strip()
    normalized = normalized.mask(normalized.str.lower().isin(["", "nan", "none", "nat"]))
    return normalized.astype("string")


def _sample_codes(df: pd.DataFrame) -> str:
    if "ts_code" not in df.columns or df.empty:
        return "-"
    values = df["ts_code"].astype("string").dropna().drop_duplicates().head(5).tolist()
    return ", ".join(values) if values else "-"


def _reject_missing_name(df: pd.DataFrame) -> None:
    bad = df[df["name"].isna()]
    if not bad.empty:
        raise StoreError(f"namechange missing name: {_sample_codes(bad)}")


def _reject_invalid_ts_codes(df: pd.DataFrame) -> None:
    bad = df[~df["ts_code"].map(lambda value: is_a_share(value) if pd.notna(value) else False)]
    if not bad.empty:
        raise StoreError(f"namechange invalid ts_code: {_sample_codes(bad)}")


def _reject_invalid_dates(df: pd.DataFrame) -> None:
    invalid_rows = []
    for index, row in df.iterrows():
        if _parse_required_date(row["start_date"]) is None:
            invalid_rows.append(index)
            continue
        for col in ("end_date", "ann_date"):
            value = row[col]
            if pd.notna(value) and _parse_required_date(value) is None:
                invalid_rows.append(index)
                break
    if invalid_rows:
        raise StoreError(f"namechange invalid date: {_sample_codes(df.loc[invalid_rows])}")

def _parse_required_date(value: object):
    if pd.isna(value):
        return None
    text = str(value)
    if not re.fullmatch(r"\d{8}", text):
        return None
    try:
        return datetime.strptime(text, "%Y%m%d").date()
    except ValueError:
        return None


def _row_records(group: pd.DataFrame) -> list[dict]:
    records = group.loc[:, NAMECHANGE_COLUMNS].to_dict("records")
    for record in records:
        for key, value in list(record.items()):
            if pd.isna(value):
                record[key] = None
    return records


def _conflict_issue(
    issue_type: str,
    ts_code: str,
    records: list[dict],
    start_date: str | None = None,
    end_date: str | None = None,
) -> dict:
    return {
        "ts_code": ts_code,
        "type": issue_type,
        "start_date": start_date,
        "end_date": end_date,
        "records": records,
    }


def _inspect_intervals_and_collect_warnings(df: pd.DataFrame) -> tuple[list[str], list[dict]]:
    warning_counts = {
        "ann_date_missing": 0,
        "ann_date_after_start": 0,
        "history_gap": 0,
    }
    warning_samples: dict[str, list[str]] = {
        "ann_date_missing": [],
        "ann_date_after_start": [],
        "history_gap": [],
    }

    def add_sample(category: str, sample: str) -> None:
        if len(warning_samples[category]) < 5 and sample not in warning_samples[category]:
            warning_samples[category].append(sample)

    for _, row in df.iterrows():
        start = _parse_required_date(row["start_date"])
        ann_value = row["ann_date"]
        ts_code = str(row["ts_code"])
        if pd.isna(ann_value):
            warning_counts["ann_date_missing"] += 1
            add_sample("ann_date_missing", ts_code)
        else:
            ann = _parse_required_date(ann_value)
            if ann is not None and start is not None and ann > start:
                warning_counts["ann_date_after_start"] += 1
                add_sample("ann_date_after_start", ts_code)

    conflicts: list[dict] = []

    for (ts_code, start_date), group in df.groupby(["ts_code", "start_date"], sort=False, dropna=False):
        if len(group.drop_duplicates(ignore_index=True)) > 1:
            conflicts.append(
                _conflict_issue(
                    "conflicting_same_key",
                    str(ts_code),
                    _row_records(group),
                    str(start_date) if pd.notna(start_date) else None,
                    None,
                )
            )

    for ts_code, group in df.groupby("ts_code", sort=False):
        rows = list(group.iterrows())
        parsed_rows = []
        for position, (index, row) in enumerate(rows):
            start = _parse_required_date(row["start_date"])
            end = _parse_required_date(row["end_date"]) if pd.notna(row["end_date"]) else None
            parsed_rows.append((position, index, row, start, end))
            if start is not None and end is not None and end < start:
                conflicts.append(
                    _conflict_issue(
                        "end_before_start",
                        str(ts_code),
                        _row_records(group.loc[[index]]),
                        str(row["start_date"]) if pd.notna(row["start_date"]) else None,
                        str(row["end_date"]) if pd.notna(row["end_date"]) else None,
                    )
                )
            if end is None and position < len(rows) - 1:
                next_records = group.iloc[[position, position + 1]]
                conflicts.append(
                    _conflict_issue(
                        "open_ended_middle",
                        str(ts_code),
                        _row_records(next_records),
                        str(row["start_date"]) if pd.notna(row["start_date"]) else None,
                        None,
                    )
                )

        previous_closed_end = None
        for _, _, row, start, end in parsed_rows:
            if previous_closed_end is not None and start is not None and start > previous_closed_end + timedelta(days=1):
                warning_counts["history_gap"] += 1
                add_sample(
                    "history_gap",
                    f"{ts_code}:{previous_closed_end.strftime('%Y%m%d')}->{start.strftime('%Y%m%d')}",
                )
            if end is not None:
                previous_closed_end = end if previous_closed_end is None else max(previous_closed_end, end)

        for left_pos, left_index, left_row, left_start, left_end in parsed_rows:
            if left_start is None:
                continue
            effective_left_end = left_end or datetime.max.date()
            for _, right_index, right_row, right_start, right_end in parsed_rows[left_pos + 1:]:
                if right_start is None:
                    continue
                effective_right_end = right_end or datetime.max.date()
                if right_start <= effective_left_end and left_start <= effective_right_end:
                    overlap_start = max(left_start, right_start).strftime("%Y%m%d")
                    overlap_end_date = min(effective_left_end, effective_right_end)
                    overlap_end = None if overlap_end_date == datetime.max.date() else overlap_end_date.strftime("%Y%m%d")
                    conflicts.append(
                        _conflict_issue(
                            "overlap",
                            str(ts_code),
                            _row_records(df.loc[[left_index, right_index]]),
                            overlap_start,
                            overlap_end,
                        )
                    )

    labels = {
        "ann_date_missing": "rows",
        "ann_date_after_start": "rows",
        "history_gap": "intervals",
    }
    warnings = []
    for name, count in warning_counts.items():
        if count:
            samples = ", ".join(warning_samples[name])
            warnings.append(f"{name}: {count} {labels[name]} [{samples}]")
    return warnings, conflicts
