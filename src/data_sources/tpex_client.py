"""TPEx（櫃買中心）OpenAPI 全市場批次資料客戶端。

單次批次抓取上櫃全市場：
- 每日收盤價量（tpex_mainboard_quotes）
- 三大法人買賣超（tpex_3insti_daily_trading）
- 融資融券餘額與使用率（tpex_mainboard_margin_balance）
- 注意股與處置股公告（動態解析處置起迄日與撮合分鐘數）
- 上櫃 MOPS 重大訊息與月營收彙總（同步補齊上櫃公司產業別）
"""

from __future__ import annotations

import hashlib
import logging
import re
from collections import defaultdict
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

TPEX_BASE = "https://www.tpex.org.tw/openapi/v1"
MATCH_MIN_RE = re.compile(r"約每\s*(\d+)\s*分鐘|每\s*(\d+)\s*分鐘")


def _norm_key(k: str) -> str:
    return re.sub(r"\s+", "", k or "").lower()


def _parse_disposal_period(period_str: str) -> Tuple[str, str]:
    """解析處置期間（如 '1151211~1151217' 或 '115/12/11～115/12/17'）。"""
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


def _parse_disposal_level(text: str) -> int:
    if not text:
        return 1
    if "第二次" in text or "再處置" in text or "20分鐘" in text or "二十分鐘" in text:
        return 2
    return 1


class TpexClient:
    """櫃買中心（TPEx）OpenAPI 封裝。"""

    def __init__(
        self,
        http: ResilientHttpClient,
        logger: Optional[logging.Logger] = None,
    ) -> None:
        self.http = http
        self.logger = logger or logging.getLogger("tw4d.tpex")

    def fetch_daily_quotes(self) -> Tuple[List[Dict[str, Any]], List[Dict[str, Any]]]:
        """抓取上櫃全市場最新交易日收盤價量，同時回傳 (daily_prices, stocks)。"""
        data = self.http.get_json(f"{TPEX_BASE}/tpex_mainboard_quotes")
        if not isinstance(data, list):
            raise RuntimeError("TPEx 收盤行情回傳格式非 list")

        prices: List[Dict[str, Any]] = []
        stocks: List[Dict[str, Any]] = []
        for item in data:
            if not isinstance(item, dict):
                continue
            ticker = normalize_ticker(item.get("SecuritiesCompanyCode"))
            trade_date = parse_tw_date(item.get("Date"))
            name = str(item.get("CompanyName") or "").strip()
            close = parse_float(item.get("Close"))
            if not ticker or not trade_date:
                continue

            stocks.append({"ticker": ticker, "name": name, "market": "TPEX"})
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
                    "open": parse_float(item.get("Open")),
                    "high": parse_float(item.get("High")),
                    "low": parse_float(item.get("Low")),
                    "close": close,
                    "volume_shares": parse_int(item.get("TradingShares")),
                    "turnover_twd": parse_float(item.get("TransactionAmount")),
                    "change": change,
                    "change_pct": change_pct,
                    "transactions": parse_int(item.get("TransactionNumber")),
                    "source": "tpex_openapi",
                }
            )
        return prices, stocks

    def fetch_institutional_trades(self) -> List[Dict[str, Any]]:
        """抓取上櫃全市場三大法人買賣超（股數）。"""
        data = self.http.get_json(f"{TPEX_BASE}/tpex_3insti_daily_trading")
        if not isinstance(data, list):
            raise RuntimeError("TPEx 三大法人回傳格式非 list")

        rows: List[Dict[str, Any]] = []
        for raw in data:
            if not isinstance(raw, dict):
                continue
            item = {_norm_key(k): v for k, v in raw.items()}
            ticker = normalize_ticker(item.get("securitiescompanycode"))
            trade_date = parse_tw_date(item.get("date"))
            if not ticker or not trade_date:
                continue

            foreign = parse_int(
                item.get("foreigninvestorsincludemainlandareainvestors-difference")
            )
            if foreign is None:
                f_ex = parse_int(
                    item.get(
                        "foreigninvestorsincludemainlandareainvestors(foreigndealersexcluded)-difference"
                    )
                ) or 0
                f_dl = parse_int(item.get("foreigndealers-difference")) or 0
                foreign = f_ex + f_dl

            trust = parse_int(item.get("securitiesinvestmenttrustcompanies-difference"))
            dealer = parse_int(item.get("dealers-difference"))
            total = parse_int(item.get("totaldifference"))
            if total is None and all(x is not None for x in (foreign, trust, dealer)):
                total = (foreign or 0) + (trust or 0) + (dealer or 0)

            rows.append(
                {
                    "ticker": ticker,
                    "trade_date": trade_date,
                    "foreign_net_shares": foreign,
                    "trust_net_shares": trust,
                    "dealer_net_shares": dealer,
                    "total_net_shares": total,
                    "source": "tpex_openapi",
                }
            )
        return rows

    def fetch_margin_trading(self) -> List[Dict[str, Any]]:
        """抓取上櫃全市場融資融券餘額與使用率（張）。"""
        data = self.http.get_json(f"{TPEX_BASE}/tpex_mainboard_margin_balance")
        if not isinstance(data, list):
            raise RuntimeError("TPEx 融資融券回傳格式非 list")

        rows: List[Dict[str, Any]] = []
        for item in data:
            if not isinstance(item, dict):
                continue
            ticker = normalize_ticker(item.get("SecuritiesCompanyCode"))
            trade_date = parse_tw_date(item.get("Date"))
            if not ticker or not trade_date:
                continue

            m_bal = parse_int(item.get("MarginPurchaseBalance"))
            m_lim = parse_int(item.get("MarginPurchaseQuota"))
            usage = parse_float(item.get("MarginPurchaseUtilizationRate"))
            if usage is None:
                ratio = safe_div(m_bal, m_lim)
                usage = round(ratio * 100.0, 2) if ratio is not None else None

            rows.append(
                {
                    "ticker": ticker,
                    "trade_date": trade_date,
                    "margin_balance_lots": m_bal,
                    "margin_limit_lots": m_lim,
                    "margin_usage_pct": usage,
                    "short_balance_lots": parse_int(item.get("ShortSaleBalance")),
                    "short_limit_lots": parse_int(item.get("ShortSaleQuota")),
                    "source": "tpex_openapi",
                }
            )
        return rows

    def fetch_announcements(self) -> List[Dict[str, Any]]:
        """抓取上櫃注意股與處置股公告。"""
        rows: List[Dict[str, Any]] = []

        # 注意股
        try:
            notices = self.http.get_json(f"{TPEX_BASE}/tpex_trading_warning_information")
            if isinstance(notices, list):
                for item in notices:
                    ticker = normalize_ticker(item.get("SecuritiesCompanyCode"))
                    ann_date = parse_tw_date(item.get("Date"))
                    if not ticker or not ann_date:
                        continue
                    rows.append(
                        {
                            "market": "TPEX",
                            "ticker": ticker,
                            "name": str(item.get("CompanyName") or "").strip(),
                            "kind": "notice",
                            "announce_date": ann_date,
                            "reason": str(item.get("TradingInformation") or "").strip(),
                            "disposal_level": 0,
                            "raw_detail": str(item.get("TradingInformation") or "").strip(),
                        }
                    )
        except Exception as exc:
            self.logger.warning("抓取 TPEx 注意股失敗：%s", exc)

        # 處置股
        try:
            disposals = self.http.get_json(f"{TPEX_BASE}/tpex_disposal_information")
            if isinstance(disposals, list):
                for item in disposals:
                    ticker = normalize_ticker(item.get("SecuritiesCompanyCode"))
                    ann_date = parse_tw_date(item.get("Date"))
                    if not ticker or not ann_date:
                        continue
                    period = str(item.get("DispositionPeriod") or "").strip()
                    cond = str(item.get("DisposalCondition") or "").strip()
                    start_d, end_d = _parse_disposal_period(period)
                    rows.append(
                        {
                            "market": "TPEX",
                            "ticker": ticker,
                            "name": str(item.get("CompanyName") or "").strip(),
                            "kind": "disposal",
                            "announce_date": ann_date,
                            "start_date": start_d,
                            "end_date": end_d,
                            "match_minutes": _parse_match_minutes(cond),
                            "reason": str(item.get("DispositionReasons") or "").strip(),
                            "disposal_level": _parse_disposal_level(cond),
                            "raw_detail": cond[:500],
                        }
                    )
        except Exception as exc:
            self.logger.warning("抓取 TPEx 處置股失敗：%s", exc)

        return rows

    def fetch_monthly_revenue(self) -> Tuple[List[Dict[str, Any]], List[Dict[str, Any]]]:
        """抓取上櫃最新月營收彙總，同時回傳 (monthly_revenue, stocks_with_industry)。"""
        data = self.http.get_json(f"{TPEX_BASE}/mopsfin_t187ap05_O")
        if not isinstance(data, list):
            raise RuntimeError("TPEx 月營收彙總回傳格式非 list")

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
                        "market": "TPEX",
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
                    "source": "tpex_mops",
                }
            )
        return revs, stocks

    def fetch_material_news(self) -> List[Dict[str, Any]]:
        """抓取上櫃每日 MOPS 重大訊息。"""
        data = self.http.get_json(f"{TPEX_BASE}/mopsfin_t187ap04_O")
        if not isinstance(data, list):
            raise RuntimeError("TPEx 重大訊息回傳格式非 list")

        rows: List[Dict[str, Any]] = []
        for raw in data:
            if not isinstance(raw, dict):
                continue
            item = {k.strip(): v for k, v in raw.items()}
            ticker = normalize_ticker(item.get("SecuritiesCompanyCode") or item.get("公司代號"))
            ann_date = parse_tw_date(item.get("發言日期") or item.get("Date"))
            subject = re.sub(r"\s+", " ", str(item.get("主旨") or "")).strip()
            if not ticker or not ann_date or not subject:
                continue

            ann_time = str(item.get("發言時間") or "").strip()
            digest = hashlib.sha256(
                f"TPEX|{ticker}|{ann_date}|{ann_time}|{subject}".encode("utf-8")
            ).hexdigest()
            rows.append(
                {
                    "content_hash": digest,
                    "market": "TPEX",
                    "ticker": ticker,
                    "company_name": str(item.get("CompanyName") or item.get("公司名稱") or "").strip(),
                    "announce_date": ann_date,
                    "announce_time": ann_time,
                    "subject": subject,
                    "clause": str(item.get("符合條款") or "").strip(),
                    "fact_date": parse_tw_date(item.get("事實發生日")) or "",
                }
            )
        return rows

    @staticmethod
    def compute_sector_flows(
        prices: List[Dict[str, Any]], stock_industry_map: Dict[str, str]
    ) -> List[Dict[str, Any]]:
        """依上櫃收盤行情與產業別即時彙總上櫃各類股成交金額與比重。"""
        by_date_sector: Dict[Tuple[str, str], Dict[str, float]] = defaultdict(
            lambda: {"vol": 0.0, "val": 0.0, "weighted_chg": 0.0}
        )
        total_val_by_date: Dict[str, float] = defaultdict(float)

        for p in prices:
            ticker = p.get("ticker") or ""
            trade_date = p.get("trade_date") or ""
            val = p.get("turnover_twd") or 0.0
            vol = p.get("volume_shares") or 0
            chg_pct = p.get("change_pct")
            industry = stock_industry_map.get(ticker, "")
            if not trade_date or not industry or val <= 0:
                continue
            acc = by_date_sector[(trade_date, industry)]
            acc["vol"] += float(vol)
            acc["val"] += float(val)
            if chg_pct is not None:
                acc["weighted_chg"] += float(val) * float(chg_pct)
            total_val_by_date[trade_date] += float(val)

        rows: List[Dict[str, Any]] = []
        for (trade_date, industry), acc in by_date_sector.items():
            total_val = total_val_by_date.get(trade_date, 0.0)
            ratio = round((acc["val"] / total_val) * 100.0, 2) if total_val > 0 else None
            w_chg = round(acc["weighted_chg"] / acc["val"], 2) if acc["val"] > 0 else None
            rows.append(
                {
                    "market": "TPEX",
                    "sector_name": industry,
                    "trade_date": trade_date,
                    "volume_shares": int(round(acc["vol"])),
                    "turnover_twd": round(acc["val"], 2),
                    "turnover_ratio_pct": ratio,
                    "change_pct": w_chg,
                    "source": "tpex_computed",
                }
            )
        return rows
