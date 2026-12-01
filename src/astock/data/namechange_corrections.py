from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pandas as pd

from astock.core.exceptions import StoreError
from astock.data.namechange import NAMECHANGE_COLUMNS, validate_namechange


SUPPORTED_ACTIONS = {"drop", "update"}


def apply_namechange_corrections(raw: pd.DataFrame, correction_set: dict[str, Any]) -> pd.DataFrame:
    """Apply audited human corrections and return strict-validated clean namechange rows."""
    if correction_set.get("schema_version") != 1:
        raise StoreError("namechange corrections schema_version unsupported")
    corrections = correction_set.get("corrections")
    if not isinstance(corrections, list):
        raise StoreError("namechange corrections must include corrections list")

    current = raw.loc[:, NAMECHANGE_COLUMNS].copy()
    for index, correction in enumerate(corrections, start=1):
        _validate_correction_record(correction, index)
        mask = _match_mask(current, correction["match"])
        matched = current.index[mask].tolist()
        if len(matched) != 1:
            raise StoreError(f"namechange correction #{index} matched {len(matched)} rows")

        row_index = matched[0]
        action = correction["action"]
        if action == "drop":
            current = current.drop(index=row_index)
        elif action == "update":
            for column, value in correction.get("values", {}).items():
                current.at[row_index, column] = value

    clean, warnings = validate_namechange(current.reset_index(drop=True))
    if warnings:
        raise StoreError(f"namechange clean table still has warnings: {'; '.join(warnings)}")
    return clean


def load_corrections(path: Path) -> dict[str, Any]:
    with open(path, encoding="utf-8") as f:
        return json.load(f)


def build_namechange_clean(raw_path: Path, corrections_path: Path, output_path: Path) -> int:
    """Build a strict clean table from raw parquet plus audited corrections."""
    raw = pd.read_parquet(raw_path)
    corrections = load_corrections(corrections_path)
    clean = apply_namechange_corrections(raw, corrections)
    output_path.parent.mkdir(parents=True, exist_ok=True)
    temporary_path = output_path.with_name(f".{output_path.name}.tmp")
    try:
        clean.to_parquet(temporary_path, index=False)
        temporary_path.replace(output_path)
    except Exception as exc:
        if temporary_path.exists():
            temporary_path.unlink()
        raise StoreError(f"Failed to write clean namechange parquet: {exc}") from exc
    return len(clean)


def _validate_correction_record(correction: dict[str, Any], index: int) -> None:
    action = correction.get("action")
    if action not in SUPPORTED_ACTIONS:
        raise StoreError(f"namechange correction #{index} action unsupported: {action}")
    match = correction.get("match")
    if not isinstance(match, dict) or not match:
        raise StoreError(f"namechange correction #{index} missing match")
    unknown_match = sorted(set(match) - set(NAMECHANGE_COLUMNS))
    if unknown_match:
        raise StoreError(f"namechange correction #{index} unknown match columns: {', '.join(unknown_match)}")
    evidence_urls = correction.get("evidence_urls")
    if not isinstance(evidence_urls, list) or not evidence_urls:
        raise StoreError(f"namechange correction #{index} missing evidence_urls")
    if not all(isinstance(url, str) and url.startswith("https://") for url in evidence_urls):
        raise StoreError(f"namechange correction #{index} evidence_urls must be https URLs")
    reason = correction.get("reason")
    if not isinstance(reason, str) or not reason.strip():
        raise StoreError(f"namechange correction #{index} missing reason")
    if action == "update":
        values = correction.get("values")
        if not isinstance(values, dict) or not values:
            raise StoreError(f"namechange correction #{index} missing values")
        unknown_values = sorted(set(values) - set(NAMECHANGE_COLUMNS))
        if unknown_values:
            raise StoreError(f"namechange correction #{index} unknown value columns: {', '.join(unknown_values)}")


def _match_mask(frame: pd.DataFrame, match: dict[str, Any]) -> pd.Series:
    mask = pd.Series(True, index=frame.index)
    for column, expected in match.items():
        values = frame[column]
        if expected is None:
            mask &= values.isna()
        else:
            mask &= values.astype("string").eq(str(expected))
    return mask
