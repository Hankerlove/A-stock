import time
from typing import Any

import pandas as pd
import requests
import tushare as ts

from astock.core.exceptions import APIError


class TushareClient:
    """Client for fetching data from Tushare API with retry logic."""

    _DATAAPI_BASE = "https://api.waditu.com/dataapi"
    _ALLOWED_SECURE_APIS = {"namechange", "stock_basic"}
    _NO_RETRY_ERROR_KEYWORDS = ("权限", "token", "Token", "TOKEN", "IP", "ip", "频", "limit", "积分", "401", "403", "429")
    _MAX_ERROR_TEXT = 500

    def __init__(self, token: str):
        self.token = token
        self._pro = ts.pro_api(token)

    def _retry(self, func, *args, max_retries: int = 3, delay: int = 5, **kwargs):
        """Call func with retry and exponential backoff."""
        last_exc = None
        for attempt in range(max_retries):
            try:
                return func(*args, **kwargs)
            except Exception as e:
                last_exc = e
                if attempt < max_retries - 1:
                    wait = delay * (2 ** attempt)
                    time.sleep(wait)
        raise APIError(
            f"API call failed after {max_retries} retries: {last_exc}"
        )

    def _secure_dataapi_request(
        self,
        api_name: str,
        params: dict[str, Any],
        fields: str,
        min_interval_seconds: float,
    ) -> pd.DataFrame:
        """Call the fixed HTTPS Tushare dataapi endpoint for new APIs only."""
        if api_name not in self._ALLOWED_SECURE_APIS:
            raise APIError(f"Unsupported secure dataapi: {api_name}")

        request_params = dict(params)
        request_params["ts_type_name"] = self._DATAAPI_BASE
        payload = {
            "api_name": api_name,
            "token": self.token,
            "params": request_params,
            "fields": fields,
        }
        url = f"{self._DATAAPI_BASE}/{api_name}"
        last_exc: Exception | None = None
        for attempt in range(3):
            try:
                if attempt > 0:
                    time.sleep(min_interval_seconds * (2 ** (attempt - 1)))
                response = requests.post(
                    url,
                    json=payload,
                    timeout=(10, 30),
                    verify=True,
                    allow_redirects=False,
                )
                if response.status_code != 200:
                    raise APIError(
                        f"Tushare dataapi HTTP {response.status_code}: {self._redact_error_text(getattr(response, 'text', ''))}",
                        status_code=response.status_code,
                    )
                data = response.json()
                self._validate_dataapi_json(data)
                if data.get("code") != 0:
                    msg = self._redact_error_text(str(data.get("msg", "")))
                    raise APIError(f"Tushare dataapi {api_name} error {data.get('code')}: {msg}")
                payload_data = data["data"]
                frame = pd.DataFrame(payload_data["items"], columns=payload_data["fields"])
                time.sleep(min_interval_seconds)
                return frame
            except APIError as exc:
                if self._is_non_retryable_api_error(str(exc)):
                    raise
                last_exc = exc
                if attempt == 2:
                    break
            except (requests.exceptions.Timeout, requests.exceptions.ConnectionError) as exc:
                last_exc = exc
                if attempt == 2:
                    break
            except requests.exceptions.RequestException as exc:
                last_exc = exc
                break
            except ValueError as exc:
                raise APIError(f"Tushare dataapi invalid JSON: {self._redact_error_text(str(exc))}") from exc
        raise APIError(f"Tushare dataapi {api_name} failed after 3 retries: {self._redact_error_text(str(last_exc))}")

    def _validate_dataapi_json(self, data: Any) -> None:
        if not isinstance(data, dict):
            raise APIError("Tushare dataapi invalid response: root is not object")
        if "code" not in data:
            raise APIError("Tushare dataapi invalid response: missing code")
        if data.get("code") != 0:
            return
        if "data" not in data:
            raise APIError("Tushare dataapi invalid response: missing data")
        payload = data["data"]
        if not isinstance(payload, dict):
            raise APIError("Tushare dataapi invalid response: data is not object")
        fields = payload.get("fields")
        items = payload.get("items")
        if not isinstance(fields, list) or not all(isinstance(col, str) for col in fields):
            raise APIError("Tushare dataapi invalid response: invalid fields")
        if not isinstance(items, list):
            raise APIError("Tushare dataapi invalid response: invalid items")
        width = len(fields)
        for item in items:
            if not isinstance(item, list) or len(item) != width:
                raise APIError("Tushare dataapi invalid response: item width mismatch")

    def _is_non_retryable_api_error(self, message: str) -> bool:
        return any(keyword in message for keyword in self._NO_RETRY_ERROR_KEYWORDS)

    def _redact_error_text(self, text: str) -> str:
        redacted = text.replace(self.token, "<redacted>") if self.token else text
        return redacted[:self._MAX_ERROR_TEXT]

    def fetch_stock_basic(self, list_status: str = "L") -> pd.DataFrame:
        return self._retry(
            self._pro.stock_basic,
            list_status=list_status,
            fields="ts_code,symbol,name,area,industry,fullname,enname,cnspell,"
                   "market,exchange,curr_type,list_status,list_date,delist_date,"
                   "is_hs,act_name,act_ent_type",
        )

    def fetch_stock_basic_history(self, list_status: str, exchange: str) -> pd.DataFrame:
        return self._secure_dataapi_request(
            "stock_basic",
            params={"list_status": list_status, "exchange": exchange},
            fields="ts_code,list_status,exchange",
            min_interval_seconds=1.3,
        )

    def fetch_namechange(self, ts_code: str) -> pd.DataFrame:
        return self._secure_dataapi_request(
            "namechange",
            params={"ts_code": ts_code},
            fields="ts_code,name,start_date,end_date,ann_date,change_reason",
            min_interval_seconds=0.4,
        )

    def fetch_trade_cal(
        self,
        exchange: str = "SSE",
        start_date: str | None = None,
        end_date: str | None = None,
    ) -> pd.DataFrame:
        return self._retry(
            self._pro.trade_cal,
            exchange=exchange,
            start_date=start_date,
            end_date=end_date,
        )

    def fetch_daily(
        self,
        ts_code: str = "",
        trade_date: str | None = None,
        start_date: str | None = None,
        end_date: str | None = None,
    ) -> pd.DataFrame:
        return self._retry(
            self._pro.daily,
            ts_code=ts_code,
            trade_date=trade_date,
            start_date=start_date,
            end_date=end_date,
        )

    def fetch_adj_factor(
        self,
        ts_code: str = "",
        trade_date: str | None = None,
        start_date: str | None = None,
        end_date: str | None = None,
    ) -> pd.DataFrame:
        return self._retry(
            self._pro.adj_factor,
            ts_code=ts_code,
            trade_date=trade_date,
            start_date=start_date,
            end_date=end_date,
        )

    def fetch_daily_basic(
        self,
        ts_code: str = "",
        trade_date: str | None = None,
        start_date: str | None = None,
        end_date: str | None = None,
    ) -> pd.DataFrame:
        return self._retry(
            self._pro.daily_basic,
            ts_code=ts_code,
            trade_date=trade_date,
            start_date=start_date,
            end_date=end_date,
        )

    def fetch_suspend_d(
        self,
        ts_code: str = "",
        trade_date: str | None = None,
        start_date: str | None = None,
        end_date: str | None = None,
        suspend_type: str | None = None,
    ) -> pd.DataFrame:
        return self._retry(
            self._pro.suspend_d,
            ts_code=ts_code,
            trade_date=trade_date,
            start_date=start_date,
            end_date=end_date,
            suspend_type=suspend_type,
        )
