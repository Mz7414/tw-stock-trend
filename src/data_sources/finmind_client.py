"""FinMind API v4 歷史資料補齊客戶端（附選配 yfinance 價量備援）。

主要用途：
- 補齊大盤指數（TAIEX）長天期歷史日 K（計算 60MA / 120MA）
- 補齊持股與初篩候選股的歷史日 K（計算 20/60/120MA、260 日高點、整理區間）
- 補齊單檔歷史月營收（計算近 3 月均 vs 近 12 月均、近 12 月新高）
- 補齊單檔歷史三大法人、融資融券與歷史集保（TDCC）週資料
"""

from __future__ import annotations

import datetime
import logging
from collections import defaultdict
from typing import Any, Dict, List, Optional

from src.data_sources.http_client import ResilientHttpClient
from src.utils.cleaner import normalize_ticker, parse_float, parse_int, safe_div

FINMIND_URL = "https://api.finmindtrade.com/api/v4/data"


class FinMindClient:
    """FinMind API v4 封裝（支援 Token / 環境變數 / 免費匿名額度與優雅容錯）。"""

    def __init__(
        self,
        http: ResilientHttpClient,
        token: str = "",
        logger: Optional[logging.Logger] = None,
    ) -> None:
        self.http = http
        self.token = (token or "").strip()
        self.logger = logger or logging.getLogger("tw4d.finmind")

    def _query(
        self,
        dataset: str,
        data_id: str,
        start_date: str,
        end_date: Optional[str] = None,
    ) -> List[Dict[str, Any]]:
        params: Dict[str, Any] = {
            "dataset": dataset,
            "data_id": data_id,
            "start_date": start_date,
        }
        if end_date:
            params["end_date"] = end_date

        headers: Dict[str, str] = {}
        if self.token:
            headers["Authorization"] = f"Bearer {self.token}"

        payload = self.http.get_json(FINMIND_URL, params=params, headers=headers)
        if not isinstance(payload, dict):
            raise RuntimeError(f"FinMind 回傳非預期結構：{type(payload).__name__}")

        status = payload.get("status")
        msg = payload.get("msg", "")
        if status != 200:
            raise RuntimeError(f"FinMind API 錯誤（status={status}, msg={msg}）")

        data = payload.get("data")
        return data if isinstance(data, list) else []

    def fetch_taiex_history(
        self, start_date: str, end_date: Optional[str] = None
    ) -> List[Dict[str, Any]]:
        """抓取台灣加權指數（TAIEX）歷史日 K。"""
        raw = self._query("TaiwanStockPrice", "TAIEX", start_date, end_date)
        rows: List[Dict[str, Any]] = []
        for item in raw:
            trade_date = str(item.get("date") or "").strip()
            close = parse_float(item.get("close"))
            if not trade_date or close is None:
                continue
            spread = parse_float(item.get("spread"))
            prev_close = (close - spread) if spread is not None else None
            change_pct = (
                round((spread / prev_close) * 100.0, 2)
                if spread is not None and prev_close and prev_close > 0
                else None
            )
            rows.append(
                {
                    "index_id": "TAIEX",
                    "trade_date": trade_date,
                    "open": parse_float(item.get("open")),
                    "high": parse_float(item.get("max")),
                    "low": parse_float(item.get("min")),
                    "close": close,
                    "volume_shares": parse_int(item.get("Trading_Volume")),
                    "turnover_twd": parse_float(item.get("Trading_money")),
                    "change": spread,
                    "change_pct": change_pct,
                    "source": "finmind",
                }
            )
        return rows

    def fetch_stock_daily_prices(
        self,
        ticker: str,
        start_date: str,
        end_date: Optional[str] = None,
        market: str = "TWSE",
        use_yfinance_fallback: bool = True,
    ) -> List[Dict[str, Any]]:
        """抓取單檔個股歷史日 K（失敗時可選降級至 yfinance）。"""
        code = normalize_ticker(ticker)
        try:
            raw = self._query("TaiwanStockPrice", code, start_date, end_date)
            rows: List[Dict[str, Any]] = []
            for item in raw:
                trade_date = str(item.get("date") or "").strip()
                close = parse_float(item.get("close"))
                if not trade_date or close is None:
                    continue
                spread = parse_float(item.get("spread"))
                prev_close = (close - spread) if spread is not None else None
                change_pct = (
                    round((spread / prev_close) * 100.0, 2)
                    if spread is not None and prev_close and prev_close > 0
                    else None
                )
                rows.append(
                    {
                        "ticker": code,
                        "trade_date": trade_date,
                        "open": parse_float(item.get("open")),
                        "high": parse_float(item.get("max")),
                        "low": parse_float(item.get("min")),
                        "close": close,
                        "volume_shares": parse_int(item.get("Trading_Volume")),
                        "turnover_twd": parse_float(item.get("Trading_money")),
                        "change": spread,
                        "change_pct": change_pct,
                        "transactions": parse_int(item.get("Trading_turnover")),
                        "source": "finmind",
                    }
                )
            if rows:
                return rows
        except Exception as exc:
            self.logger.warning("FinMind 抓取 %s 歷史日 K 失敗：%s", code, exc)

        if use_yfinance_fallback:
            return self._fetch_yfinance_fallback(code, start_date, end_date, market)
        return []

    def _fetch_yfinance_fallback(
        self,
        ticker: str,
        start_date: str,
        end_date: Optional[str],
        market: str,
    ) -> List[Dict[str, Any]]:
        try:
            import yfinance as yf  # type: ignore
        except ImportError:
            return []

        suffixes = [".TWO", ".TW"] if market.upper() == "TPEX" else [".TW", ".TWO"]
        for suffix in suffixes:
            symbol = f"{ticker}{suffix}"
            try:
                df = yf.download(
                    symbol,
                    start=start_date,
                    end=end_date,
                    progress=False,
                    auto_adjust=False,
                )
                if df is None or df.empty:
                    continue
                rows: List[Dict[str, Any]] = []
                prev_close: Optional[float] = None
                for idx, rec in df.iterrows():
                    trade_date = idx.strftime("%Y-%m-%d")
                    close = parse_float(rec["Close"].iloc[0] if hasattr(rec["Close"], "iloc") else rec["Close"])
                    if close is None:
                        continue
                    open_p = parse_float(rec["Open"].iloc[0] if hasattr(rec["Open"], "iloc") else rec["Open"])
                    high_p = parse_float(rec["High"].iloc[0] if hasattr(rec["High"], "iloc") else rec["High"])
                    low_p = parse_float(rec["Low"].iloc[0] if hasattr(rec["Low"], "iloc") else rec["Low"])
                    vol = parse_int(rec["Volume"].iloc[0] if hasattr(rec["Volume"], "iloc") else rec["Volume"])
                    change = round(close - prev_close, 2) if prev_close is not None else None
                    change_pct = (
                        round((change / prev_close) * 100.0, 2)
                        if change is not None and prev_close and prev_close > 0
                        else None
                    )
                    prev_close = close
                    rows.append(
                        {
                            "ticker": ticker,
                            "trade_date": trade_date,
                            "open": open_p,
                            "high": high_p,
                            "low": low_p,
                            "close": close,
                            "volume_shares": vol,
                            "turnover_twd": round(close * vol, 2) if vol is not None else None,
                            "change": change,
                            "change_pct": change_pct,
                            "transactions": None,
                            "source": "yfinance",
                        }
                    )
                if rows:
                    self.logger.info("已透過 yfinance 備援取得 %s 歷史日 K（%d 筆）", symbol, len(rows))
                    return rows
            except Exception as exc:
                self.logger.warning("yfinance 備援 %s 失敗：%s", symbol, exc)
        return []

    def fetch_monthly_revenue(
        self, ticker: str, start_date: str
    ) -> List[Dict[str, Any]]:
        """抓取單檔歷史月營收（計算近 3 月均 vs 12 月均、YoY、MoM）。"""
        code = normalize_ticker(ticker)
        raw = self._query("TaiwanStockMonthRevenue", code, start_date)
        if not raw:
            return []

        # FinMind 營收單位為「元」，本系統統一存「千元」以對齊 MOPS
        by_ym: Dict[str, Dict[str, Any]] = {}
        for item in raw:
            ry = parse_int(item.get("revenue_year"))
            rm = parse_int(item.get("revenue_month"))
            rev_twd = parse_float(item.get("revenue"))
            if not ry or not rm or rev_twd is None:
                continue
            ym = f"{ry:04d}-{rm:02d}"
            by_ym[ym] = {
                "ticker": code,
                "year_month": ym,
                "revenue_thousand": round(rev_twd / 1000.0, 2),
                "announce_date": str(item.get("date") or "").strip(),
                "source": "finmind",
            }

        # 自行計算 MoM、YoY、累計營收與累計 YoY
        sorted_yms = sorted(by_ym.keys())
        rows: List[Dict[str, Any]] = []
        for ym in sorted_yms:
            rec = by_ym[ym]
            y, m = map(int, ym.split("-"))
            prev_m_ym = f"{y - 1:04d}-12" if m == 1 else f"{y:04d}-{m - 1:02d}"
            prev_y_ym = f"{y - 1:04d}-{m:02d}"

            cur_rev = rec["revenue_thousand"]
            prev_m_rev = by_ym.get(prev_m_ym, {}).get("revenue_thousand")
            prev_y_rev = by_ym.get(prev_y_ym, {}).get("revenue_thousand")

            mom_pct = (
                round(((cur_rev - prev_m_rev) / prev_m_rev) * 100.0, 2)
                if prev_m_rev and prev_m_rev > 0
                else None
            )
            yoy_pct = (
                round(((cur_rev - prev_y_rev) / prev_y_rev) * 100.0, 2)
                if prev_y_rev and prev_y_rev > 0
                else None
            )

            # 當年累計營收（1..m 月皆齊全才計算，避免缺月失真）
            cur_year_months = [f"{y:04d}-{mm:02d}" for mm in range(1, m + 1)]
            prev_year_months = [f"{y - 1:04d}-{mm:02d}" for mm in range(1, m + 1)]
            cum_rev = (
                round(sum(by_ym[k]["revenue_thousand"] for k in cur_year_months), 2)
                if all(k in by_ym for k in cur_year_months)
                else None
            )
            prev_cum_rev = (
                round(sum(by_ym[k]["revenue_thousand"] for k in prev_year_months), 2)
                if all(k in by_ym for k in prev_year_months)
                else None
            )
            cum_yoy_pct = (
                round(((cum_rev - prev_cum_rev) / prev_cum_rev) * 100.0, 2)
                if cum_rev is not None and prev_cum_rev and prev_cum_rev > 0
                else None
            )

            rec.update(
                {
                    "mom_pct": mom_pct,
                    "yoy_pct": yoy_pct,
                    "cum_revenue_thousand": cum_rev,
                    "cum_yoy_pct": cum_yoy_pct,
                }
            )
            rows.append(rec)
        return rows

    def fetch_institutional_trades(
        self, ticker: str, start_date: str
    ) -> List[Dict[str, Any]]:
        """抓取單檔歷史三大法人買賣超（彙總為每日股數）。"""
        code = normalize_ticker(ticker)
        raw = self._query("TaiwanStockInstitutionalInvestorsBuySell", code, start_date)
        by_date: Dict[str, Dict[str, int]] = defaultdict(
            lambda: {"foreign": 0, "trust": 0, "dealer": 0}
        )
        for item in raw:
            d = str(item.get("date") or "").strip()
            name = str(item.get("name") or "").strip()
            buy = parse_int(item.get("buy")) or 0
            sell = parse_int(item.get("sell")) or 0
            net = buy - sell
            if not d:
                continue
            if "Foreign" in name:
                by_date[d]["foreign"] += net
            elif "Investment_Trust" in name:
                by_date[d]["trust"] += net
            elif "Dealer" in name:
                by_date[d]["dealer"] += net

        rows: List[Dict[str, Any]] = []
        for d in sorted(by_date.keys()):
            vals = by_date[d]
            total = vals["foreign"] + vals["trust"] + vals["dealer"]
            rows.append(
                {
                    "ticker": code,
                    "trade_date": d,
                    "foreign_net_shares": vals["foreign"],
                    "trust_net_shares": vals["trust"],
                    "dealer_net_shares": vals["dealer"],
                    "total_net_shares": total,
                    "source": "finmind",
                }
            )
        return rows

    def fetch_margin_trading(
        self, ticker: str, start_date: str
    ) -> List[Dict[str, Any]]:
        """抓取單檔歷史融資融券餘額與使用率（張）。"""
        code = normalize_ticker(ticker)
        raw = self._query("TaiwanStockMarginPurchaseShortSale", code, start_date)
        rows: List[Dict[str, Any]] = []
        for item in raw:
            d = str(item.get("date") or "").strip()
            if not d:
                continue
            m_bal = parse_int(item.get("MarginPurchaseTodayBalance"))
            m_lim = parse_int(item.get("MarginPurchaseLimit"))
            s_bal = parse_int(item.get("ShortSaleTodayBalance"))
            s_lim = parse_int(item.get("ShortSaleLimit"))
            usage = safe_div(m_bal, m_lim)
            rows.append(
                {
                    "ticker": code,
                    "trade_date": d,
                    "margin_balance_lots": m_bal,
                    "margin_limit_lots": m_lim,
                    "margin_usage_pct": round(usage * 100.0, 2) if usage is not None else None,
                    "short_balance_lots": s_bal,
                    "short_limit_lots": s_lim,
                    "source": "finmind",
                }
            )
        return rows

    def fetch_tdcc_history(
        self, ticker: str, start_date: str
    ) -> List[Dict[str, Any]]:
        """抓取單檔歷史集保股權分散表並彙總 400 張大戶、10 張與 20 張散戶比例。"""
        code = normalize_ticker(ticker)
        raw = self._query("TaiwanStockHoldingSharesPer", code, start_date)
        if not raw:
            return []

        # FinMind HoldingSharesLevel 文字分級對應
        retail10_levels = {"1-999", "1,000-5,000", "5,001-10,000"}
        retail20_levels = retail10_levels | {"10,001-15,000", "15,001-20,000"}
        big400_levels = {
            "400,001-600,000",
            "600,001-800,000",
            "800,001-1,000,000",
            "more than 1,000,001",
        }

        by_date: Dict[str, Dict[str, Any]] = defaultdict(
            lambda: {
                "total_holders": 0,
                "total_shares": 0,
                "big400_shares": 0,
                "big400_pct": 0.0,
                "retail10_shares": 0,
                "retail10_pct": 0.0,
                "retail20_shares": 0,
                "retail20_pct": 0.0,
            }
        )

        for item in raw:
            d = str(item.get("date") or "").strip()
            lvl = str(item.get("HoldingSharesLevel") or "").strip()
            people = parse_int(item.get("people")) or 0
            unit = parse_int(item.get("unit")) or 0
            pct = parse_float(item.get("percent")) or 0.0
            if not d:
                continue

            agg = by_date[d]
            if lvl.lower() == "total":
                agg["total_holders"] = people
                agg["total_shares"] = unit
            else:
                if lvl in big400_levels:
                    agg["big400_shares"] += unit
                    agg["big400_pct"] += pct
                if lvl in retail10_levels:
                    agg["retail10_shares"] += unit
                    agg["retail10_pct"] += pct
                if lvl in retail20_levels:
                    agg["retail20_shares"] += unit
                    agg["retail20_pct"] += pct

        rows: List[Dict[str, Any]] = []
        for d in sorted(by_date.keys()):
            agg = by_date[d]
            rows.append(
                {
                    "ticker": code,
                    "data_date": d,
                    "total_holders": agg["total_holders"] or None,
                    "total_shares": agg["total_shares"] or None,
                    "big400_shares": agg["big400_shares"],
                    "big400_pct": round(agg["big400_pct"], 2),
                    "retail10_shares": agg["retail10_shares"],
                    "retail10_pct": round(agg["retail10_pct"], 2),
                    "retail20_shares": agg["retail20_shares"],
                    "retail20_pct": round(agg["retail20_pct"], 2),
                    "source": "finmind",
                }
            )
        return rows

    # -------------------- 官方公司行動（免費帳號全開放）--------------------
    def fetch_all_splits(self, start_date: str = "2020-01-01") -> List[Dict[str, Any]]:
        """1 次 API 請求抓取全市場所有拆股／變更面額官方前後參考價。"""
        params: Dict[str, Any] = {
            "dataset": "TaiwanStockSplitPrice",
            "start_date": start_date,
        }
        headers: Dict[str, str] = {}
        if self.token:
            headers["Authorization"] = f"Bearer {self.token}"
        payload = self.http.get_json(FINMIND_URL, params=params, headers=headers)
        if not isinstance(payload, dict) or payload.get("status") != 200:
            return []
        rows: List[Dict[str, Any]] = []
        for item in payload.get("data") or []:
            tk = normalize_ticker(str(item.get("stock_id") or ""))
            d = str(item.get("date") or "").strip()
            bp = parse_float(item.get("before_price"))
            ap = parse_float(item.get("after_price"))
            if not tk or not d or not bp or not ap or bp <= 0 or ap <= 0:
                continue
            rows.append(
                {
                    "ticker": tk,
                    "action_date": d,
                    "action_type": "split",
                    "before_price": bp,
                    "after_price": ap,
                    "factor": round(ap / bp, 8),
                    "note": str(item.get("type") or "拆股/面額變更"),
                    "source": "finmind_split",
                }
            )
        return rows

    def fetch_dividend_results(
        self, ticker: str, start_date: str = "2020-01-01"
    ) -> List[Dict[str, Any]]:
        """抓取單檔官方除權息結果表（精確 before_price / after_price）。"""
        code = normalize_ticker(ticker)
        raw = self._query("TaiwanStockDividendResult", code, start_date)
        rows: List[Dict[str, Any]] = []
        for item in raw:
            d = str(item.get("date") or "").strip()
            bp = parse_float(item.get("before_price"))
            ap = parse_float(item.get("after_price"))
            if not d or not bp or not ap or bp <= 0 or ap <= 0:
                continue
            kind = str(item.get("stock_or_cache_dividend") or "除權息")
            div_v = parse_float(item.get("stock_and_cache_dividend"))
            note = f"除{kind}" + (f" {div_v:.2f}" if div_v else "")
            rows.append(
                {
                    "ticker": code,
                    "action_date": d,
                    "action_type": "dividend",
                    "before_price": bp,
                    "after_price": ap,
                    "factor": round(ap / bp, 8),
                    "note": note,
                    "source": "finmind_div",
                }
            )
        return rows

    def fetch_capital_reductions(
        self, ticker: str, start_date: str = "2020-01-01"
    ) -> List[Dict[str, Any]]:
        """抓取單檔官方減資恢復買賣參考價表。"""
        code = normalize_ticker(ticker)
        raw = self._query("TaiwanStockCapitalReductionReferencePrice", code, start_date)
        rows: List[Dict[str, Any]] = []
        for item in raw:
            d = str(item.get("date") or "").strip()
            bp = parse_float(item.get("ClosingPriceonTheLastTradingDay"))
            ap = parse_float(item.get("PostReductionReferencePrice")) or parse_float(
                item.get("OpeningReferencePrice")
            )
            if not d or not bp or not ap or bp <= 0 or ap <= 0:
                continue
            reason = str(item.get("ReasonforCapitalReduction") or "減資")
            rows.append(
                {
                    "ticker": code,
                    "action_date": d,
                    "action_type": "capital_reduction",
                    "before_price": bp,
                    "after_price": ap,
                    "factor": round(ap / bp, 8),
                    "note": f"減資({reason})",
                    "source": "finmind_capred",
                }
            )
        return rows
