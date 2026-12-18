#!/usr/bin/env python3
"""TW Trend Hunter（台股趨勢股獵人）CLI 入口。

支援模式：
  - hunter  ：同步全市場最新盤後、月營收、新聞與官方分割，執行趨勢獵人五關檢定與 AI 聯網深度查證
  - monitor ：檢核大盤燈號與現有持股 H3 兩日確認出場防守
  - sync    ：僅同步全市場價量、法人、月營收與輿情至本地 SQLite 快取
  - log     ：查看現有持股或快速新增／平倉紀錄
"""

from __future__ import annotations

import argparse
import datetime
import sys

from src.ai.ai_client import AIClient
from src.data_sources.finmind_client import FinMindClient
from src.data_sources.sync_manager import SyncManager
from src.portfolio.manager import PortfolioManager
from src.reporting.monitor_report import write_monitor_report
from src.sentiment.news_fetcher import SentimentFetcher
from src.storage.db import CacheDB
from src.strategy.market_regime import evaluate_market_regime
from src.strategy.position_monitor import monitor_portfolio
from src.strategy.trend_hunter import build_hunter_snapshot, run_ai_deep_research, save_hunter_snapshot
from src.utils.config_loader import load_config, load_themes, resolve_path, setup_logger


def main() -> int:
    parser = argparse.ArgumentParser(description="台股趨勢股獵人（TW Trend Hunter）CLI")
    parser.add_argument("--mode", choices=["hunter", "monitor", "sync", "log"], default="hunter")
    parser.add_argument("--config", default="config.yaml")
    parser.add_argument("--no-sync", action="store_true", help="跳過外部 API 同步，僅使用本地快取")
    parser.add_argument("--ai", choices=["gemini", "ollama", "llama_cpp", "none"], default=None)
    parser.add_argument("--model", default=None)
    args = parser.parse_args()

    logger = setup_logger()
    cfg = load_config(args.config)
    files = cfg.get("files") or {}
    db = CacheDB(resolve_path(str(files.get("db_path", "data/tw4d_cache.db"))))
    pm = PortfolioManager(
        portfolio_path=resolve_path(str(files.get("portfolio_path", "portfolio.json"))),
        journal_path=resolve_path(str(files.get("journal_path", "trade_journal.csv"))),
    )
    themes = load_themes(str(files.get("themes_path", "themes.yaml")))
    reports_dir = resolve_path(str(files.get("reports_dir", "reports")))

    try:
        mgr = SyncManager(cfg, db, logger=logger)
        if args.mode == "sync":
            mgr.sync_daily_market(include_mops_news=True)
            mgr.ensure_taiex_history()
            mgr.sync_monthly_revenue_all()
            SentimentFetcher(cfg, db, mgr.http, logger=logger).sync_all()
            splits = FinMindClient(cfg).fetch_all_splits()
            if splits:
                db.upsert_corporate_actions(splits)
            print("✅ 全市場盤後、月營收、新聞與官方分割同步完成。")
            return 0

        if args.mode == "monitor":
            if not args.no_sync:
                mgr.sync_daily_market(include_mops_news=False)
                mgr.ensure_taiex_history()
            regime = evaluate_market_regime(db, cfg)
            mon = monitor_portfolio(db, cfg, pm, regime, update_highest=True)
            out_p = write_monitor_report(regime, mon, reports_dir=reports_dir)
            print(f"✅ 持股 H3 監控完成（大盤：{regime.light_label}｜持股 {len(mon)} 檔）→ {out_p}")
            return 0

        if args.mode == "hunter":
            if not args.no_sync:
                mgr.sync_daily_market(include_mops_news=True)
                mgr.ensure_taiex_history()
                mgr.sync_monthly_revenue_all()
                SentimentFetcher(cfg, db, mgr.http, logger=logger).sync_all()
                splits = FinMindClient(cfg).fetch_all_splits()
                if splits:
                    db.upsert_corporate_actions(splits)

            ai_client = AIClient(cfg, provider_override=args.ai, model_override=args.model)
            if ai_client.provider != "none":
                snap = run_ai_deep_research(cfg=cfg, db=db, themes=themes, ai_client=ai_client, force_us_refresh=True)
            else:
                snap = build_hunter_snapshot(db, themes, cfg, force_us_refresh=True)
                save_hunter_snapshot(snap)
            top = (snap.get("theme_cards") or [{}])[0]
            print(
                f"✅ 趨勢獵人完成｜最強主線：{top.get('theme_name', 'N/A')} ({top.get('total_score', 0)} 分)｜"
                f"甦醒 {len(snap.get('awakening_stocks') or [])} 檔｜"
                f"紅燈抗跌池 {len(snap.get('red_light_leaders') or [])} 檔"
            )
            return 0

        if args.mode == "log":
            positions = pm.load_positions()
            if not positions:
                print("目前尚無追蹤中的持股（可透過 Web UI 或 Android App 新增）。")
            else:
                for p in positions:
                    print(f"- {p.get('ticker')} {p.get('name')} | {p.get('track', 'H')}軌 | 成本 {p.get('avg_cost')} | 進場日 {p.get('entry_date')}")
            return 0
    finally:
        db.close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
