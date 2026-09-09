import fcntl
import hashlib
import json
import os
from datetime import date
from pathlib import Path

import pandas as pd
import pytest

from astock.core.exceptions import SyncError
from astock.data.store.db import DataStore
from astock.data.sync.namechange import sync_namechange


class FakeNamechangeClient:
    def __init__(self, listings=None, histories=None):
        self.listings = listings or {}
        self.histories = histories or {}
        self.basic_calls = []
        self.namechange_calls = []

    def fetch_stock_basic_history(self, list_status, exchange):
        self.basic_calls.append((list_status, exchange))
        return self.listings.get((list_status, exchange), pd.DataFrame(columns=["ts_code"]))

    def fetch_namechange(self, ts_code):
        self.namechange_calls.append(ts_code)
        value = self.histories[ts_code]
        if isinstance(value, Exception):
            raise value
        return value.copy()


def make_store(tmp_path):
    return DataStore(db_path=str(tmp_path / "test.duckdb"), data_dir=str(tmp_path / "data"))


def history(ts_code, name="平安银行"):
    return pd.DataFrame([{
        "ts_code": ts_code,
        "name": name,
        "start_date": "20200101",
        "end_date": None,
        "ann_date": "20191230",
        "change_reason": "改名",
    }])


def listing(*codes):
    return pd.DataFrame({"ts_code": list(codes)})


def write_manifest(staging_dir, manifest):
    staging_dir.mkdir(parents=True, exist_ok=True)
    (staging_dir / "manifest.json").write_text(json.dumps(manifest, ensure_ascii=False), encoding="utf-8")


def test_sync_merges_local_stock_basic_codes(tmp_path, monkeypatch):
    """捕获错误：目标名单只合并 daily 本地代码，遗漏本地 stock_basic。"""
    store = make_store(tmp_path)
    store.save("stock_basic", pd.DataFrame({
        "ts_code": ["000002.SZ"],
        "symbol": ["000002"],
        "name": ["万科A"],
        "list_status": ["L"],
        "list_date": ["19910129"],
        "delist_date": [None],
    }), mode="append")
    client = FakeNamechangeClient(
        listings={("L", "SZSE"): listing("000001.SZ")},
        histories={"000001.SZ": history("000001.SZ"), "000002.SZ": history("000002.SZ", "万科A")},
    )

    rows = sync_namechange(client, store)

    assert rows == 2
    assert client.namechange_calls == ["000001.SZ", "000002.SZ"]
    manifest = json.loads((store.data_dir / "_namechange_staging" / "manifest.json").read_text())
    assert manifest["quality_status"] == "clean"
    assert manifest["conflict_count"] == 0
    assert (store.data_dir / manifest["conflict_report"]).exists()


def test_existing_conflict_report_reused_across_as_of_for_same_raw_hash(tmp_path, monkeypatch):
    """捕获错误：同 raw hash 的内容寻址报告因 as_of 不同被拒绝或覆盖。"""
    store = make_store(tmp_path)
    first_client = FakeNamechangeClient(
        listings={("L", "SZSE"): listing("000001.SZ")},
        histories={"000001.SZ": history("000001.SZ")},
    )
    assert sync_namechange(first_client, store) == 1
    first_manifest = json.loads((store.data_dir / "_namechange_staging" / "manifest.json").read_text())
    report_path = store.data_dir / first_manifest["conflict_report"]
    first_report = json.loads(report_path.read_text(encoding="utf-8"))
    first_report["as_of"] = "19990101"
    report_path.write_text(json.dumps(first_report, ensure_ascii=False), encoding="utf-8")

    second_client = FakeNamechangeClient(
        listings={("L", "SZSE"): listing("000001.SZ")},
        histories={"000001.SZ": history("000001.SZ")},
    )
    assert sync_namechange(second_client, store) == 1
    second_manifest = json.loads((store.data_dir / "_namechange_staging" / "manifest.json").read_text())

    assert second_client.namechange_calls == ["000001.SZ"]
    assert second_manifest["conflict_report"] == first_manifest["conflict_report"]
    assert json.loads(report_path.read_text(encoding="utf-8"))["as_of"] == "19990101"


def test_completed_manifest_with_old_date_refreshes_before_network(tmp_path, monkeypatch):
    """捕获错误：已完成旧 manifest 被跨日拒绝，而不是作为新快照刷新。"""
    store = make_store(tmp_path)
    staging = store.data_dir / "_namechange_staging"
    write_manifest(staging, {
        "version": 1,
        "as_of": "19990101",
        "target_codes": ["600000.SH"],
        "completed": ["600000.SH"],
        "status": "completed",
        "total_codes": 1,
        "rows": 1,
        "warnings": [],
    })
    (staging / "600000_SH.parquet").write_bytes(b"stale")
    client = FakeNamechangeClient(
        listings={("L", "SZSE"): listing("000001.SZ")},
        histories={"000001.SZ": history("000001.SZ")},
    )

    assert sync_namechange(client, store) == 1
    assert client.namechange_calls == ["000001.SZ"]
    manifest = json.loads((staging / "manifest.json").read_text())
    assert manifest["status"] == "completed"
    assert manifest["target_codes"] == ["000001.SZ"]


def test_unfinished_old_manifest_refuses_before_network(tmp_path, monkeypatch):
    """捕获错误：过期未完成 manifest 在拒绝前已经请求 9 组名单或股票历史。"""
    store = make_store(tmp_path)
    staging = store.data_dir / "_namechange_staging"
    write_manifest(staging, {
        "version": 1,
        "as_of": "19990101",
        "target_codes": ["000001.SZ"],
        "completed": [],
        "status": "failed",
        "total_codes": 1,
        "rows": 0,
        "warnings": [],
    })
    client = FakeNamechangeClient(
        listings={("L", "SZSE"): listing("000001.SZ")},
        histories={"000001.SZ": history("000001.SZ")},
    )

    with pytest.raises(SyncError, match="暂存快照日期不同"):
        sync_namechange(client, store)

    assert client.basic_calls == []
    assert client.namechange_calls == []


def test_prepared_manifest_recovers_committed_table_before_network(tmp_path, monkeypatch):
    """捕获错误：提交后 manifest 写失败留下 prepared，下次仍联网重拉或跨日拒绝。"""
    store = make_store(tmp_path)
    final_dir = store.data_dir / "namechange"
    final_dir.mkdir(parents=True)
    final_path = final_dir / "namechange.parquet"
    final = history("000001.SZ")
    final.to_parquet(final_path, index=False)
    digest = hashlib.sha256(final_path.read_bytes()).hexdigest()
    staging = store.data_dir / "_namechange_staging"
    write_manifest(staging, {
        "version": 1,
        "as_of": "19990101",
        "target_codes": ["000001.SZ"],
        "completed": ["000001.SZ"],
        "status": "prepared",
        "total_codes": 1,
        "rows": 1,
        "warnings": [],
        "prepared_sha256": digest,
        "prepared_rows": 1,
    })
    client = FakeNamechangeClient(
        listings={("L", "SZSE"): listing("000002.SZ")},
        histories={"000002.SZ": history("000002.SZ", "万科A")},
    )

    assert sync_namechange(client, store) == 1
    assert client.basic_calls == []
    assert client.namechange_calls == []
    manifest = json.loads((staging / "manifest.json").read_text())
    assert manifest["status"] == "completed"
    assert manifest["rows"] == 1


def test_conflict_report_failure_keeps_old_formal_raw(tmp_path, monkeypatch):
    """捕获错误：冲突报告写失败后仍替换正式 raw，造成 raw/hash/report 不一致。"""
    store = make_store(tmp_path)
    table_dir = store.data_dir / "namechange"
    table_dir.mkdir(parents=True)
    final_path = table_dir / "namechange.parquet"
    history("000002.SZ", "旧表").to_parquet(final_path, index=False)
    before = final_path.read_bytes()

    import astock.data.sync.namechange as module

    def fail_report(*args, **kwargs):
        raise SyncError("report disk full")

    monkeypatch.setattr(module, "_write_conflict_report", fail_report)
    client = FakeNamechangeClient(
        listings={("L", "SZSE"): listing("000001.SZ")},
        histories={"000001.SZ": history("000001.SZ")},
    )

    with pytest.raises(SyncError, match="report disk full"):
        sync_namechange(client, store)

    assert final_path.read_bytes() == before
    manifest = json.loads((store.data_dir / "_namechange_staging" / "manifest.json").read_text())
    assert manifest["status"] == "failed"


def test_publish_failure_before_commit_keeps_old_file_and_prepared_manifest(tmp_path, monkeypatch):
    """捕获错误：提交点前失败替换旧正式表，或没有留下可续提交的 prepared 摘要。"""
    store = make_store(tmp_path)
    table_dir = store.data_dir / "namechange"
    table_dir.mkdir(parents=True)
    final_path = table_dir / "namechange.parquet"
    history("000002.SZ", "旧表").to_parquet(final_path, index=False)
    before = final_path.read_bytes()

    import astock.data.sync.namechange as module
    real_replace = module.os.replace

    def fail_only_final_replace(src, dst):
        if Path(dst) == final_path:
            raise OSError("commit point failed")
        return real_replace(src, dst)

    monkeypatch.setattr(module.os, "replace", fail_only_final_replace)
    client = FakeNamechangeClient(
        listings={("L", "SZSE"): listing("000001.SZ")},
        histories={"000001.SZ": history("000001.SZ")},
    )

    with pytest.raises(SyncError, match="提交前失败"):
        sync_namechange(client, store)

    assert final_path.read_bytes() == before
    manifest = json.loads((store.data_dir / "_namechange_staging" / "manifest.json").read_text())
    assert manifest["status"] == "prepared"
    assert manifest["prepared_rows"] == 1
    assert (store.data_dir / "_namechange_staging" / "prepared" / "namechange.parquet").exists()


def test_manifest_failure_after_commit_reports_committed_and_recovers_next_run(tmp_path, monkeypatch):
    """捕获错误：提交点后摘要写失败被误报未发布，且下次重复发网络请求。"""
    store = make_store(tmp_path)

    import astock.data.sync.namechange as module
    real_write_manifest = module._write_manifest
    state = {"fail_completed": True}

    def fail_completed_manifest(staging_dir, manifest):
        if state["fail_completed"] and manifest.get("status") == "completed":
            state["fail_completed"] = False
            raise OSError("manifest disk full")
        return real_write_manifest(staging_dir, manifest)

    monkeypatch.setattr(module, "_write_manifest", fail_completed_manifest)
    client = FakeNamechangeClient(
        listings={("L", "SZSE"): listing("000001.SZ")},
        histories={"000001.SZ": history("000001.SZ")},
    )

    with pytest.raises(SyncError, match="正式表已提交，摘要待恢复"):
        sync_namechange(client, store)

    assert store.table_exists("namechange")
    assert client.namechange_calls == ["000001.SZ"]

    monkeypatch.setattr(module, "_write_manifest", real_write_manifest)
    recovery_client = FakeNamechangeClient(
        listings={("L", "SZSE"): listing("000002.SZ")},
        histories={"000002.SZ": history("000002.SZ", "万科A")},
    )
    assert sync_namechange(recovery_client, store) == 1
    assert recovery_client.basic_calls == []
    assert recovery_client.namechange_calls == []


def test_committed_prepared_recovery_wraps_manifest_write_failure(tmp_path, monkeypatch):
    """捕获错误：正式 hash 已匹配但恢复 manifest 失败时抛裸异常。"""
    store = make_store(tmp_path)
    final_dir = store.data_dir / "namechange"
    final_dir.mkdir(parents=True)
    final_path = final_dir / "namechange.parquet"
    final = history("000001.SZ")
    final.to_parquet(final_path, index=False)
    staging = store.data_dir / "_namechange_staging"
    write_manifest(staging, {
        "version": 1,
        "as_of": "19990101",
        "target_codes": ["000001.SZ"],
        "completed": ["000001.SZ"],
        "status": "prepared",
        "total_codes": 1,
        "rows": 1,
        "warnings": [],
        "prepared_sha256": hashlib.sha256(final_path.read_bytes()).hexdigest(),
        "prepared_rows": 1,
    })

    import astock.data.sync.namechange as module

    def fail_completed_manifest(staging_dir, manifest):
        if manifest.get("status") == "completed":
            raise OSError("manifest disk full")
        raise AssertionError("unexpected manifest write")

    monkeypatch.setattr(module, "_write_manifest", fail_completed_manifest)
    client = FakeNamechangeClient(
        listings={("L", "SZSE"): listing("000002.SZ")},
        histories={"000002.SZ": history("000002.SZ", "万科A")},
    )

    with pytest.raises(SyncError, match="正式表已提交，摘要待恢复"):
        sync_namechange(client, store)

    assert client.basic_calls == []
    assert client.namechange_calls == []


def test_prepared_manifest_with_conflict_report_commits_before_network(tmp_path, monkeypatch):
    """捕获错误：prepared 恢复未校验/保留 conflict_report，或恢复时重新联网。"""
    store = make_store(tmp_path)
    staging = store.data_dir / "_namechange_staging"
    prepared_dir = staging / "prepared"
    prepared_dir.mkdir(parents=True)
    prepared_path = prepared_dir / "namechange.parquet"
    prepared = pd.DataFrame([
        dict(ts_code="000001.SZ", name="甲", start_date="20200101", end_date="20210101", ann_date="20191231", change_reason="其他"),
        dict(ts_code="000001.SZ", name="乙", start_date="20201231", end_date=None, ann_date="20201230", change_reason="改名"),
    ])
    prepared.to_parquet(prepared_path, index=False)
    digest = hashlib.sha256(prepared_path.read_bytes()).hexdigest()
    report_dir = store.data_dir / "namechange_conflicts"
    report_dir.mkdir(parents=True)
    (report_dir / f"{digest}.json").write_text(
        json.dumps(
            {
                "schema_version": 1,
                "as_of": date.today().strftime("%Y%m%d"),
                "raw_sha256": digest,
                "total_codes": 1,
                "rows": 2,
                "conflict_count": 1,
                "conflict_code_count": 1,
                "conflicts": [{"ts_code": "000001.SZ", "type": "overlap", "start_date": "20201231", "end_date": "20210101", "records": []}],
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )
    write_manifest(staging, {
        "version": 1,
        "as_of": date.today().strftime("%Y%m%d"),
        "target_codes": ["000001.SZ"],
        "completed": ["000001.SZ"],
        "status": "prepared",
        "total_codes": 1,
        "rows": 2,
        "warnings": [],
        "quality_status": "conflicts",
        "conflict_count": 1,
        "conflict_code_count": 1,
        "conflict_report": f"namechange_conflicts/{digest}.json",
        "prepared_sha256": digest,
        "prepared_rows": 2,
    })
    client = FakeNamechangeClient(
        listings={("L", "SZSE"): listing("000002.SZ")},
        histories={"000002.SZ": history("000002.SZ", "万科A")},
    )

    assert sync_namechange(client, store) == 2
    assert client.basic_calls == []
    assert client.namechange_calls == []
    manifest = json.loads((staging / "manifest.json").read_text())
    assert manifest["status"] == "completed"
    assert manifest["conflict_report"] == f"namechange_conflicts/{digest}.json"


def test_prepared_manifest_commits_prepared_file_before_network(tmp_path, monkeypatch):
    """捕获错误：提交点前中断后下次混入新目标请求，而不是先提交 prepared。"""
    store = make_store(tmp_path)
    staging = store.data_dir / "_namechange_staging"
    prepared_dir = staging / "prepared"
    prepared_dir.mkdir(parents=True)
    prepared_path = prepared_dir / "namechange.parquet"
    prepared = history("000001.SZ")
    prepared.to_parquet(prepared_path, index=False)
    write_manifest(staging, {
        "version": 1,
        "as_of": date.today().strftime("%Y%m%d"),
        "target_codes": ["000001.SZ"],
        "completed": ["000001.SZ"],
        "status": "prepared",
        "total_codes": 1,
        "rows": 1,
        "warnings": [],
        "prepared_sha256": hashlib.sha256(prepared_path.read_bytes()).hexdigest(),
        "prepared_rows": 1,
    })
    client = FakeNamechangeClient(
        listings={("L", "SZSE"): listing("000002.SZ")},
        histories={"000002.SZ": history("000002.SZ", "万科A")},
    )

    assert sync_namechange(client, store) == 1
    assert client.basic_calls == []
    assert client.namechange_calls == []
    assert store.load("namechange")["ts_code"].tolist() == ["000001.SZ"]


def test_sync_rejects_unknown_formal_subdir_and_staging_reset_unknown_file(tmp_path, monkeypatch):
    """捕获错误：未知正式子目录或 completed 快照重置时未知文件被递归删除。"""
    store = make_store(tmp_path)
    table_dir = store.data_dir / "namechange"
    (table_dir / "manual").mkdir(parents=True)
    client = FakeNamechangeClient(
        listings={("L", "SZSE"): listing("000001.SZ")},
        histories={"000001.SZ": history("000001.SZ")},
    )

    with pytest.raises(SyncError, match="未知正式目录布局"):
        sync_namechange(client, store)

    (table_dir / "manual").rmdir()
    table_dir.rmdir()
    staging = store.data_dir / "_namechange_staging"
    write_manifest(staging, {
        "version": 1,
        "as_of": "19990101",
        "target_codes": ["000001.SZ"],
        "completed": ["000001.SZ"],
        "status": "completed",
        "total_codes": 1,
        "rows": 1,
        "warnings": [],
    })
    (staging / "unknown.bin").write_bytes(b"do not delete")

    with pytest.raises(SyncError, match="未知暂存目录布局"):
        sync_namechange(client, store)
    assert (staging / "unknown.bin").read_bytes() == b"do not delete"


def test_sync_enumerates_all_status_exchange_pairs_and_local_daily_codes(tmp_path, monkeypatch):
    """捕获错误：远程 L/D/P * SSE/SZSE/BSE 枚举不完整，或本地 daily 额外代码漏拉。"""
    store = make_store(tmp_path)
    store.save("daily", pd.DataFrame({
        "ts_code": ["000002.SZ"],
        "trade_date": ["20240102"],
        "open": [1.0], "high": [1.0], "low": [1.0], "close": [1.0],
    }), mode="append")
    client = FakeNamechangeClient(
        listings={
            ("L", "SSE"): listing("600000.SH"),
            ("L", "SZSE"): listing("000001.SZ"),
            ("L", "BSE"): listing("430001.BJ"),
        },
        histories={
            "000001.SZ": history("000001.SZ"),
            "000002.SZ": history("000002.SZ", "万科A"),
            "430001.BJ": history("430001.BJ", "北交所A"),
            "600000.SH": history("600000.SH", "浦发银行"),
        },
    )

    rows = sync_namechange(client, store)

    assert rows == 4
    assert client.basic_calls == [
        ("L", "SSE"), ("L", "SZSE"), ("L", "BSE"),
        ("D", "SSE"), ("D", "SZSE"), ("D", "BSE"),
        ("P", "SSE"), ("P", "SZSE"), ("P", "BSE"),
    ]
    assert client.namechange_calls == ["000001.SZ", "000002.SZ", "430001.BJ", "600000.SH"]
    assert not store.table_exists("stock_basic")
    saved = store.load("namechange")
    assert saved["ts_code"].tolist() == ["000001.SZ", "000002.SZ", "430001.BJ", "600000.SH"]


def test_sync_keeps_existing_formal_parquet_bytes_when_later_stock_fails(tmp_path, monkeypatch):
    """捕获错误：部分失败时替换或删除旧正式 parquet。"""
    store = make_store(tmp_path)
    table_dir = store.data_dir / "namechange"
    table_dir.mkdir(parents=True)
    final_path = table_dir / "namechange.parquet"
    history("000001.SZ").to_parquet(final_path, index=False)
    before = final_path.read_bytes()
    client = FakeNamechangeClient(
        listings={("L", "SZSE"): listing("000001.SZ", "000002.SZ")},
        histories={"000001.SZ": history("000001.SZ"), "000002.SZ": RuntimeError("network down")},
    )

    with pytest.raises(SyncError, match="未完成"):
        sync_namechange(client, store)

    assert final_path.read_bytes() == before
    manifest = json.loads((store.data_dir / "_namechange_staging" / "manifest.json").read_text())
    assert manifest["completed"] == ["000001.SZ"]
    assert manifest["status"] == "failed"


def test_sync_resumes_only_unfinished_codes_and_refreshes_after_complete(tmp_path, monkeypatch):
    """捕获错误：断点恢复重拉已完成代码，或完整快照后下一次不刷新。"""
    store = make_store(tmp_path)
    first_client = FakeNamechangeClient(
        listings={("L", "SZSE"): listing("000001.SZ", "000002.SZ")},
        histories={"000001.SZ": history("000001.SZ"), "000002.SZ": RuntimeError("temporary")},
    )
    with pytest.raises(SyncError):
        sync_namechange(first_client, store)

    second_client = FakeNamechangeClient(
        listings={("L", "SZSE"): listing("000001.SZ", "000002.SZ")},
        histories={"000001.SZ": history("000001.SZ"), "000002.SZ": history("000002.SZ", "万科A")},
    )
    assert sync_namechange(second_client, store) == 2
    assert second_client.namechange_calls == ["000002.SZ"]

    third_client = FakeNamechangeClient(
        listings={("L", "SZSE"): listing("000001.SZ", "000002.SZ")},
        histories={"000001.SZ": history("000001.SZ"), "000002.SZ": history("000002.SZ", "万科A")},
    )
    assert sync_namechange(third_client, store) == 2
    assert third_client.namechange_calls == ["000001.SZ", "000002.SZ"]


def test_sync_final_inspection_includes_completed_checkpoints_on_resume(tmp_path, monkeypatch):
    """捕获错误：断点续跑只检查新股票，漏掉旧 checkpoint 的语义冲突报告。"""
    store = make_store(tmp_path)
    staging = store.data_dir / "_namechange_staging"
    conflict_history = pd.DataFrame([
        {
            "ts_code": "300132.SZ",
            "name": "青松股份",
            "start_date": "20101026",
            "end_date": "20260810",
            "ann_date": "20101026",
            "change_reason": "其他",
        },
        {
            "ts_code": "300132.SZ",
            "name": "诺斯贝尔",
            "start_date": "20260718",
            "end_date": None,
            "ann_date": "20260718",
            "change_reason": "其他",
        },
    ])
    _atomic_path = staging / "300132_SZ.parquet"
    staging.mkdir(parents=True)
    conflict_history.to_parquet(_atomic_path, index=False)
    write_manifest(
        staging,
        {
            "version": 1,
            "as_of": date.today().strftime("%Y%m%d"),
            "target_codes": ["000001.SZ", "300132.SZ"],
            "completed": ["300132.SZ"],
            "status": "failed",
            "total_codes": 2,
            "rows": 0,
            "warnings": [],
        },
    )
    client = FakeNamechangeClient(
        listings={("L", "SZSE"): listing("000001.SZ", "300132.SZ")},
        histories={"000001.SZ": history("000001.SZ")},
    )

    assert sync_namechange(client, store) == 3
    assert client.namechange_calls == ["000001.SZ"]
    manifest = json.loads((staging / "manifest.json").read_text())
    assert manifest["quality_status"] == "conflicts"
    assert manifest["conflict_count"] >= 1


def test_sync_continues_on_semantic_conflicts_and_writes_report(tmp_path, monkeypatch):
    """捕获错误：单股语义冲突阻断全量，或冲突报告/manifest 与 raw 快照脱节。"""
    store = make_store(tmp_path)
    conflict_history = pd.DataFrame([
        {
            "ts_code": "300132.SZ",
            "name": "青松股份",
            "start_date": "20101026",
            "end_date": "20260810",
            "ann_date": "20101026",
            "change_reason": "其他",
        },
        {
            "ts_code": "300132.SZ",
            "name": "诺斯贝尔",
            "start_date": "20260718",
            "end_date": None,
            "ann_date": "20260718",
            "change_reason": "其他",
        },
        {
            "ts_code": "300132.SZ",
            "name": "诺斯贝尔",
            "start_date": "20260811",
            "end_date": None,
            "ann_date": "20260718",
            "change_reason": "其他",
        },
    ])
    client = FakeNamechangeClient(
        listings={("L", "SZSE"): listing("000001.SZ", "300132.SZ")},
        histories={"000001.SZ": history("000001.SZ"), "300132.SZ": conflict_history},
    )

    assert sync_namechange(client, store) == 4

    saved = store.load("namechange")
    assert saved.loc[saved["ts_code"] == "300132.SZ", "name"].tolist() == ["青松股份", "诺斯贝尔", "诺斯贝尔"]
    manifest = json.loads((store.data_dir / "_namechange_staging" / "manifest.json").read_text())
    assert manifest["status"] == "completed"
    assert manifest["quality_status"] == "conflicts"
    assert manifest["conflict_count"] >= 2
    assert manifest["conflict_code_count"] == 1
    report_path = store.data_dir / manifest["conflict_report"]
    report = json.loads(report_path.read_text(encoding="utf-8"))
    assert report["raw_sha256"] == manifest["prepared_sha256"]
    assert report["rows"] == 4
    assert report["conflict_count"] == manifest["conflict_count"]
    assert {issue["type"] for issue in report["conflicts"]} >= {"overlap", "open_ended_middle"}
    assert all("records" in issue and issue["records"] for issue in report["conflicts"])


def test_sync_rejects_bad_per_stock_data_without_marking_complete(tmp_path, monkeypatch):
    """捕获错误：空响应、坏 schema、错误 ts_code 被记为 completed。"""
    store = make_store(tmp_path)
    client = FakeNamechangeClient(
        listings={("L", "SZSE"): listing("000001.SZ", "000002.SZ", "000003.SZ")},
        histories={
            "000001.SZ": pd.DataFrame(),
            "000002.SZ": pd.DataFrame([{"ts_code": "000002.SZ", "name": "万科A"}]),
            "000003.SZ": history("999999.SH"),
        },
    )

    with pytest.raises(SyncError):
        sync_namechange(client, store)

    manifest = json.loads((store.data_dir / "_namechange_staging" / "manifest.json").read_text())
    assert manifest["completed"] == []
    assert not store.table_exists("namechange")


def test_sync_rejects_duplicate_process_lock(tmp_path, monkeypatch):
    """捕获错误：两个进程同时发布同一暂存目录。"""
    store = make_store(tmp_path)
    staging = store.data_dir / "_namechange_staging"
    staging.mkdir(parents=True)
    lock_path = staging / ".lock"
    with open(lock_path, "w") as lock_file:
        fcntl.flock(lock_file.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        client = FakeNamechangeClient(
            listings={("L", "SZSE"): listing("000001.SZ")},
            histories={"000001.SZ": history("000001.SZ")},
        )
        with pytest.raises(SyncError, match="另一个 namechange 同步正在运行"):
            sync_namechange(client, store)
        fcntl.flock(lock_file.fileno(), fcntl.LOCK_UN)


def test_sync_rejects_unknown_formal_directory_layout(tmp_path, monkeypatch):
    """捕获错误：正式目录存在未知 parquet 布局时仍然发布，可能覆盖人工/旧布局。"""
    store = make_store(tmp_path)
    table_dir = store.data_dir / "namechange"
    table_dir.mkdir(parents=True)
    history("000001.SZ").to_parquet(table_dir / "unexpected.parquet", index=False)
    client = FakeNamechangeClient(
        listings={("L", "SZSE"): listing("000001.SZ")},
        histories={"000001.SZ": history("000001.SZ")},
    )

    with pytest.raises(SyncError, match="未知正式目录布局"):
        sync_namechange(client, store)


def test_sync_rejects_empty_required_listed_universe(tmp_path, monkeypatch):
    """捕获错误：L 状态整体基础名单为空仍继续发布。"""
    store = make_store(tmp_path)
    client = FakeNamechangeClient(listings={}, histories={})

    with pytest.raises(SyncError, match="基础名单为空"):
        sync_namechange(client, store)


def test_sync_rejects_truncated_stock_basic_listing(tmp_path, monkeypatch):
    """捕获错误：stock_basic 命中 6000 上限仍发布不完整名单。"""
    store = make_store(tmp_path)
    codes = [f"{i:06d}.SZ" for i in range(6000)]
    client = FakeNamechangeClient(
        listings={("L", "SSE"): listing("600000.SH"), ("L", "SZSE"): listing(*codes)},
        histories={},
    )

    with pytest.raises(SyncError, match="6000"):
        sync_namechange(client, store)
