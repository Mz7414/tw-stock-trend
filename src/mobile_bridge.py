"""Android（Chaquopy）與共用 Python 核心的 JSON 橋接層。

職責：
1. 設定 TW4D_HOME 指向 Android App 私有儲存空間，並以記憶體環境變數注入 Keystore 加密還原的
   FinMind Token 與 Gemini ADC 憑證（不在手機外部儲存寫入明文機密）。
2. 將既有 src/ 策略、官方還原引擎、趨勢嗅探、持股防守監控、個股 K 線×營收體檢包裝為
   穩定的 JSON 介面，保證絕不讓 Python 例外直接導致 JVM 閃退。
3. 嚴格遵守純分析邊界：無下單 API、無資金部位計算、缺漏標註 N/A（待人工確認）。
"""

from __future__ import annotations

import csv
import datetime
import json
import os
import traceback
from pathlib import Path
from typing import Any, Dict, List, Optional

import requests
import yaml

from src.ai.ai_client import AIClient, inspect_adc_status
from src.data_sources.fed_rate_client import FedRateClient
from src.data_sources.finmind_client import FinMindClient
from src.data_sources.market_warmup import fetch_yf_daily
from src.data_sources.sync_manager import SyncManager
from src.portfolio.manager import PortfolioManager
from src.portfolio.watchlist import WatchlistManager
from src.sentiment.news_analyzer import NewsAnalyzer, format_ptt_push
from src.sentiment.news_fetcher import SentimentFetcher
from src.storage.db import CacheDB
from src.strategy.market_flow import get_top_sectors
from src.strategy.market_regime import compute_sma, evaluate_market_regime
from src.strategy.position_monitor import monitor_portfolio
from src.strategy.trend_hunter import (
    build_hunter_snapshot,
    load_hunter_snapshot,
    run_ai_deep_research,
    save_hunter_snapshot,
)
from src.utils.cleaner import normalize_ticker
from src.utils.config_loader import get_project_root, load_config, load_themes, resolve_path


def _ok(data: Any) -> str:
    return json.dumps({"ok": True, "data": data}, ensure_ascii=False, default=str)


def _err(message: str, exc: Optional[BaseException] = None) -> str:
    payload: Dict[str, Any] = {"ok": False, "error": str(message)}
    if exc is not None:
        payload["detail"] = "".join(traceback.format_exception_only(type(exc), exc)).strip()
    return json.dumps(payload, ensure_ascii=False, default=str)


def _compute_ma_series(values: List[float], window: int) -> List[Optional[float]]:
    out: List[Optional[float]] = []
    running = 0.0
    for i, v in enumerate(values):
        running += v
        if i >= window:
            running -= values[i - window]
        if i >= window - 1:
            out.append(round(running / window, 2))
        else:
            out.append(None)
    return out


DEFAULT_MOBILE_CONFIG: Dict[str, Any] = {
    "api": {
        "finmind_api_token": "",
        "request_timeout": 15,
        "retry_times": 2,
    },
    "ai": {
        "provider": "gemini",
        "skip_when_no_candidates": True,
        "gemini": {
            "auth_mode": "adc",
            "model": "gemini-4-neon",
            "location": "global",
            "project_id": "",
            "api_key": "",
        },
    },
    "strategy": {
        "track_a_min_avg_vol_lots": 500,
        "track_a_min_avg_val_twd": 100_000_000,
        "track_b_min_avg_vol_lots": 300,
        "track_b_min_avg_val_twd": 50_000_000,
        "track_a_min_rev_yoy": 15.0,
        "max_margin_usage_pct": 40.0,
        "track_a_hard_stop_pct": -8.0,
        "track_b_hard_stop_pct": -6.0,
        "cloud_emergency_stop_pct": -10.0,
        "max_open_chase_pct": 4.0,
        "commission_discount": 0.28,
        "tax_rate": 0.003,
        "slippage_rate": 0.004,
    },
    "files": {
        "db_path": "data/tw4d_cache.db",
        "portfolio_path": "portfolio.json",
        "journal_path": "trade_journal.csv",
        "reports_dir": "reports",
        "themes_path": "themes.yaml",
    },
    "news_sentiment": {
        "catalyst_keywords": [
            "漲價", "調漲", "缺貨", "減產", "大單", "資本支出", "擴產", "標案",
            "量產", "滿載", "轉盈", "創高", "CoWoS", "GB200", "GB300", "CPO",
        ],
        "negative_keywords": ["砍單", "下修", "虧損", "裁員", "停工", "延後", "減資虧損"],
    },
}


def _open_ctx():
    cfg = load_config("config.yaml")
    files = cfg.get("files") or {}
    db = CacheDB(resolve_path(str(files.get("db_path", "data/tw4d_cache.db"))))
    pm = PortfolioManager(
        portfolio_path=resolve_path(str(files.get("portfolio_path", "portfolio.json"))),
        journal_path=resolve_path(str(files.get("journal_path", "trade_journal.csv"))),
    )
    themes = load_themes(str(files.get("themes_path", "themes.yaml")))
    return cfg, db, pm, themes


def init_mobile_env(
    home_dir: str,
    finmind_token: str = "",
    adc_json: str = "",
    gemini_model: str = "gemini-4-neon",
    default_themes_yaml: str = "",
    gemini_project_id: str = "",
) -> str:
    """初始化手機端工作目錄、環境變數與預設檔案（App 啟動與設定變更時呼叫）。"""
    try:
        root = Path(home_dir)
        root.mkdir(parents=True, exist_ok=True)
        (root / "data").mkdir(parents=True, exist_ok=True)
        (root / "logs").mkdir(parents=True, exist_ok=True)
        (root / "reports").mkdir(parents=True, exist_ok=True)

        os.environ["TW4D_HOME"] = str(root)
        if finmind_token is not None:
            os.environ["FINMIND_API_TOKEN"] = str(finmind_token).strip()
        proj_id = str(gemini_project_id or "").strip()
        if adc_json is not None:
            os.environ["TW4D_ADC_JSON"] = str(adc_json).strip()
            # 若 ADC JSON 含 quota_project_id，優先作備援帶入
            try:
                if str(adc_json).strip() and not proj_id:
                    ad = json.loads(str(adc_json))
                    qp = str(ad.get("quota_project_id") or "").strip()
                    if qp:
                        proj_id = qp
            except Exception:
                pass
        if proj_id:
            os.environ["GOOGLE_CLOUD_PROJECT"] = proj_id

        cfg_file = root / "config.yaml"
        if not cfg_file.exists():
            cfg_copy = json.loads(json.dumps(DEFAULT_MOBILE_CONFIG))
            if gemini_model:
                cfg_copy["ai"]["gemini"]["model"] = str(gemini_model).strip()
            if proj_id:
                cfg_copy["ai"]["gemini"]["project_id"] = proj_id
            cfg_file.write_text(
                yaml.safe_dump(cfg_copy, allow_unicode=True, sort_keys=False),
                encoding="utf-8",
            )
        else:
            try:
                cur_cfg = yaml.safe_load(cfg_file.read_text(encoding="utf-8")) or {}
                g_cfg = cur_cfg.setdefault("ai", {}).setdefault("gemini", {})
                changed = False
                if gemini_model and g_cfg.get("model") != str(gemini_model).strip():
                    g_cfg["model"] = str(gemini_model).strip()
                    changed = True
                if proj_id and g_cfg.get("project_id") != proj_id:
                    g_cfg["project_id"] = proj_id
                    changed = True
                if changed:
                    cfg_file.write_text(
                        yaml.safe_dump(cur_cfg, allow_unicode=True, sort_keys=False),
                        encoding="utf-8",
                    )
            except Exception:
                pass

        themes_file = root / "themes.yaml"
        if not themes_file.exists() and default_themes_yaml.strip():
            themes_file.write_text(default_themes_yaml, encoding="utf-8")

        port_file = root / "portfolio.json"
        if not port_file.exists():
            port_file.write_text("[]", encoding="utf-8")
        else:
            # 自動修復舊版誤寫成 {"positions": [...]} 的格式為標準陣列
            try:
                raw_p = json.loads(port_file.read_text(encoding="utf-8"))
                if isinstance(raw_p, dict):
                    arr_p = raw_p.get("positions") if isinstance(raw_p.get("positions"), list) else []
                    port_file.write_text(json.dumps(arr_p, ensure_ascii=False, indent=2), encoding="utf-8")
            except Exception:
                port_file.write_text("[]", encoding="utf-8")

        wl_file = root / "watchlist.json"
        if not wl_file.exists():
            wl_file.write_text("[]", encoding="utf-8")
        else:
            try:
                raw_w = json.loads(wl_file.read_text(encoding="utf-8"))
                if isinstance(raw_w, dict):
                    arr_w = raw_w.get("items") if isinstance(raw_w.get("items"), list) else []
                    wl_file.write_text(json.dumps(arr_w, ensure_ascii=False, indent=2), encoding="utf-8")
            except Exception:
                wl_file.write_text("[]", encoding="utf-8")

        cfg, db, _, _ = _open_ctx()
        try:
            counts = db.get_table_counts()
            common_240 = int(
                db.conn.execute(
                    "SELECT COUNT(*) FROM (SELECT ticker FROM daily_prices GROUP BY ticker HAVING COUNT(*) >= 240)"
                ).fetchone()[0]
            )
            latest_date = db.get_latest_date("daily_prices", "trade_date") or "N/A"
            adc = inspect_adc_status()
            return _ok(
                {
                    "home_dir": str(root),
                    "latest_price_date": latest_date,
                    "stocks_240d": common_240,
                    "table_counts": counts,
                    "adc_ready": bool(adc.get("exists")),
                    "adc_project": adc.get("detected_project_id") or "",
                    "gemini_model": str(((cfg.get("ai") or {}).get("gemini") or {}).get("model") or "gemini-4-neon"),
                    "has_finmind_token": bool((cfg.get("api") or {}).get("finmind_api_token")),
                }
            )
        finally:
            db.close()
    except Exception as exc:
        return _err("初始化行動環境失敗", exc)


def get_dashboard() -> str:
    """回傳首頁戰情總覽：大盤燈號、TAIEX 走勢、Fed 升息監控、紅燈抗跌池與持股摘要。"""
    try:
        cfg, db, pm, themes = _open_ctx()
        try:
            regime = evaluate_market_regime(db, cfg)
            monitor = monitor_portfolio(db, cfg, pm, regime, update_highest=False)
            top_sectors = get_top_sectors(db, cfg)
            counts = db.get_table_counts()

            taiex_rows = db.get_market_index("TAIEX", limit=90, ascending=True)
            valid_t = [r for r in taiex_rows if r.get("close") is not None]
            closes = [float(r["close"]) for r in valid_t]
            ma60s = _compute_ma_series(closes, 60)
            ma120s = _compute_ma_series(closes, 120)
            taiex_series = [
                {
                    "time": r["trade_date"],
                    "close": round(float(r["close"]), 2),
                    "ma60": ma60s[i],
                    "ma120": ma120s[i],
                }
                for i, r in enumerate(valid_t)
            ]

            saved_hunter = load_hunter_snapshot() or {}
            red_leaders = (saved_hunter.get("red_light_leaders") or [])[:12]
            top_themes = [
                {
                    "theme_name": c.get("theme_name"),
                    "total_score": c.get("total_score"),
                    "raw_total_score": c.get("raw_total_score", c.get("total_score")),
                    "tier_code": c.get("tier_code"),
                    "tier_label": c.get("tier_label"),
                    "ai_driver_tier": c.get("ai_driver_tier", 0),
                    "ai_driver_tier_label": c.get("ai_driver_tier_label", ""),
                    "ai_false_catalyst_veto": bool(c.get("ai_false_catalyst_veto", False)),
                    "ai_downgraded": bool(c.get("ai_downgraded", False)),
                    "awake_count": c.get("awake_count"),
                    "driver_source": c.get("driver_source"),
                }
                for c in (saved_hunter.get("theme_cards") or [])[:5]
            ]

            # Fed 升息監控（有快取讀快取，首次無快取自動抓取）
            fed_data: Dict[str, Any] = {}
            try:
                fed_data = FedRateClient().get_fed_rate_monitor(force_refresh=False) or {}
            except Exception:
                fed_data = {}

            alert_positions = [
                {
                    "ticker": x.get("ticker"),
                    "name": x.get("name"),
                    "track": x.get("track"),
                    "return_pct": x.get("return_pct"),
                    "h_exit_signal": x.get("h_exit_signal"),
                    "red_light_count": x.get("red_light_count"),
                    "alerts": (x.get("alerts") or [])[:3],
                }
                for x in monitor
            ]

            common_240 = int(
                db.conn.execute(
                    "SELECT COUNT(*) FROM (SELECT ticker FROM daily_prices GROUP BY ticker HAVING COUNT(*) >= 240)"
                ).fetchone()[0]
            )
            adc = inspect_adc_status()

            return _ok(
                {
                    "market_regime": regime.to_dict(),
                    "taiex_series": taiex_series,
                    "fed_rate": fed_data,
                    "red_light_leaders": red_leaders,
                    "top_themes": top_themes,
                    "awakening_summary": saved_hunter.get("awakening_summary") or {},
                    "hunter_updated_at": saved_hunter.get("updated_at") or "",
                    "portfolio_positions": alert_positions,
                    "portfolio_summary": {
                        "total_positions": len(monitor),
                        "alert_count": sum(len(x.get("alerts") or []) for x in monitor),
                        "red_light_positions": sum(1 for x in monitor if (x.get("red_light_count") or 0) >= 2),
                    },
                    "top_sectors": (top_sectors.get("TWSE") or [])[:5],
                    "db_status": {
                        "stocks_240d": common_240,
                        "latest_price_date": db.get_latest_date("daily_prices", "trade_date") or "N/A",
                        "latest_rev_ym": db.get_latest_date("monthly_revenue", "year_month") or "N/A",
                        "corporate_actions": counts.get("corporate_actions", 0),
                    },
                    "adc_ready": bool(adc.get("exists")),
                }
            )
        finally:
            db.close()
    except Exception as exc:
        return _err("載入首頁戰情失敗", exc)


def get_trend_hunter() -> str:
    """讀取本地最新趨勢嗅探快照（若尚未產出且資料庫有股價則即時組裝）。"""
    try:
        saved = load_hunter_snapshot()
        if saved and saved.get("theme_cards"):
            return _ok(saved)
        cfg, db, _, themes = _open_ctx()
        try:
            snap = build_hunter_snapshot(db, themes, cfg, force_us_refresh=False, ai_overrides=None)
            save_hunter_snapshot(snap)
            return _ok(snap)
        finally:
            db.close()
    except Exception as exc:
        return _err("載入趨勢嗅探失敗", exc)


def refresh_trend_hunter(
    force_us: bool = True,
    run_ai: bool = False,
    model: str = "",
    sync_market_first: bool = False,
) -> str:
    """重新掃描趨勢嗅探（可先手機獨立抓全市場最新盤後價與法人），並可直接在手機觸發 Gemini 4 聯網深度查證。"""
    try:
        cfg, db, _, themes = _open_ctx()
        try:
            if sync_market_first:
                try:
                    mgr = SyncManager(cfg, db)
                    mgr.sync_daily_market(include_mops_news=True)
                    mgr.sync_monthly_revenue_all()
                except Exception:
                    pass
                try:
                    SentimentFetcher(cfg, db).sync_all()
                except Exception:
                    pass
                try:
                    splits = FinMindClient(cfg).fetch_all_splits()
                    if splits:
                        db.upsert_corporate_actions(splits)
                except Exception:
                    pass
                try:
                    FedRateClient().get_fed_rate_monitor(force_refresh=True)
                except Exception:
                    pass

            if run_ai:
                ai_client = AIClient(
                    cfg,
                    provider_override="gemini",
                    model_override=str(model).strip() or None,
                )
                final_snap = run_ai_deep_research(
                    cfg=cfg,
                    db=db,
                    themes=themes,
                    ai_client=ai_client,
                    force_us_refresh=bool(force_us),
                )
                ai_info = final_snap.get("ai_research") or {}
                if ai_info.get("last_error"):
                    final_snap["ai_last_error"] = str(ai_info.get("last_error"))
                return _ok(final_snap)

            prev = load_hunter_snapshot() or {}
            prev_ai = prev.get("ai_research")
            base_snap = build_hunter_snapshot(
                db, themes, cfg, force_us_refresh=bool(force_us), ai_overrides=prev_ai
            )
            save_hunter_snapshot(base_snap)
            return _ok(base_snap)
        finally:
            db.close()
    except Exception as exc:
        return _err("更新趨勢嗅探失敗", exc)


def run_hunter_step(step: str, model: str = "") -> str:
    """提供手機端分階段執行趨勢嗅探流程，讓頂部狀態列即時顯示當前執行步驟。"""
    step_name = str(step or "").strip().lower()
    try:
        cfg, db, _, themes = _open_ctx()
        try:
            if step_name == "market":
                try:
                    mgr = SyncManager(cfg, db)
                    mgr.sync_daily_market(include_mops_news=True)
                    mgr.sync_monthly_revenue_all()
                except Exception:
                    pass
                try:
                    splits = FinMindClient(cfg).fetch_all_splits()
                    if splits:
                        db.upsert_corporate_actions(splits)
                except Exception:
                    pass
                return _ok({"step": "market"})

            if step_name == "sentiment":
                try:
                    SentimentFetcher(cfg, db).sync_all()
                except Exception:
                    pass
                try:
                    FedRateClient().get_fed_rate_monitor(force_refresh=True)
                except Exception:
                    pass
                return _ok({"step": "sentiment"})

            if step_name == "radar":
                prev = load_hunter_snapshot() or {}
                prev_ai = prev.get("ai_research")
                base_snap = build_hunter_snapshot(
                    db, themes, cfg, force_us_refresh=True, ai_overrides=prev_ai
                )
                save_hunter_snapshot(base_snap)
                return _ok(base_snap)

            if step_name == "ai":
                ai_client = AIClient(
                    cfg,
                    provider_override="gemini",
                    model_override=str(model).strip() or None,
                )
                final_snap = run_ai_deep_research(
                    cfg=cfg,
                    db=db,
                    themes=themes,
                    ai_client=ai_client,
                    force_us_refresh=False,
                )
                ai_info = final_snap.get("ai_research") or {}
                if ai_info.get("last_error"):
                    final_snap["ai_last_error"] = str(ai_info.get("last_error"))
                return _ok(final_snap)

            return _err(f"不支援的步驟：{step_name}")
        finally:
            db.close()
    except Exception as exc:
        return _err(f"執行步驟失敗（{step_name}）", exc)


def run_standalone_daily_sync(
    include_revenue: bool = True,
    include_news: bool = True,
    rebuild_hunter: bool = True,
) -> str:
    """手機 100% 獨立全市場盤後更新（零電腦依賴）：
    1. 證交所／櫃買整批日K（1800+檔）、大盤、類股資金流、三大法人、注意處置與 MOPS 重訊
    2. 全市場最新月營收（2次免費請求）＋官方全市場分割表（1次免費請求）
    3. PTT Stock ＋ 鉅亨網 RSS 新聞 ＋ Fed 升息監控
    4. 重算趨勢嗅探（美股對標池＋12 大題材族群＋甦醒雷達＋紅燈抗跌備戰池，保留既有 AI 備忘錄）
    """
    try:
        cfg, db, _, themes = _open_ctx()
        try:
            summary: Dict[str, Any] = {}
            mgr = SyncManager(cfg, db)
            daily_res = mgr.sync_daily_market(include_mops_news=True)
            summary["daily_steps"] = len(daily_res) if isinstance(daily_res, dict) else 0

            if include_revenue:
                try:
                    mgr.sync_monthly_revenue_all()
                    summary["revenue_synced"] = True
                except Exception:
                    summary["revenue_synced"] = False

            try:
                splits = FinMindClient(cfg).fetch_all_splits()
                if splits:
                    db.upsert_corporate_actions(splits)
                summary["splits_synced"] = len(splits) if splits else 0
            except Exception:
                summary["splits_synced"] = 0

            if include_news:
                try:
                    news_cnt = SentimentFetcher(cfg, db).sync_all()
                    summary["news_counts"] = news_cnt
                except Exception:
                    summary["news_counts"] = {}

            try:
                FedRateClient().get_fed_rate_monitor(force_refresh=True)
            except Exception:
                pass

            if rebuild_hunter:
                prev = load_hunter_snapshot() or {}
                snap = build_hunter_snapshot(
                    db, themes, cfg, force_us_refresh=True, ai_overrides=prev.get("ai_research")
                )
                save_hunter_snapshot(snap)
                summary["awake_count"] = len(snap.get("awakening_stocks") or [])
                summary["red_leaders_count"] = len(snap.get("red_light_leaders") or [])

            summary["latest_price_date"] = db.get_latest_date("daily_prices", "trade_date") or "N/A"
            summary["latest_rev_ym"] = db.get_latest_date("monthly_revenue", "year_month") or "N/A"
            return _ok(summary)
        finally:
            db.close()
    except Exception as exc:
        return _err("手機獨立全市場更新失敗", exc)


def get_portfolio() -> str:
    """回傳現有持股防守監控明細、歷史平倉交易與自選追蹤清單。"""
    try:
        cfg, db, pm, _ = _open_ctx()
        try:
            regime = evaluate_market_regime(db, cfg)
            monitored = monitor_portfolio(db, cfg, pm, regime, update_highest=True)

            # 交易紀錄
            journal_rows: List[Dict[str, Any]] = []
            j_path = pm.journal_path
            if j_path.exists():
                with j_path.open("r", encoding="utf-8-sig", newline="") as f:
                    for row in csv.DictReader(f):
                        journal_rows.append(dict(row))
            journal_rows.reverse()

            # 自選清單
            wl = WatchlistManager(resolve_path("watchlist.json"))
            wl_items = wl.load()
            for item in wl_items:
                tk = str(item.get("ticker") or "")
                p_rows, _ = db.get_daily_prices_adjusted(tk, limit=2, ascending=True)
                if p_rows:
                    item["latest_close"] = p_rows[-1].get("close")
                    item["latest_chg_pct"] = round(float(p_rows[-1].get("change_pct") or 0.0), 2)
                    item["latest_date"] = p_rows[-1].get("trade_date")

            return _ok(
                {
                    "market_regime": regime.to_dict(),
                    "positions": monitored,
                    "journal": journal_rows[:50],
                    "watchlist": wl_items,
                }
            )
        finally:
            db.close()
    except Exception as exc:
        return _err("讀取持股監控失敗", exc)


def add_or_update_holding(payload_json: str) -> str:
    """新增或更新一筆持股紀錄。"""
    try:
        req = json.loads(payload_json)
        cfg, db, pm, _ = _open_ctx()
        try:
            code = normalize_ticker(str(req.get("ticker") or ""))
            if not code:
                return _err("請輸入有效的股票代號")
            info = db.get_stock_info(code) or {}
            name = str(req.get("name") or info.get("name") or code).strip()
            sector = str(req.get("sector") or info.get("industry") or "").strip()
            track = str(req.get("track") or "H").strip().upper()
            avg_cost = float(req.get("avg_cost") or 0.0)
            if avg_cost <= 0:
                return _err("進場成本價必須大於 0")
            entry_date = str(req.get("entry_date") or datetime.date.today().isoformat()).strip()
            breakout_low = float(req.get("breakout_low") or round(avg_cost * 0.94, 2))
            stage = int(req.get("stage") or 1)
            disposal_level = int(req.get("disposal_level") or 0)
            reason = str(req.get("entry_reason") or "").strip()

            existing = pm.get_position(code)
            if existing:
                pm.update_position(
                    code,
                    name=name,
                    track=track,
                    sector=sector,
                    stage=stage,
                    avg_cost=avg_cost,
                    entry_date=entry_date,
                    breakout_low=breakout_low,
                    disposal_level=disposal_level,
                    entry_reason=reason,
                )
            else:
                pm.add_position(
                    ticker=code,
                    name=name,
                    track=track,
                    sector=sector,
                    avg_cost=avg_cost,
                    entry_date=entry_date,
                    breakout_low=breakout_low,
                    stage=stage,
                    disposal_level=disposal_level,
                    entry_reason=reason,
                )
            return _ok({"ticker": code, "saved": True})
        finally:
            db.close()
    except Exception as exc:
        return _err("儲存持股失敗", exc)


def close_holding(ticker: str, exit_price: float, exit_trigger: str = "手動平倉", notes: str = "") -> str:
    """將持股平倉並結算報酬率寫入 trade_journal.csv。"""
    try:
        _, db, pm, _ = _open_ctx()
        try:
            code = normalize_ticker(ticker)
            res = pm.close_position(
                ticker=code,
                exit_price=float(exit_price),
                exit_date=datetime.date.today().isoformat(),
                exit_trigger=str(exit_trigger or "手動平倉"),
                notes=str(notes or ""),
            )
            return _ok(res)
        finally:
            db.close()
    except Exception as exc:
        return _err("平倉入帳失敗", exc)


def delete_holding(ticker: str) -> str:
    """從持股清單移除指定標的（不記損益）。"""
    try:
        _, db, pm, _ = _open_ctx()
        try:
            code = normalize_ticker(ticker)
            positions = [p for p in pm.load_positions() if str(p.get("ticker")) != code]
            pm.save_positions(positions)
            return _ok({"ticker": code, "deleted": True})
        finally:
            db.close()
    except Exception as exc:
        return _err("刪除持股失敗", exc)


def toggle_watchlist(ticker: str, name: str = "", price: float = 0.0) -> str:
    """加入或移除自選追蹤清單。"""
    try:
        code = normalize_ticker(ticker)
        wl = WatchlistManager(resolve_path("watchlist.json"))
        existing = {str(x.get("ticker")) for x in wl.load()}
        if code in existing:
            wl.remove(code)
            return _ok({"ticker": code, "in_watchlist": False})
        wl.add_or_update(ticker=code, name=name or code, watch_price=float(price) if price else None)
        return _ok({"ticker": code, "in_watchlist": True})
    except Exception as exc:
        return _err("切換自選清單失敗", exc)


def get_stock_checkup(ticker: str, fetch_if_missing: bool = False) -> str:
    """回傳單股完整原生詳情：官方還原 K 線（含均線）、24 個月股價×營收雙軸資料、體檢、趨勢嗅探與新聞。"""
    try:
        cfg, db, pm, themes = _open_ctx()
        try:
            code = normalize_ticker(ticker)
            if not code:
                return _err("請輸入有效的股票代號")

            prices, applied_ca = db.get_daily_prices_adjusted(code, limit=520, ascending=True)
            info = db.get_stock_info(code) or {"ticker": code, "name": code, "market": "TWSE", "industry": ""}

            if fetch_if_missing and len(prices) < 60:
                # 優先使用免費 Yahoo 快速補單檔 2 年日 K 與分割事件
                mkt = str(info.get("market") or "TWSE").upper()
                rows_yf, ca_yf = fetch_yf_daily(code, mkt, range_str="2y")
                if rows_yf:
                    db.upsert_daily_prices(rows_yf)
                if ca_yf:
                    db.upsert_corporate_actions(ca_yf)
                if rows_yf or ca_yf:
                    prices, applied_ca = db.get_daily_prices_adjusted(code, limit=520, ascending=True)

            valid = [p for p in prices if p.get("close") is not None and float(p["close"]) > 0]
            closes = [float(p["close"]) for p in valid]
            ma5 = _compute_ma_series(closes, 5)
            ma10 = _compute_ma_series(closes, 10)
            ma20 = _compute_ma_series(closes, 20)
            ma60 = _compute_ma_series(closes, 60)
            ma120 = _compute_ma_series(closes, 120)
            ma240 = _compute_ma_series(closes, 240)

            show_offset = max(0, len(valid) - 180)
            candles = [
                {
                    "time": valid[i]["trade_date"],
                    "open": round(float(valid[i].get("open") or valid[i]["close"]), 2),
                    "high": round(float(valid[i].get("high") or valid[i]["close"]), 2),
                    "low": round(float(valid[i].get("low") or valid[i]["close"]), 2),
                    "close": round(float(valid[i]["close"]), 2),
                    "change_pct": round(float(valid[i].get("change_pct") or 0.0), 2),
                    "volume": round(float(valid[i].get("volume_shares") or 0) / 1000.0, 1),
                    "ma5": ma5[i],
                    "ma10": ma10[i],
                    "ma20": ma20[i],
                    "ma60": ma60[i],
                    "ma120": ma120[i],
                    "ma240": ma240[i],
                }
                for i in range(show_offset, len(valid))
            ]

            revs = db.get_monthly_revenues(code, limit=24, ascending=True)
            insts = db.get_institutional_history(code, limit=25, ascending=True)
            margins = db.get_margin_history(code, limit=6, ascending=True)
            tdcc = db.get_tdcc_history(code, limit=6, ascending=True)

            # 組合股價 × 月營收雙軸對照序列（完全對齊桌面版）
            month_last_price: Dict[str, Dict[str, Any]] = {}
            for p in valid:
                ym = str(p["trade_date"])[:7]
                month_last_price[ym] = {"date": p["trade_date"], "close": round(float(p["close"]), 2)}

            rev_map = {str(r["year_month"]): r for r in revs if r.get("year_month")}
            all_yms = sorted(set(rev_map.keys()) | set(month_last_price.keys()))[-18:]
            price_rev_series = []
            for ym in all_yms:
                r = rev_map.get(ym)
                mp = month_last_price.get(ym)
                rev_yi = round(float(r["revenue_thousand"]) / 1e5, 2) if (r and r.get("revenue_thousand") is not None) else None
                price_rev_series.append(
                    {
                        "ym": ym,
                        "rev_yi": rev_yi,
                        "yoy_pct": round(float(r["yoy_pct"]), 1) if (r and r.get("yoy_pct") is not None) else None,
                        "mom_pct": round(float(r["mom_pct"]), 1) if (r and r.get("mom_pct") is not None) else None,
                        "close": mp["close"] if mp else None,
                        "price_date": mp["date"] if mp else None,
                    }
                )

            # 核心指標計算
            latest_close = round(closes[-1], 2) if closes else None
            latest_chg = round(float(valid[-1].get("change_pct") or 0.0), 2) if valid else None
            latest_date = valid[-1]["trade_date"] if valid else "N/A"
            anchor = compute_sma(closes, 240) or compute_sma(closes, 120)
            dist_anchor = round((latest_close / anchor - 1.0) * 100.0, 1) if (latest_close and anchor and anchor > 0) else None
            ret_20d = round((closes[-1] / closes[-21] - 1.0) * 100.0, 1) if len(closes) >= 21 and closes[-21] > 0 else None
            is_golden_zone = bool(
                dist_anchor is not None and 0.0 <= dist_anchor <= 25.0 and (ret_20d is None or ret_20d <= 25.0)
            )

            taiex_rows = db.get_market_index("TAIEX", limit=70, ascending=True)
            t_closes = [float(r["close"]) for r in taiex_rows if r.get("close")]
            taiex_ret60 = ((t_closes[-1] / t_closes[-61] - 1.0) * 100.0) if len(t_closes) >= 61 else 0.0
            rs60 = round(((closes[-1] / closes[-61] - 1.0) * 100.0) - taiex_ret60, 1) if len(closes) >= 61 else None

            vals = [float(p.get("turnover_twd") or 0.0) for p in valid]
            val5 = compute_sma(vals, 5) or 0.0
            val20 = compute_sma(vals, 20) or 0.0
            val60 = compute_sma(vals, 60) or 0.0
            vol_ratio = round(val5 / val60, 2) if val60 > 0 else None

            ft_20d = round(
                sum(float(r.get("foreign_net_shares") or 0) + float(r.get("trust_net_shares") or 0) for r in insts[-20:])
                / 1000.0,
                0,
            )
            margin_usage = round(float(margins[-1]["margin_usage_pct"]), 1) if (margins and margins[-1].get("margin_usage_pct") is not None) else None

            # 新聞與 PTT
            news_items = []
            try:
                rows_news = db.conn.execute(
                    """
                    SELECT source, published_at, title, url, raw_meta_json
                    FROM news_articles
                    WHERE tickers_json LIKE ? OR title LIKE ?
                    ORDER BY published_at DESC
                    LIMIT 12
                    """,
                    (f'%"{code}"%', f"%{info.get('name') or code}%"),
                ).fetchall()
                for nr in rows_news:
                    src_l = str(nr["source"] or "")
                    push_s = ""
                    if "ptt" in src_l.lower():
                        try:
                            meta = json.loads(nr["raw_meta_json"] or "{}")
                            push_s = format_ptt_push(meta.get("push_count"))
                        except Exception:
                            push_s = ""
                    news_items.append(
                        {
                            "source": "PTT" if "ptt" in src_l.lower() else ("MOPS" if "mops" in src_l.lower() else "新聞"),
                            "date": str(nr["published_at"] or "")[:10],
                            "title": str(nr["title"] or ""),
                            "url": str(nr["url"] or ""),
                            "push": push_s,
                        }
                    )
            except Exception:
                pass

            # 所屬題材
            stock_themes = [tname for tname, tks in themes.items() if code in tks]
            wl = WatchlistManager(resolve_path("watchlist.json"))
            in_watchlist = any(str(x.get("ticker")) == code for x in wl.load())
            in_portfolio = pm.get_position(code) is not None

            # 參考防呆價位
            chase_limit = round(latest_close * 1.04, 2) if latest_close else None
            stop_h = round(latest_close * 0.90, 2) if latest_close else None
            catastrophe_stop = round(latest_close * 0.87, 2) if latest_close else None

            return _ok(
                {
                    "ticker": code,
                    "name": info.get("name") or code,
                    "market": info.get("market") or "",
                    "industry": info.get("industry") or "未分類",
                    "themes": stock_themes,
                    "latest_date": latest_date,
                    "latest_close": latest_close,
                    "latest_change_pct": latest_chg,
                    "rs60_pct": rs60,
                    "vol_ratio_5_60": vol_ratio,
                    "avg_val20_yi": round(val20 / 1e8, 2) if val20 else None,
                    "dist_anchor_pct": dist_anchor,
                    "ret_20d_pct": ret_20d,
                    "is_golden_zone": is_golden_zone,
                    "chase_zone_label": "🎯 趨勢嗅探" if is_golden_zone else "⚠️ 乖離偏大",
                    "ft_20d_lots": ft_20d,
                    "margin_usage_pct": margin_usage,
                    "applied_corporate_actions": applied_ca,
                    "guard_prices": {
                        "chase_limit_4pct": chase_limit,
                        "stop_10pct": stop_h,
                        "catastrophe_13pct": catastrophe_stop,
                        "ma20": ma20[-1] if ma20 else None,
                        "ma60": ma60[-1] if ma60 else None,
                        "ma120": ma120[-1] if ma120 else None,
                        "ma240": ma240[-1] if ma240 else None,
                    },
                    "in_watchlist": in_watchlist,
                    "in_portfolio": in_portfolio,
                    "candles": candles,
                    "price_rev_series": price_rev_series,
                    "recent_revenues": revs[-12:][::-1],
                    "recent_inst": insts[-10:][::-1],
                    "recent_tdcc": tdcc[-6:][::-1],
                    "news": news_items,
                }
            )
        finally:
            db.close()
    except Exception as exc:
        return _err(f"查詢 {ticker} 詳情失敗", exc)





def search_stocks(query: str, limit: int = 25) -> str:
    """本地毫秒級股票代號／中文名稱搜尋。"""
    try:
        q = str(query or "").strip()
        if not q:
            return _ok([])
        _, db, _, _ = _open_ctx()
        try:
            rows = db.conn.execute(
                """
                SELECT s.ticker, s.name, s.market, s.industry,
                       (SELECT close FROM daily_prices d WHERE d.ticker = s.ticker ORDER BY trade_date DESC LIMIT 1) AS close,
                       (SELECT change_pct FROM daily_prices d WHERE d.ticker = s.ticker ORDER BY trade_date DESC LIMIT 1) AS chg
                FROM stocks s
                WHERE s.ticker LIKE ? OR s.name LIKE ?
                ORDER BY CASE WHEN s.ticker = ? THEN 0 WHEN s.ticker LIKE ? THEN 1 ELSE 2 END, s.ticker ASC
                LIMIT ?
                """,
                (f"%{q}%", f"%{q}%", q, f"{q}%", int(limit)),
            ).fetchall()
            return _ok([dict(r) for r in rows])
        finally:
            db.close()
    except Exception as exc:
        return _err("搜尋股票失敗", exc)


def quick_refresh_live_quotes() -> str:
    """手機外出時透過免費 Yahoo Chart API 快速更新大盤、持股、自選與熱門領頭羊收盤價。"""
    try:
        cfg, db, pm, themes = _open_ctx()
        try:
            updated = 0

            # 1. 更新 TAIEX
            try:
                url = "https://query1.finance.yahoo.com/v8/finance/chart/%5ETWII"
                r = requests.get(
                    url,
                    params={"range": "1mo", "interval": "1d"},
                    headers={"User-Agent": "Mozilla/5.0"},
                    timeout=12,
                )
                if r.status_code == 200:
                    res = ((r.json().get("chart") or {}).get("result") or [None])[0]
                    if res:
                        ts = res.get("timestamp") or []
                        q = ((res.get("indicators") or {}).get("quote") or [{}])[0]
                        t_rows = []
                        prev_c = None
                        for i, t in enumerate(ts):
                            c = (q.get("close") or [None])[i]
                            if c is None or float(c) <= 0:
                                continue
                            d_str = datetime.datetime.fromtimestamp(int(t), tz=datetime.timezone(datetime.timedelta(hours=8))).strftime("%Y-%m-%d")
                            c_f = round(float(c), 2)
                            chg_p = round((c_f / prev_c - 1.0) * 100.0, 2) if prev_c else 0.0
                            prev_c = c_f
                            t_rows.append(
                                {
                                    "index_id": "TAIEX",
                                    "trade_date": d_str,
                                    "open": round(float((q.get("open") or [c_f])[i] or c_f), 2),
                                    "high": round(float((q.get("high") or [c_f])[i] or c_f), 2),
                                    "low": round(float((q.get("low") or [c_f])[i] or c_f), 2),
                                    "close": c_f,
                                    "change_pct": chg_p,
                                }
                            )
                        if t_rows:
                            db.upsert_market_index(t_rows)
                            updated += 1
            except Exception:
                pass

            # 2. 更新持股 ＋ 自選 ＋ 紅燈前 8 檔
            target_codes: List[str] = []
            for p in pm.load_positions():
                target_codes.append(str(p.get("ticker") or ""))
            wl = WatchlistManager(resolve_path("watchlist.json"))
            for w in wl.load():
                target_codes.append(str(w.get("ticker") or ""))
            saved = load_hunter_snapshot() or {}
            for rl in (saved.get("red_light_leaders") or [])[:8]:
                target_codes.append(str(rl.get("ticker") or ""))

            seen = set()
            for code in target_codes:
                code = normalize_ticker(code)
                if not code or code in seen:
                    continue
                seen.add(code)
                info = db.get_stock_info(code) or {}
                mkt = str(info.get("market") or "TWSE").upper()
                rows, ca_rows = fetch_yf_daily(code, mkt, range_str="1mo")
                if rows:
                    db.upsert_daily_prices(rows)
                    updated += 1
                if ca_rows:
                    db.upsert_corporate_actions(ca_rows)

            # 3. 更新 Fed 升息監控
            try:
                FedRateClient().get_fed_rate_monitor(force_refresh=True)
            except Exception:
                pass

            return _ok(
                {
                    "updated_targets": updated,
                    "latest_price_date": db.get_latest_date("daily_prices", "trade_date") or "N/A",
                }
            )
        finally:
            db.close()
    except Exception as exc:
        return _err("快速更新報價失敗", exc)


def test_gemini_connection(adc_json: str = "", model: str = "gemini-4-neon") -> str:
    """從設定頁直接測試手機端 ADC 憑證呼叫 Gemini 4 連線是否正常。"""
    try:
        if adc_json.strip():
            os.environ["TW4D_ADC_JSON"] = adc_json.strip()
            try:
                ad = json.loads(adc_json)
                qp = str(ad.get("quota_project_id") or "").strip()
                if qp:
                    os.environ["GOOGLE_CLOUD_PROJECT"] = qp
            except Exception:
                pass

        cfg = load_config("config.yaml")
        cfg.setdefault("ai", {})["provider"] = "gemini"
        cfg["ai"].setdefault("gemini", {})["auth_mode"] = "adc"
        cfg["ai"]["gemini"]["model"] = str(model or "gemini-4-neon").strip()

        client = AIClient(cfg)
        ok, msg = client.health_check()
        return _ok({"connected": ok, "message": msg, "model": client.model})
    except Exception as exc:
        return _err("測試 Gemini 連線失敗", exc)
