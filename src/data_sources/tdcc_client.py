"""TDCC 臺灣集中保管結算所 — 每週全市場集保股權分散表開放資料客戶端。

單一 HTTP 請求即可取得全體上市櫃最新一週 1–17 級股權分散表，
無需消耗 FinMind API 額度逐檔查詢。
"""

from __future__ import annotations

import csv
import io
import logging
from collections import defaultdict
from typing import Any, Dict, List, Optional

from src.data_sources.http_client import ResilientHttpClient
from src.utils.cleaner import normalize_ticker, parse_float, parse_int, parse_tw_date

TDCC_OPENDATA_CSV_URL = "https://smart.tdcc.com.tw/opendata/getOD.ashx?id=1-5"

# TDCC 官方持股分級編碼（1–15 為股數區間，16 為差異數調整，17 為合計）：
# 1: 1-999股, 2: 1,000-5,000股, 3: 5,001-10,000股  => 10 張以下 = {1, 2, 3}
# 4: 10,001-15,000股, 5: 15,001-20,000股           => 20 張以下 = {1, 2, 3, 4, 5}
# 12: 400,001-600,000股, 13: 600,001-800,000股,
# 14: 800,001-1,000,000股, 15: 1,000,001股以上      => 400 張以上 = {12, 13, 14, 15}
RETAIL10_LEVELS = {1, 2, 3}
RETAIL20_LEVELS = {1, 2, 3, 4, 5}
BIG400_LEVELS = {12, 13, 14, 15}
TOTAL_LEVEL = 17


class TdccClient:
    """下載並彙總最新一週全市場集保股權分散資料。"""

    def __init__(
        self,
        http: ResilientHttpClient,
        logger: Optional[logging.Logger] = None,
    ) -> None:
        self.http = http
        self.logger = logger or logging.getLogger("tw4d.tdcc")

    def fetch_latest_all(self) -> List[Dict[str, Any]]:
        """下載最新全市場集保 CSV，依股票彙總 400 張大戶、10 張與 20 張散戶比例。"""
        text = self.http.get_text(TDCC_OPENDATA_CSV_URL, timeout=30, encoding="utf-8-sig")
        reader = csv.DictReader(io.StringIO(text))

        agg_map: Dict[tuple[str, str], Dict[str, Any]] = defaultdict(
            lambda: {
                "total_holders": None,
                "total_shares": None,
                "big400_shares": 0,
                "big400_pct": 0.0,
                "retail10_shares": 0,
                "retail10_pct": 0.0,
                "retail20_shares": 0,
                "retail20_pct": 0.0,
            }
        )

        for raw_row in reader:
            row = {(k or "").strip(): (v or "").strip() for k, v in raw_row.items()}
            data_date = parse_tw_date(row.get("資料日期"))
            ticker = normalize_ticker(row.get("證券代號"))
            level = parse_int(row.get("持股分級"))
            if not data_date or not ticker or level is None:
                continue

            holders = parse_int(row.get("人數")) or 0
            shares = parse_int(row.get("股數")) or 0
            pct = parse_float(row.get("占集保庫存數比例%")) or 0.0

            acc = agg_map[(ticker, data_date)]
            if level == TOTAL_LEVEL:
                acc["total_holders"] = holders
                acc["total_shares"] = shares
            else:
                if level in BIG400_LEVELS:
                    acc["big400_shares"] += shares
                    acc["big400_pct"] += pct
                if level in RETAIL10_LEVELS:
                    acc["retail10_shares"] += shares
                    acc["retail10_pct"] += pct
                if level in RETAIL20_LEVELS:
                    acc["retail20_shares"] += shares
                    acc["retail20_pct"] += pct

        rows: List[Dict[str, Any]] = []
        for (ticker, data_date), acc in agg_map.items():
            rows.append(
                {
                    "ticker": ticker,
                    "data_date": data_date,
                    "total_holders": acc["total_holders"],
                    "total_shares": acc["total_shares"],
                    "big400_shares": acc["big400_shares"],
                    "big400_pct": round(acc["big400_pct"], 2),
                    "retail10_shares": acc["retail10_shares"],
                    "retail10_pct": round(acc["retail10_pct"], 2),
                    "retail20_shares": acc["retail20_shares"],
                    "retail20_pct": round(acc["retail20_pct"], 2),
                    "source": "tdcc_opendata",
                }
            )

        self.logger.info("TDCC 全市場集保解析完成：%d 檔", len(rows))
        return rows
