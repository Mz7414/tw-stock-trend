"""美股領先對標池抓取器（Yahoo Finance 公開 JSON，免費零金鑰，內建 6 小時快取）。

追蹤台股 12 大超級主線對應的美股領頭羊（NVDA、MU、AVGO、COHR、GEV、AMAT、ZIM 等），
計算各檔 20/60 日報酬率、是否站上 60MA/200MA 與距一年新高比例，作為台股主線的「源頭水脈」外部硬指標。
任何抓取失敗的標的皆明確標記 N/A，絕不捏造數據。
"""

from __future__ import annotations

import datetime
import json
import logging
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path
from typing import Any, Dict, List, Optional

import requests

from src.utils.config_loader import resolve_path

YAHOO_1Y_URL = "https://query1.finance.yahoo.com/v8/finance/chart/{symbol}?range=1y&interval=1d"
DEFAULT_UA = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36"}

# 台股 themes.yaml 主題 <-> 美股領先對標池對照
DEFAULT_THEME_US_PEERS: Dict[str, List[Dict[str, str]]] = {
    "AI伺服器與組裝": [
        {"symbol": "NVDA", "name": "輝達"},
        {"symbol": "AVGO", "name": "博通"},
        {"symbol": "SMCI", "name": "美超微"},
        {"symbol": "TSM", "name": "台積電ADR"},
    ],
    "散熱模組": [
        {"symbol": "VRT", "name": "Vertiv 液冷"},
        {"symbol": "MOD", "name": "Modine 散熱"},
        {"symbol": "NVDA", "name": "輝達"},
    ],
    "矽光子_CPO": [
        {"symbol": "COHR", "name": "Coherent 光通訊"},
        {"symbol": "LITE", "name": "Lumentum 光通訊"},
        {"symbol": "FN", "name": "Fabrinet 光模組"},
        {"symbol": "MRVL", "name": "邁威爾"},
    ],
    "記憶體": [
        {"symbol": "MU", "name": "美光 Micron"},
        {"symbol": "WDC", "name": "威騰 WD"},
        {"symbol": "STX", "name": "希捷 Seagate"},
    ],
    "重電與綠能電網": [
        {"symbol": "GEV", "name": "GE Vernova 電力"},
        {"symbol": "ETN", "name": "Eaton 電網"},
        {"symbol": "VST", "name": "Vistra 電力"},
    ],
    "半導體設備_CoWoS": [
        {"symbol": "AMAT", "name": "應用材料"},
        {"symbol": "LRCX", "name": "科林研發"},
        {"symbol": "ASML", "name": "艾司摩爾"},
        {"symbol": "KLAC", "name": "科磊"},
    ],
    "BBU與不斷電系統": [
        {"symbol": "VRT", "name": "Vertiv 電源"},
        {"symbol": "ETN", "name": "Eaton 不斷電"},
        {"symbol": "TSLA", "name": "特斯拉儲能"},
    ],
    "PCB與CCL銅箔基板": [
        {"symbol": "ANET", "name": "Arista 交換器"},
        {"symbol": "AVGO", "name": "博通"},
        {"symbol": "NVDA", "name": "輝達"},
    ],
    "資安與軟體雲端": [
        {"symbol": "CRWD", "name": "CrowdStrike"},
        {"symbol": "PANW", "name": "Palo Alto"},
        {"symbol": "PLTR", "name": "Palantir"},
    ],
    "貨櫃與散裝航運": [
        {"symbol": "ZIM", "name": "以星航運"},
        {"symbol": "MATX", "name": "美森航運"},
        {"symbol": "BDRY", "name": "散裝運價ETF"},
    ],
    "機器人與自動化": [
        {"symbol": "ISRG", "name": "直覺手術"},
        {"symbol": "TER", "name": "泰瑞達"},
        {"symbol": "SYM", "name": "Symbotic"},
    ],
    "軍工與航太": [
        {"symbol": "LMT", "name": "洛克希德馬丁"},
        {"symbol": "RTX", "name": "雷神"},
        {"symbol": "NOC", "name": "諾斯洛普"},
    ],
}


def _sma(values: List[float], n: int) -> Optional[float]:
    if len(values) < n:
        return None
    return sum(values[-n:]) / float(n)


class USPeersClient:
    """抓取並彙整美股領先對標股近一年日 K 動能與均線位階。"""

    def __init__(
        self,
        cache_path: str = "data/us_peers_cache.json",
        ttl_hours: float = 6.0,
        timeout: int = 12,
        logger: Optional[logging.Logger] = None,
    ) -> None:
        self.cache_path = resolve_path(cache_path)
        self.ttl_hours = ttl_hours
        self.timeout = timeout
        self.logger = logger or logging.getLogger("tw4d.us_peers")

    def _fetch_one(self, symbol: str) -> Dict[str, Any]:
        url = YAHOO_1Y_URL.format(symbol=symbol)
        try:
            resp = requests.get(url, headers=DEFAULT_UA, timeout=self.timeout)
            if resp.status_code != 200:
                return {"symbol": symbol, "ok": False, "error": f"HTTP {resp.status_code}"}
            data = resp.json()
            res = ((data.get("chart") or {}).get("result") or [None])[0]
            if not res:
                return {"symbol": symbol, "ok": False, "error": "無回傳資料"}

            ts_list = res.get("timestamp") or []
            quote = (((res.get("indicators") or {}).get("quote") or [{}])[0]) or {}
            raw_closes = quote.get("close") or []
            closes: List[float] = []
            last_ts: Optional[int] = None
            for ts, c in zip(ts_list, raw_closes):
                if c is not None and float(c) > 0:
                    closes.append(float(c))
                    last_ts = int(ts)

            if len(closes) < 25:
                return {"symbol": symbol, "ok": False, "error": f"有效日K僅 {len(closes)} 筆"}

            cur = closes[-1]
            prev = closes[-2]
            chg_1d = round((cur / prev - 1.0) * 100.0, 2) if prev > 0 else None
            ret_20d = round((cur / closes[-21] - 1.0) * 100.0, 2) if len(closes) >= 21 else None
            ret_60d = round((cur / closes[-61] - 1.0) * 100.0, 2) if len(closes) >= 61 else None
            ma60 = _sma(closes, 60)
            ma200 = _sma(closes, 200)
            hi52 = max(closes[-252:]) if closes else cur
            near_52w = round((cur / hi52) * 100.0, 1) if hi52 > 0 else None
            trade_date = (
                datetime.datetime.fromtimestamp(last_ts, tz=datetime.timezone.utc).strftime("%Y-%m-%d")
                if last_ts
                else ""
            )

            return {
                "symbol": symbol,
                "ok": True,
                "trade_date": trade_date,
                "close": round(cur, 2),
                "chg_1d_pct": chg_1d,
                "ret_20d_pct": ret_20d,
                "ret_60d_pct": ret_60d,
                "ma60": round(ma60, 2) if ma60 is not None else None,
                "ma200": round(ma200, 2) if ma200 is not None else None,
                "above_60ma": (cur >= ma60) if ma60 is not None else None,
                "above_200ma": (cur >= ma200) if ma200 is not None else None,
                "near_52w_pct": near_52w,
            }
        except Exception as exc:
            self.logger.warning("抓取美股 %s 失敗：%s", symbol, exc)
            return {"symbol": symbol, "ok": False, "error": str(exc)[:100]}

    def get_snapshot(
        self,
        theme_peers: Optional[Dict[str, List[Dict[str, str]]]] = None,
        force_refresh: bool = False,
    ) -> Dict[str, Any]:
        """取得所有主題對應美股領先對標快照（優先讀快取，逾期或強制刷新才抓取）。"""
        mapping = theme_peers or DEFAULT_THEME_US_PEERS

        if not force_refresh and self.cache_path.exists():
            try:
                cached = json.loads(self.cache_path.read_text(encoding="utf-8"))
                fetched_at = float(cached.get("_fetched_at") or 0.0)
                if (time.time() - fetched_at) < self.ttl_hours * 3600.0 and cached.get("by_theme"):
                    return cached
            except Exception:
                pass

        unique_symbols: Dict[str, str] = {}
        for peers in mapping.values():
            for p in peers:
                unique_symbols[p["symbol"]] = p.get("name") or p["symbol"]

        raw_quotes: Dict[str, Dict[str, Any]] = {}
        with ThreadPoolExecutor(max_workers=8) as ex:
            futs = {ex.submit(self._fetch_one, sym): sym for sym in unique_symbols}
            for fut in as_completed(futs):
                sym = futs[fut]
                q = fut.result()
                q["name"] = unique_symbols[sym]
                raw_quotes[sym] = q

        by_theme: Dict[str, Dict[str, Any]] = {}
        for theme_name, peers in mapping.items():
            items: List[Dict[str, Any]] = []
            valid_items: List[Dict[str, Any]] = []
            for p in peers:
                q = dict(raw_quotes.get(p["symbol"]) or {"symbol": p["symbol"], "ok": False})
                q["name"] = p.get("name") or q.get("name") or p["symbol"]
                items.append(q)
                if q.get("ok"):
                    valid_items.append(q)

            if not valid_items:
                by_theme[theme_name] = {
                    "theme_name": theme_name,
                    "peers": items,
                    "valid_count": 0,
                    "avg_ret_20d": None,
                    "avg_ret_60d": None,
                    "pct_above_60ma": None,
                    "pct_above_200ma": None,
                    "us_score_20": 0,
                    "status": "N/A（美股資料抓取失敗）",
                    "status_code": "NA",
                }
                continue

            r20s = [float(x["ret_20d_pct"]) for x in valid_items if x.get("ret_20d_pct") is not None]
            r60s = [float(x["ret_60d_pct"]) for x in valid_items if x.get("ret_60d_pct") is not None]
            a60 = [1 for x in valid_items if x.get("above_60ma") is True]
            a200 = [1 for x in valid_items if x.get("above_200ma") is True]
            a200_den = sum(1 for x in valid_items if x.get("above_200ma") is not None)

            avg_20 = round(sum(r20s) / len(r20s), 1) if r20s else 0.0
            avg_60 = round(sum(r60s) / len(r60s), 1) if r60s else 0.0
            pct_60 = round((len(a60) / len(valid_items)) * 100.0, 0)
            pct_200 = round((len(a200) / a200_den) * 100.0, 0) if a200_den > 0 else pct_60

            # 換算外部硬指標分數（滿分 20 分；若 60 日均報酬為負，最高封頂 10 分防假強勢）
            score = 0.0
            if pct_200 >= 66:
                score += 5
            elif pct_200 >= 33:
                score += 2.5
            if pct_60 >= 66:
                score += 5
            elif pct_60 >= 33:
                score += 2.5
            if avg_60 >= 15:
                score += 6
            elif avg_60 >= 5:
                score += 4
            elif avg_60 > 0:
                score += 2
            if avg_20 >= 6:
                score += 4
            elif avg_20 > 0:
                score += 2
            if avg_60 <= 0:
                score = min(score, 10.0)
            us_score = int(round(min(20.0, max(0.0, score))))

            if us_score >= 16:
                status, code = "🔥 全球強勢領漲", "STRONG"
            elif us_score >= 10:
                status, code = "🌱 轉強萌芽", "WARMING"
            elif us_score >= 5:
                status, code = "⏸️ 震盪觀望", "NEUTRAL"
            else:
                status, code = "❄️ 弱勢轉空", "WEAK"

            by_theme[theme_name] = {
                "theme_name": theme_name,
                "peers": items,
                "valid_count": len(valid_items),
                "avg_ret_20d": avg_20,
                "avg_ret_60d": avg_60,
                "pct_above_60ma": pct_60,
                "pct_above_200ma": pct_200,
                "us_score_20": us_score,
                "status": status,
                "status_code": code,
            }

        snapshot = {
            "_fetched_at": time.time(),
            "updated_at": datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
            "quotes": raw_quotes,
            "by_theme": by_theme,
        }
        try:
            self.cache_path.parent.mkdir(parents=True, exist_ok=True)
            self.cache_path.write_text(json.dumps(snapshot, ensure_ascii=False, indent=2), encoding="utf-8")
        except Exception as exc:
            self.logger.warning("寫入美股快取失敗：%s", exc)
        return snapshot
