#!/usr/bin/env python3
"""TW-4D-Momentum-Tracker CLI 主程式入口。

支援模式：
  - daily     : 每日盤後選股、持股三層監控、方案 A 輿情與防呆檢核報告
  - weekly    : 每週大盤、TDCC 集保籌碼體檢、本週新聞／PTT 熱度與交易復盤報告
  - monthly   : 每月 10 日營收換股池、持股營收體檢與潛伏觀察名單
  - log       : 持股新增／更新／分批鎖利／平倉結算與交易紀錄查詢
  - monitor   : 快速大盤燈號與持股三層監控報告
  - sync      : 手動同步全市場資料至本地 SQLite 快取
  - db-status : 檢視 SQLite 本地快取各表狀態

AI 模型覆蓋範例：
  python main.py --mode daily --ai-provider gemini --ai-model gemini-2.5-flash
  python main.py --mode weekly --ai-provider ollama --ai-model qwen2.5:14b
  python main.py --mode daily --ai-provider llama_cpp --export-prompt
  python main.py --mode daily --no-ai
"""

from __future__ import annotations

import argparse
import statistics
import sys
from typing import Any, Dict, List, Optional

from src.ai.ai_client import AIClient
from src.data_sources.sync_manager import SyncManager
from src.notifications.line_notifier import LineNotifier
from src.portfolio.manager import PortfolioManager
from src.reporting.monitor_report import write_monitor_report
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
from src.utils.cleaner import parse_float, parse_int
from src.utils.config_loader import load_config, load_themes, setup_logger


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="台股四維共振選股、持股監控與交易紀錄工具（TW-4D-Momentum-Tracker）"
    )
    parser.add_argument("--config", default="config.yaml", help="設定檔路徑（預設：config.yaml）")
    parser.add_argument(
        "--mode",
        required=True,
        choices=["daily", "weekly", "monthly", "log", "monitor", "sync", "db-status", "notify-test"],
        help="執行模式",
    )

    # 同步與快取控制
    parser.add_argument("--no-sync", action="store_true", help="直接使用本地 SQLite 快取，不重新連線同步")
    parser.add_argument("--skip-news", action="store_true", help="跳過抓取最新鉅亨／PTT／巴哈輿情，沿用本地快取")
    parser.add_argument("--skip-tdcc", action="store_true", help="sync 模式跳過全市場 TDCC 集保下載")
    parser.add_argument("--skip-rev", action="store_true", help="sync 模式跳過全市場 MOPS 月營收下載")
    parser.add_argument("--tickers", default="", help="sync 模式：逗號分隔補齊歷史快取的股票代號")
    parser.add_argument("--pool-size", type=int, default=45, help="daily/monthly 初篩精選池上限（預設 45，保護免費額度）")

    # 多後端 AI 覆蓋參數
    parser.add_argument(
        "--ai-provider",
        choices=["none", "llama_cpp", "ollama", "gemini"],
        default=None,
        help="覆蓋設定檔的 AI 後端（none / llama_cpp / ollama / gemini）",
    )
    parser.add_argument("--ai-model", default=None, help="覆蓋 AI 模型名稱（如 gemini-2.5-flash、qwen2.5:14b）")
    parser.add_argument("--no-ai", action="store_true", help="本次執行停用 AI（等同 --ai-provider none）")
    parser.add_argument("--export-prompt", action="store_true", help="同時匯出精簡 AI prompt 文字檔至 reports/")
    parser.add_argument("--push-line", action="store_true", help="強制於報告產出後發送 LINE Messaging API 推播")

    # log 模式專用參數
    parser.add_argument(
        "--action",
        default="list",
        choices=["list", "add", "update", "close", "journal"],
        help="log 模式動作：list / add / update / close / journal",
    )
    parser.add_argument("--ticker", default="", help="股票代號（log 模式用）")
    parser.add_argument("--name", default="", help="股票名稱（留空自動查快取）")
    parser.add_argument("--track", choices=["A", "B"], default=None, help="軌道：A（甲軌）或 B（乙軌）")
    parser.add_argument("--sector", default="", help="所屬類股／族群（留空自動查快取）")
    parser.add_argument("--stage", type=int, choices=[1, 2], default=None, help="持股階段：1=試單 / 2=已加碼")
    parser.add_argument("--cost", type=float, default=None, help="平均成本價")
    parser.add_argument("--entry-date", default="", help="進場日期（YYYY-MM-DD 或民國年，預設今日）")
    parser.add_argument("--breakout-low", type=float, default=None, help="突破日低點")
    parser.add_argument("--disposal-level", type=int, choices=[0, 1, 2], default=None, help="處置等級（0/1/2）")
    parser.add_argument("--expiry", default=None, help="雲端智慧單到期日（YYYY-MM-DD）")
    parser.add_argument("--ex-div", default=None, help="除權息日（YYYY-MM-DD）")
    parser.add_argument("--reason", default=None, help="進場理由筆記")
    parser.add_argument("--exit-price", type=float, default=None, help="平倉／鎖利出場價")
    parser.add_argument("--exit-date", default="", help="出場日期（YYYY-MM-DD，預設今日）")
    parser.add_argument("--trigger", default="人工出場", help="出場觸發層級與規則")
    parser.add_argument("--notes", default="", help="人工復盤心得")
    parser.add_argument("--partial", action="store_true", help="分批獲利了結（歸檔交易紀錄但保留持股）")
    return parser


def _make_ai_client(args: argparse.Namespace, cfg: Dict[str, Any], logger) -> AIClient:
    provider = "none" if args.no_ai else args.ai_provider
    client = AIClient(cfg, provider_override=provider, model_override=args.ai_model, logger=logger)
    if args.export_prompt:
        client.export_prompt_file = True
    return client


def print_db_status(db: CacheDB) -> None:
    counts = db.get_table_counts()
    print("\n=== SQLite 本地快取狀態 ===")
    print(f"資料庫路徑：{db.db_path}")
    latest_map = {
        "daily_prices": db.get_latest_date("daily_prices", "trade_date"),
        "market_index": db.get_latest_date("market_index", "trade_date"),
        "institutional_trades": db.get_latest_date("institutional_trades", "trade_date"),
        "margin_trading": db.get_latest_date("margin_trading", "trade_date"),
        "sector_flows": db.get_latest_date("sector_flows", "trade_date"),
        "tdcc_holdings": db.get_latest_date("tdcc_holdings", "data_date"),
        "monthly_revenue": db.get_latest_date("monthly_revenue", "year_month"),
        "material_news": db.get_latest_date("material_news", "announce_date"),
    }
    for tbl, cnt in counts.items():
        latest = latest_map.get(tbl)
        suffix = f"（最新：{latest}）" if latest else ""
        print(f"  - {tbl:<22}: {cnt:>8} 筆{suffix}")


def _prompt_if_empty(val: Any, prompt_text: str, required: bool = False) -> str:
    if val is not None and str(val).strip() != "":
        return str(val).strip()
    while True:
        ans = input(prompt_text).strip()
        if ans or not required:
            return ans
        print("此欄位為必填，請重新輸入。")


def handle_log_mode(args: argparse.Namespace, pm: PortfolioManager) -> int:
    action = args.action
    if action == "list":
        positions = pm.load_positions()
        print(f"\n=== 現有持股清單（共 {len(positions)} 檔）===")
        if not positions:
            print("目前尚無持股紀錄。可用 `python main.py --mode log --action add` 新增。")
            return 0
        for p in positions:
            print(
                f"  - {p['ticker']} {p['name'] or '-':<6} | {p['track']}軌 S{p['stage']} | "
                f"成本 {p['avg_cost']:.2f} | 突破低 {p['breakout_low'] or 'N/A'} | "
                f"最高收 {p['highest_close_since_entry']:.2f} | 進場 {p['entry_date']} | "
                f"處置:{p['disposal_level']} | 雲端到期:{p['cloud_order_expiry'] or '-'} | "
                f"除權息:{p['ex_dividend_date'] or '-'}"
            )
            if p.get("entry_reason"):
                print(f"    理由：{p['entry_reason']}")
        return 0

    if action == "journal":
        rows = pm.load_journal()
        print(f"\n=== 歷史交易紀錄（共 {len(rows)} 筆）===")
        if not rows:
            print("目前尚無已實現交易紀錄。")
            return 0
        returns: List[float] = []
        for r in rows:
            ret = parse_float(r.get("return_pct"))
            if ret is not None:
                returns.append(ret)
            print(
                f"  - {r['trade_id']} | {r['ticker']} {r['name']} ({r['track']}軌) | "
                f"{r['entry_date']}({r['entry_price']}) -> {r['exit_date']}({r['exit_price']}) | "
                f"報酬 {r['return_pct']}% (最高浮盈 {r['max_favorable_pct']}%) | {r['exit_trigger']}"
            )
            if r.get("notes"):
                print(f"    心得：{r['notes']}")
        if returns:
            wins = sum(1 for x in returns if x > 0)
            print(
                f"\n  彙總：勝率 {wins}/{len(returns)} ({wins / len(returns) * 100:.1f}%)｜"
                f"平均報酬 {statistics.mean(returns):+.2f}%｜中位數 {statistics.median(returns):+.2f}%"
            )
        return 0

    if action == "add":
        ticker = _prompt_if_empty(args.ticker, "股票代號（例 3017）：", required=True)
        cost_val = args.cost
        if cost_val is None:
            cost_val = parse_float(_prompt_if_empty("", "平均成本價：", required=True))
        if cost_val is None or cost_val <= 0:
            print("錯誤：成本價必須為大於 0 的數字。")
            return 1

        track = args.track or (_prompt_if_empty("", "軌道（A=甲軌 / B=乙軌，預設 A）：").upper() or "A")
        stage = args.stage or (parse_int(_prompt_if_empty("", "階段（1=試單 / 2=已加碼，預設 1）：")) or 1)
        b_low = args.breakout_low
        if b_low is None and not args.ticker:
            b_low = parse_float(input("突破日低點（可留空 Enter 跳過）：").strip())

        expiry = args.expiry if args.expiry is not None else (
            input("雲端智慧單到期日 YYYY-MM-DD（可留空）：").strip() if not args.ticker else ""
        )
        ex_div = args.ex_div if args.ex_div is not None else (
            input("除權息日 YYYY-MM-DD（可留空）：").strip() if not args.ticker else ""
        )
        reason = args.reason if args.reason is not None else (
            input("進場理由筆記（可留空）：").strip() if not args.ticker else ""
        )

        pos = pm.add_position(
            ticker=ticker,
            avg_cost=cost_val,
            track=track,
            entry_date=args.entry_date or None,
            stage=stage,
            breakout_low=b_low,
            name=args.name,
            sector=args.sector,
            disposal_level=args.disposal_level or 0,
            cloud_order_expiry=expiry or "",
            ex_dividend_date=ex_div or "",
            entry_reason=reason or "",
        )
        print(f"[OK] 已新增持股：{pos['ticker']} {pos['name']}（{pos['track']}軌 S{pos['stage']}，成本 {pos['avg_cost']}）")
        return 0

    if action == "update":
        ticker = _prompt_if_empty(args.ticker, "欲更新之股票代號：", required=True)
        updates: Dict[str, Any] = {
            "name": args.name or None,
            "track": args.track,
            "sector": args.sector or None,
            "stage": args.stage,
            "avg_cost": args.cost,
            "entry_date": args.entry_date or None,
            "breakout_low": args.breakout_low,
            "disposal_level": args.disposal_level,
            "cloud_order_expiry": args.expiry,
            "ex_dividend_date": args.ex_div,
            "entry_reason": args.reason,
        }
        updated = pm.update_position(ticker, **updates)
        print(f"[OK] 已更新持股：{updated['ticker']} {updated['name']}（S{updated['stage']}，成本 {updated['avg_cost']}）")
        return 0

    if action == "close":
        ticker = _prompt_if_empty(args.ticker, "欲平倉／鎖利之股票代號：", required=True)
        exit_price = args.exit_price
        if exit_price is None:
            exit_price = parse_float(_prompt_if_empty("", "出場成交價：", required=True))
        if exit_price is None or exit_price <= 0:
            print("錯誤：出場價必須為大於 0 的數字。")
            return 1

        trigger = args.trigger
        notes = args.notes
        if not args.ticker:
            t_in = input(f"出場觸發規則（預設 {trigger}）：").strip()
            if t_in:
                trigger = t_in
            n_in = input("人工復盤心得（可留空）：").strip()
            if n_in:
                notes = n_in

        rec = pm.close_position(
            ticker=ticker,
            exit_price=exit_price,
            exit_date=args.exit_date or None,
            exit_trigger=trigger,
            notes=notes,
            partial=args.partial,
        )
        mode_txt = "分批鎖利歸檔（保留持股）" if args.partial else "平倉結算並移除持股"
        print(
            f"[OK] {mode_txt}：{rec['trade_id']} | {rec['ticker']} {rec['name']} | "
            f"報酬 {rec['return_pct']:+.2f}%（持有最高浮盈 {rec['max_favorable_pct']:+.2f}%）"
        )
        return 0

    return 0


def handle_daily_mode(args, cfg, db, pm, themes, logger) -> int:
    mgr = SyncManager(cfg, db, logger=logger)
    positions = pm.load_positions()

    if not args.no_sync:
        print("=== [Daily] 同步每日全市場行情與大盤歷史 ===")
        mgr.sync_daily_market(include_mops_news=True)
        mgr.ensure_taiex_history()
        if positions:
            mgr.ensure_ticker_history([p["ticker"] for p in positions])

    if not args.skip_news:
        print("=== [Daily] 同步方案 A 新聞與論壇輿情（鉅亨／PTT／選配巴哈）===")
        SentimentFetcher(cfg, db, mgr.http, logger=logger).sync_all()

    print("=== [Daily] 執行大盤燈號、持股監控與雙軌四維選股 ===")
    regime = evaluate_market_regime(db, cfg)
    monitor_results = monitor_portfolio(db, cfg, pm, regime, update_highest=True)
    screener_result = run_daily_screener(
        db=db,
        cfg=cfg,
        themes=themes,
        sync_mgr=mgr,
        max_pool_size=args.pool_size,
        no_sync=args.no_sync,
        logger=logger,
    )

    ai_client = _make_ai_client(args, cfg, logger)
    reports_dir = (cfg.get("files") or {}).get("reports_dir", "reports")
    buzz_summary = NewsAnalyzer(cfg, db).get_hot_buzz_summary(days=3)
    report_path = generate_daily_report(
        regime=regime,
        monitor_results=monitor_results,
        screener_result=screener_result,
        ai_client=ai_client,
        reports_dir=reports_dir,
        buzz_summary=buzz_summary,
    )

    print(f"\n大盤燈號：{regime.light_label}（TAIEX {regime.close}）")
    print(
        f"持股監控：{len(monitor_results)} 檔｜甲軌候選：{len(screener_result['track_a'])} 檔｜"
        f"乙軌候選：{len(screener_result['track_b'])} 檔｜早鳥觀察：{len(screener_result.get('early_radar') or [])} 檔｜"
        f"排除禁區：{len(screener_result['forbidden'])} 檔"
    )
    print(f"[OK] 每日盤後報告已產出：{report_path}")
    notifier = LineNotifier(cfg, logger=logger)
    msg, actionable = notifier.build_daily_message(regime, monitor_results, screener_result, report_path)
    can_send, _ = notifier.should_notify("daily", has_actionable=actionable, force=args.push_line)
    if can_send:
        ok, l_msg = notifier.push_text(msg)
        print(f"[{'OK' if ok else 'WARN'}] LINE 推播：{l_msg}")
    return 0


def handle_weekly_mode(args, cfg, db, pm, themes, logger) -> int:
    mgr = SyncManager(cfg, db, logger=logger)
    positions = pm.load_positions()

    if not args.no_sync:
        print("=== [Weekly] 同步全市場 TDCC 集保與最新行情 ===")
        mgr.sync_weekly_tdcc_all()
        mgr.sync_daily_market(include_mops_news=True)
        mgr.ensure_taiex_history()
        if positions:
            mgr.ensure_ticker_history([p["ticker"] for p in positions])

    if not args.skip_news:
        print("=== [Weekly] 同步一週新聞與論壇輿情 ===")
        SentimentFetcher(cfg, db, mgr.http, logger=logger).sync_all()

    regime = evaluate_market_regime(db, cfg)
    monitor_results = monitor_portfolio(db, cfg, pm, regime, update_highest=True)
    top_sectors = get_top_sectors(db, cfg)
    resonant_themes = detect_resonant_themes(db, themes, cfg)
    buzz_summary = NewsAnalyzer(cfg, db).get_hot_buzz_summary(days=7)

    tdcc_summary: List[Dict[str, Any]] = []
    for p in positions:
        hist = db.get_tdcc_history(p["ticker"], limit=6, ascending=True)
        _, note = _check_tdcc_distribution(hist)
        latest = hist[-1] if hist else {}
        tdcc_summary.append(
            {
                "ticker": p["ticker"],
                "name": p.get("name") or "",
                "data_date": latest.get("data_date") or "N/A",
                "big400_pct": latest.get("big400_pct"),
                "retail10_pct": latest.get("retail10_pct"),
                "retail20_pct": latest.get("retail20_pct"),
                "trend_note": note,
            }
        )

    ai_client = _make_ai_client(args, cfg, logger)
    reports_dir = (cfg.get("files") or {}).get("reports_dir", "reports")
    report_path = generate_weekly_report(
        regime=regime,
        monitor_results=monitor_results,
        top_sectors=top_sectors,
        resonant_themes=resonant_themes,
        tdcc_summary=tdcc_summary,
        buzz_summary=buzz_summary,
        journal_rows=pm.load_journal(),
        ai_client=ai_client,
        reports_dir=reports_dir,
    )
    print(f"\n[OK] 每週體檢報告已產出：{report_path}")
    notifier = LineNotifier(cfg, logger=logger)
    msg, actionable = notifier.build_weekly_message(regime, monitor_results, buzz_summary, report_path)
    can_send, _ = notifier.should_notify("weekly", has_actionable=actionable, force=args.push_line)
    if can_send:
        ok, l_msg = notifier.push_text(msg)
        print(f"[{'OK' if ok else 'WARN'}] LINE 推播：{l_msg}")
    return 0


def handle_monthly_mode(args, cfg, db, pm, logger) -> int:
    mgr = SyncManager(cfg, db, logger=logger)
    positions = pm.load_positions()

    if not args.no_sync:
        print("=== [Monthly] 同步全體上市櫃 MOPS 最新月營收彙總 ===")
        mgr.sync_monthly_revenue_all()
        mgr.sync_daily_market(include_mops_news=False)
        mgr.ensure_taiex_history()
        if positions:
            mgr.ensure_ticker_history([p["ticker"] for p in positions])

    regime = evaluate_market_regime(db, cfg)
    monitor_results = monitor_portfolio(db, cfg, pm, regime, update_highest=False)
    monthly_pool = screen_monthly_revenue_pool(
        db=db,
        cfg=cfg,
        sync_mgr=mgr,
        max_candidates=args.pool_size,
        no_sync=args.no_sync,
    )

    portfolio_rev_check: List[Dict[str, Any]] = []
    for res in monitor_results:
        revs = db.get_monthly_revenues(res["ticker"], limit=2, ascending=True)
        latest = revs[-1] if revs else {}
        rl1 = next((rl for rl in (res.get("red_lights") or []) if rl["id"] == 1), None)
        rl_txt = (
            f"🔴 {rl1['detail']}"
            if rl1 and rl1["status"] is True
            else (f"⚪ {rl1['detail']}" if rl1 and rl1["status"] is None else f"🟢 {rl1['detail']}" if rl1 else "N/A")
        )
        portfolio_rev_check.append(
            {
                "ticker": res["ticker"],
                "name": res.get("name") or "",
                "track": res["track"],
                "year_month": latest.get("year_month") or "N/A",
                "yoy_pct": latest.get("yoy_pct"),
                "mom_pct": latest.get("mom_pct"),
                "rev_red_light": rl_txt,
            }
        )

    ai_client = _make_ai_client(args, cfg, logger)
    reports_dir = (cfg.get("files") or {}).get("reports_dir", "reports")
    report_path = generate_monthly_report(
        regime=regime,
        monthly_pool=monthly_pool,
        portfolio_rev_check=portfolio_rev_check,
        ai_client=ai_client,
        reports_dir=reports_dir,
    )
    print(
        f"\n月營收強勢多頭：{len(monthly_pool['strong_bull'])} 檔｜潛伏觀察：{len(monthly_pool['lurking_watch'])} 檔"
    )
    print(f"[OK] 每月營收換股報告已產出：{report_path}")
    notifier = LineNotifier(cfg, logger=logger)
    msg, actionable = notifier.build_monthly_message(regime, monthly_pool, portfolio_rev_check, report_path)
    can_send, _ = notifier.should_notify("monthly", has_actionable=actionable, force=args.push_line)
    if can_send:
        ok, l_msg = notifier.push_text(msg)
        print(f"[{'OK' if ok else 'WARN'}] LINE 推播：{l_msg}")
    return 0


def handle_monitor_mode(args, cfg, db, pm, logger) -> int:
    positions = pm.load_positions()
    if not args.no_sync:
        mgr = SyncManager(cfg, db, logger=logger)
        mgr.ensure_taiex_history()
        if positions:
            mgr.sync_daily_market(include_mops_news=False)
            mgr.ensure_ticker_history([p["ticker"] for p in positions])

    regime = evaluate_market_regime(db, cfg)
    results = monitor_portfolio(db, cfg, pm, regime, update_highest=True)
    reports_dir = (cfg.get("files") or {}).get("reports_dir", "reports")
    report_path = write_monitor_report(regime, results, reports_dir=reports_dir)

    print(f"\n=== 大盤位階燈號（{regime.trade_date}）===")
    print(f"  加權指數：{regime.close}｜60MA：{regime.ma60}｜120MA：{regime.ma120}")
    print(f"  燈號狀態：{regime.light_label}")
    print(f"\n=== 持股監控摘要（共 {len(results)} 檔）===")
    for r in results:
        u_txt = f"{r['unrealized_pct']:+.2f}%" if r["unrealized_pct"] is not None else "N/A"
        print(
            f"  - {r['ticker']} {r['name']} ({r['track']}軌 S{r['stage']}) | "
            f"現價 {r['current_price']} ({u_txt}) | 紅燈 {r['red_light_count']}/5 | {r['stage_signal']}"
        )
    print(f"\n[OK] 完整監控報告已產出：{report_path}")
    return 0


def main(argv: Optional[List[str]] = None) -> int:
    args = build_parser().parse_args(argv)
    cfg = load_config(args.config)
    files_cfg = cfg.get("files") or {}
    logger = setup_logger("tw4d", logs_dir=files_cfg.get("logs_dir", "logs"))
    themes = load_themes(files_cfg.get("themes_path", "themes.yaml"))

    db_path = (cfg.get("database") or {}).get("path", "data/tw4d_cache.db")
    with CacheDB(db_path) as db:
        pm = PortfolioManager(
            portfolio_path=files_cfg.get("portfolio_path", "portfolio.json"),
            journal_path=files_cfg.get("trade_journal_path", "trade_journal.csv"),
            db=db,
        )

        if args.mode == "db-status":
            print_db_status(db)
            return 0

        if args.mode == "notify-test":
            notifier = LineNotifier(cfg, logger=logger)
            ok, msg = notifier.send_test_message()
            print(f"[{'OK' if ok else 'FAIL'}] {msg}")
            return 0 if ok else 1

        if args.mode == "sync":
            mgr = SyncManager(cfg, db, logger=logger)
            print("=== 開始執行全市場資料同步 ===")
            if not args.skip_rev:
                mgr.sync_monthly_revenue_all()
            mgr.sync_daily_market(include_mops_news=True)
            mgr.ensure_taiex_history()
            if not args.skip_tdcc:
                mgr.sync_weekly_tdcc_all()
            if not args.skip_news:
                SentimentFetcher(cfg, db, mgr.http, logger=logger).sync_all()

            t_list = [t.strip() for t in args.tickers.split(",") if t.strip()]
            for p in pm.load_positions():
                if p["ticker"] not in t_list:
                    t_list.append(p["ticker"])
            if t_list:
                print(f"\n=== 增量補齊個股歷史快取：{', '.join(t_list)} ===")
                mgr.ensure_ticker_history(t_list)

            print_db_status(db)
            return 0

        if args.mode == "log":
            try:
                return handle_log_mode(args, pm)
            except (ValueError, KeyError) as exc:
                print(f"錯誤：{exc}")
                return 1

        if args.mode == "monitor":
            return handle_monitor_mode(args, cfg, db, pm, logger)

        if args.mode == "daily":
            return handle_daily_mode(args, cfg, db, pm, themes, logger)

        if args.mode == "weekly":
            return handle_weekly_mode(args, cfg, db, pm, themes, logger)

        if args.mode == "monthly":
            return handle_monthly_mode(args, cfg, db, pm, logger)

    return 0


if __name__ == "__main__":
    sys.exit(main())
