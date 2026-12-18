"""TW-4D-Momentum-Tracker FastAPI 後端 API 橋接層。"""

from __future__ import annotations

import datetime
import json
import statistics
from pathlib import Path
from typing import Any, Dict, List, Optional

import requests
import yaml
from fastapi import FastAPI, HTTPException, Query
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from src.ai.ai_client import AIClient, inspect_adc_status
from src.data_sources.fed_rate_client import FedRateClient
from src.data_sources.sync_manager import SyncManager
from src.notifications.line_notifier import LineNotifier
from src.portfolio.manager import PortfolioManager
from src.portfolio.watchlist import WatchlistManager
from src.scheduler.win_scheduler import (
    get_scheduler_status,
    install_schedules,
    uninstall_schedules,
)
from src.sentiment.news_analyzer import NewsAnalyzer
from src.storage.db import CacheDB
from src.strategy.backtester import SingleStockBacktester
from src.strategy.market_regime import compute_sma, evaluate_market_regime
from src.strategy.position_monitor import monitor_portfolio
from src.strategy.screener import (
    _eval_preflight,
    _evaluate_candidate_core,
    check_forbidden_zone,
    detect_resonant_themes,
    get_top_sectors,
    run_daily_screener,
    screen_monthly_revenue_pool,
)
from src.strategy.trend_hunter import (
    build_hunter_snapshot,
    load_hunter_snapshot,
    load_theme_journal,
    run_ai_deep_research,
    save_hunter_snapshot,
)
from src.utils.cleaner import normalize_ticker, parse_float
from src.utils.config_loader import load_config, load_themes, resolve_path
from src.web.mobile_sync import router as mobile_sync_router
from src.web.task_runner import TaskRunner

STATIC_DIR = Path(__file__).resolve().parent / "static"
CONFIG_PATH = "config.yaml"

app = FastAPI(title="TW-4D-Momentum-Tracker API", version="1.0.0")
app.include_router(mobile_sync_router)
task_runner = TaskRunner(config_path=CONFIG_PATH)
fed_client = FedRateClient()

if STATIC_DIR.exists():
    app.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")


# ==================== Pydantic Schemas ====================

class PositionAddReq(BaseModel):
    ticker: str
    avg_cost: float
    track: str = "A"
    stage: int = 1
    entry_date: Optional[str] = None
    breakout_low: Optional[float] = None
    name: str = ""
    sector: str = ""
    disposal_level: int = 0
    cloud_order_expiry: str = ""
    ex_dividend_date: str = ""
    entry_reason: str = ""


class PositionUpdateReq(BaseModel):
    name: Optional[str] = None
    track: Optional[str] = None
    sector: Optional[str] = None
    stage: Optional[int] = None
    avg_cost: Optional[float] = None
    entry_date: Optional[str] = None
    breakout_low: Optional[float] = None
    disposal_level: Optional[int] = None
    cloud_order_expiry: Optional[str] = None
    ex_dividend_date: Optional[str] = None
    entry_reason: Optional[str] = None


class PositionCloseReq(BaseModel):
    exit_price: float
    exit_date: Optional[str] = None
    exit_trigger: str = "人工出場"
    notes: str = ""
    partial: bool = False


class RunTaskReq(BaseModel):
    mode: str
    ai_provider: Optional[str] = None
    ai_model: Optional[str] = None
    no_sync: bool = False
    skip_news: bool = False
    pool_size: int = 30
    export_prompt: bool = False
    force_refresh: bool = False


class AITestReq(BaseModel):
    provider: str
    model: Optional[str] = None
    base_url: Optional[str] = None
    gemini_auth_mode: Optional[str] = None
    gemini_project_id: Optional[str] = None
    gemini_location: Optional[str] = None
    gemini_thinking_level: Optional[str] = None


class SettingsUpdateReq(BaseModel):
    ai_active_provider: Optional[str] = None
    ai_max_tokens: Optional[int] = None
    ai_skip_ai_when_no_candidates: Optional[bool] = None
    ai_llama_base_url: Optional[str] = None
    ai_llama_model: Optional[str] = None
    ai_ollama_base_url: Optional[str] = None
    ai_ollama_model: Optional[str] = None
    ai_gemini_auth_mode: Optional[str] = None
    ai_gemini_project_id: Optional[str] = None
    ai_gemini_location: Optional[str] = None
    ai_gemini_thinking_level: Optional[str] = None
    ai_gemini_model: Optional[str] = None
    ai_gemini_api_key: Optional[str] = None
    ai_export_prompt_file: Optional[bool] = None
    finmind_api_token: Optional[str] = None
    manual_quote_reversal_sectors: Optional[List[str]] = None
    manual_quote_reversal_tickers: Optional[List[str]] = None
    bahamut_enabled: Optional[bool] = None
    bahamut_cookie: Optional[str] = None
    track_a_min_rev_yoy: Optional[float] = None
    max_margin_usage_pct: Optional[float] = None
    max_open_chase_pct: Optional[float] = None
    # LINE Messaging API
    line_enabled: Optional[bool] = None
    line_channel_access_token: Optional[str] = None
    line_user_id: Optional[str] = None
    line_notify_on_modes: Optional[List[str]] = None
    line_include_ai_summary: Optional[bool] = None
    line_only_when_actionable: Optional[bool] = None
    # Windows 本機排程
    scheduler_start_when_available: Optional[bool] = None
    scheduler_daily_enabled: Optional[bool] = None
    scheduler_daily_time: Optional[str] = None
    scheduler_weekly_enabled: Optional[bool] = None
    scheduler_weekly_time: Optional[str] = None
    scheduler_monthly_enabled: Optional[bool] = None
    scheduler_monthly_day: Optional[int] = None
    scheduler_monthly_time: Optional[str] = None


class LineTestReq(BaseModel):
    channel_access_token: Optional[str] = None
    user_id: Optional[str] = None


class ThemesUpdateReq(BaseModel):
    themes: Dict[str, List[str]]


class WatchlistAddReq(BaseModel):
    ticker: str
    watch_price: Optional[float] = None
    note: str = ""
    name: str = ""
    sector: str = ""


class BacktestRunReq(BaseModel):
    ticker: str
    start_date: str = "2023-01-01"
    end_date: Optional[str] = None
    cooldown_days: int = 15
    force_refresh: bool = False


class HunterAIReq(BaseModel):
    ai_provider: Optional[str] = None
    ai_model: Optional[str] = None
    force_us: bool = False


# ==================== 輔助工具 ====================

def _open_context():
    cfg = load_config(CONFIG_PATH)
    files_cfg = cfg.get("files") or {}
    db_path = (cfg.get("database") or {}).get("path", "data/tw4d_cache.db")
    db = CacheDB(db_path)
    pm = PortfolioManager(
        portfolio_path=files_cfg.get("portfolio_path", "portfolio.json"),
        journal_path=files_cfg.get("trade_journal_path", "trade_journal.csv"),
        db=db,
    )
    themes = load_themes(files_cfg.get("themes_path", "themes.yaml"))
    return cfg, db, pm, themes


def _compute_ma_series(values: List[float], window: int) -> List[Optional[float]]:
    out: List[Optional[float]] = []
    acc = 0.0
    for i, v in enumerate(values):
        acc += v
        if i >= window:
            acc -= values[i - window]
        if i + 1 >= window:
            out.append(round(acc / window, 2))
        else:
            out.append(None)
    return out


# ==================== 前端入口 ====================

@app.get("/")
def serve_index():
    index_file = STATIC_DIR / "index.html"
    if not index_file.exists():
        raise HTTPException(status_code=404, detail="前端頁面尚未建置")
    return FileResponse(str(index_file))


# ==================== 1. 總覽與盤勢戰情室 ====================

@app.get("/api/dashboard")
def api_dashboard():
    cfg, db, pm, themes = _open_context()
    try:
        regime = evaluate_market_regime(db, cfg)
        monitor = monitor_portfolio(db, cfg, pm, regime, update_highest=False)
        top_sectors = get_top_sectors(db, cfg)
        resonant = detect_resonant_themes(db, themes, cfg)
        counts = db.get_table_counts()

        taiex_rows = db.get_market_index("TAIEX", limit=140, ascending=True)
        closes = [float(r["close"]) for r in taiex_rows if r.get("close") is not None]
        ma60s = _compute_ma_series(closes, 60)
        ma120s = _compute_ma_series(closes, 120)
        taiex_series = []
        valid_taiex = [r for r in taiex_rows if r.get("close") is not None]
        for idx, r in enumerate(valid_taiex):
            taiex_series.append(
                {
                    "time": r["trade_date"],
                    "open": r.get("open") or r["close"],
                    "high": r.get("high") or r["close"],
                    "low": r.get("low") or r["close"],
                    "close": r["close"],
                    "ma60": ma60s[idx],
                    "ma120": ma120s[idx],
                }
            )

        ai_client = AIClient(cfg)
        alert_count = sum(len(x.get("alerts") or []) for x in monitor)
        red_positions = sum(1 for x in monitor if (x.get("red_light_count") or 0) >= 2)

        reports_dir = resolve_path(str((cfg.get("files") or {}).get("reports_dir", "reports")))
        latest_reports = []
        if reports_dir.exists():
            files = sorted(
                [p for p in reports_dir.iterdir() if p.is_file() and p.suffix in (".md", ".txt")],
                key=lambda p: p.stat().st_mtime,
                reverse=True,
            )
            latest_reports = [p.name for p in files[:5]]

        saved_hunter = load_hunter_snapshot() or {}
        red_leaders = (saved_hunter.get("red_light_leaders") or [])[:10]

        return {
            "market_regime": regime.to_dict(),
            "taiex_series": taiex_series,
            "top_sectors": top_sectors,
            "resonant_themes": resonant,
            "red_light_leaders": red_leaders,
            "portfolio_summary": {
                "total_positions": len(monitor),
                "alert_count": alert_count,
                "red_light_positions": red_positions,
            },
            "db_status": {
                "counts": counts,
                "latest_price_date": db.get_latest_date("daily_prices", "trade_date"),
                "latest_tdcc_date": db.get_latest_date("tdcc_holdings", "data_date"),
                "latest_rev_ym": db.get_latest_date("monthly_revenue", "year_month"),
            },
            "ai_status": {
                "provider": ai_client.provider,
                "model": ai_client.model,
                "label": ai_client.describe(),
            },
            "latest_reports": latest_reports,
            "tasks": task_runner.list_tasks(limit=5),
        }
    finally:
        db.close()


@app.get("/api/fed-rate")
def api_fed_rate(force: bool = Query(False)):
    """取得聯準會現行利率、相較上次升／降息幾碼與未來 FOMC 會議機率。"""
    return fed_client.get_fed_rate_monitor(force_refresh=force)


# ==================== 2. 持股監控與交易紀錄 ====================

@app.get("/api/portfolio")
def api_portfolio():
    cfg, db, pm, _ = _open_context()
    try:
        regime = evaluate_market_regime(db, cfg)
        monitored = monitor_portfolio(db, cfg, pm, regime, update_highest=True)
        raw_positions = pm.load_positions()
        return {
            "market_regime": regime.to_dict(),
            "monitored": monitored,
            "raw_positions": raw_positions,
        }
    finally:
        db.close()


@app.post("/api/portfolio/add")
def api_portfolio_add(req: PositionAddReq):
    _, db, pm, _ = _open_context()
    try:
        pos = pm.add_position(
            ticker=req.ticker,
            avg_cost=req.avg_cost,
            track=req.track,
            entry_date=req.entry_date,
            stage=req.stage,
            breakout_low=req.breakout_low,
            name=req.name,
            sector=req.sector,
            disposal_level=req.disposal_level,
            cloud_order_expiry=req.cloud_order_expiry,
            ex_dividend_date=req.ex_dividend_date,
            entry_reason=req.entry_reason,
        )
        return {"ok": True, "position": pos}
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    finally:
        db.close()


@app.put("/api/portfolio/{ticker}")
def api_portfolio_update(ticker: str, req: PositionUpdateReq):
    _, db, pm, _ = _open_context()
    try:
        updates = req.model_dump(exclude_none=True)
        updated = pm.update_position(ticker, **updates)
        return {"ok": True, "position": updated}
    except (KeyError, ValueError) as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    finally:
        db.close()


@app.post("/api/portfolio/{ticker}/close")
def api_portfolio_close(ticker: str, req: PositionCloseReq):
    _, db, pm, _ = _open_context()
    try:
        rec = pm.close_position(
            ticker=ticker,
            exit_price=req.exit_price,
            exit_date=req.exit_date,
            exit_trigger=req.exit_trigger,
            notes=req.notes,
            partial=req.partial,
        )
        return {"ok": True, "journal_record": rec}
    except (KeyError, ValueError) as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    finally:
        db.close()


@app.get("/api/journal")
def api_journal():
    _, db, pm, _ = _open_context()
    try:
        rows = pm.load_journal()
        rets = [parse_float(r.get("return_pct")) for r in rows]
        valid = [x for x in rets if x is not None]
        wins = sum(1 for x in valid if x > 0)
        stats = {
            "total_trades": len(valid),
            "win_count": wins,
            "win_rate_pct": round((wins / len(valid)) * 100.0, 1) if valid else None,
            "avg_return_pct": round(statistics.mean(valid), 2) if valid else None,
            "median_return_pct": round(statistics.median(valid), 2) if valid else None,
            "best_return_pct": round(max(valid), 2) if valid else None,
            "worst_return_pct": round(min(valid), 2) if valid else None,
        }
        return {"stats": stats, "rows": list(reversed(rows))}
    finally:
        db.close()


@app.get("/api/stock/{ticker}/kline")
def api_stock_kline(ticker: str, limit: int = Query(120, ge=20, le=300)):
    cfg, db, pm, _ = _open_context()
    try:
        code = normalize_ticker(ticker)
        info = db.get_stock_info(code) or {"ticker": code, "name": "", "market": "", "industry": ""}
        prices = db.get_daily_prices(code, limit=limit, ascending=True)
        valid = [p for p in prices if p.get("close") is not None]
        closes = [float(p["close"]) for p in valid]
        ma5 = _compute_ma_series(closes, 5)
        ma10 = _compute_ma_series(closes, 10)
        ma20 = _compute_ma_series(closes, 20)
        ma60 = _compute_ma_series(closes, 60)

        candles = []
        for i, p in enumerate(valid):
            candles.append(
                {
                    "time": p["trade_date"],
                    "open": p.get("open") or p["close"],
                    "high": p.get("high") or p["close"],
                    "low": p.get("low") or p["close"],
                    "close": p["close"],
                    "volume": round((p.get("volume_shares") or 0) / 1000.0, 1),  # 張
                    "ma5": ma5[i],
                    "ma10": ma10[i],
                    "ma20": ma20[i],
                    "ma60": ma60[i],
                }
            )

        # 若為現有持股，一併提供關鍵防守價位線
        ref_lines: Dict[str, Optional[float]] = {}
        pos = pm.get_position(code)
        if pos:
            regime = evaluate_market_regime(db, cfg)
            mon = monitor_portfolio(db, cfg, pm, regime, update_highest=False)
            hit = next((m for m in mon if m["ticker"] == code), None)
            if hit:
                lvl = hit.get("exit_levels") or {}
                ref_lines = {
                    "avg_cost": pos["avg_cost"],
                    "hard_stop": lvl.get("hard_stop_price"),
                    "cloud_stop": lvl.get("cloud_emergency_price"),
                    "breakeven": lvl.get("breakeven_guard_price"),
                    "trailing_7pct": lvl.get("trailing_pullback_price"),
                }

        sentiment = NewsAnalyzer(cfg, db).analyze_ticker(code)
        revs = db.get_monthly_revenues(code, limit=6, ascending=True)
        tdcc = db.get_tdcc_history(code, limit=4, ascending=True)

        return {
            "stock": info,
            "candles": candles,
            "ref_lines": ref_lines,
            "sentiment": sentiment,
            "recent_revenues": revs,
            "recent_tdcc": tdcc,
        }
    finally:
        db.close()


@app.get("/api/stock/{ticker}/checkup")
def api_stock_checkup(
    ticker: str,
    fetch: bool = Query(False, description="若本地歷史日K不足130日，是否立即向 FinMind 補齊該單檔"),
):
    """單股即時四維體檢：一次回傳 K 線、均線、四維逐項過關/卡關明細、防呆價位與新聞。"""
    cfg, db, pm, themes = _open_context()
    try:
        code = normalize_ticker(ticker)
        if not code:
            raise HTTPException(status_code=400, detail="請輸入有效的股票代號")

        existing_p, applied_ca = db.get_daily_prices_adjusted(code, limit=520, ascending=True)
        fetched_now = False
        if fetch and len(existing_p) < 130:
            mgr = SyncManager(cfg, db)
            mgr.ensure_ticker_history([code])
            existing_p, applied_ca = db.get_daily_prices_adjusted(code, limit=520, ascending=True)
            fetched_now = True

        info = db.get_stock_info(code) or {"ticker": code, "name": "", "market": "", "industry": ""}
        valid = [p for p in existing_p if p.get("close") is not None]
        closes = [float(p["close"]) for p in valid]
        highs = [float(p["high"]) if p.get("high") is not None else float(p["close"]) for p in valid]
        vols = [float(p["volume_shares"]) for p in valid if p.get("volume_shares") is not None]
        vals = [float(p["turnover_twd"]) for p in valid if p.get("turnover_twd") is not None]

        ma5 = _compute_ma_series(closes, 5)
        ma10 = _compute_ma_series(closes, 10)
        ma20 = _compute_ma_series(closes, 20)
        ma60 = _compute_ma_series(closes, 60)
        ma120 = _compute_ma_series(closes, 120)
        ma240 = _compute_ma_series(closes, 240)

        candles = []
        show_offset = max(0, len(valid) - 180)
        for i in range(show_offset, len(valid)):
            p = valid[i]
            candles.append(
                {
                    "time": p["trade_date"],
                    "open": p.get("open") or p["close"],
                    "high": p.get("high") or p["close"],
                    "low": p.get("low") or p["close"],
                    "close": p["close"],
                    "change_pct": round(float(p.get("change_pct") or 0.0), 2),
                    "volume": round((p.get("volume_shares") or 0) / 1000.0, 1),
                    "turnover_yi": round((p.get("turnover_twd") or 0.0) / 1e8, 2),
                    "ma5": ma5[i],
                    "ma10": ma10[i],
                    "ma20": ma20[i],
                    "ma60": ma60[i],
                    "ma120": ma120[i],
                    "ma240": ma240[i],
                }
            )

        revs = db.get_monthly_revenues(code, limit=24, ascending=True)
        insts = db.get_institutional_history(code, limit=25, ascending=True)
        margins = db.get_margin_history(code, limit=6, ascending=True)
        tdcc = db.get_tdcc_history(code, limit=6, ascending=True)
        sentiment = NewsAnalyzer(cfg, db).analyze_ticker(code)

        # 處置／注意公告
        ann_map: Dict[str, Dict[str, Any]] = {}
        for row in db.conn.execute(
            "SELECT ticker, kind, start_date, end_date, disposal_level, reason FROM announcements WHERE ticker = ? ORDER BY announce_date ASC",
            (code,),
        ).fetchall():
            d = dict(row)
            prev = ann_map.get(code)
            if not prev or d["kind"] == "disposal" or prev["kind"] != "disposal":
                ann_map[code] = d

        top_sectors = get_top_sectors(db, cfg)
        top_sector_norms: Dict[str, Dict[str, Any]] = {}
        for mkt in ("TWSE", "TPEX"):
            for sec in top_sectors.get(mkt) or []:
                top_sector_norms[sec["norm_name"]] = sec

        resonant = detect_resonant_themes(db, themes, cfg)
        res_map: Dict[str, List[str]] = {}
        for rt in resonant:
            for t in rt["all_tickers"]:
                res_map.setdefault(t, []).append(rt["theme_name"])

        ev = _evaluate_candidate_core(
            ticker=code,
            info=info,
            prices=valid,
            revs=revs,
            insts=insts,
            margin=margins[-1] if margins else None,
            tdcc=tdcc,
            top_sector_norms=top_sector_norms,
            resonant_ticker_themes=res_map,
            sentiment=sentiment,
            ann_map=ann_map,
            cfg=cfg,
        )

        # 組合逐項白話四維體檢表
        st_cfg = cfg.get("strategy") or {}
        latest_close = round(closes[-1], 2) if closes else None
        latest_low = float(valid[-1].get("low") or latest_close) if valid and latest_close else None
        watch_high_20d = round(max(closes[-20:]), 2) if closes else None

        ma20_v = compute_sma(closes, 20)
        ma60_v = compute_sma(closes, 60)
        ma120_v = compute_sma(closes, 120)
        ma20_vol = compute_sma(vols, 20)
        ma20_val = compute_sma(vals, 20)
        avg_lots = round(ma20_vol / 1000.0, 0) if ma20_vol else None
        avg_val_yi = round(ma20_val / 1e8, 2) if ma20_val else None

        valid_revs = [r for r in revs if r.get("revenue_thousand") is not None]
        latest_rev = valid_revs[-1] if valid_revs else None
        rev_yoy = latest_rev.get("yoy_pct") if latest_rev else None
        rev_mom = latest_rev.get("mom_pct") if latest_rev else None
        rev_3gt12 = None
        if len(valid_revs) >= 12:
            rev_3gt12 = (sum(float(r["revenue_thousand"]) for r in valid_revs[-3:]) / 3.0) > (
                sum(float(r["revenue_thousand"]) for r in valid_revs[-12:]) / 12.0
            )

        inst_5d = sum(int(r.get("total_net_shares") or 0) for r in insts[-5:]) if insts else None
        trust_10d = sum(int(r.get("trust_net_shares") or 0) for r in insts[-10:]) if insts else None
        margin_use = margins[-1].get("margin_usage_pct") if margins else None
        near_1y_pct = (
            round((latest_close / max(highs[-260:])) * 100.0, 1)
            if latest_close and highs
            else None
        )

        checks = [
            {
                "name": "流動性（20日均量／均額）",
                "status": "pass"
                if (avg_lots is not None and avg_lots >= 300 and avg_val_yi is not None and avg_val_yi >= 0.5)
                else ("na" if avg_lots is None else "fail"),
                "detail": f"20日均量 {avg_lots:.0f} 張 / 均成交值 {avg_val_yi:.2f} 億"
                if avg_lots is not None and avg_val_yi is not None
                else "歷史價量不足 20 日（可點補抓歷史）",
            },
            {
                "name": "月營收基本面",
                "status": "pass"
                if (rev_yoy is not None and float(rev_yoy) >= float(st_cfg.get("track_a_min_rev_yoy", 15.0)))
                else ("na" if rev_yoy is None else "fail"),
                "detail": (
                    f"{latest_rev['year_month']} YoY {float(rev_yoy):+.1f}%"
                    + (f" / MoM {float(rev_mom):+.1f}%" if rev_mom is not None else "")
                    + ("｜3月均>12月均 ✅" if rev_3gt12 is True else ("｜3月均<=12月均" if rev_3gt12 is False else ""))
                )
                if latest_rev and rev_yoy is not None
                else "尚無月營收資料（N/A）",
            },
            {
                "name": "三大法人籌碼",
                "status": "pass"
                if (inst_5d is not None and inst_5d > 0)
                else ("na" if inst_5d is None else "fail"),
                "detail": f"近5日合計 {inst_5d / 1000:+.0f} 張｜投信近10日 {trust_10d / 1000:+.0f} 張"
                if inst_5d is not None and trust_10d is not None
                else "尚無法人紀錄（N/A）",
            },
            {
                "name": "融資使用率與集保",
                "status": "pass"
                if (margin_use is None or float(margin_use) < float(st_cfg.get("max_margin_usage_pct", 40.0)))
                else "fail",
                "detail": (
                    (f"融資使用率 {float(margin_use):.1f}%" if margin_use is not None else "無信用交易／融資 0%")
                    + (f"｜最新400張大戶 {tdcc[-1]['big400_pct']}%" if tdcc else "｜集保 N/A")
                ),
            },
            {
                "name": "均線結構與年高位階",
                "status": "pass"
                if (latest_close and ma20_v and ma60_v and latest_close >= ma20_v and latest_close >= ma60_v)
                else ("na" if ma60_v is None else "fail"),
                "detail": (
                    f"收 {latest_close:.2f}｜20MA {ma20_v:.2f}｜60MA {ma60_v:.2f}"
                    + (f"｜120MA {ma120_v:.2f}" if ma120_v else "")
                    + (f"｜距年高 {near_1y_pct}%" if near_1y_pct else "")
                )
                if latest_close and ma20_v and ma60_v
                else "日K不足 60 日（請點「補抓完整歷史」）",
            },
            {
                "name": "新聞與 PTT 輿情",
                "status": "info",
                "detail": f"{sentiment.get('summary_tag')}（鉅亨7日 {sentiment.get('cnyes_count_7d', 0)} 篇｜重訊 {sentiment.get('mops_count_7d', 0)} 筆｜PTT 3日 {sentiment.get('ptt_count_3d', 0)} 篇）",
            },
        ]

        forbidden_reasons = ev.get("forbidden_reasons") or check_forbidden_zone(valid, cfg)
        suggested_track = "A"
        if ev.get("status") == "forbidden":
            verdict = "🚫 觸犯絕對禁區（不建議買進）"
        elif ev.get("track_a"):
            verdict = "✅ 通過甲軌四維（主流趨勢波段）"
            suggested_track = "A"
        elif ev.get("track_b"):
            verdict = f"⚡ 通過乙軌（{ev['track_b'].get('b_mode', '短波')}）"
            suggested_track = "B"
        elif ev.get("early_radar"):
            verdict = f"🔭 符合早鳥起漲觀察（{ev['early_radar']['pattern']}）"
            suggested_track = "A"
        elif len(valid) < 60:
            verdict = "⏳ 本地歷史日 K 不足（請點「補抓完整歷史」進行完整體檢）"
        else:
            verdict = "📋 尚未完全通過四維買進條件（請參閱下方逐項明細）"

        preflight = (
            _eval_preflight(code, latest_close, latest_low or latest_close, suggested_track, ann_map, cfg)
            if latest_close
            else {}
        )

        # 若為現有持股，一併回傳完整防守線與紅燈監控資訊
        ref_lines: Dict[str, Optional[float]] = {}
        position_monitor: Optional[Dict[str, Any]] = None
        pos = pm.get_position(code)
        if pos:
            regime = evaluate_market_regime(db, cfg)
            mon = monitor_portfolio(db, cfg, pm, regime, update_highest=False)
            hit = next((m for m in mon if m["ticker"] == code), None)
            if hit:
                lvl = hit.get("exit_levels") or {}
                ref_lines = {
                    "avg_cost": pos["avg_cost"],
                    "hard_stop": lvl.get("hard_stop_price"),
                    "cloud_stop": lvl.get("cloud_emergency_price"),
                    "breakeven": lvl.get("breakeven_guard_price"),
                    "ratchet_stop": lvl.get("ratchet_stop_price"),
                    "trailing_7pct": lvl.get("trailing_pullback_price"),
                }
                position_monitor = {
                    "track": hit.get("track"),
                    "stage": hit.get("stage"),
                    "avg_cost": hit.get("avg_cost"),
                    "unrealized_pct": hit.get("unrealized_pct"),
                    "max_favorable_pct": hit.get("max_favorable_pct"),
                    "active_layer": hit.get("active_layer"),
                    "ratchet_stop_price": lvl.get("ratchet_stop_price"),
                    "ratchet_rule_label": lvl.get("ratchet_rule_label"),
                    "disposal_status": hit.get("disposal_status"),
                    "red_light_count": hit.get("red_light_count", 0),
                    "red_lights": hit.get("red_lights") or [],
                    "alerts": hit.get("alerts") or [],
                }

        # 趨勢獵人與進階價量指標（RS60、5日/60日量比、距年線、題材歸屬）
        taiex_rows_60 = db.get_market_index("TAIEX", limit=70, ascending=True)
        taiex_cl = [float(r["close"]) for r in taiex_rows_60 if r.get("close") is not None and float(r["close"]) > 0]
        taiex_ret60 = ((taiex_cl[-1] / taiex_cl[-61] - 1.0) * 100.0) if len(taiex_cl) >= 61 else 0.0
        rs60_pct = (
            round(((closes[-1] / closes[-61] - 1.0) * 100.0) - taiex_ret60, 1)
            if len(closes) >= 61 and closes[-61] > 0
            else None
        )
        ma240_v = compute_sma(closes, 240)
        anchor_ma = ma240_v if ma240_v is not None else ma120_v
        anchor_label = "240MA年線" if ma240_v is not None else "120MA半年線"
        dist_anchor_pct = (
            round(((latest_close / anchor_ma) - 1.0) * 100.0, 1)
            if latest_close and anchor_ma and anchor_ma > 0
            else None
        )
        val5_v = compute_sma(vals, 5) or 0.0
        val60_v = compute_sma(vals, 60) or 0.0
        vol_ratio_5_60 = round(val5_v / val60_v, 2) if val60_v > 0 else None
        ft20_lots = (
            round(
                sum(float(r.get("foreign_net_shares") or 0) + float(r.get("trust_net_shares") or 0) for r in insts[-20:])
                / 1000.0,
                0,
            )
            if insts
            else None
        )
        stock_themes = [t_name for t_name, tks in themes.items() if code in tks]
        latest_chg_pct = round(float(valid[-1].get("change_pct") or 0.0), 2) if valid else None

        recent_insts = [
            {
                "trade_date": r.get("trade_date"),
                "foreign_lots": round(float(r.get("foreign_net_shares") or 0) / 1000.0, 0),
                "trust_lots": round(float(r.get("trust_net_shares") or 0) / 1000.0, 0),
                "dealer_lots": round(float(r.get("dealer_net_shares") or 0) / 1000.0, 0),
                "total_lots": round(float(r.get("total_net_shares") or 0) / 1000.0, 0),
            }
            for r in insts[-10:]
        ]

        # 近期 MOPS 重大訊息（30 天內最多 8 筆）
        d30_str = (datetime.date.today() - datetime.timedelta(days=30)).isoformat()
        mops_recent = [
            dict(r)
            for r in db.conn.execute(
                """
                SELECT announce_date, announce_time, subject, clause
                FROM material_news
                WHERE ticker = ? AND announce_date >= ?
                ORDER BY announce_date DESC, announce_time DESC
                LIMIT 8
                """,
                (code, d30_str),
            ).fetchall()
        ]

        # 組裝「股價折線 × 月營收長條」雙軸月度對齊序列（最多近 24 個月）
        month_close_map: Dict[str, Tuple[str, float]] = {}
        for p in valid:
            td_s = str(p.get("trade_date") or "")
            if len(td_s) >= 7:
                ym_k = td_s[:7]
                month_close_map[ym_k] = (td_s, round(float(p["close"]), 2))

        rev_by_ym: Dict[str, Dict[str, Any]] = {}
        for rv in revs:
            ym_k = str(rv.get("year_month") or "")
            if len(ym_k) >= 7 and rv.get("revenue_thousand") is not None:
                rev_by_ym[ym_k] = rv

        all_yms = sorted(set(rev_by_ym.keys()) | set(month_close_map.keys()))
        # 只保留涵蓋營收區間（最多最新 24 個月）
        if rev_by_ym:
            min_rev_ym = min(rev_by_ym.keys())
            all_yms = [ym for ym in all_yms if ym >= min_rev_ym]
        all_yms = all_yms[-24:]

        price_rev_series: List[Dict[str, Any]] = []
        for ym_k in all_yms:
            rv = rev_by_ym.get(ym_k)
            mc = month_close_map.get(ym_k)
            price_rev_series.append(
                {
                    "year_month": ym_k,
                    "time": f"{ym_k}-01",
                    "revenue_yi": round(float(rv["revenue_thousand"]) / 100000.0, 2) if rv else None,
                    "yoy_pct": round(float(rv["yoy_pct"]), 1) if (rv and rv.get("yoy_pct") is not None) else None,
                    "mom_pct": round(float(rv["mom_pct"]), 1) if (rv and rv.get("mom_pct") is not None) else None,
                    "month_close": mc[1] if mc else None,
                    "price_date": mc[0] if mc else None,
                }
            )

        wm = WatchlistManager(db=db)
        w_item = next((x for x in wm.load() if x["ticker"] == code), None)

        return {
            "stock": info,
            "candles": candles,
            "price_rev_series": price_rev_series,
            "ref_lines": ref_lines,
            "position_monitor": position_monitor,
            "hunter_metrics": {
                "latest_change_pct": latest_chg_pct,
                "rs60_pct": rs60_pct,
                "vol_ratio_5_60": vol_ratio_5_60,
                "val5_yi": round(val5_v / 1e8, 2) if val5_v else None,
                "val20_yi": avg_val_yi,
                "anchor_label": anchor_label,
                "anchor_ma": round(anchor_ma, 2) if anchor_ma else None,
                "dist_anchor_pct": dist_anchor_pct,
                "ft_20d_lots": ft20_lots,
                "margin_usage_pct": round(float(margin_use), 1) if margin_use is not None else None,
                "themes": stock_themes,
            },
            "sentiment": sentiment,
            "recent_revenues": revs[-8:],
            "recent_insts": recent_insts,
            "recent_tdcc": tdcc[-4:],
            "recent_mops": mops_recent,
            "in_portfolio": pos is not None,
            "in_watchlist": w_item is not None,
            "watchlist_item": w_item,
            "fetched_now": fetched_now,
            "needs_history_fetch": len(valid) < 130,
            "checkup": {
                "verdict": verdict,
                "suggested_track": suggested_track,
                "latest_close": latest_close,
                "latest_low": latest_low,
                "watch_breakout_price": watch_high_20d,
                "forbidden_reasons": forbidden_reasons,
                "checks": checks,
                "preflight": preflight,
            },
        }
    finally:
        db.close()


# ==================== 2.5 個人自選觀察清單（Watchlist） ====================

@app.get("/api/watchlist")
def api_watchlist():
    _, db, _, _ = _open_context()
    try:
        wm = WatchlistManager(db=db)
        return {"items": wm.evaluate_all()}
    finally:
        db.close()


@app.post("/api/watchlist/add")
def api_watchlist_add(req: WatchlistAddReq):
    _, db, _, _ = _open_context()
    try:
        wm = WatchlistManager(db=db)
        rec = wm.add_or_update(
            ticker=req.ticker,
            watch_price=req.watch_price,
            note=req.note,
            name=req.name,
            sector=req.sector,
        )
        return {"ok": True, "item": rec}
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    finally:
        db.close()


@app.delete("/api/watchlist/{ticker}")
def api_watchlist_remove(ticker: str):
    _, db, _, _ = _open_context()
    try:
        wm = WatchlistManager(db=db)
        removed = wm.remove(ticker)
        return {"ok": True, "removed": removed}
    finally:
        db.close()


# ==================== 3. 雙軌選股與月營收池 ====================

@app.get("/api/screener")
def api_screener(pool_size: int = Query(45, ge=5, le=120)):
    cfg, db, _, themes = _open_context()
    try:
        return run_daily_screener(
            db=db,
            cfg=cfg,
            themes=themes,
            sync_mgr=None,
            max_pool_size=pool_size,
            no_sync=True,
        )
    finally:
        db.close()


@app.get("/api/monthly-pool")
def api_monthly_pool(pool_size: int = Query(60, ge=5, le=120)):
    cfg, db, pm, _ = _open_context()
    try:
        return screen_monthly_revenue_pool(
            db=db,
            cfg=cfg,
            sync_mgr=None,
            max_candidates=pool_size,
            no_sync=True,
            current_holdings=pm.load_positions(),
        )
    finally:
        db.close()


# ==================== 3.5 超級趨勢股獵人（Mega-Trend Hunter） ====================

@app.get("/api/hunter")
def api_hunter(force_us: bool = Query(False)):
    """取得超級趨勢股獵人最新檢定結果：美股領先對標池 ＋ 冷門甦醒雷達 ＋ PTT 溫度計 ＋ 五關檢定卡。"""
    cfg, db, _, themes = _open_context()
    try:
        saved = load_hunter_snapshot()
        saved_ai = saved.get("ai_research") if saved else None
        snap = build_hunter_snapshot(
            db=db,
            themes=themes,
            cfg=cfg,
            force_us_refresh=force_us,
            ai_overrides=saved_ai,
        )
        save_hunter_snapshot(snap)
        snap["journal"] = load_theme_journal(limit=12)
        return snap
    finally:
        db.close()


@app.post("/api/hunter/ai-research")
def api_hunter_ai_research(req: HunterAIReq):
    """啟動 Gemini Google Search Grounding 聯網深度查證，更新五關真偽檢定卡與每週主題日誌。"""
    cfg, db, _, themes = _open_context()
    try:
        ai_client = AIClient(
            cfg,
            provider_override=req.ai_provider,
            model_override=req.ai_model,
        )
        snap = run_ai_deep_research(
            cfg=cfg,
            db=db,
            themes=themes,
            ai_client=ai_client,
            force_us_refresh=bool(req.force_us),
        )
        snap["journal"] = load_theme_journal(limit=12)
        return snap
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"趨勢獵人 AI 聯網查證失敗：{exc}")
    finally:
        db.close()


# ==================== 4. 輿情與新聞中心 ====================

@app.get("/api/sentiment")
def api_sentiment(
    q: str = "",
    source: str = "all",
    days: int = Query(7, ge=1, le=30),
    limit: int = Query(60, ge=10, le=200),
):
    cfg, db, _, _ = _open_context()
    try:
        since = (datetime.date.today() - datetime.timedelta(days=days)).isoformat()
        keyword = q.strip()
        analyzer = NewsAnalyzer(cfg, db)
        buzz = analyzer.get_hot_buzz_summary(days=days, top_n=12)

        # 新聞與 PTT / 巴哈
        sql = """
            SELECT source, external_id, published_at, title, url, summary, tickers_json, category, raw_meta_json
            FROM news_articles
            WHERE published_at >= ?
        """
        params: List[Any] = [since]
        if source in ("cnyes", "ptt_stock", "bahamut"):
            sql += " AND source = ?"
            params.append(source)
        if keyword:
            sql += " AND (title LIKE ? OR summary LIKE ? OR tickers_json LIKE ?)"
            pat = f"%{keyword}%"
            params.extend([pat, pat, pat])
        sql += " ORDER BY published_at DESC LIMIT ?"
        params.append(limit)

        articles = []
        for r in db.conn.execute(sql, params).fetchall():
            meta = json.loads(r["raw_meta_json"] or "{}")
            articles.append(
                {
                    "source": r["source"],
                    "published_at": r["published_at"],
                    "title": r["title"],
                    "url": r["url"],
                    "summary": r["summary"],
                    "tickers": json.loads(r["tickers_json"] or "[]"),
                    "category": r["category"],
                    "push": meta.get("push"),
                }
            )

        # MOPS 重大訊息
        m_sql = """
            SELECT market, ticker, company_name, announce_date, announce_time, subject, clause
            FROM material_news
            WHERE announce_date >= ?
        """
        m_params: List[Any] = [since]
        if keyword:
            m_sql += " AND (ticker LIKE ? OR company_name LIKE ? OR subject LIKE ?)"
            pat = f"%{keyword}%"
            m_params.extend([pat, pat, pat])
        m_sql += " ORDER BY announce_date DESC, announce_time DESC LIMIT ?"
        m_params.append(limit)

        material_news = [dict(r) for r in db.conn.execute(m_sql, m_params).fetchall()]

        return {
            "buzz": buzz,
            "articles": articles,
            "material_news": material_news,
        }
    finally:
        db.close()


# ==================== 5. 背景任務執行與即時日誌 ====================

@app.post("/api/tasks/run")
def api_run_task(req: RunTaskReq):
    if req.mode not in ("sync", "daily", "weekly", "monthly", "monitor", "news", "hunter"):
        raise HTTPException(status_code=400, detail=f"不支援的任務模式：{req.mode}")
    try:
        return task_runner.start_task(
            mode=req.mode,
            ai_provider=req.ai_provider,
            ai_model=req.ai_model,
            no_sync=req.no_sync,
            skip_news=req.skip_news,
            pool_size=req.pool_size,
            export_prompt=req.export_prompt,
            force_refresh=req.force_refresh,
        )
    except RuntimeError as exc:
        raise HTTPException(status_code=409, detail=str(exc))


@app.get("/api/tasks")
def api_list_tasks():
    return {"tasks": task_runner.list_tasks(limit=12)}


@app.get("/api/tasks/{task_id}")
def api_get_task(task_id: str):
    t = task_runner.get_task(task_id)
    if not t:
        raise HTTPException(status_code=404, detail="找不到指定任務")
    return t


# ==================== 6. 設定、題材族群、AI 測試與報告庫 ====================

@app.get("/api/settings")
def api_get_settings():
    cfg = load_config(CONFIG_PATH)
    api_cfg = cfg.get("api") or {}
    st_cfg = cfg.get("strategy") or {}
    ai_cfg = cfg.get("ai") or {}
    gem_cfg = ai_cfg.get("gemini") or {}
    ns_cfg = cfg.get("news_sentiment") or {}
    baha_cfg = ns_cfg.get("bahamut") or {}
    line_cfg = (cfg.get("notifications") or {}).get("line") or {}
    sc_cfg = cfg.get("scheduler") or {}
    adc_info = inspect_adc_status()

    return {
        "has_finmind_token": bool(str(api_cfg.get("finmind_api_token") or "").strip()),
        "has_gemini_key": bool(str(gem_cfg.get("api_key") or "").strip()),
        "has_baha_cookie": bool(str(baha_cfg.get("cookie") or "").strip()),
        "has_line_token": bool(str(line_cfg.get("channel_access_token") or "").strip()),
        "has_line_user_id": bool(str(line_cfg.get("user_id") or "").strip()),
        "adc_status": {
            "exists": adc_info["exists"],
            "type": adc_info["type"],
            "detected_project_id": adc_info["detected_project_id"],
            "gcloud_installed": adc_info["gcloud_installed"],
        },
        "ai": {
            "active_provider": ai_cfg.get("active_provider", "gemini"),
            "max_tokens": int(ai_cfg.get("max_tokens", 4096)),
            "skip_ai_when_no_candidates": bool(ai_cfg.get("skip_ai_when_no_candidates", True)),
            "export_prompt_file": bool(ai_cfg.get("export_prompt_file", False)),
            "llama_cpp": {
                "base_url": (ai_cfg.get("llama_cpp") or {}).get("base_url", "http://127.0.0.1:8080/v1"),
                "model": (ai_cfg.get("llama_cpp") or {}).get("model", ""),
            },
            "ollama": {
                "base_url": (ai_cfg.get("ollama") or {}).get("base_url", "http://127.0.0.1:11434"),
                "model": (ai_cfg.get("ollama") or {}).get("model", "qwen2.5:14b"),
            },
            "gemini": {
                "auth_mode": gem_cfg.get("auth_mode", "adc"),
                "project_id": gem_cfg.get("project_id", ""),
                "location": gem_cfg.get("location", "global"),
                "thinking_level": gem_cfg.get("thinking_level", "low"),
                "model": gem_cfg.get("model", "gemini-2.5-flash"),
            },
        },
        "strategy": {
            "track_a_min_rev_yoy": st_cfg.get("track_a_min_rev_yoy", 15.0),
            "max_margin_usage_pct": st_cfg.get("max_margin_usage_pct", 40.0),
            "max_open_chase_pct": st_cfg.get("max_open_chase_pct", 4.0),
            "manual_quote_reversal_sectors": st_cfg.get("manual_quote_reversal_sectors") or [],
            "manual_quote_reversal_tickers": st_cfg.get("manual_quote_reversal_tickers") or [],
        },
        "bahamut": {
            "enabled": bool(baha_cfg.get("enabled", False)),
            "url": baha_cfg.get("url", ""),
        },
        "notifications": {
            "line": {
                "enabled": bool(line_cfg.get("enabled", False)),
                "notify_on_modes": list(line_cfg.get("notify_on_modes") or ["daily", "weekly", "monthly"]),
                "include_ai_summary": bool(line_cfg.get("include_ai_summary", True)),
                "only_when_actionable": bool(line_cfg.get("only_when_actionable", False)),
            }
        },
        "scheduler": {
            "start_when_available": bool(sc_cfg.get("start_when_available", True)),
            "daily_enabled": bool(sc_cfg.get("daily_enabled", True)),
            "daily_time": str(sc_cfg.get("daily_time") or "16:30"),
            "weekly_enabled": bool(sc_cfg.get("weekly_enabled", True)),
            "weekly_time": str(sc_cfg.get("weekly_time") or "10:00"),
            "monthly_enabled": bool(sc_cfg.get("monthly_enabled", True)),
            "monthly_day": int(sc_cfg.get("monthly_day") or 11),
            "monthly_time": str(sc_cfg.get("monthly_time") or "16:40"),
        },
    }


@app.post("/api/settings")
def api_update_settings(req: SettingsUpdateReq):
    cfg_file = resolve_path(CONFIG_PATH)
    with cfg_file.open("r", encoding="utf-8") as f:
        raw: Dict[str, Any] = yaml.safe_load(f) or {}

    ai_cfg = raw.setdefault("ai", {})
    if req.ai_active_provider in ("none", "llama_cpp", "ollama", "gemini"):
        ai_cfg["active_provider"] = req.ai_active_provider
    if req.ai_max_tokens is not None and 512 <= int(req.ai_max_tokens) <= 32768:
        ai_cfg["max_tokens"] = int(req.ai_max_tokens)
    if req.ai_skip_ai_when_no_candidates is not None:
        ai_cfg["skip_ai_when_no_candidates"] = req.ai_skip_ai_when_no_candidates
    if req.ai_export_prompt_file is not None:
        ai_cfg["export_prompt_file"] = req.ai_export_prompt_file
    if req.ai_llama_base_url is not None:
        ai_cfg.setdefault("llama_cpp", {})["base_url"] = req.ai_llama_base_url.strip()
    if req.ai_llama_model is not None:
        ai_cfg.setdefault("llama_cpp", {})["model"] = req.ai_llama_model.strip()
    if req.ai_ollama_base_url is not None:
        ai_cfg.setdefault("ollama", {})["base_url"] = req.ai_ollama_base_url.strip()
    if req.ai_ollama_model is not None:
        ai_cfg.setdefault("ollama", {})["model"] = req.ai_ollama_model.strip()
    if req.ai_gemini_auth_mode in ("adc", "api_key"):
        ai_cfg.setdefault("gemini", {})["auth_mode"] = req.ai_gemini_auth_mode
    if req.ai_gemini_project_id is not None:
        ai_cfg.setdefault("gemini", {})["project_id"] = req.ai_gemini_project_id.strip()
    if req.ai_gemini_location is not None:
        ai_cfg.setdefault("gemini", {})["location"] = req.ai_gemini_location.strip() or "global"
    if req.ai_gemini_thinking_level in ("low", "medium", "high", "auto"):
        ai_cfg.setdefault("gemini", {})["thinking_level"] = req.ai_gemini_thinking_level
    if req.ai_gemini_model is not None:
        ai_cfg.setdefault("gemini", {})["model"] = req.ai_gemini_model.strip()
    if req.ai_gemini_api_key and req.ai_gemini_api_key.strip():
        ai_cfg.setdefault("gemini", {})["api_key"] = req.ai_gemini_api_key.strip()

    if req.finmind_api_token and req.finmind_api_token.strip():
        raw.setdefault("api", {})["finmind_api_token"] = req.finmind_api_token.strip()

    st_cfg = raw.setdefault("strategy", {})
    if req.manual_quote_reversal_sectors is not None:
        st_cfg["manual_quote_reversal_sectors"] = [s.strip() for s in req.manual_quote_reversal_sectors if s.strip()]
    if req.manual_quote_reversal_tickers is not None:
        st_cfg["manual_quote_reversal_tickers"] = [normalize_ticker(t) for t in req.manual_quote_reversal_tickers if t.strip()]
    if req.track_a_min_rev_yoy is not None:
        st_cfg["track_a_min_rev_yoy"] = float(req.track_a_min_rev_yoy)
    if req.max_margin_usage_pct is not None:
        st_cfg["max_margin_usage_pct"] = float(req.max_margin_usage_pct)
    if req.max_open_chase_pct is not None:
        st_cfg["max_open_chase_pct"] = float(req.max_open_chase_pct)

    baha_cfg = raw.setdefault("news_sentiment", {}).setdefault("bahamut", {})
    if req.bahamut_enabled is not None:
        baha_cfg["enabled"] = req.bahamut_enabled
    if req.bahamut_cookie and req.bahamut_cookie.strip():
        baha_cfg["cookie"] = req.bahamut_cookie.strip()

    line_cfg = raw.setdefault("notifications", {}).setdefault("line", {})
    if req.line_enabled is not None:
        line_cfg["enabled"] = req.line_enabled
    if req.line_channel_access_token and req.line_channel_access_token.strip():
        line_cfg["channel_access_token"] = req.line_channel_access_token.strip()
    if req.line_user_id and req.line_user_id.strip():
        line_cfg["user_id"] = req.line_user_id.strip()
    if req.line_notify_on_modes is not None:
        line_cfg["notify_on_modes"] = [m for m in req.line_notify_on_modes if m in ("daily", "weekly", "monthly")]
    if req.line_include_ai_summary is not None:
        line_cfg["include_ai_summary"] = req.line_include_ai_summary
    if req.line_only_when_actionable is not None:
        line_cfg["only_when_actionable"] = req.line_only_when_actionable

    sc_cfg = raw.setdefault("scheduler", {})
    if req.scheduler_start_when_available is not None:
        sc_cfg["start_when_available"] = req.scheduler_start_when_available
    if req.scheduler_daily_enabled is not None:
        sc_cfg["daily_enabled"] = req.scheduler_daily_enabled
    if req.scheduler_daily_time:
        sc_cfg["daily_time"] = req.scheduler_daily_time.strip()
    if req.scheduler_weekly_enabled is not None:
        sc_cfg["weekly_enabled"] = req.scheduler_weekly_enabled
    if req.scheduler_weekly_time:
        sc_cfg["weekly_time"] = req.scheduler_weekly_time.strip()
    if req.scheduler_monthly_enabled is not None:
        sc_cfg["monthly_enabled"] = req.scheduler_monthly_enabled
    if req.scheduler_monthly_day is not None and 1 <= int(req.scheduler_monthly_day) <= 28:
        sc_cfg["monthly_day"] = int(req.scheduler_monthly_day)
    if req.scheduler_monthly_time:
        sc_cfg["monthly_time"] = req.scheduler_monthly_time.strip()

    tmp = cfg_file.with_suffix(".yaml.tmp")
    with tmp.open("w", encoding="utf-8") as f:
        yaml.safe_dump(raw, f, allow_unicode=True, sort_keys=False)
    tmp.replace(cfg_file)
    return {"ok": True}


@app.get("/api/themes")
def api_get_themes():
    cfg = load_config(CONFIG_PATH)
    t_path = (cfg.get("files") or {}).get("themes_path", "themes.yaml")
    return {"themes": load_themes(t_path)}


@app.post("/api/themes")
def api_save_themes(req: ThemesUpdateReq):
    cfg = load_config(CONFIG_PATH)
    t_path = resolve_path(str((cfg.get("files") or {}).get("themes_path", "themes.yaml")))
    cleaned: Dict[str, List[str]] = {}
    for k, v in req.themes.items():
        name = k.strip()
        if not name:
            continue
        codes = [normalize_ticker(x) for x in v if str(x).strip()]
        if codes:
            cleaned[name] = list(dict.fromkeys(codes))
    tmp = t_path.with_suffix(".yaml.tmp")
    with tmp.open("w", encoding="utf-8") as f:
        yaml.safe_dump({"themes": cleaned}, f, allow_unicode=True, sort_keys=False)
    tmp.replace(t_path)
    return {"ok": True, "themes": cleaned}


@app.get("/api/ai/ollama-models")
def api_ollama_models():
    cfg = load_config(CONFIG_PATH)
    base_url = str(((cfg.get("ai") or {}).get("ollama") or {}).get("base_url") or "http://127.0.0.1:11434").rstrip("/")
    try:
        r = requests.get(f"{base_url}/api/tags", timeout=2.5)
        if r.status_code != 200:
            return {"reachable": False, "models": [], "message": f"HTTP {r.status_code}"}
        models = [m.get("name") for m in (r.json().get("models") or []) if m.get("name")]
        return {"reachable": True, "models": models, "message": f"偵測到 {len(models)} 個本機模型"}
    except Exception as exc:
        return {"reachable": False, "models": [], "message": f"本機 Ollama 未啟動或無法連線（{type(exc).__name__}）"}


@app.post("/api/ai/test")
def api_ai_test(req: AITestReq):
    cfg = load_config(CONFIG_PATH)
    if req.base_url and req.provider in ("ollama", "llama_cpp"):
        cfg.setdefault("ai", {}).setdefault(req.provider, {})["base_url"] = req.base_url.strip()
    if req.provider == "gemini":
        g_cfg = cfg.setdefault("ai", {}).setdefault("gemini", {})
        if req.gemini_auth_mode in ("adc", "api_key"):
            g_cfg["auth_mode"] = req.gemini_auth_mode
        if req.gemini_project_id is not None:
            g_cfg["project_id"] = req.gemini_project_id.strip()
        if req.gemini_location is not None and req.gemini_location.strip():
            g_cfg["location"] = req.gemini_location.strip()
        if req.gemini_thinking_level in ("low", "medium", "high", "auto"):
            g_cfg["thinking_level"] = req.gemini_thinking_level
    client = AIClient(cfg, provider_override=req.provider, model_override=req.model)
    if not client.is_enabled:
        return {"ok": True, "message": "目前為純規則模式（未啟用 AI）", "reply": ""}
    reply, status = client.generate(
        "你是連線測試助手，請只回覆一句繁體中文確認收到。",
        "請回覆：連線成功",
    )
    return {"ok": reply is not None, "message": status, "reply": (reply or "")[:200]}


@app.post("/api/notify/line/test")
def api_line_test(req: LineTestReq):
    cfg = load_config(CONFIG_PATH)
    line_cfg = cfg.setdefault("notifications", {}).setdefault("line", {})
    if req.channel_access_token and req.channel_access_token.strip():
        line_cfg["channel_access_token"] = req.channel_access_token.strip()
    if req.user_id and req.user_id.strip():
        line_cfg["user_id"] = req.user_id.strip()
    notifier = LineNotifier(cfg)
    ok, msg = notifier.send_test_message()
    return {"ok": ok, "message": msg}


@app.get("/api/scheduler/status")
def api_scheduler_status():
    return get_scheduler_status()


@app.post("/api/scheduler/install")
def api_scheduler_install():
    cfg = load_config(CONFIG_PATH)
    res = install_schedules(cfg)
    res["status"] = get_scheduler_status()
    return res


@app.post("/api/scheduler/uninstall")
def api_scheduler_uninstall():
    res = uninstall_schedules()
    res["status"] = get_scheduler_status()
    return res


@app.get("/api/reports")
def api_list_reports():
    cfg = load_config(CONFIG_PATH)
    rep_dir = resolve_path(str((cfg.get("files") or {}).get("reports_dir", "reports")))
    if not rep_dir.exists():
        return {"reports": []}
    files = sorted(
        [p for p in rep_dir.iterdir() if p.is_file() and p.suffix in (".md", ".txt")],
        key=lambda p: p.stat().st_mtime,
        reverse=True,
    )
    return {
        "reports": [
            {
                "name": p.name,
                "size_kb": round(p.stat().st_size / 1024.0, 1),
                "modified_at": datetime.datetime.fromtimestamp(p.stat().st_mtime).strftime("%Y-%m-%d %H:%M"),
            }
            for p in files
        ]
    }


@app.get("/api/reports/{filename}")
def api_read_report(filename: str):
    if "/" in filename or "\\" in filename or ".." in filename:
        raise HTTPException(status_code=400, detail="非法的檔案名稱")
    cfg = load_config(CONFIG_PATH)
    rep_dir = resolve_path(str((cfg.get("files") or {}).get("reports_dir", "reports")))
    target = (rep_dir / filename).resolve()
    if not target.exists() or target.parent != rep_dir.resolve():
        raise HTTPException(status_code=404, detail="找不到指定報告")
    return {"name": target.name, "content": target.read_text(encoding="utf-8")}


# ==================== 單支股票歷史訊號回測 ====================

@app.post("/api/backtest/run")
def api_run_backtest(req: BacktestRunReq):
    cfg, db, _, _ = _open_context()
    try:
        bt = SingleStockBacktester(db=db, cfg=cfg)
        return bt.run(
            ticker=req.ticker,
            start_date=req.start_date,
            end_date=req.end_date,
            cooldown_days=max(1, min(int(req.cooldown_days or 15), 60)),
            force_refresh=bool(req.force_refresh),
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"回測執行失敗：{exc}")
    finally:
        db.close()
