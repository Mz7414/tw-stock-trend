#!/usr/bin/env python3
"""Windows 本機排程專用執行入口（含開機等網路就緒、智慧防重複與自動 LINE 推播）。

由 Windows 工作排程器呼叫（建議使用 pythonw.exe 靜默執行）：
  pythonw run_scheduled.py --mode daily
  pythonw run_scheduled.py --mode weekly
  pythonw run_scheduled.py --mode monthly
"""

from __future__ import annotations

import argparse
import datetime
import logging
import sys
import time
from pathlib import Path

import requests

ROOT = Path(__file__).resolve().parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from src.ai.ai_client import AIClient
from src.data_sources.sync_manager import SyncManager
from src.notifications.line_notifier import LineNotifier
from src.portfolio.manager import PortfolioManager
from src.reporting.report_builder import (
    generate_daily_report,
    generate_monthly_report,
    generate_weekly_report,
)
from src.sentiment.news_analyzer import NewsAnalyzer
from src.sentiment.news_fetcher import SentimentFetcher
from src.storage.db import CacheDB
from src.strategy.market_regime import evaluate_market_regime
from src.strategy.position_monitor import _check_tdcc_distribution, monitor_portfolio
from src.strategy.screener import (
    detect_resonant_themes,
    get_top_sectors,
    run_daily_screener,
    screen_monthly_revenue_pool,
)
from src.utils.config_loader import load_config, load_themes, resolve_path


def _setup_scheduler_logger(logs_dir: str) -> logging.Logger:
    logger = logging.getLogger("tw4d.scheduler")
    if logger.handlers:
        return logger
    logger.setLevel(logging.INFO)
    log_path = resolve_path(logs_dir)
    log_path.mkdir(parents=True, exist_ok=True)
    fh = logging.FileHandler(log_path / "scheduler.log", encoding="utf-8")
    fh.setFormatter(logging.Formatter("%(asctime)s [%(levelname)s] %(message)s", "%Y-%m-%d %H:%M:%S"))
    logger.addHandler(fh)
    return logger


def _wait_for_network(logger: logging.Logger, max_wait_sec: int = 45) -> bool:
    """開機喚醒補跑時，最多等待 45 秒確認網路已恢復連線。"""
    deadline = time.monotonic() + max_wait_sec
    while time.monotonic() < deadline:
        try:
            r = requests.get("https://openapi.twse.com.tw/v1/exchangeReport/STOCK_DAY_ALL", timeout=5)
            if r.status_code < 500:
                return True
        except Exception:
            pass
        logger.info("等待網路恢復連線中（5 秒後重試）...")
        time.sleep(5)
    return False


def run_scheduled_job(mode: str, config_path: str = "config.yaml", force_push: bool = False) -> int:
    cfg = load_config(config_path)
    files_cfg = cfg.get("files") or {}
    logger = _setup_scheduler_logger(files_cfg.get("logs_dir", "logs"))
    logger.info("========== 排程啟動：mode=%s ==========", mode)

    if not _wait_for_network(logger):
        logger.error("等待網路逾時，本次排程中止（Windows 將於 5 分鐘後自動重試）")
        return 1

    themes = load_themes(files_cfg.get("themes_path", "themes.yaml"))
    db_path = (cfg.get("database") or {}).get("path", "data/tw4d_cache.db")
    reports_dir = files_cfg.get("reports_dir", "reports")
    pool_size = int((cfg.get("scheduler") or {}).get("pool_size", 35))

    notifier = LineNotifier(cfg, logger=logger)
    ai_client = AIClient(cfg, logger=logger)

    with CacheDB(db_path) as db:
        pm = PortfolioManager(
            portfolio_path=files_cfg.get("portfolio_path", "portfolio.json"),
            journal_path=files_cfg.get("trade_journal_path", "trade_journal.csv"),
            db=db,
        )
        mgr = SyncManager(cfg, db, logger=logger)
        positions = pm.load_positions()

        if mode == "daily":
            mgr.sync_daily_market(include_mops_news=True)
            mgr.ensure_taiex_history()
            if positions:
                mgr.ensure_ticker_history([p["ticker"] for p in positions])
            SentimentFetcher(cfg, db, mgr.http, logger=logger).sync_all()

            regime = evaluate_market_regime(db, cfg)
            mon = monitor_portfolio(db, cfg, pm, regime, update_highest=True)
            sc = run_daily_screener(db=db, cfg=cfg, themes=themes, sync_mgr=mgr, max_pool_size=pool_size, logger=logger)
            buzz = NewsAnalyzer(cfg, db).get_hot_buzz_summary(days=3)
            rep_path = generate_daily_report(regime, mon, sc, ai_client, reports_dir=reports_dir, buzz_summary=buzz)
            period_key = sc.get("trade_date") or regime.trade_date or datetime.date.today().isoformat()
            msg, actionable = notifier.build_daily_message(regime, mon, sc, rep_path)

        elif mode == "weekly":
            mgr.sync_weekly_tdcc_all()
            mgr.sync_daily_market(include_mops_news=True)
            mgr.ensure_taiex_history()
            if positions:
                mgr.ensure_ticker_history([p["ticker"] for p in positions])
            SentimentFetcher(cfg, db, mgr.http, logger=logger).sync_all()

            regime = evaluate_market_regime(db, cfg)
            mon = monitor_portfolio(db, cfg, pm, regime, update_highest=True)
            top_sec = get_top_sectors(db, cfg)
            res_themes = detect_resonant_themes(db, themes, cfg)
            buzz = NewsAnalyzer(cfg, db).get_hot_buzz_summary(days=7)
            tdcc_summary = []
            for pos in positions:
                hist = db.get_tdcc_history(pos["ticker"], limit=6, ascending=True)
                _, note = _check_tdcc_distribution(hist)
                latest = hist[-1] if hist else {}
                tdcc_summary.append(
                    {
                        "ticker": pos["ticker"],
                        "name": pos.get("name") or "",
                        "data_date": latest.get("data_date") or "N/A",
                        "big400_pct": latest.get("big400_pct"),
                        "retail10_pct": latest.get("retail10_pct"),
                        "retail20_pct": latest.get("retail20_pct"),
                        "trend_note": note,
                    }
                )
            rep_path = generate_weekly_report(
                regime, mon, top_sec, res_themes, tdcc_summary, buzz, pm.load_journal(), ai_client, reports_dir=reports_dir
            )
            iso_year, iso_week, _ = datetime.date.today().isocalendar()
            period_key = f"{iso_year}-W{iso_week:02d}"
            msg, actionable = notifier.build_weekly_message(regime, mon, buzz, rep_path)

        elif mode == "monthly":
            mgr.sync_monthly_revenue_all()
            mgr.sync_daily_market(include_mops_news=False)
            mgr.ensure_taiex_history()
            if positions:
                mgr.ensure_ticker_history([p["ticker"] for p in positions])

            regime = evaluate_market_regime(db, cfg)
            mon = monitor_portfolio(db, cfg, pm, regime, update_highest=False)
            mpool = screen_monthly_revenue_pool(db, cfg, sync_mgr=mgr, max_candidates=pool_size)
            rev_chk = []
            for res in mon:
                revs = db.get_monthly_revenues(res["ticker"], limit=2, ascending=True)
                latest = revs[-1] if revs else {}
                rl1 = next((rl for rl in (res.get("red_lights") or []) if rl["id"] == 1), None)
                rev_chk.append(
                    {
                        "ticker": res["ticker"],
                        "name": res.get("name") or "",
                        "track": res["track"],
                        "year_month": latest.get("year_month") or "N/A",
                        "yoy_pct": latest.get("yoy_pct"),
                        "mom_pct": latest.get("mom_pct"),
                        "rev_red_light": rl1["detail"] if rl1 else "N/A",
                    }
                )
            rep_path = generate_monthly_report(regime, mpool, rev_chk, ai_client, reports_dir=reports_dir)
            period_key = mpool.get("latest_year_month") or datetime.date.today().strftime("%Y-%m")
            msg, actionable = notifier.build_monthly_message(regime, mpool, rev_chk, rep_path)
        else:
            logger.error("不支援的排程模式：%s", mode)
            return 1

        logger.info("報告已產出：%s（週期鍵：%s）", rep_path, period_key)

        # 執行 LINE 推播（含開機補跑防重複鎖）
        if not force_push and notifier.already_notified(mode, period_key):
            logger.info("週期鍵 %s (%s) 已推播過，自動略過重複推播。", period_key, mode)
            return 0

        can_send, reason = notifier.should_notify(mode, has_actionable=actionable, force=force_push)
        if can_send:
            ok, res_msg = notifier.push_text(msg)
            logger.info("LINE 推播結果（ok=%s）：%s", ok, res_msg)
            if ok:
                notifier.mark_notified(mode, period_key)
        else:
            logger.info("略過 LINE 推播：%s", reason)

    logger.info("========== 排程完成：mode=%s ==========", mode)
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description="TW-4D Windows 本機排程執行器")
    parser.add_argument("--mode", required=True, choices=["daily", "weekly", "monthly"])
    parser.add_argument("--config", default="config.yaml")
    parser.add_argument("--force-push", action="store_true", help="忽略同日防重複鎖強制推播 LINE")
    args = parser.parse_args()
    try:
        return run_scheduled_job(args.mode, config_path=args.config, force_push=args.force_push)
    except Exception as exc:
        logging.getLogger("tw4d.scheduler").exception("排程執行發生未預期錯誤：%s", exc)
        return 1


if __name__ == "__main__":
    sys.exit(main())
