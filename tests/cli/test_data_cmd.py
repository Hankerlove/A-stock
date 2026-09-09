import os
from unittest.mock import MagicMock, patch

import pandas as pd
from typer.testing import CliRunner

from astock.cli.main import app
from astock.data.store.db import DataStore
from astock.data.sync.manager import SyncResult


runner = CliRunner()


def test_data_sync_accepts_namechange_and_exits_one_on_failure():
    """捕获错误：CLI 不接受第 8 表，或同步失败仍返回 exit 0。"""
    mgr = MagicMock()
    mgr.sync_table.return_value = SyncResult(
        table="namechange", mode="inc", rows=0, status="failed", error="000002.SZ bad history",
    )
    with patch("astock.cli.data_cmd._get_sync_manager", return_value=mgr):
        result = runner.invoke(app, ["data", "sync", "--table", "namechange"])

    assert result.exit_code == 1
    assert "namechange" in result.output
    assert "000002.SZ bad history" in result.output
    mgr.sync_table.assert_called_once_with("namechange", mode="inc")


def test_data_status_shows_namechange_without_latest_market_date(tmp_path, monkeypatch):
    """捕获错误：status 遗漏 namechange，或把 start_date 当行情最新日期显示。"""
    monkeypatch.chdir(tmp_path)
    data_dir = tmp_path / "data"
    store = DataStore(db_path=str(data_dir / "test.duckdb"), data_dir=str(data_dir))
    store.save("namechange", pd.DataFrame([{
        "ts_code": "000001.SZ",
        "name": "平安银行",
        "start_date": "20200101",
        "end_date": None,
        "ann_date": "20191230",
        "change_reason": "改名",
    }]), mode="append")
    (tmp_path / "config.yaml").write_text(
        f"""
tushare:
  token: dummy
storage:
  data_dir: {data_dir}
  db_path: {data_dir / 'test.duckdb'}
sync: {{}}
log: {{}}
""".strip(),
        encoding="utf-8",
    )

    result = runner.invoke(app, ["data", "status"])

    assert result.exit_code == 0
    assert "namechange" in result.output
    assert "20200101" not in result.output
    assert "-" in result.output
