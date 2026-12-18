"""共用容錯 HTTP 客戶端：支援重試、逾時、頻率節流與 SSL 設定。"""

from __future__ import annotations

import logging
import time
from typing import Any, Dict, Optional

import requests
import urllib3

DEFAULT_UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
    "AppleWebKit/537.36 (KHTML, like Gecko) "
    "Chrome/128.0.0.0 Safari/537.36"
)


class NonRetryableHttpError(RuntimeError):
    """永久性 HTTP 錯誤（如 400/401/403/404），無需重試。"""

    def __init__(self, status_code: int, url: str, body: str = "") -> None:
        self.status_code = status_code
        self.url = url
        self.body = body
        detail = f" | {body[:200]}" if body else ""
        super().__init__(f"HTTP {status_code} ({url}){detail}")


class ResilientHttpClient:
    """封裝 requests.Session，提供重試、退避與優雅錯誤處理。"""

    def __init__(
        self,
        timeout: int = 15,
        retry_times: int = 2,
        delay_sec: float = 0.35,
        verify_ssl: bool = True,
        logger: Optional[logging.Logger] = None,
    ) -> None:
        self.timeout = max(5, int(timeout))
        self.retry_times = max(0, int(retry_times))
        self.delay_sec = max(0.0, float(delay_sec))
        self.verify_ssl = bool(verify_ssl)
        self.logger = logger or logging.getLogger("tw4d.http")

        self.session = requests.Session()
        self.session.headers.update({"User-Agent": DEFAULT_UA})
        self._last_request_ts = 0.0

        if not self.verify_ssl:
            urllib3.disable_warnings(urllib3.exceptions.InsecureRequestWarning)

    def _throttle(self) -> None:
        if self.delay_sec <= 0:
            return
        elapsed = time.monotonic() - self._last_request_ts
        if elapsed < self.delay_sec:
            time.sleep(self.delay_sec - elapsed)
        self._last_request_ts = time.monotonic()

    def get(
        self,
        url: str,
        params: Optional[Dict[str, Any]] = None,
        headers: Optional[Dict[str, str]] = None,
        timeout: Optional[int] = None,
    ) -> requests.Response:
        """執行 GET 請求並自動重試；若最終失敗則拋出例外由呼叫端捕獲降級。"""
        req_timeout = timeout or self.timeout
        last_exc: Optional[Exception] = None

        for attempt in range(self.retry_times + 1):
            self._throttle()
            try:
                resp = self.session.get(
                    url,
                    params=params,
                    headers=headers,
                    timeout=req_timeout,
                    verify=self.verify_ssl,
                )
                if resp.status_code == 200:
                    return resp
                # 429 或 5xx 值得重試；4xx（如 400/401/403/404）直接回報不浪費時間重試
                if resp.status_code in (429, 500, 502, 503, 504):
                    raise RuntimeError(f"HTTP {resp.status_code} ({url})")
                raise NonRetryableHttpError(resp.status_code, url, (resp.text or "").strip())
            except NonRetryableHttpError:
                raise
            except requests.exceptions.SSLError as exc:
                # 台灣官方站台偶有中繼憑證問題，若設定 verify_ssl=True 遇到 SSL 錯則記錄並嘗試降級一次
                last_exc = exc
                self.logger.warning(
                    "SSL 驗證失敗（%s），嘗試以非驗證憑證重試一次：%s", url, exc
                )
                urllib3.disable_warnings(urllib3.exceptions.InsecureRequestWarning)
                try:
                    resp = self.session.get(
                        url,
                        params=params,
                        headers=headers,
                        timeout=req_timeout,
                        verify=False,
                    )
                    if resp.status_code == 200:
                        return resp
                    last_exc = RuntimeError(f"HTTP {resp.status_code} ({url})")
                except Exception as inner_exc:
                    last_exc = inner_exc
            except Exception as exc:
                last_exc = exc

            if attempt < self.retry_times:
                backoff = min(5.0, (attempt + 1) * 1.2)
                self.logger.warning(
                    "請求失敗（第 %d/%d 次，%.1fs 後重試）：%s -> %s",
                    attempt + 1,
                    self.retry_times + 1,
                    backoff,
                    url,
                    last_exc,
                )
                time.sleep(backoff)

        raise RuntimeError(f"HTTP 請求最終失敗（{url}）：{last_exc}") from last_exc

    def get_json(
        self,
        url: str,
        params: Optional[Dict[str, Any]] = None,
        headers: Optional[Dict[str, str]] = None,
        timeout: Optional[int] = None,
    ) -> Any:
        resp = self.get(url, params=params, headers=headers, timeout=timeout)
        try:
            return resp.json()
        except Exception as exc:
            snippet = (resp.text or "")[:160].replace("\n", " ")
            raise RuntimeError(
                f"回應非合法 JSON（{url}）：{snippet}"
            ) from exc

    def get_text(
        self,
        url: str,
        params: Optional[Dict[str, Any]] = None,
        headers: Optional[Dict[str, str]] = None,
        timeout: Optional[int] = None,
        encoding: str = "utf-8-sig",
    ) -> str:
        resp = self.get(url, params=params, headers=headers, timeout=timeout)
        resp.encoding = encoding
        return resp.text
