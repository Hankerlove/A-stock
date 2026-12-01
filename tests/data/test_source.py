from unittest.mock import MagicMock, patch

import pandas as pd
import pytest
import requests

from astock.core.exceptions import APIError
from astock.data.source.client import TushareClient


@pytest.fixture
def mock_pro():
    with patch("tushare.pro_api") as mock:
        yield mock


class TestTushareClient:
    def test_fetch_stock_basic(self, mock_pro):
        mock_instance = MagicMock()
        mock_pro.return_value = mock_instance
        mock_instance.stock_basic.return_value = pd.DataFrame({
            "ts_code": ["000001.SZ"],
            "name": ["平安银行"],
        })

        client = TushareClient(token="test-token")
        df = client.fetch_stock_basic()

        assert len(df) == 1
        mock_instance.stock_basic.assert_called_once()

    def test_fetch_trade_cal(self, mock_pro):
        mock_instance = MagicMock()
        mock_pro.return_value = mock_instance
        mock_instance.trade_cal.return_value = pd.DataFrame({
            "exchange": ["SSE"],
            "cal_date": ["20240101"],
            "is_open": ["0"],
        })

        client = TushareClient(token="test-token")
        df = client.fetch_trade_cal(exchange="SSE", start_date="20240101", end_date="20240105")

        assert len(df) == 1
        mock_instance.trade_cal.assert_called_once_with(
            exchange="SSE", start_date="20240101", end_date="20240105"
        )

    def test_fetch_daily(self, mock_pro):
        mock_instance = MagicMock()
        mock_pro.return_value = mock_instance
        mock_instance.daily.return_value = pd.DataFrame({
            "ts_code": ["000001.SZ"],
            "trade_date": ["20240102"],
            "close": [10.5],
        })

        client = TushareClient(token="test-token")
        df = client.fetch_daily(ts_code="000001.SZ", trade_date="20240102")

        assert len(df) == 1

    def test_fetch_adj_factor(self, mock_pro):
        mock_instance = MagicMock()
        mock_pro.return_value = mock_instance
        mock_instance.adj_factor.return_value = pd.DataFrame({
            "ts_code": ["000001.SZ"],
            "trade_date": ["20240102"],
            "adj_factor": [1.2],
        })

        client = TushareClient(token="test-token")
        df = client.fetch_adj_factor(trade_date="20240102")

        assert len(df) == 1

    def test_fetch_daily_basic(self, mock_pro):
        mock_instance = MagicMock()
        mock_pro.return_value = mock_instance
        mock_instance.daily_basic.return_value = pd.DataFrame({
            "ts_code": ["000001.SZ"],
            "trade_date": ["20240102"],
            "pe": [5.5],
        })

        client = TushareClient(token="test-token")
        df = client.fetch_daily_basic(trade_date="20240102")

        assert len(df) == 1

    def test_fetch_suspend_d(self, mock_pro):
        mock_instance = MagicMock()
        mock_pro.return_value = mock_instance
        mock_instance.suspend_d.return_value = pd.DataFrame({
            "ts_code": ["000003.SZ"],
            "trade_date": ["20240102"],
            "suspend_type": ["S"],
        })

        client = TushareClient(token="test-token")
        df = client.fetch_suspend_d(trade_date="20240102", suspend_type="S")

        assert len(df) == 1

    def test_retry_on_failure(self, mock_pro):
        mock_instance = MagicMock()
        mock_pro.return_value = mock_instance
        call_count = [0]

        def side_effect(*args, **kwargs):
            call_count[0] += 1
            if call_count[0] < 3:
                raise Exception("connection error")
            return pd.DataFrame({"ts_code": ["000001.SZ"]})

        mock_instance.stock_basic.side_effect = side_effect

        client = TushareClient(token="test-token")
        df = client.fetch_stock_basic()

        assert len(df) == 1
        assert call_count[0] == 3

    def test_retry_exhausted_raises_api_error(self, mock_pro):
        mock_instance = MagicMock()
        mock_pro.return_value = mock_instance
        mock_instance.stock_basic.side_effect = Exception("connection error")

        client = TushareClient(token="test-token")
        with pytest.raises(APIError, match="3 retries"):
            client.fetch_stock_basic()

    def test_fetch_namechange_uses_https_dataapi_not_sdk(self, mock_pro, monkeypatch):
        """捕获错误：新增 namechange 调用走 SDK 默认 HTTP 或未带固定安全请求参数。"""
        mock_instance = MagicMock()
        mock_pro.return_value = mock_instance
        calls = []

        class Response:
            status_code = 200

            def json(self):
                return {
                    "code": 0,
                    "msg": "",
                    "data": {
                        "fields": ["ts_code", "name", "start_date", "end_date", "ann_date", "change_reason"],
                        "items": [["000001.SZ", "平安银行", "20200101", None, "20191230", "改名"]],
                    },
                }

        def fake_post(url, **kwargs):
            calls.append((url, kwargs))
            return Response()

        monkeypatch.setattr("astock.data.source.client.requests.post", fake_post)
        monkeypatch.setattr("astock.data.source.client.time.sleep", lambda _: None)
        client = TushareClient(token="secret-token")

        df = client.fetch_namechange("000001.SZ")

        assert df.to_dict("records") == [{
            "ts_code": "000001.SZ",
            "name": "平安银行",
            "start_date": "20200101",
            "end_date": None,
            "ann_date": "20191230",
            "change_reason": "改名",
        }]
        assert calls == [("https://api.waditu.com/dataapi/namechange", {
            "json": {
                "api_name": "namechange",
                "token": "secret-token",
                "params": {"ts_code": "000001.SZ", "ts_type_name": "https://api.waditu.com/dataapi"},
                "fields": "ts_code,name,start_date,end_date,ann_date,change_reason",
            },
            "timeout": (10, 30),
            "verify": True,
            "allow_redirects": False,
        })]
        mock_instance.namechange.assert_not_called()

    def test_fetch_stock_basic_history_uses_fixed_https_endpoint_and_params(self, mock_pro, monkeypatch):
        """捕获错误：历史基础名单请求缺少 list_status/exchange 或开放任意接口名。"""
        calls = []

        class Response:
            status_code = 200

            def json(self):
                return {
                    "code": 0,
                    "msg": "",
                    "data": {
                        "fields": ["ts_code", "list_status", "exchange"],
                        "items": [["000001.SZ", "L", "SZSE"]],
                    },
                }

        monkeypatch.setattr("astock.data.source.client.requests.post", lambda url, **kwargs: calls.append((url, kwargs)) or Response())
        monkeypatch.setattr("astock.data.source.client.time.sleep", lambda _: None)
        client = TushareClient(token="secret-token")

        df = client.fetch_stock_basic_history(list_status="L", exchange="SZSE")

        assert df.to_dict("records") == [{"ts_code": "000001.SZ", "list_status": "L", "exchange": "SZSE"}]
        assert calls[0][0] == "https://api.waditu.com/dataapi/stock_basic"
        assert calls[0][1]["json"]["params"] == {
            "list_status": "L",
            "exchange": "SZSE",
            "ts_type_name": "https://api.waditu.com/dataapi",
        }

    def test_secure_dataapi_retries_temporary_network_errors_only(self, mock_pro, monkeypatch):
        """捕获错误：临时网络错误不重试，或权限/token 类 API 错误被错误重试。"""
        attempts = []

        class Response:
            status_code = 200

            def json(self):
                return {"code": 0, "msg": "", "data": {"fields": ["ts_code"], "items": [["000001.SZ"]]}}

        def flaky_post(url, **kwargs):
            attempts.append(url)
            if len(attempts) < 3:
                raise requests.exceptions.Timeout("timeout")
            return Response()

        monkeypatch.setattr("astock.data.source.client.requests.post", flaky_post)
        sleeps = []
        monkeypatch.setattr("astock.data.source.client.time.sleep", lambda seconds: sleeps.append(seconds))
        client = TushareClient(token="secret-token")

        df = client.fetch_stock_basic_history(list_status="L", exchange="SZSE")

        assert df["ts_code"].tolist() == ["000001.SZ"]
        assert len(attempts) == 3
        assert sleeps == [1.3, 2.6, 1.3]

        class DeniedResponse:
            status_code = 200

            def json(self):
                return {"code": 40203, "msg": "权限不足 token secret-token", "data": {"fields": [], "items": []}}

        denied_attempts = []
        monkeypatch.setattr(
            "astock.data.source.client.requests.post",
            lambda url, **kwargs: denied_attempts.append(url) or DeniedResponse(),
        )
        with pytest.raises(APIError, match="权限不足 token"):
            client.fetch_stock_basic_history(list_status="L", exchange="SZSE")
        assert len(denied_attempts) == 1

    def test_secure_dataapi_reports_nonzero_code_without_data_without_retry(self, mock_pro, monkeypatch):
        """捕获错误：code 非零且无 data 的权限/token/IP/频控响应被结构校验吞掉或重试。"""
        attempts = []

        class Response:
            status_code = 200

            def json(self):
                return {"code": 40203, "msg": "权限不足 token secret-token"}

        monkeypatch.setattr(
            "astock.data.source.client.requests.post",
            lambda url, **kwargs: attempts.append(url) or Response(),
        )
        monkeypatch.setattr("astock.data.source.client.time.sleep", lambda _: None)
        client = TushareClient(token="secret-token")

        with pytest.raises(APIError, match="权限不足 token") as excinfo:
            client.fetch_namechange("000001.SZ")

        assert "secret-token" not in str(excinfo.value)
        assert "<redacted>" in str(excinfo.value)
        assert len(attempts) == 1

    def test_secure_dataapi_stops_immediately_on_rate_limit_http_status(self, mock_pro, monkeypatch):
        """捕获错误：HTTP 429 限频仍被自动重试，继续冲击额度。"""
        attempts = []

        class Response:
            status_code = 429
            text = "too many requests"

            def json(self):
                return {}

        monkeypatch.setattr(
            "astock.data.source.client.requests.post",
            lambda url, **kwargs: attempts.append(url) or Response(),
        )
        monkeypatch.setattr("astock.data.source.client.time.sleep", lambda _: None)
        client = TushareClient(token="secret-token")

        with pytest.raises(APIError, match="429"):
            client.fetch_namechange("000001.SZ")

        assert len(attempts) == 1
