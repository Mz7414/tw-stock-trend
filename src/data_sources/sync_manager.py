"""統一資料同步協調器（全市場批次優先、FinMind 增量補歷史、優雅容錯降級）。"""

from __future__ import annotations

import datetime
import logging
from typing import Any, Dict, List, Optional, Sequence

from src.data_sources.finmind_client import FinMindClient
from src.data_sources.http_client import NonRetryableHttpError, ResilientHttpClient
from src.data_sources.tdcc_client import TdccClient
from src.data_sources.tpex_client import TpexClient
from src.data_sources.twse_client import TwseClient
from src.storage.db import CacheDB
from src.utils.cleaner import is_common_stock, normalize_ticker


class SyncManager:
    """協調 TWSE / TPEx / TDCC / MOPS / FinMind 同步至本地 SQLite 快取。"""

    def __init__(
        self,
        cfg: Dict[str, Any],
        db: CacheDB,
        logger: Optional[logging.Logger] = None,
    ) -> None:
        self.cfg = cfg
        self.db = db
        self.logger = logger or logging.getLogger("tw4d.sync")

        api_cfg = cfg.get("api") or {}
        self.http = ResilientHttpClient(
            timeout=int(api_cfg.get("request_timeout", 15)),
            retry_times=int(api_cfg.get("retry_times", 2)),
            delay_sec=float(api_cfg.get("request_delay_sec", 0.35)),
            verify_ssl=bool(api_cfg.get("verify_ssl", True)),
            logger=self.logger,
        )
        self.twse = TwseClient(self.http, logger=self.logger)
        self.tpex = TpexClient(self.http, logger=self.logger)
        self.tdcc = TdccClient(self.http, logger=self.logger)
        self.finmind = FinMindClient(
            self.http,
            token=str(api_cfg.get("finmind_api_token") or ""),
            logger=self.logger,
        )
        self._finmind_tdcc_blocked = False

    def _run_step(self, task_name: str, source: str, fn) -> Dict[str, Any]:
        """單步容錯包裝：捕獲任何例外、寫入 sync_logs，不中斷整體同步流程。"""
        try:
            count, target_date = fn()
            self.db.log_sync(
                task_name=task_name,
                source=source,
                status="ok",
                rows_affected=count,
                target_date=target_date or "",
            )
            self.logger.info("[OK] %s (%s): 寫入 %d 筆 (日期: %s)", task_name, source, count, target_date or "-")
            return {"status": "ok", "rows": count, "date": target_date or "", "error": ""}
        except Exception as exc:
            msg = str(exc)
            self.db.log_sync(
                task_name=task_name,
                source=source,
                status="error",
                rows_affected=0,
                message=msg[:400],
            )
            self.logger.error("[FAIL] %s (%s): %s", task_name, source, msg)
            return {"status": "error", "rows": 0, "date": "", "error": msg}

    def _load_industry_map(self) -> Dict[str, str]:
        cur = self.db.conn.execute("SELECT ticker, industry FROM stocks WHERE industry != ''")
        return {str(r["ticker"]): str(r["industry"]) for r in cur.fetchall()}

    def sync_monthly_revenue_all(self) -> Dict[str, Any]:
        """同步全體上市櫃最新月營收彙總（同步補齊各股所屬產業別）。"""
        summary: Dict[str, Any] = {}

        def _twse_rev():
            revs, stocks = self.twse.fetch_monthly_revenue()
            self.db.upsert_stocks(stocks)
            n = self.db.upsert_monthly_revenue(revs)
            latest_ym = max((r["year_month"] for r in revs), default="")
            return n, latest_ym

        def _tpex_rev():
            revs, stocks = self.tpex.fetch_monthly_revenue()
            self.db.upsert_stocks(stocks)
            n = self.db.upsert_monthly_revenue(revs)
            latest_ym = max((r["year_month"] for r in revs), default="")
            return n, latest_ym

        summary["twse_mops_rev"] = self._run_step("monthly_revenue", "twse_mops", _twse_rev)
        summary["tpex_mops_rev"] = self._run_step("monthly_revenue", "tpex_mops", _tpex_rev)
        return summary

    def sync_weekly_tdcc_all(self) -> Dict[str, Any]:
        """同步最新一週全市場集保股權分散表（TDCC 開放資料單次下載）。"""

        def _tdcc():
            rows = self.tdcc.fetch_latest_all()
            n = self.db.upsert_tdcc_holdings(rows)
            latest_d = max((r["data_date"] for r in rows), default="")
            return n, latest_d

        return {"tdcc_all": self._run_step("weekly_tdcc", "tdcc_opendata", _tdcc)}

    def sync_daily_market(self, include_mops_news: bool = True) -> Dict[str, Any]:
        """同步每日全市場收盤價量、三大法人、融資融券、類股比重、注意／處置與重訊。"""
        summary: Dict[str, Any] = {}
        twse_total_turnover: Optional[float] = None
        tpex_prices_cache: List[Dict[str, Any]] = []

        # 若 stocks 表尚未建立產業別，先抓一次月營收彙總自動補齊所有上市櫃公司產業分類
        if not self._load_industry_map():
            self.logger.info("偵測到尚未載入公司產業分類，先行同步 MOPS 月營收彙總以建立全市場產業對照表...")
            summary.update(self.sync_monthly_revenue_all())

        def _twse_quotes():
            nonlocal twse_total_turnover
            prices, stocks = self.twse.fetch_daily_quotes()
            self.db.upsert_stocks(stocks)
            n = self.db.upsert_daily_prices(prices)
            latest_d = max((p["trade_date"] for p in prices), default="")
            # 僅加總一般普通股成交額作為類股比重分母（與官方類股結構對齊）
            twse_total_turnover = sum(
                float(p["turnover_twd"] or 0.0)
                for p in prices
                if is_common_stock(p["ticker"])
            )
            return n, latest_d

        def _tpex_quotes():
            nonlocal tpex_prices_cache
            prices, stocks = self.tpex.fetch_daily_quotes()
            tpex_prices_cache = prices
            self.db.upsert_stocks(stocks)
            n = self.db.upsert_daily_prices(prices)
            latest_d = max((p["trade_date"] for p in prices), default="")
            return n, latest_d

        def _twse_taiex():
            rows = self.twse.fetch_taiex_month()
            n = self.db.upsert_market_index(rows)
            latest_d = max((r["trade_date"] for r in rows), default="")
            return n, latest_d

        def _twse_inst():
            rows = self.twse.fetch_institutional_trades()
            n = self.db.upsert_institutional_trades(rows)
            latest_d = max((r["trade_date"] for r in rows), default="")
            return n, latest_d

        def _tpex_inst():
            rows = self.tpex.fetch_institutional_trades()
            n = self.db.upsert_institutional_trades(rows)
            latest_d = max((r["trade_date"] for r in rows), default="")
            return n, latest_d

        def _twse_margin():
            rows = self.twse.fetch_margin_trading()
            n = self.db.upsert_margin_trading(rows)
            latest_d = max((r["trade_date"] for r in rows), default="")
            return n, latest_d

        def _tpex_margin():
            rows = self.tpex.fetch_margin_trading()
            n = self.db.upsert_margin_trading(rows)
            latest_d = max((r["trade_date"] for r in rows), default="")
            return n, latest_d

        def _twse_sector():
            rows = self.twse.fetch_sector_flows(total_market_turnover=twse_total_turnover)
            n = self.db.upsert_sector_flows(rows)
            latest_d = max((r["trade_date"] for r in rows), default="")
            return n, latest_d

        def _tpex_sector():
            ind_map = self._load_industry_map()
            rows = self.tpex.compute_sector_flows(tpex_prices_cache, ind_map)
            n = self.db.upsert_sector_flows(rows)
            latest_d = max((r["trade_date"] for r in rows), default="")
            return n, latest_d

        def _twse_ann():
            rows = self.twse.fetch_announcements()
            n = self.db.upsert_announcements(rows)
            latest_d = max((r["announce_date"] for r in rows), default="")
            return n, latest_d

        def _tpex_ann():
            rows = self.tpex.fetch_announcements()
            n = self.db.upsert_announcements(rows)
            latest_d = max((r["announce_date"] for r in rows), default="")
            return n, latest_d

        summary["twse_quotes"] = self._run_step("daily_quotes", "twse", _twse_quotes)
        summary["tpex_quotes"] = self._run_step("daily_quotes", "tpex", _tpex_quotes)
        summary["twse_taiex_month"] = self._run_step("taiex_month", "twse", _twse_taiex)
        summary["twse_inst"] = self._run_step("institutional", "twse", _twse_inst)
        summary["tpex_inst"] = self._run_step("institutional", "tpex", _tpex_inst)
        summary["twse_margin"] = self._run_step("margin", "twse", _twse_margin)
        summary["tpex_margin"] = self._run_step("margin", "tpex", _tpex_margin)
        summary["twse_sector"] = self._run_step("sector_flows", "twse", _twse_sector)
        summary["tpex_sector"] = self._run_step("sector_flows", "tpex", _tpex_sector)
        summary["twse_announcements"] = self._run_step("announcements", "twse", _twse_ann)
        summary["tpex_announcements"] = self._run_step("announcements", "tpex", _tpex_ann)

        if include_mops_news:
            def _twse_mat():
                rows = self.twse.fetch_material_news()
                n = self.db.upsert_material_news(rows)
                latest_d = max((r["announce_date"] for r in rows), default="")
                return n, latest_d

            def _tpex_mat():
                rows = self.tpex.fetch_material_news()
                n = self.db.upsert_material_news(rows)
                latest_d = max((r["announce_date"] for r in rows), default="")
                return n, latest_d

            summary["twse_material_news"] = self._run_step("material_news", "twse_mops", _twse_mat)
            summary["tpex_material_news"] = self._run_step("material_news", "tpex_mops", _tpex_mat)

        return summary

    def ensure_taiex_history(self, min_rows: int = 160, lookback_days: int = 260) -> Dict[str, Any]:
        """確保本地 SQLite 至少有足夠計算 120MA 的 TAIEX 歷史日 K。"""
        existing = self.db.get_market_index("TAIEX", limit=min_rows)
        if len(existing) >= min_rows:
            return {"status": "cached", "rows": len(existing), "date": existing[-1]["trade_date"], "error": ""}

        start_date = (datetime.date.today() - datetime.timedelta(days=lookback_days)).isoformat()

        def _fetch():
            rows = self.finmind.fetch_taiex_history(start_date=start_date)
            n = self.db.upsert_market_index(rows)
            latest_d = max((r["trade_date"] for r in rows), default="")
            return n, latest_d

        return self._run_step("taiex_history_backfill", "finmind", _fetch)

    def ensure_ticker_history(
        self,
        tickers: Sequence[str],
        min_price_rows: int = 260,
        price_lookback_days: int = 420,
        min_rev_months: int = 14,
        rev_lookback_days: int = 560,
        min_inst_rows: int = 12,
        inst_lookback_days: int = 35,
        min_tdcc_weeks: int = 5,
        tdcc_lookback_days: int = 60,
    ) -> Dict[str, Dict[str, Any]]:
        """針對持股或候選股，僅在本地快取不足時呼叫 FinMind 增量補歷史（大幅節省額度）。"""
        today = datetime.date.today()
        price_start = (today - datetime.timedelta(days=price_lookback_days)).isoformat()
        rev_start = (today - datetime.timedelta(days=rev_lookback_days)).isoformat()
        inst_start = (today - datetime.timedelta(days=inst_lookback_days)).isoformat()
        tdcc_start = (today - datetime.timedelta(days=tdcc_lookback_days)).isoformat()

        report: Dict[str, Dict[str, Any]] = {}
        for raw_t in tickers:
            ticker = normalize_ticker(raw_t)
            if not ticker:
                continue
            info = self.db.get_stock_info(ticker) or {}
            market = info.get("market") or "TWSE"
            t_res: Dict[str, Any] = {}

            # 1. 歷史日 K
            existing_p = self.db.get_daily_prices(ticker, limit=min_price_rows)
            if len(existing_p) < min_price_rows:
                t_res["prices"] = self._run_step(
                    f"hist_price:{ticker}",
                    "finmind",
                    lambda c=ticker, m=market: (
                        lambda rows: (
                            self.db.upsert_daily_prices(rows),
                            max((r["trade_date"] for r in rows), default=""),
                        )
                    )(self.finmind.fetch_stock_daily_prices(c, price_start, market=m)),
                )
            else:
                t_res["prices"] = {"status": "cached", "rows": len(existing_p)}

            # 2. 歷史月營收
            existing_r = self.db.get_monthly_revenues(ticker, limit=min_rev_months)
            if len(existing_r) < min_rev_months:
                t_res["revenue"] = self._run_step(
                    f"hist_rev:{ticker}",
                    "finmind",
                    lambda c=ticker: (
                        lambda rows: (
                            self.db.upsert_monthly_revenue(rows),
                            max((r["year_month"] for r in rows), default=""),
                        )
                    )(self.finmind.fetch_monthly_revenue(c, rev_start)),
                )
            else:
                t_res["revenue"] = {"status": "cached", "rows": len(existing_r)}

            # 3. 歷史三大法人
            existing_i = self.db.get_institutional_history(ticker, limit=min_inst_rows)
            if len(existing_i) < min_inst_rows:
                t_res["institutional"] = self._run_step(
                    f"hist_inst:{ticker}",
                    "finmind",
                    lambda c=ticker: (
                        lambda rows: (
                            self.db.upsert_institutional_trades(rows),
                            max((r["trade_date"] for r in rows), default=""),
                        )
                    )(self.finmind.fetch_institutional_trades(c, inst_start)),
                )
            else:
                t_res["institutional"] = {"status": "cached", "rows": len(existing_i)}

            # 4. 歷史集保（TDCC 4 週變化；若 FinMind 免費方案未開放則自動降級由每週本地 TDCC 累積）
            existing_tdcc = self.db.get_tdcc_history(ticker, limit=min_tdcc_weeks)
            if len(existing_tdcc) >= min_tdcc_weeks:
                t_res["tdcc"] = {"status": "cached", "rows": len(existing_tdcc)}
            elif self._finmind_tdcc_blocked:
                t_res["tdcc"] = {
                    "status": "degraded",
                    "rows": len(existing_tdcc),
                    "error": "FinMind 歷史集保需付費等級，已改採每週本地 TDCC 開放資料累積",
                }
            else:
                try:
                    rows = self.finmind.fetch_tdcc_history(ticker, tdcc_start)
                    n = self.db.upsert_tdcc_holdings(rows)
                    latest_d = max((r["data_date"] for r in rows), default="")
                    self.db.log_sync(f"hist_tdcc:{ticker}", "finmind", "ok", n, latest_d)
                    t_res["tdcc"] = {"status": "ok", "rows": n, "date": latest_d}
                except NonRetryableHttpError as exc:
                    body_low = exc.body.lower()
                    if exc.status_code in (400, 402, 403) and (
                        "update your user level" in body_low
                        or "level is free" in body_low
                        or "level is register" in body_low
                    ):
                        self._finmind_tdcc_blocked = True
                        msg = "FinMind 歷史集保需較高會員等級，本次自動降級：改以每週 TDCC 開放資料累積（不影響主流程）"
                        self.logger.warning("[DEGRADED] %s", msg)
                        self.db.log_sync(f"hist_tdcc:{ticker}", "finmind", "partial", len(existing_tdcc), message=msg)
                        t_res["tdcc"] = {"status": "degraded", "rows": len(existing_tdcc), "error": msg}
                    else:
                        self.logger.error("[FAIL] hist_tdcc:%s (finmind): %s", ticker, exc)
                        self.db.log_sync(f"hist_tdcc:{ticker}", "finmind", "error", 0, message=str(exc)[:400])
                        t_res["tdcc"] = {"status": "error", "rows": 0, "error": str(exc)}
                except Exception as exc:
                    self.logger.error("[FAIL] hist_tdcc:%s (finmind): %s", ticker, exc)
                    self.db.log_sync(f"hist_tdcc:{ticker}", "finmind", "error", 0, message=str(exc)[:400])
                    t_res["tdcc"] = {"status": "error", "rows": 0, "error": str(exc)}

            report[ticker] = t_res
        return report
