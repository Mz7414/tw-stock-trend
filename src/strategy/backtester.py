"""單支股票歷史策略訊號重播引擎（純分析與績效檢核，無本金配置與下單）。

核心原則：
1. 直接呼叫現行 `src.strategy.screener._evaluate_candidate_core`，與每日實盤選股邏輯 100% 一致。
2. 嚴格防前視偏差：月營收於次月 11 日才生效；價量、三大法人、融資、大盤均線僅使用當日（含）以前資料。
3. 缺漏資料優雅降級與誠實揭露：歷史集保（TDCC）與全市場族群共振明確標註 N/A，絕不捏造數據。
4. 獨立本地 JSON 快取（`data/backtest_cache/`），避免重複消耗 FinMind API 額度。
"""

from __future__ import annotations

import datetime
import json
import logging
import statistics
import time
from collections import Counter, defaultdict
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence

from src.data_sources.finmind_client import FinMindClient
from src.data_sources.http_client import ResilientHttpClient
from src.storage.db import CacheDB
from src.strategy.screener import (
    _evaluate_candidate_core,
    check_forbidden_zone,
    compute_sma,
)
from src.utils.cleaner import normalize_ticker

CACHE_TTL_HOURS = 12


def _rev_effective_date(year_month: str) -> str:
    """月營收嚴格防前視偏差：YYYY-MM 營收統一於次月 11 日（法定公告日 10 日後）生效。"""
    y, m = map(int, year_month.split("-"))
    if m == 12:
        return f"{y + 1:04d}-01-11"
    return f"{y:04d}-{m + 1:02d}-11"


def _shift_date(date_str: str, days: int) -> str:
    dt = datetime.date.fromisoformat(date_str)
    return (dt + datetime.timedelta(days=days)).isoformat()


def _sma_series(values: Sequence[float], window: int) -> List[Optional[float]]:
    out: List[Optional[float]] = []
    acc = 0.0
    for i, v in enumerate(values):
        acc += v
        if i >= window:
            acc -= values[i - window]
        if i >= window - 1:
            out.append(round(acc / window, 2))
        else:
            out.append(None)
    return out


def _forward_stats(
    prices: Sequence[Dict[str, Any]], idx: int, horizons: Sequence[int] = (20, 60)
) -> Dict[str, Optional[float]]:
    base_close = float(prices[idx]["close"])
    res: Dict[str, Optional[float]] = {}
    for h in horizons:
        end_i = min(len(prices) - 1, idx + h)
        if end_i <= idx or base_close <= 0:
            res[f"ret_{h}d"] = None
            res[f"max_{h}d"] = None
            res[f"min_{h}d"] = None
            continue
        window = prices[idx + 1 : end_i + 1]
        end_close = float(prices[end_i]["close"])
        max_close = max(float(p["close"]) for p in window)
        min_close = min(float(p["close"]) for p in window)
        res[f"ret_{h}d"] = round((end_close / base_close - 1.0) * 100.0, 1)
        res[f"max_{h}d"] = round((max_close / base_close - 1.0) * 100.0, 1)
        res[f"min_{h}d"] = round((min_close / base_close - 1.0) * 100.0, 1)
    return res


def _cluster_signals(
    signals: Sequence[Dict[str, Any]], cooldown_days: int = 15
) -> List[Dict[str, Any]]:
    picked: List[Dict[str, Any]] = []
    last_idx_by_type: Dict[str, int] = {}
    for sig in signals:
        st = sig["signal_type"]
        idx = int(sig["idx"])
        if idx - last_idx_by_type.get(st, -99999) >= cooldown_days:
            picked.append(sig)
            last_idx_by_type[st] = idx
    return picked


def _build_taiex_regime_map(taiex_rows: Sequence[Dict[str, Any]]) -> Dict[str, str]:
    """依歷史每日 TAIEX 收盤價與 60MA/120MA 計算當日大盤位階燈號。"""
    valid = [r for r in taiex_rows if r.get("close") is not None]
    closes = [float(r["close"]) for r in valid]
    ma60 = _sma_series(closes, 60)
    ma120 = _sma_series(closes, 120)
    out: Dict[str, str] = {}
    for i, r in enumerate(valid):
        c = closes[i]
        m60 = ma60[i]
        m120 = ma120[i]
        if m60 is None or m120 is None:
            out[r["trade_date"]] = "UNKNOWN"
        elif c >= m60:
            out[r["trade_date"]] = "GREEN"
        elif c >= m120:
            out[r["trade_date"]] = "YELLOW"
        else:
            out[r["trade_date"]] = "RED"
    return out


class SingleStockBacktester:
    """單支股票歷史訊號重播器（支援本地 JSON 快取與 FinMind 自動補抓）。"""

    def __init__(
        self,
        db: CacheDB,
        cfg: Dict[str, Any],
        cache_dir: Optional[Path] = None,
        finmind: Optional[FinMindClient] = None,
        logger: Optional[logging.Logger] = None,
    ) -> None:
        self.db = db
        self.cfg = cfg
        self.logger = logger or logging.getLogger("tw4d.backtest")
        if cache_dir is None:
            db_parent = Path(db.db_path).parent if hasattr(db, "db_path") else Path("data")
            cache_dir = db_parent / "backtest_cache"
        self.cache_dir = Path(cache_dir)
        self.cache_dir.mkdir(parents=True, exist_ok=True)

        if finmind is None:
            api_cfg = cfg.get("api") or {}
            http = ResilientHttpClient(
                timeout=int(api_cfg.get("request_timeout", 20)),
                retry_times=int(api_cfg.get("retry_times", 2)),
            )
            finmind = FinMindClient(
                http=http,
                token=str(api_cfg.get("finmind_api_token") or ""),
                logger=self.logger,
            )
        self.finmind = finmind

    def _cache_file(self, key: str) -> Path:
        return self.cache_dir / f"{key}.json"

    def _is_cache_fresh(
        self, data: Dict[str, Any], req_price_start: str, req_end: str
    ) -> bool:
        fetched_at = float(data.get("_fetched_at") or 0.0)
        cached_start = str(data.get("_price_start") or "9999-99-99")
        if cached_start > req_price_start:
            return False
        age_hours = (time.time() - fetched_at) / 3600.0
        # 若查詢結束日遠早於快取最後一天，且快取起始日已覆蓋，無須重抓
        prices = data.get("prices") or []
        if prices and prices[-1].get("trade_date", "") >= req_end:
            return True
        return age_hours < CACHE_TTL_HOURS

    def _load_or_fetch_taiex(
        self, price_start: str, end_date: str, force_refresh: bool = False
    ) -> List[Dict[str, Any]]:
        fp = self._cache_file("TAIEX")
        if not force_refresh and fp.exists():
            try:
                with open(fp, "r", encoding="utf-8") as f:
                    cached = json.load(f)
                if self._is_cache_fresh(cached, price_start, end_date):
                    return cached.get("prices") or []
            except Exception:
                pass

        try:
            rows = self.finmind.fetch_taiex_history(start_date=price_start)
            if rows:
                payload = {
                    "_fetched_at": time.time(),
                    "_price_start": price_start,
                    "prices": rows,
                }
                with open(fp, "w", encoding="utf-8") as f:
                    json.dump(payload, f, ensure_ascii=False)
                return rows
        except Exception as exc:
            self.logger.warning("抓取歷史 TAIEX 失敗，將以 UNKNOWN 燈號繼續：%s", exc)
        return []

    def _load_or_fetch_ticker(
        self,
        ticker: str,
        market: str,
        price_start: str,
        rev_start: str,
        end_date: str,
        force_refresh: bool = False,
    ) -> Dict[str, Any]:
        fp = self._cache_file(ticker)
        if not force_refresh and fp.exists():
            try:
                with open(fp, "r", encoding="utf-8") as f:
                    cached = json.load(f)
                if self._is_cache_fresh(cached, price_start, end_date):
                    return cached
            except Exception:
                pass

        prices = self.finmind.fetch_stock_daily_prices(
            ticker, start_date=price_start, market=market, use_yfinance_fallback=False
        )
        if not prices:
            raise ValueError(f"查無 `{ticker}` 的歷史日 K 資料（請確認股票代碼是否正確或 API 額度）")

        revs: List[Dict[str, Any]] = []
        insts: List[Dict[str, Any]] = []
        margins: List[Dict[str, Any]] = []
        fetch_warnings: List[str] = []

        try:
            revs = self.finmind.fetch_monthly_revenue(ticker, start_date=rev_start)
        except Exception as exc:
            fetch_warnings.append(f"月營收抓取失敗（{exc}）")

        try:
            insts = self.finmind.fetch_institutional_trades(ticker, start_date=price_start)
        except Exception as exc:
            fetch_warnings.append(f"三大法人抓取失敗（{exc}）")

        try:
            margins = self.finmind.fetch_margin_trading(ticker, start_date=price_start)
        except Exception as exc:
            fetch_warnings.append(f"融資融券抓取失敗（{exc}）")

        payload = {
            "_fetched_at": time.time(),
            "_price_start": price_start,
            "_rev_start": rev_start,
            "ticker": ticker,
            "prices": prices,
            "revs": revs,
            "insts": insts,
            "margins": margins,
            "fetch_warnings": fetch_warnings,
        }
        with open(fp, "w", encoding="utf-8") as f:
            json.dump(payload, f, ensure_ascii=False)
        return payload

    def run(
        self,
        ticker: str,
        start_date: str = "2023-01-01",
        end_date: Optional[str] = None,
        cooldown_days: int = 15,
        force_refresh: bool = False,
    ) -> Dict[str, Any]:
        """針對單支股票執行歷史訊號重播，回傳前端圖表與績效統計所需全部資料。"""
        code = normalize_ticker(ticker)
        if not code:
            raise ValueError("請輸入有效的台股代碼（例如 2603、2408、6446）")

        today_str = datetime.date.today().isoformat()
        end_str = (end_date or today_str).strip()
        start_str = start_date.strip()
        # 驗證日期格式
        datetime.date.fromisoformat(start_str)
        datetime.date.fromisoformat(end_str)
        if start_str > end_str:
            raise ValueError("起始日期不可晚於結束日期")

        info = self.db.get_stock_info(code) or {
            "ticker": code,
            "name": code,
            "market": "TWSE",
            "industry": "",
        }
        market = str(info.get("market") or "TWSE")

        # 預留暖身期：日 K 需 260+ 交易日（約 420 日曆日），月營收需 15 個月以上（約 500 日曆日）
        price_start = _shift_date(start_str, -430)
        rev_start = _shift_date(start_str, -520)

        raw = self._load_or_fetch_ticker(
            ticker=code,
            market=market,
            price_start=price_start,
            rev_start=rev_start,
            end_date=end_str,
            force_refresh=force_refresh,
        )
        taiex_rows = self._load_or_fetch_taiex(
            price_start=price_start, end_date=end_str, force_refresh=force_refresh
        )
        taiex_regime_map = _build_taiex_regime_map(taiex_rows)

        prices = [
            p
            for p in raw["prices"]
            if p.get("trade_date", "") <= end_str
            and p.get("close") is not None
            and float(p["close"]) > 0
        ]
        if len(prices) < 30:
            raise ValueError(f"`{code}` 在指定區間內有效日 K 不足 30 筆，無法進行均線與訊號回測")

        revs = sorted(raw.get("revs") or [], key=lambda r: r["year_month"])
        for r in revs:
            r["_eff"] = _rev_effective_date(r["year_month"])
        insts = sorted(raw.get("insts") or [], key=lambda x: x["trade_date"])
        margins_sorted = sorted(raw.get("margins") or [], key=lambda x: x["trade_date"])

        # 偵測未還原股價之重大跳階（減資／超高除息）提醒使用者
        corp_notes: List[str] = []
        for i in range(1, len(prices)):
            td_cur = prices[i]["trade_date"]
            if td_cur < start_str:
                continue
            p0 = float(prices[i - 1]["close"])
            p1 = float(prices[i]["close"])
            if p0 > 0:
                ratio = p1 / p0
                if ratio > 1.18:
                    corp_notes.append(
                        f"{td_cur} 價格跳升 {(ratio - 1) * 100:+.1f}%（{p0:.1f} → {p1:.1f}，可能為減資或無漲跌幅限制）"
                    )
                elif ratio < 0.75:
                    corp_notes.append(
                        f"{td_cur} 價格跳空 {(ratio - 1) * 100:+.1f}%（{p0:.1f} → {p1:.1f}，可能為大額除權息或分割）"
                    )

        # 計算全段均線供前端繪圖
        all_closes = [float(p["close"]) for p in prices]
        all_vals = [float(p.get("turnover_twd") or 0.0) for p in prices]
        ma10_all = _sma_series(all_closes, 10)
        ma20_all = _sma_series(all_closes, 20)
        ma60_all = _sma_series(all_closes, 60)
        ma120_all = _sma_series(all_closes, 120)
        ma240_all = _sma_series(all_closes, 240)
        taiex_close_map = {
            r["trade_date"]: float(r["close"])
            for r in taiex_rows
            if r.get("close") is not None and float(r["close"]) > 0
        }

        all_signals: List[Dict[str, Any]] = []
        block_reasons: Counter[str] = Counter()
        regime_days: Counter[str] = Counter()
        eval_days = 0
        forbidden_days = 0
        series_out: List[Dict[str, Any]] = []

        st_cfg = self.cfg.get("strategy") or {}
        liq_by_val = bool(st_cfg.get("liquidity_by_value_primary", True))
        b_min_val = float(st_cfg.get("track_b_min_avg_val_twd", 50_000_000))
        max_margin_b = float(st_cfg.get("track_b_max_margin_usage_pct", 55.0))

        i_ptr = 0
        r_ptr = 0
        m_ptr = 0

        for idx, p in enumerate(prices):
            td = p["trade_date"]
            while i_ptr < len(insts) and insts[i_ptr]["trade_date"] <= td:
                i_ptr += 1
            while r_ptr < len(revs) and revs[r_ptr]["_eff"] <= td:
                r_ptr += 1
            while m_ptr < len(margins_sorted) and margins_sorted[m_ptr]["trade_date"] <= td:
                m_ptr += 1

            if td < start_str:
                continue

            light = taiex_regime_map.get(td, "UNKNOWN")
            series_out.append(
                {
                    "d": td,
                    "o": round(float(p["open"]), 2) if p.get("open") is not None else round(float(p["close"]), 2),
                    "h": round(float(p["high"]), 2) if p.get("high") is not None else round(float(p["close"]), 2),
                    "l": round(float(p["low"]), 2) if p.get("low") is not None else round(float(p["close"]), 2),
                    "c": round(float(p["close"]), 2),
                    "v": round(float(p.get("volume_shares") or 0) / 1000.0, 0),
                    "chg": round(float(p.get("change_pct") or 0.0), 2),
                    "ma20": ma20_all[idx],
                    "ma60": ma60_all[idx],
                    "ma120": ma120_all[idx],
                    "ma240": ma240_all[idx],
                    "light": light,
                }
            )

            if idx < 60:
                continue

            eval_days += 1
            regime_days[light] += 1

            p_slice = prices[max(0, idx - 300) : idx + 1]
            r_slice = revs[max(0, r_ptr - 24) : r_ptr]
            i_slice = insts[max(0, i_ptr - 30) : i_ptr]
            m_slice = margins_sorted[max(0, m_ptr - 6) : m_ptr]
            m_latest = m_slice[-1] if m_slice and m_slice[-1]["trade_date"] == td else (m_slice[-1] if m_slice else None)

            ev = _evaluate_candidate_core(
                ticker=code,
                info=info,
                prices=p_slice,
                revs=r_slice,
                insts=i_slice,
                margin=m_latest,
                margins=m_slice,
                tdcc=[],
                top_sector_norms={},
                resonant_ticker_themes={},
                sentiment={},
                ann_map={},
                cfg=self.cfg,
            )

            status = ev.get("status")
            if status == "forbidden":
                forbidden_days += 1
                for fr in ev.get("forbidden_reasons") or []:
                    block_reasons[f"禁區：{fr.split('（')[0]}"] += 1
                continue

            hits = []
            if ev.get("track_a"):
                hits.append(("track_a", ev["track_a"]))
            if ev.get("track_b"):
                hits.append(("track_b", ev["track_b"]))
            if ev.get("early_radar"):
                hits.append(("early_radar", ev["early_radar"]))

            if hits:
                fstats = _forward_stats(prices, idx, (20, 60))
                for st, payload in hits:
                    all_signals.append(
                        {
                            "idx": idx,
                            "trade_date": td,
                            "signal_type": st,
                            "close": payload["close"],
                            "change_pct": payload["change_pct"],
                            "rev_yoy": payload.get("rev_yoy"),
                            "rev_mom": payload.get("rev_mom"),
                            "avg_vol_lots": payload.get("avg_vol_lots"),
                            "avg_val_yi": payload.get("avg_val_yi"),
                            "margin_usage_pct": payload.get("margin_usage_pct"),
                            "pattern": payload.get("pattern", ""),
                            "inst_summary": payload.get("inst_summary", ""),
                            "high_level_warning": bool(payload.get("high_level_warning")),
                            "high_margin_warning": bool(payload.get("high_margin_warning")),
                            "risk_warnings": payload.get("risk_warnings") or [],
                            "taiex_light": light,
                            **fstats,
                        }
                    )
            else:
                # 記錄未觸發的常見阻擋主因（供使用者診斷為何某段期間沒選到）
                if float(ev.get("avg_val_yi") or 0.0) * 1e8 < b_min_val and liq_by_val:
                    block_reasons["流動性：20日均成交值未達門檻"] += 1
                elif m_latest and m_latest.get("margin_usage_pct") is not None and float(m_latest["margin_usage_pct"]) >= max_margin_b:
                    block_reasons[f"籌碼：融資使用率 ≥ {max_margin_b:.0f}%"] += 1
                elif r_slice and r_slice[-1].get("yoy_pct") is not None and float(r_slice[-1]["yoy_pct"]) < 15.0:
                    block_reasons["基本面：月營收 YoY < 15%"] += 1
                elif i_slice and sum(int(x.get("total_net_shares") or 0) for x in i_slice[-5:]) <= 0:
                    block_reasons["籌碼：三大法人近 5 日賣超"] += 1
                else:
                    block_reasons["技術：未達突破或量縮回測型態"] += 1

        if not series_out:
            raise ValueError(f"`{code}` 在 {start_str} ～ {end_str} 區間無交易資料")

        key_signals = _cluster_signals(all_signals, cooldown_days=cooldown_days)
        all_counts = dict(Counter(s["signal_type"] for s in all_signals))
        key_counts = dict(Counter(s["signal_type"] for s in key_signals))

        # 計算分訊號績效統計
        stats_by_type: Dict[str, Dict[str, Any]] = {}
        for st in ("early_radar", "track_a", "track_b"):
            items = [s for s in key_signals if s["signal_type"] == st]
            m60 = [s["max_60d"] for s in items if s.get("max_60d") is not None]
            r60 = [s["ret_60d"] for s in items if s.get("ret_60d") is not None]
            m20 = [s["max_20d"] for s in items if s.get("max_20d") is not None]
            stats_by_type[st] = {
                "key_count": len(items),
                "total_days": all_counts.get(st, 0),
                "median_max_20d": round(statistics.median(m20), 1) if m20 else None,
                "median_max_60d": round(statistics.median(m60), 1) if m60 else None,
                "avg_max_60d": round(statistics.mean(m60), 1) if m60 else None,
                "median_ret_60d": round(statistics.median(r60), 1) if r60 else None,
                "hit_15_pct": round(sum(1 for x in m60 if x >= 15.0) / len(m60) * 100.0, 1) if m60 else None,
                "hit_30_pct": round(sum(1 for x in m60 if x >= 30.0) / len(m60) * 100.0, 1) if m60 else None,
                "drop_15_pct": round(sum(1 for x in r60 if x <= -15.0) / len(r60) * 100.0, 1) if r60 else None,
            }

        # 大盤紅綠燈下訊號分佈（觀察空頭紅燈期與多頭綠燈期表現差異）
        regime_breakdown: Dict[str, Dict[str, Any]] = {}
        for lg in ("GREEN", "YELLOW", "RED"):
            items = [s for s in key_signals if s.get("taiex_light") == lg]
            r60 = [s["ret_60d"] for s in items if s.get("ret_60d") is not None]
            m60 = [s["max_60d"] for s in items if s.get("max_60d") is not None]
            regime_breakdown[lg] = {
                "trading_days": regime_days.get(lg, 0),
                "key_signals": len(items),
                "median_max_60d": round(statistics.median(m60), 1) if m60 else None,
                "median_ret_60d": round(statistics.median(r60), 1) if r60 else None,
                "drop_15_pct": round(sum(1 for x in r60 if x <= -15.0) / len(r60) * 100.0, 1) if r60 else None,
            }

        min_pt = min(series_out, key=lambda x: x["c"])
        max_pt = max(series_out, key=lambda x: x["c"])
        first_c = series_out[0]["c"]
        last_c = series_out[-1]["c"]
        bh_pct = round((last_c / first_c - 1.0) * 100.0, 1) if first_c > 0 else None

        missing_dims = [
            "歷史集保股權分散（TDCC 4週大戶變化）：N/A（FinMind 免費/註冊方案不提供歷史集保，該項略過）",
            "當日全市場族群共振：N/A（單股回測不含 1,800 檔同步漲幅，乙軌統一以「方案 C 單兵突圍」判定）",
            "歷史新聞與 PTT 輿情熱度：N/A（僅作實盤輔助，不影響技術籌碼過濾）",
        ]
        if raw.get("fetch_warnings"):
            missing_dims.extend(raw["fetch_warnings"])

        # ==================== 趨勢獵人「年線甦醒點火日」＋「甲軌寬鬆大波段黃金版」實戰回測 ====================
        awakening_signals: List[Dict[str, Any]] = []
        last_awake_idx = -999
        wide_trades: List[Dict[str, Any]] = []
        in_pos = False
        pos_entry_date = ""
        pos_entry_price = 0.0
        pos_entry_idx = 0
        pos_hi_close = 0.0
        pos_ratchet = 0.0
        pending_entry_sig: Optional[Dict[str, Any]] = None
        round_trip_cost_pct = 0.78

        inst_ptr2 = 0
        rev_ptr2 = 0
        for idx, p in enumerate(prices):
            td = p["trade_date"]
            while inst_ptr2 < len(insts) and insts[inst_ptr2]["trade_date"] <= td:
                inst_ptr2 += 1
            while rev_ptr2 < len(revs) and revs[rev_ptr2]["_eff"] <= td:
                rev_ptr2 += 1

            c = float(p["close"])
            o = float(p["open"]) if p.get("open") is not None else c
            lo = float(p["low"]) if p.get("low") is not None else c

            if idx > 0 and float(prices[idx - 1]["close"]) > 0:
                ov_ratio = o / float(prices[idx - 1]["close"])
                if ov_ratio > 1.18 or ov_ratio < 0.78:
                    pending_entry_sig = None
                    if in_pos:
                        in_pos = False
                        continue

            if pending_entry_sig is not None and not in_pos:
                prev_c = float(pending_entry_sig["sig_close"])
                gap_pct = ((o / prev_c) - 1.0) * 100.0 if prev_c > 0 else 99.0
                if gap_pct <= 4.0 and o > 0:
                    in_pos = True
                    pos_entry_date = td
                    pos_entry_price = o
                    pos_entry_idx = idx
                    pos_hi_close = max(o, c)
                    pos_ratchet = o * 0.92
                pending_entry_sig = None

            if in_pos and idx > pos_entry_idx:
                exit_reason = None
                exit_price = c
                cloud_stop = pos_entry_price * 0.90
                if lo <= cloud_stop:
                    exit_reason = "盤中-10%雲端保命單"
                    exit_price = min(o, cloud_stop)
                else:
                    max_fav = ((pos_hi_close / pos_entry_price) - 1.0) * 100.0
                    m60_cur = ma60_all[idx]
                    if max_fav >= 80.0:
                        cand_stop = max(pos_entry_price * 1.012, pos_hi_close * 0.90, m60_cur or 0.0)
                        pos_ratchet = max(pos_ratchet, cand_stop)
                        if c <= pos_ratchet:
                            exit_reason = "高點回檔10%/60MA（倍數右肩鎖利）"
                    elif max_fav >= 15.0:
                        cand_stop = max(pos_entry_price * 1.012, pos_hi_close * 0.85, m60_cur or 0.0)
                        pos_ratchet = max(pos_ratchet, cand_stop)
                        if c <= pos_ratchet:
                            exit_reason = (
                                "跌破60MA季線（趨勢結束）"
                                if (m60_cur and abs(pos_ratchet - m60_cur) < 1e-6)
                                else "高點回檔15%（右肩鎖利）"
                            )
                    elif max_fav >= 7.0:
                        pos_ratchet = max(pos_ratchet, pos_entry_price * 1.012)
                        if c <= pos_ratchet:
                            exit_reason = "第二層提早保本(+1.2%)"
                    else:
                        if c <= pos_entry_price * 0.92:
                            exit_reason = "第一層硬停損(-8%)"

                if exit_reason:
                    net_ret = round(((exit_price / pos_entry_price) - 1.0) * 100.0 - round_trip_cost_pct, 2)
                    max_f = round(((pos_hi_close / pos_entry_price) - 1.0) * 100.0, 1)
                    wide_trades.append(
                        {
                            "entry_date": pos_entry_date,
                            "exit_date": td,
                            "hold_days": idx - pos_entry_idx,
                            "entry_price": round(pos_entry_price, 2),
                            "exit_price": round(exit_price, 2),
                            "net_return_pct": net_ret,
                            "max_fav_pct": max_f,
                            "exit_reason": exit_reason,
                        }
                    )
                    in_pos = False
                else:
                    pos_hi_close = max(pos_hi_close, c)

            if td < start_str or idx < 65:
                continue

            m10_v = ma10_all[idx]
            m20_v = ma20_all[idx]
            m60_v = ma60_all[idx]
            m120_v = ma120_all[idx]
            m240_v = ma240_all[idx]
            val5_v = sum(all_vals[idx - 4 : idx + 1]) / 5.0
            val20_v = sum(all_vals[idx - 19 : idx + 1]) / 20.0
            val60_v = sum(all_vals[idx - 59 : idx + 1]) / 60.0
            ft_slice = insts[max(0, inst_ptr2 - 20) : inst_ptr2]
            ft20_v = sum(float(r.get("foreign_net_shares") or 0) + float(r.get("trust_net_shares") or 0) for r in ft_slice) / 1000.0
            ft10_slice = insts[max(0, inst_ptr2 - 10) : inst_ptr2]
            trust10_v = sum(float(r.get("trust_net_shares") or 0) for r in ft10_slice)
            ft10_v = sum(float(r.get("foreign_net_shares") or 0) + float(r.get("trust_net_shares") or 0) for r in ft10_slice)

            anchor_v = m240_v if m240_v is not None else m120_v
            if (
                idx - last_awake_idx >= 60
                and m60_v is not None
                and anchor_v is not None
                and c > m60_v
                and c >= anchor_v
                and (c / anchor_v - 1.0) <= 0.40
                and c > max(all_closes[idx - 60 : idx])
                and val5_v >= 50_000_000
                and val60_v > 0
                and (val5_v / val60_v) >= 1.8
                and (len(ft_slice) == 0 or ft20_v >= 0)
            ):
                fwd_a = _forward_stats(prices, idx, horizons=(20, 60))
                cur_rev_a = revs[rev_ptr2 - 1] if rev_ptr2 > 0 else None
                awakening_signals.append(
                    {
                        "trade_date": td,
                        "close": round(c, 2),
                        "vol_ratio": round(val5_v / val60_v, 2),
                        "yoy_pct": round(float(cur_rev_a["yoy_pct"]), 1) if (cur_rev_a and cur_rev_a.get("yoy_pct") is not None) else None,
                        "ft_20d_lots": round(ft20_v, 0),
                        "taiex_light": taiex_regime_map.get(td, "UNKNOWN"),
                        **fwd_a,
                    }
                )
                last_awake_idx = idx

            if not in_pos and pending_entry_sig is None and idx < len(prices) - 1:
                light_cur = taiex_regime_map.get(td, "UNKNOWN")
                if light_cur in ("GREEN", "UNKNOWN") and m10_v and m20_v and m60_v and m120_v and val20_v >= 100_000_000:
                    if c >= m20_v > m60_v > m120_v:
                        hi250 = max(all_closes[max(0, idx - 250) : idx + 1])
                        rs60_v = None
                        td60 = prices[idx - 60]["trade_date"]
                        if td in taiex_close_map and td60 in taiex_close_map and all_closes[idx - 60] > 0:
                            rs60_v = ((c / all_closes[idx - 60] - 1.0) - (taiex_close_map[td] / taiex_close_map[td60] - 1.0)) * 100.0
                        cur_revs_ok = False
                        if rev_ptr2 >= 12:
                            r_win = revs[:rev_ptr2]
                            cur_y = r_win[-1].get("yoy_pct")
                            m3_r = sum(float(x.get("revenue_thousand") or 0) for x in r_win[-3:]) / 3.0
                            m12_r = sum(float(x.get("revenue_thousand") or 0) for x in r_win[-12:]) / 12.0
                            if cur_y is not None and float(cur_y) >= 15.0 and m3_r > m12_r:
                                cur_revs_ok = True
                        inst_ok_w = (len(ft10_slice) == 0) or (trust10_v > 0 or ft10_v > 0)
                        pullback_10ma_red = (lo <= m10_v * 1.02) and (c >= m10_v * 0.99) and (c > o)
                        if (
                            cur_revs_ok
                            and inst_ok_w
                            and c >= hi250 * 0.88
                            and (rs60_v is None or rs60_v >= 15.0)
                            and pullback_10ma_red
                        ):
                            pending_entry_sig = {"sig_date": td, "sig_close": c}

        if in_pos and prices:
            last_p = float(prices[-1]["close"])
            net_ret = round(((last_p / pos_entry_price) - 1.0) * 100.0 - round_trip_cost_pct, 2)
            max_f = round(((max(pos_hi_close, last_p) / pos_entry_price) - 1.0) * 100.0, 1)
            wide_trades.append(
                {
                    "entry_date": pos_entry_date,
                    "exit_date": prices[-1]["trade_date"],
                    "hold_days": len(prices) - 1 - pos_entry_idx,
                    "entry_price": round(pos_entry_price, 2),
                    "exit_price": round(last_p, 2),
                    "net_return_pct": net_ret,
                    "max_fav_pct": max_f,
                    "exit_reason": "期末持有中（未觸發出場）",
                }
            )

        w_cnt = len(wide_trades)
        w_wins = [t for t in wide_trades if t["net_return_pct"] > 0]
        w_losses = [t for t in wide_trades if t["net_return_pct"] <= 0]
        w_cum = 1.0
        for t in wide_trades:
            w_cum *= (1.0 + t["net_return_pct"] / 100.0)
        gross_win = sum(t["net_return_pct"] for t in w_wins)
        gross_loss = abs(sum(t["net_return_pct"] for t in w_losses))
        track_a_wide_sim = {
            "trade_count": w_cnt,
            "win_rate_pct": round(len(w_wins) / w_cnt * 100.0, 1) if w_cnt else None,
            "avg_return_pct": round(sum(t["net_return_pct"] for t in wide_trades) / w_cnt, 2) if w_cnt else None,
            "cum_return_pct": round((w_cum - 1.0) * 100.0, 1) if w_cnt else 0.0,
            "profit_factor": round(gross_win / gross_loss, 2) if gross_loss > 0 else (99.0 if gross_win > 0 else None),
            "best_trade_pct": round(max(t["net_return_pct"] for t in wide_trades), 1) if w_cnt else None,
            "worst_trade_pct": round(min(t["net_return_pct"] for t in wide_trades), 1) if w_cnt else None,
            "trades": wide_trades,
        }

        return {
            "meta": {
                "ticker": code,
                "name": info.get("name") or code,
                "market": market,
                "industry": info.get("industry") or "",
                "requested_start": start_str,
                "requested_end": end_str,
                "actual_start": series_out[0]["d"],
                "actual_end": series_out[-1]["d"],
                "eval_days": eval_days,
                "forbidden_days": forbidden_days,
                "cooldown_days": cooldown_days,
                "first_close": first_c,
                "last_close": last_c,
                "buy_and_hold_pct": bh_pct,
                "min_price": {"date": min_pt["d"], "close": min_pt["c"]},
                "max_price": {"date": max_pt["d"], "close": max_pt["c"]},
                "recommend_log_scale": (max_pt["c"] / max(min_pt["c"], 0.01)) >= 4.0,
                "corporate_action_notes": corp_notes,
                "missing_dimensions": missing_dims,
            },
            "all_signal_counts": all_counts,
            "key_signal_counts": key_counts,
            "stats_by_type": stats_by_type,
            "regime_breakdown": regime_breakdown,
            "block_summary": [
                {"reason": k, "days": v, "pct": round(v / max(eval_days, 1) * 100.0, 1)}
                for k, v in block_reasons.most_common(6)
            ],
            "key_signals": key_signals,
            "awakening_signals": awakening_signals,
            "track_a_wide_sim": track_a_wide_sim,
            "all_signal_points": [
                {"d": s["trade_date"], "t": s["signal_type"], "c": s["close"]}
                for s in all_signals
            ],
            "series": series_out,
        }
