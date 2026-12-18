"""TWSE（臺灣證券交易所）OpenAPI 與 RWD 全市場批次資料客戶端。

單次批次抓取上市全市場：
- 每日收盤行情（優先 MI_INDEX 取得最新交易日，備援 STOCK_DAY_ALL）
- 加權指數歷史日 K（MI_5MINS_HIST）
- 三大法人買賣超（T86）
- 融資融券餘額與限額（MI_MARGN）
- 類股成交比重（BFIAMU）
- 注意股與處置股公告（動態解析處置起迄日與撮合分鐘數）
- 上市 MOPS 重大訊息（t187ap04_L）與月營收彙總（t187ap05_L）
"""

from __future__ import annotations

import hashlib
import logging
import re
from typing import Any, Dict, List, Optional, Tuple

from src.data_sources.http_client import ResilientHttpClient
from src.utils.cleaner import (
    normalize_ticker,
    parse_float,
    parse_int,
    parse_tw_date,
    parse_tw_year_month,
    safe_div,
)

TWSE_OPENAPI_BASE = "https://openapi.twse.com.tw/v1"
TWSE_RWD_BASE = "https://www.twse.com.tw/rwd/zh"
MATCH_MIN_RE = re.compile(r"約每\s*(\d+)\s*分鐘|每\s*(\d+)\s*分鐘")


def _parse_sign(sign_html: Any) -> Optional[int]:
    s = str(sign_html or "").strip()
    if "+" in s:
        return 1
    if "-" in s:
        return -1
    if "X" in s.upper():
        return None
    return 0


def _parse_disposal_period(period_str: str) -> Tuple[str, str]:
    if not period_str:
        return "", ""
    parts = re.split(r"[~～\-–—]+", period_str.strip())
    if len(parts) >= 2:
        return parse_tw_date(parts[0]) or "", parse_tw_date(parts[1]) or ""
    return "", ""


def _parse_match_minutes(text: str) -> Optional[int]:
    if not text:
        return None
    m = MATCH_MIN_RE.search(text)
    if not m:
        return None
    val = m.group(1) or m.group(2)
    return int(val) if val else None


def _parse_disposal_level(measures: str, detail: str) -> int:
    combined = f"{measures} {detail}"
    if "第二次" in combined or "再處置" in combined or "20分鐘" in combined or "二十分鐘" in combined:
        return 2
    return 1


class TwseClient:
    """臺灣證券交易所（TWSE）批次資料抓取封裝。"""

    def __init__(
        self,
        http: ResilientHttpClient,
        logger: Optional[logging.Logger] = None,
    ) -> None:
        self.http = http
        self.logger = logger or logging.getLogger("tw4d.twse")

    def fetch_daily_quotes(
        self, date_yyyymmdd: Optional[str] = None
    ) -> Tuple[List[Dict[str, Any]], List[Dict[str, Any]]]:
        """優先透過 MI_INDEX 取得最新上市全市場收盤價量，失敗時降級至 STOCK_DAY_ALL。"""
        try:
            prices, stocks = self._fetch_mi_index_quotes(date_yyyymmdd)
            if prices:
                return prices, stocks
        except Exception as exc:
            self.logger.warning("TWSE MI_INDEX 抓取失敗，改用 STOCK_DAY_ALL 備援：%s", exc)

        return self._fetch_stock_day_all()

    def _fetch_mi_index_quotes(
        self, date_yyyymmdd: Optional[str] = None
    ) -> Tuple[List[Dict[str, Any]], List[Dict[str, Any]]]:
        params: Dict[str, Any] = {"response": "json", "type": "ALLBUT0999"}
        if date_yyyymmdd:
            params["date"] = date_yyyymmdd
        payload = self.http.get_json(f"{TWSE_RWD_BASE}/afterTrading/MI_INDEX", params=params)
        if not isinstance(payload, dict) or payload.get("stat") != "OK":
            raise RuntimeError(f"MI_INDEX 回應狀態異常：{payload.get('stat') if isinstance(payload, dict) else 'unknown'}")

        trade_date = parse_tw_date(payload.get("date"))
        if not trade_date:
            raise RuntimeError("MI_INDEX 缺少交易日期")

        tables = payload.get("tables") or []
        quote_table = None
        for t in tables:
            title = str(t.get("title") or "")
            if "每日收盤行情" in title and t.get("data"):
                quote_table = t
                break
        if not quote_table:
            raise RuntimeError("MI_INDEX 找不到每日收盤行情表")

        prices: List[Dict[str, Any]] = []
        stocks: List[Dict[str, Any]] = []
        for row in quote_table.get("data") or []:
            if not isinstance(row, list) or len(row) < 11:
                continue
            ticker = normalize_ticker(row[0])
            name = str(row[1] or "").strip()
            if not ticker:
                continue
            stocks.append({"ticker": ticker, "name": name, "market": "TWSE"})

            close = parse_float(row[8])
            if close is None:
                continue

            sign = _parse_sign(row[9])
            diff = parse_float(row[10])
            change: Optional[float]
            if sign is None or diff is None:
                change = None
            elif sign == 0:
                change = 0.0
            else:
                change = round(sign * abs(diff), 2)

            prev_close = (close - change) if change is not None else None
            change_pct = (
                round((change / prev_close) * 100.0, 2)
                if change is not None and prev_close and prev_close > 0
                else None
            )

            prices.append(
                {
                    "ticker": ticker,
                    "trade_date": trade_date,
                    "open": parse_float(row[5]),
                    "high": parse_float(row[6]),
                    "low": parse_float(row[7]),
                    "close": close,
                    "volume_shares": parse_int(row[2]),
                    "turnover_twd": parse_float(row[4]),
                    "change": change,
                    "change_pct": change_pct,
                    "transactions": parse_int(row[3]),
                    "source": "twse_mi_index",
                }
            )
        return prices, stocks

    def _fetch_stock_day_all(self) -> Tuple[List[Dict[str, Any]], List[Dict[str, Any]]]:
        data = self.http.get_json(f"{TWSE_OPENAPI_BASE}/exchangeReport/STOCK_DAY_ALL")
        if not isinstance(data, list):
            raise RuntimeError("TWSE STOCK_DAY_ALL 回傳格式非 list")

        prices: List[Dict[str, Any]] = []
        stocks: List[Dict[str, Any]] = []
        for item in data:
            if not isinstance(item, dict):
                continue
            ticker = normalize_ticker(item.get("Code"))
            trade_date = parse_tw_date(item.get("Date"))
            name = str(item.get("Name") or "").strip()
            if not ticker or not trade_date:
                continue

            stocks.append({"ticker": ticker, "name": name, "market": "TWSE"})
            close = parse_float(item.get("ClosingPrice"))
            if close is None:
                continue

            change = parse_float(item.get("Change"))
            prev_close = (close - change) if change is not None else None
            change_pct = (
                round((change / prev_close) * 100.0, 2)
                if change is not None and prev_close and prev_close > 0
                else None
            )
            prices.append(
                {
                    "ticker": ticker,
                    "trade_date": trade_date,
                    "open": parse_float(item.get("OpeningPrice")),
                    "high": parse_float(item.get("HighestPrice")),
                    "low": parse_float(item.get("LowestPrice")),
                    "close": close,
                    "volume_shares": parse_int(item.get("TradeVolume")),
                    "turnover_twd": parse_float(item.get("TradeValue")),
                    "change": change,
                    "change_pct": change_pct,
                    "transactions": parse_int(item.get("Transaction")),
                    "source": "twse_stock_day_all",
                }
            )
        return prices, stocks

    def fetch_taiex_month(self, date_yyyymmdd: Optional[str] = None) -> List[Dict[str, Any]]:
        """抓取當月（或指定月份）加權指數日 K（MI_5MINS_HIST）。"""
        params: Dict[str, Any] = {"response": "json"}
        if date_yyyymmdd:
            params["date"] = date_yyyymmdd
        payload = self.http.get_json(f"{TWSE_RWD_BASE}/TAIEX/MI_5MINS_HIST", params=params)
        if not isinstance(payload, dict) or payload.get("stat") != "OK":
            raise RuntimeError(f"MI_5MINS_HIST 狀態異常：{payload.get('stat') if isinstance(payload, dict) else 'unknown'}")

        rows: List[Dict[str, Any]] = []
        prev_close: Optional[float] = None
        for row in payload.get("data") or []:
            if not isinstance(row, list) or len(row) < 5:
                continue
            trade_date = parse_tw_date(row[0])
            close = parse_float(row[4])
            if not trade_date or close is None:
                continue
            change = round(close - prev_close, 2) if prev_close is not None else None
            change_pct = (
                round((change / prev_close) * 100.0, 2)
                if change is not None and prev_close and prev_close > 0
                else None
            )
            prev_close = close
            rows.append(
                {
                    "index_id": "TAIEX",
                    "trade_date": trade_date,
                    "open": parse_float(row[1]),
                    "high": parse_float(row[2]),
                    "low": parse_float(row[3]),
                    "close": close,
                    "volume_shares": None,
                    "turnover_twd": None,
                    "change": change,
                    "change_pct": change_pct,
                    "source": "twse_mi_5mins_hist",
                }
            )
        return rows

    def fetch_institutional_trades(
        self, date_yyyymmdd: Optional[str] = None
    ) -> List[Dict[str, Any]]:
        """抓取上市全市場三大法人買賣超（T86，單位：股）。"""
        params: Dict[str, Any] = {"response": "json", "selectType": "ALLBUT0999"}
        if date_yyyymmdd:
            params["date"] = date_yyyymmdd
        payload = self.http.get_json(f"{TWSE_RWD_BASE}/fund/T86", params=params)
        if not isinstance(payload, dict) or payload.get("stat") != "OK":
            raise RuntimeError(f"TWSE T86 狀態異常：{payload.get('stat') if isinstance(payload, dict) else 'unknown'}")

        trade_date = parse_tw_date(payload.get("date"))
        if not trade_date:
            raise RuntimeError("TWSE T86 缺少交易日期")

        rows: List[Dict[str, Any]] = []
        for row in payload.get("data") or []:
            if not isinstance(row, list) or len(row) < 19:
                continue
            ticker = normalize_ticker(row[0])
            if not ticker:
                continue

            f_main = parse_int(row[4]) or 0
            f_dealer = parse_int(row[7]) or 0
            foreign_net = f_main + f_dealer
            trust_net = parse_int(row[10])
            dealer_net = parse_int(row[11])
            total_net = parse_int(row[18])

            rows.append(
                {
                    "ticker": ticker,
                    "trade_date": trade_date,
                    "foreign_net_shares": foreign_net,
                    "trust_net_shares": trust_net,
                    "dealer_net_shares": dealer_net,
                    "total_net_shares": total_net,
                    "source": "twse_t86",
                }
            )
        return rows

    def fetch_margin_trading(
        self, date_yyyymmdd: Optional[str] = None
    ) -> List[Dict[str, Any]]:
        """抓取上市全市場融資融券餘額與限額（MI_MARGN，單位：張）。"""
        params: Dict[str, Any] = {"response": "json", "selectType": "ALL"}
        if date_yyyymmdd:
            params["date"] = date_yyyymmdd
        payload = self.http.get_json(f"{TWSE_RWD_BASE}/marginTrading/MI_MARGN", params=params)
        if not isinstance(payload, dict) or payload.get("stat") != "OK":
            raise RuntimeError(f"TWSE MI_MARGN 狀態異常：{payload.get('stat') if isinstance(payload, dict) else 'unknown'}")

        trade_date = parse_tw_date(payload.get("date"))
        if not trade_date:
            raise RuntimeError("TWSE MI_MARGN 缺少交易日期")

        tables = payload.get("tables") or []
        detail_table = None
        for t in tables:
            title = str(t.get("title") or "")
            if "融資融券彙總" in title and t.get("data"):
                detail_table = t
                break
        if not detail_table and len(tables) >= 2:
            detail_table = tables[1]
        if not detail_table:
            raise RuntimeError("TWSE MI_MARGN 找不到融資融券彙總表")

        rows: List[Dict[str, Any]] = []
        for row in detail_table.get("data") or []:
            if not isinstance(row, list) or len(row) < 14:
                continue
            ticker = normalize_ticker(row[0])
            if not ticker:
                continue

            m_bal = parse_int(row[6])
            m_lim = parse_int(row[7])
            s_bal = parse_int(row[12])
            s_lim = parse_int(row[13])
            ratio = safe_div(m_bal, m_lim)
            usage_pct = round(ratio * 100.0, 2) if ratio is not None else None

            rows.append(
                {
                    "ticker": ticker,
                    "trade_date": trade_date,
                    "margin_balance_lots": m_bal,
                    "margin_limit_lots": m_lim,
                    "margin_usage_pct": usage_pct,
                    "short_balance_lots": s_bal,
                    "short_limit_lots": s_lim,
                    "source": "twse_mi_margn",
                }
            )
        return rows

    def fetch_sector_flows(
        self,
        date_yyyymmdd: Optional[str] = None,
        total_market_turnover: Optional[float] = None,
    ) -> List[Dict[str, Any]]:
        """抓取上市各類股成交金額與比重（BFIAMU）。"""
        params: Dict[str, Any] = {"response": "json"}
        if date_yyyymmdd:
            params["date"] = date_yyyymmdd
        payload = self.http.get_json(f"{TWSE_RWD_BASE}/afterTrading/BFIAMU", params=params)
        if not isinstance(payload, dict) or payload.get("stat") != "OK":
            raise RuntimeError(f"TWSE BFIAMU 狀態異常：{payload.get('stat') if isinstance(payload, dict) else 'unknown'}")

        trade_date = parse_tw_date(payload.get("date"))
        if not trade_date:
            raise RuntimeError("TWSE BFIAMU 缺少交易日期")

        raw_rows: List[Dict[str, Any]] = []
        # BFIAMU 含「電子工業類指數」總類與細分電子類（半導體、電腦週邊等）；
        # 若未傳入外部大盤成交總額，以細分類股加總（排除彙總指數）估算分母。
        aggregate_names = {"電子類指數", "電子工業類指數", "不含金融保險類指數", "未含金融電子類指數"}
        leaf_sum = 0.0
        for row in payload.get("data") or []:
            if not isinstance(row, list) or len(row) < 5:
                continue
            name = str(row[0] or "").strip()
            vol = parse_int(row[1])
            val = parse_float(row[2])
            chg_pts = parse_float(row[4])
            if not name or val is None:
                continue
            if name not in aggregate_names:
                leaf_sum += val
            raw_rows.append(
                {
                    "sector_name": name,
                    "volume_shares": vol,
                    "turnover_twd": val,
                    "change_pct": chg_pts,  # BFIAMU 第 5 欄為漲跌點數，保留備查
                }
            )

        denom = (
            total_market_turnover
            if total_market_turnover and total_market_turnover > 0
            else leaf_sum
        )

        rows: List[Dict[str, Any]] = []
        for item in raw_rows:
            ratio = (
                round((item["turnover_twd"] / denom) * 100.0, 2)
                if denom and denom > 0
                else None
            )
            rows.append(
                {
                    "market": "TWSE",
                    "sector_name": item["sector_name"],
                    "trade_date": trade_date,
                    "volume_shares": item["volume_shares"],
                    "turnover_twd": item["turnover_twd"],
                    "turnover_ratio_pct": ratio,
                    "change_pct": item["change_pct"],
                    "source": "twse_bfiamu",
                }
            )
        return rows

    def fetch_announcements(self) -> List[Dict[str, Any]]:
        """抓取上市注意股與處置股公告。"""
        rows: List[Dict[str, Any]] = []

        # 注意股
        try:
            notices = self.http.get_json(f"{TWSE_OPENAPI_BASE}/announcement/notice")
            if isinstance(notices, list):
                for item in notices:
                    ticker = normalize_ticker(item.get("Code"))
                    ann_date = parse_tw_date(item.get("Date"))
                    if not ticker or not ann_date:
                        continue
                    rows.append(
                        {
                            "market": "TWSE",
                            "ticker": ticker,
                            "name": str(item.get("Name") or "").strip(),
                            "kind": "notice",
                            "announce_date": ann_date,
                            "reason": str(item.get("TradingInfoForAttention") or "").strip(),
                            "disposal_level": 0,
                            "raw_detail": str(item.get("TradingInfoForAttention") or "").strip(),
                        }
                    )
        except Exception as exc:
            self.logger.warning("抓取 TWSE 注意股失敗：%s", exc)

        # 處置股
        try:
            punish = self.http.get_json(f"{TWSE_OPENAPI_BASE}/announcement/punish")
            if isinstance(punish, list):
                for item in punish:
                    ticker = normalize_ticker(item.get("Code"))
                    ann_date = parse_tw_date(item.get("Date"))
                    if not ticker or not ann_date:
                        continue
                    period = str(item.get("DispositionPeriod") or "").strip()
                    measures = str(item.get("DispositionMeasures") or "").strip()
                    detail = str(item.get("Detail") or "").strip()
                    start_d, end_d = _parse_disposal_period(period)
                    rows.append(
                        {
                            "market": "TWSE",
                            "ticker": ticker,
                            "name": str(item.get("Name") or "").strip(),
                            "kind": "disposal",
                            "announce_date": ann_date,
                            "start_date": start_d,
                            "end_date": end_d,
                            "match_minutes": _parse_match_minutes(f"{measures} {detail}"),
                            "reason": str(item.get("ReasonsOfDisposition") or "").strip(),
                            "disposal_level": _parse_disposal_level(measures, detail),
                            "raw_detail": f"{measures} | {detail}"[:500],
                        }
                    )
        except Exception as exc:
            self.logger.warning("抓取 TWSE 處置股失敗：%s", exc)

        return rows

    def fetch_monthly_revenue(self) -> Tuple[List[Dict[str, Any]], List[Dict[str, Any]]]:
        """抓取上市最新月營收彙總（t187ap05_L），同步更新公司產業別。"""
        data = self.http.get_json(f"{TWSE_OPENAPI_BASE}/opendata/t187ap05_L")
        if not isinstance(data, list):
            raise RuntimeError("TWSE 月營收彙總回傳格式非 list")

        revs: List[Dict[str, Any]] = []
        stocks: List[Dict[str, Any]] = []
        for raw in data:
            if not isinstance(raw, dict):
                continue
            item = {k.strip(): v for k, v in raw.items()}
            ticker = normalize_ticker(item.get("公司代號"))
            ym = parse_tw_year_month(item.get("資料年月"))
            name = str(item.get("公司名稱") or "").strip()
            industry = str(item.get("產業別") or "").strip()
            if not ticker:
                continue

            if industry or name:
                stocks.append(
                    {
                        "ticker": ticker,
                        "name": name,
                        "market": "TWSE",
                        "industry": industry,
                    }
                )

            rev_val = parse_float(item.get("營業收入-當月營收"))
            if not ym or rev_val is None:
                continue
            revs.append(
                {
                    "ticker": ticker,
                    "year_month": ym,
                    "revenue_thousand": rev_val,
                    "mom_pct": parse_float(item.get("營業收入-上月比較增減(%)")),
                    "yoy_pct": parse_float(item.get("營業收入-去年同月增減(%)")),
                    "cum_revenue_thousand": parse_float(item.get("累計營業收入-當月累計營收")),
                    "cum_yoy_pct": parse_float(item.get("累計營業收入-前期比較增減(%)")),
                    "announce_date": parse_tw_date(item.get("出表日期")) or "",
                    "source": "twse_mops",
                }
            )
        return revs, stocks

    def fetch_material_news(self) -> List[Dict[str, Any]]:
        """抓取上市每日 MOPS 重大訊息（t187ap04_L）。"""
        data = self.http.get_json(f"{TWSE_OPENAPI_BASE}/opendata/t187ap04_L")
        if not isinstance(data, list):
            raise RuntimeError("TWSE 重大訊息回傳格式非 list")

        rows: List[Dict[str, Any]] = []
        for raw in data:
            if not isinstance(raw, dict):
                continue
            item = {k.strip(): v for k, v in raw.items()}
            ticker = normalize_ticker(item.get("公司代號"))
            ann_date = parse_tw_date(item.get("發言日期") or item.get("出表日期"))
            subject = re.sub(r"\s+", " ", str(item.get("主旨") or "")).strip()
            if not ticker or not ann_date or not subject:
                continue

            ann_time = str(item.get("發言時間") or "").strip()
            digest = hashlib.sha256(
                f"TWSE|{ticker}|{ann_date}|{ann_time}|{subject}".encode("utf-8")
            ).hexdigest()
            rows.append(
                {
                    "content_hash": digest,
                    "market": "TWSE",
                    "ticker": ticker,
                    "company_name": str(item.get("公司名稱") or "").strip(),
                    "announce_date": ann_date,
                    "announce_time": ann_time,
                    "subject": subject,
                    "clause": str(item.get("符合條款") or "").strip(),
                    "fact_date": parse_tw_date(item.get("事實發生日")) or "",
                }
            )
        return rows
