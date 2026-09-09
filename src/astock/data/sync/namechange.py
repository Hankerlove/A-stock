from __future__ import annotations

import fcntl
import hashlib
import json
import os
from contextlib import contextmanager
from datetime import date
from pathlib import Path
from typing import Iterator

import pandas as pd

from astock.core.exceptions import APIError, StoreError, SyncError
from astock.data.namechange import NAMECHANGE_COLUMNS, inspect_namechange, is_a_share
from astock.data.source.client import TushareClient
from astock.data.store.db import DataStore


STAGING_DIR_NAME = "_namechange_staging"
MANIFEST_VERSION = 1
FINAL_FILE_NAME = "namechange.parquet"
PREPARED_DIR_NAME = "prepared"
CONFLICT_DIR_NAME = "namechange_conflicts"
CONFLICT_SCHEMA_VERSION = 1
STATUSES = ("L", "D", "P")
EXCHANGES = ("SSE", "SZSE", "BSE")
TUSHARE_STOCK_BASIC_LIMIT = 6000


def sync_namechange(client: TushareClient, store: DataStore) -> int:
    """Sync the independent namechange table with resumable checkpoints."""
    staging_dir = store.data_dir / STAGING_DIR_NAME
    staging_dir.mkdir(parents=True, exist_ok=True)
    with _staging_lock(staging_dir):
        _ensure_known_formal_layout(store)
        as_of = date.today().strftime("%Y%m%d")
        existing_manifest = _read_manifest(staging_dir)
        recovered_rows = _recover_prepared_if_committed(store, staging_dir, existing_manifest)
        if recovered_rows is not None:
            return recovered_rows
        _reject_stale_unfinished_manifest(existing_manifest, as_of)

        target_codes = _load_target_codes(client, store)
        manifest = _load_or_start_manifest(staging_dir, existing_manifest, as_of, target_codes)
        completed = set(manifest.get("completed", []))

        try:
            for index, ts_code in enumerate(target_codes, start=1):
                if ts_code in completed:
                    continue
                try:
                    frame = client.fetch_namechange(ts_code)
                    checkpoint = _validate_single_stock_frame(ts_code, frame)
                    _atomic_write_parquet(checkpoint, _checkpoint_path(staging_dir, ts_code))
                    written = pd.read_parquet(_checkpoint_path(staging_dir, ts_code))
                    inspect_namechange(written)
                    completed.add(ts_code)
                    manifest["completed"] = sorted(completed)
                    manifest["status"] = "running"
                    _write_manifest(staging_dir, manifest)
                except Exception as exc:
                    _mark_failed(staging_dir, manifest, completed, str(exc))
                    remaining = len(target_codes) - len(completed)
                    raise SyncError(f"namechange 同步未完成: code={ts_code}, 未完成 {remaining} 个, {exc}") from exc
                if index % 100 == 0:
                    print(
                        f"  [namechange] {index}/{len(target_codes)} "
                        f"completed={len(completed)} cached={len(list(staging_dir.glob('*.parquet')))}",
                        flush=True,
                    )

            final_frame = _load_completed_checkpoints(staging_dir, target_codes)
            final_frame, warnings, conflicts = inspect_namechange(final_frame)
            prepared_path = _prepare_final(staging_dir, final_frame)
            prepared_sha = _sha256_file(prepared_path)
            conflict_report = _write_conflict_report(
                store,
                prepared_sha,
                manifest.get("as_of", as_of),
                len(target_codes),
                final_frame,
                conflicts,
            )
            manifest.update({
                "completed": target_codes,
                "status": "prepared",
                "total_codes": len(target_codes),
                "rows": len(final_frame),
                "warnings": warnings,
                "quality_status": "conflicts" if conflicts else "clean",
                "conflict_count": len(conflicts),
                "conflict_code_count": len({str(item.get("ts_code")) for item in conflicts}),
                "conflict_report": conflict_report,
                "prepared_sha256": prepared_sha,
                "prepared_rows": len(final_frame),
                "prepared_as_of": manifest.get("as_of", as_of),
            })
            manifest.pop("last_error", None)
            _write_manifest(staging_dir, manifest)
            _commit_prepared(store, prepared_path)
            manifest["status"] = "completed"
            try:
                _write_manifest(staging_dir, manifest)
            except Exception as exc:
                raise SyncError(
                    f"namechange 正式表已提交，摘要待恢复: rows={len(final_frame)}, sha256={prepared_sha}, {exc}"
                ) from exc
            print(
                f"  [namechange] 完成，{len(final_frame)} 条记录，"
                f"semantic_conflicts={len(conflicts)} report=data/{conflict_report}",
                flush=True,
            )
            return len(final_frame)
        except SyncError as exc:
            if "正式表已提交，摘要待恢复" in str(exc):
                raise
            _mark_failed(staging_dir, manifest, completed, str(exc))
            raise
        except (APIError, StoreError) as exc:
            _mark_failed(staging_dir, manifest, completed, str(exc))
            raise
        except Exception as exc:
            _mark_failed(staging_dir, manifest, completed, str(exc))
            raise SyncError(f"namechange 同步未完成: 未完成 {len(target_codes) - len(completed)} 个, {exc}") from exc


@contextmanager
def _staging_lock(staging_dir: Path) -> Iterator[None]:
    lock_path = staging_dir / ".lock"
    with open(lock_path, "w", encoding="utf-8") as lock_file:
        try:
            fcntl.flock(lock_file.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError as exc:
            raise SyncError("另一个 namechange 同步正在运行") from exc
        try:
            yield
        finally:
            fcntl.flock(lock_file.fileno(), fcntl.LOCK_UN)


def _ensure_known_formal_layout(store: DataStore) -> None:
    table_dir = store.data_dir / "namechange"
    if not table_dir.exists():
        return
    allowed = {FINAL_FILE_NAME}
    unknown = sorted(path.name for path in table_dir.iterdir() if path.name not in allowed)
    parquet_files = sorted(path.name for path in table_dir.glob("*.parquet"))
    if unknown or (parquet_files and parquet_files != [FINAL_FILE_NAME]):
        samples = unknown or parquet_files
        raise SyncError(f"namechange 未知正式目录布局: {', '.join(samples[:5])}")


def _read_manifest(staging_dir: Path) -> dict | None:
    manifest_path = staging_dir / "manifest.json"
    if not manifest_path.exists():
        return None
    with open(manifest_path, encoding="utf-8") as f:
        manifest = json.load(f)
    if manifest.get("version") != MANIFEST_VERSION:
        raise SyncError("namechange 暂存 manifest 版本不兼容")
    return manifest


def _recover_prepared_if_committed(store: DataStore, staging_dir: Path, manifest: dict | None) -> int | None:
    if not manifest or manifest.get("status") != "prepared":
        return None
    final_path = store.data_dir / "namechange" / FINAL_FILE_NAME
    expected_sha = manifest.get("prepared_sha256")
    rows = int(manifest.get("prepared_rows", manifest.get("rows", 0)))
    if final_path.exists() and expected_sha and _sha256_file(final_path) == expected_sha:
        _verify_manifest_conflict_report(store, manifest, expected_sha)
        manifest["status"] = "completed"
        manifest["rows"] = rows
        try:
            _write_manifest(staging_dir, manifest)
        except Exception as exc:
            raise SyncError(
                f"namechange 正式表已提交，摘要待恢复: rows={rows}, sha256={expected_sha}, {exc}"
            ) from exc
        return rows
    if manifest.get("as_of") != date.today().strftime("%Y%m%d"):
        raise SyncError("namechange prepared 快照日期不同，请显式清理后重新同步")
    prepared_path = _prepared_path(staging_dir)
    if not prepared_path.exists():
        raise SyncError("namechange prepared 文件缺失，请显式清理后重新同步")
    if expected_sha and _sha256_file(prepared_path) != expected_sha:
        raise SyncError("namechange prepared 文件校验失败，请显式清理后重新同步")
    _verify_manifest_conflict_report(store, manifest, expected_sha)
    _commit_prepared(store, prepared_path)
    manifest["status"] = "completed"
    manifest["rows"] = rows
    try:
        _write_manifest(staging_dir, manifest)
    except Exception as exc:
        raise SyncError(f"namechange 正式表已提交，摘要待恢复: rows={rows}, sha256={expected_sha}, {exc}") from exc
    return rows


def _reject_stale_unfinished_manifest(manifest: dict | None, as_of: str) -> None:
    if not manifest or manifest.get("status") in {"completed", "prepared"}:
        return
    if manifest.get("as_of") != as_of:
        raise SyncError("namechange 暂存快照日期不同，请显式清理后重新同步")


def _load_target_codes(client: TushareClient, store: DataStore) -> list[str]:
    codes: set[str] = set()
    listed_codes: set[str] = set()
    for status in STATUSES:
        for exchange in EXCHANGES:
            df = client.fetch_stock_basic_history(list_status=status, exchange=exchange)
            if len(df) >= TUSHARE_STOCK_BASIC_LIMIT:
                raise SyncError(
                    f"stock_basic {status}/{exchange} 命中 {TUSHARE_STOCK_BASIC_LIMIT} 上限，须细分后再同步"
                )
            if "ts_code" not in df.columns:
                raise SyncError(f"stock_basic {status}/{exchange} 缺 ts_code 字段")
            exchange_codes = [code for code in df["ts_code"].dropna().astype(str).tolist() if is_a_share(code)]
            if status == "L":
                listed_codes.update(exchange_codes)
            codes.update(exchange_codes)
    if not listed_codes:
        raise SyncError("stock_basic L 基础名单为空")
    codes.update(_load_local_table_codes(store, "stock_basic"))
    codes.update(_load_local_table_codes(store, "daily"))
    if not codes:
        raise SyncError("namechange 目标代码为空")
    return sorted(codes)


def _load_local_table_codes(store: DataStore, table: str) -> set[str]:
    table_dir = store.data_dir / table
    if not table_dir.exists() or not any(table_dir.glob("*.parquet")):
        return set()
    parquet_glob = str(table_dir / "*.parquet")
    df = store._conn.execute(
        f"SELECT DISTINCT ts_code FROM read_parquet('{parquet_glob}', union_by_name=true)"
    ).df()
    return {code for code in df["ts_code"].dropna().astype(str).tolist() if is_a_share(code)}


def _load_or_start_manifest(
    staging_dir: Path,
    manifest: dict | None,
    as_of: str,
    target_codes: list[str],
) -> dict:
    if manifest is None:
        return _new_manifest(as_of, target_codes)
    if manifest.get("status") == "completed":
        _reset_completed_snapshot(staging_dir)
        return _new_manifest(as_of, target_codes)
    if manifest.get("target_codes") != target_codes:
        raise SyncError("namechange 暂存目标代码集合变化，请显式清理后重新同步")
    return manifest


def _new_manifest(as_of: str, target_codes: list[str]) -> dict:
    return {
        "version": MANIFEST_VERSION,
        "as_of": as_of,
        "target_codes": target_codes,
        "completed": [],
        "status": "running",
        "total_codes": len(target_codes),
        "rows": 0,
        "warnings": [],
        "quality_status": "clean",
        "conflict_count": 0,
        "conflict_code_count": 0,
    }


def _reset_completed_snapshot(staging_dir: Path) -> None:
    allowed = {".lock", "manifest.json", ".manifest.json.tmp", PREPARED_DIR_NAME}
    for path in staging_dir.iterdir():
        if path.name in allowed:
            continue
        if path.is_file() and path.suffix == ".parquet" and _is_checkpoint_name(path.name):
            path.unlink()
            continue
        raise SyncError(f"namechange 未知暂存目录布局: {path.name}")
    prepared_dir = staging_dir / PREPARED_DIR_NAME
    if prepared_dir.exists():
        for path in prepared_dir.iterdir():
            if path.name in {FINAL_FILE_NAME, f".{FINAL_FILE_NAME}.tmp"}:
                if path.is_file():
                    path.unlink()
                    continue
            raise SyncError(f"namechange 未知暂存目录布局: {PREPARED_DIR_NAME}/{path.name}")
        prepared_dir.rmdir()
    manifest_path = staging_dir / "manifest.json"
    if manifest_path.exists():
        manifest_path.unlink()


def _is_checkpoint_name(name: str) -> bool:
    stem = name.removesuffix(".parquet")
    if stem == name:
        return False
    parts = stem.split("_")
    if len(parts) != 2:
        return False
    return is_a_share(f"{parts[0]}.{parts[1]}")


def _validate_single_stock_frame(ts_code: str, frame: pd.DataFrame) -> pd.DataFrame:
    if frame.empty:
        raise StoreError(f"namechange empty history: {ts_code}")
    normalized, _, _ = inspect_namechange(frame)
    actual_codes = set(normalized["ts_code"].dropna().astype(str).tolist())
    if actual_codes != {ts_code}:
        sample = ", ".join(sorted(actual_codes)[:5]) or "-"
        raise StoreError(f"namechange response code mismatch: requested={ts_code}, actual={sample}")
    return normalized


def _checkpoint_path(staging_dir: Path, ts_code: str) -> Path:
    if not is_a_share(ts_code):
        raise StoreError(f"namechange invalid ts_code: {ts_code}")
    return staging_dir / f"{ts_code.replace('.', '_')}.parquet"


def _atomic_write_parquet(frame: pd.DataFrame, final_path: Path) -> None:
    temporary_path = final_path.with_name(f".{final_path.name}.tmp")
    try:
        frame.to_parquet(temporary_path, index=False)
        os.replace(temporary_path, final_path)
    except Exception as exc:
        if temporary_path.exists():
            temporary_path.unlink()
        raise StoreError(f"Failed to write namechange parquet: {exc}") from exc


def _write_manifest(staging_dir: Path, manifest: dict) -> None:
    manifest_path = staging_dir / "manifest.json"
    temporary_path = staging_dir / ".manifest.json.tmp"
    with open(temporary_path, "w", encoding="utf-8") as f:
        json.dump(manifest, f, ensure_ascii=False, indent=2)
    os.replace(temporary_path, manifest_path)


def _mark_failed(staging_dir: Path, manifest: dict, completed: set[str], error: str) -> None:
    if manifest.get("status") == "prepared":
        return
    manifest["completed"] = sorted(completed)
    manifest["status"] = "failed"
    manifest["last_error"] = _truncate(error)
    _write_manifest(staging_dir, manifest)


def _load_completed_checkpoints(staging_dir: Path, target_codes: list[str]) -> pd.DataFrame:
    frames = []
    missing = []
    for ts_code in target_codes:
        path = _checkpoint_path(staging_dir, ts_code)
        if not path.exists():
            missing.append(ts_code)
            continue
        frames.append(pd.read_parquet(path))
    if missing:
        raise SyncError(f"namechange checkpoint missing: {', '.join(missing[:5])}")
    if not frames:
        raise SyncError("namechange checkpoint empty")
    return pd.concat(frames, ignore_index=True)


def _prepare_final(staging_dir: Path, frame: pd.DataFrame) -> Path:
    prepared_path = _prepared_path(staging_dir)
    prepared_path.parent.mkdir(parents=True, exist_ok=True)
    _atomic_write_parquet(frame.loc[:, NAMECHANGE_COLUMNS], prepared_path)
    return prepared_path


def _write_conflict_report(
    store: DataStore,
    raw_sha256: str,
    as_of: str,
    total_codes: int,
    frame: pd.DataFrame,
    conflicts: list[dict],
) -> str:
    conflict_code_count = len({str(item.get("ts_code")) for item in conflicts})
    report = {
        "schema_version": CONFLICT_SCHEMA_VERSION,
        "as_of": as_of,
        "raw_sha256": raw_sha256,
        "total_codes": total_codes,
        "rows": len(frame),
        "conflict_count": len(conflicts),
        "conflict_code_count": conflict_code_count,
        "conflicts": conflicts,
    }
    relative_path = f"{CONFLICT_DIR_NAME}/{raw_sha256}.json"
    report_dir = store.data_dir / CONFLICT_DIR_NAME
    report_dir.mkdir(parents=True, exist_ok=True)
    report_path = report_dir / f"{raw_sha256}.json"
    if report_path.exists():
        try:
            with open(report_path, encoding="utf-8") as f:
                existing = json.load(f)
        except Exception as exc:
            raise SyncError(f"namechange 冲突报告读取失败: {report_path}, {exc}") from exc
        _ensure_same_conflict_report(existing, report, report_path)
        return relative_path
    temporary_path = report_path.with_name(f".{report_path.name}.tmp")
    try:
        with open(temporary_path, "w", encoding="utf-8") as f:
            json.dump(report, f, ensure_ascii=False, indent=2)
        os.replace(temporary_path, report_path)
    except Exception as exc:
        if temporary_path.exists():
            temporary_path.unlink()
        raise SyncError(f"namechange 冲突报告写入失败，正式表未提交: {exc}") from exc
    return relative_path


def _ensure_same_conflict_report(existing: dict, expected: dict, report_path: Path) -> None:
    comparable_keys = [
        "schema_version",
        "raw_sha256",
        "rows",
        "conflict_count",
        "conflict_code_count",
        "conflicts",
    ]
    for key in comparable_keys:
        if existing.get(key) != expected.get(key):
            raise SyncError(f"namechange 冲突报告已存在但内容不匹配: {report_path}")


def _verify_manifest_conflict_report(store: DataStore, manifest: dict, expected_sha: str | None) -> None:
    report = manifest.get("conflict_report")
    if not report:
        return
    report_path = store.data_dir / str(report)
    if not report_path.exists():
        raise SyncError(f"namechange 冲突报告缺失: {report}")
    try:
        with open(report_path, encoding="utf-8") as f:
            payload = json.load(f)
    except Exception as exc:
        raise SyncError(f"namechange 冲突报告读取失败: {report}, {exc}") from exc
    if expected_sha and payload.get("raw_sha256") != expected_sha:
        raise SyncError("namechange 冲突报告 raw_sha256 与 prepared_sha256 不一致")
    if int(payload.get("rows", -1)) != int(manifest.get("prepared_rows", manifest.get("rows", -2))):
        raise SyncError("namechange 冲突报告 rows 与 manifest 不一致")
    if "conflict_count" in manifest and int(payload.get("conflict_count", -1)) != int(manifest.get("conflict_count", -2)):
        raise SyncError("namechange 冲突报告 conflict_count 与 manifest 不一致")
    if "conflict_code_count" in manifest and int(payload.get("conflict_code_count", -1)) != int(manifest.get("conflict_code_count", -2)):
        raise SyncError("namechange 冲突报告 conflict_code_count 与 manifest 不一致")


def _prepared_path(staging_dir: Path) -> Path:
    return staging_dir / PREPARED_DIR_NAME / FINAL_FILE_NAME


def _commit_prepared(store: DataStore, prepared_path: Path) -> None:
    table_dir = store.data_dir / "namechange"
    table_dir.mkdir(parents=True, exist_ok=True)
    final_path = table_dir / FINAL_FILE_NAME
    try:
        os.replace(prepared_path, final_path)
    except Exception as exc:
        raise SyncError(f"namechange 提交前失败，正式表保持不变: {exc}") from exc


def _sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _truncate(text: str, limit: int = 500) -> str:
    return text[:limit]
