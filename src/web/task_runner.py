"""Web UI 背景任務執行器：非同步跑 sync / hunter / monitor / news 並收集即時日誌。"""

from __future__ import annotations

import datetime
import logging
import threading
import time
import uuid
from typing import Any, Dict, List, Optional

from src.ai.ai_client import AIClient
from src.data_sources.sync_manager import SyncManager
from src.notifications.line_notifier import LineNotifier
from src.portfolio.manager import PortfolioManager
from src.reporting.monitor_report import write_monitor_report
from src.sentiment.news_fetcher import SentimentFetcher
from src.storage.db import CacheDB
from src.strategy.market_regime import evaluate_market_regime
from src.strategy.position_monitor import monitor_portfolio
from src.strategy.trend_hunter import run_ai_deep_research
from src.utils.config_loader import load_config, load_themes, resolve_path


class _TaskLogHandler(logging.Handler):
    """將任務期間的 log 寫入記憶體清單供前端即時輪詢顯示。

    注意：不可命名為 self.lock，否則會覆蓋 logging.Handler 內建鎖造成自我死鎖。
    """

    def __init__(self, logs_list: List[str], task_lock: threading.RLock) -> None:
        super().__init__(level=logging.INFO)
        self._logs_list = logs_list
        self._task_lock = task_lock
        self.setFormatter(logging.Formatter("%(asctime)s [%(levelname)s] %(message)s", "%H:%M:%S"))

    def emit(self, record: logging.LogRecord) -> None:
        try:
            msg = self.format(record)
            with self._task_lock:
                self._logs_list.append(msg)
                if len(self._logs_list) > 300:
                    del self._logs_list[:50]
        except Exception:
            pass


class TaskRunner:
    """管理單一執行緒佇列的背景資料同步與報告產出任務。"""

    def __init__(self, config_path: str = "config.yaml") -> None:
        self.config_path = config_path
        self._lock = threading.RLock()
        self._tasks: Dict[str, Dict[str, Any]] = {}
        self._active_task_id: Optional[str] = None

    @staticmethod
    def _calc_elapsed_sec(t: Dict[str, Any]) -> int:
        start_m = t.get("_started_monotonic")
        if start_m is None:
            return 0
        end_m = t.get("_finished_monotonic")
        ref = end_m if end_m is not None else time.monotonic()
        return max(0, int(round(ref - start_m)))

    def list_tasks(self, limit: int = 10) -> List[Dict[str, Any]]:
        with self._lock:
            items = list(self._tasks.values())
            result = []
            for t in items:
                result.append(
                    {
                        "task_id": t["task_id"],
                        "mode": t["mode"],
                        "status": t["status"],
                        "started_at": t["started_at"],
                        "finished_at": t["finished_at"],
                        "elapsed_sec": self._calc_elapsed_sec(t),
                        "report_file": t["report_file"],
                        "summary": t["summary"],
                        "error": t["error"],
                        "log_count": len(t["logs"]),
                    }
                )
        result.sort(key=lambda x: x["started_at"], reverse=True)
        return result[:limit]

    def get_task(self, task_id: str) -> Optional[Dict[str, Any]]:
        with self._lock:
            t = self._tasks.get(task_id)
            if not t:
                return None
            return {
                "task_id": t["task_id"],
                "mode": t["mode"],
                "status": t["status"],
                "started_at": t["started_at"],
                "finished_at": t["finished_at"],
                "elapsed_sec": self._calc_elapsed_sec(t),
                "report_file": t["report_file"],
                "summary": t["summary"],
                "error": t["error"],
                "logs": list(t["logs"]),
            }

    def start_task(
        self,
        mode: str,
        ai_provider: Optional[str] = None,
        ai_model: Optional[str] = None,
        no_sync: bool = False,
        skip_news: bool = False,
        pool_size: int = 30,
        export_prompt: bool = False,
        force_refresh: bool = False,
    ) -> Dict[str, Any]:
        with self._lock:
            if self._active_task_id:
                cur = self._tasks.get(self._active_task_id)
                if cur and cur["status"] == "running":
                    raise RuntimeError(f"目前已有任務執行中（{cur['mode']}），請稍候完成後再啟動新任務。")

            task_id = uuid.uuid4().hex[:10]
            cache_mode_txt = "強制重抓" if force_refresh else "智慧快取"
            task: Dict[str, Any] = {
                "task_id": task_id,
                "mode": mode,
                "status": "running",
                "started_at": datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
                "finished_at": "",
                "_started_monotonic": time.monotonic(),
                "_finished_monotonic": None,
                "report_file": "",
                "summary": "",
                "error": "",
                "logs": [
                    f"啟動任務：{mode}（模式: {cache_mode_txt}｜AI: {ai_provider or '設定檔預設'} / {ai_model or '預設模型'}）"
                ],
            }
            self._tasks[task_id] = task
            self._active_task_id = task_id

        thread = threading.Thread(
            target=self._execute,
            args=(task_id, mode, ai_provider, ai_model, no_sync, skip_news, pool_size, export_prompt, force_refresh),
            daemon=True,
        )
        thread.start()
        return self.get_task(task_id) or task

    @staticmethod
    def _is_daily_market_fresh(db: CacheDB) -> Optional[str]:
        """判斷本地每日全市場行情是否為最新（依台股 15:00 收盤與週末休市規則）。"""
        last = db.get_last_ok_sync("daily_quotes", "twse")
        if not last:
            return None
        now = datetime.datetime.now()
        # 同日判斷：若今天週末、或現在尚未 15:00（盤後未更新）、或上次已在 15:30 盤後抓完 -> 最新
        if last.date() == now.date():
            if now.weekday() >= 5:
                return last.strftime("%m/%d %H:%M")
            if last.hour > 15 or (last.hour == 15 and last.minute >= 30):
                return last.strftime("%m/%d %H:%M")
            if now.hour < 15:
                return last.strftime("%m/%d %H:%M")
        # 週末若週五 15:30 後已抓完也算最新
        if now.weekday() >= 5 and (now - last).total_seconds() < 60 * 3600:
            if last.weekday() == 4 and (last.hour > 15 or (last.hour == 15 and last.minute >= 30)):
                return last.strftime("%m/%d %H:%M")
        return None

    @staticmethod
    def _is_within_hours(db: CacheDB, task_name: str, hours: float, source: Optional[str] = None) -> Optional[str]:
        last = db.get_last_ok_sync(task_name, source)
        if not last:
            return None
        age_hours = (datetime.datetime.now() - last).total_seconds() / 3600.0
        if age_hours <= hours:
            return last.strftime("%m/%d %H:%M")
        return None

    def _append_log(self, task_id: str, msg: str) -> None:
        now = datetime.datetime.now().strftime("%H:%M:%S")
        with self._lock:
            t = self._tasks.get(task_id)
            if t:
                t["logs"].append(f"{now} [INFO] {msg}")

    def _execute(
        self,
        task_id: str,
        mode: str,
        ai_provider: Optional[str],
        ai_model: Optional[str],
        no_sync: bool,
        skip_news: bool,
        pool_size: int,
        export_prompt: bool,
        force_refresh: bool,
    ) -> None:
        task_logger = logging.getLogger(f"tw4d.task.{task_id}")
        task_logger.setLevel(logging.INFO)
        task_logger.propagate = False
        handler = _TaskLogHandler(self._tasks[task_id]["logs"], self._lock)
        task_logger.addHandler(handler)

        try:
            cfg = load_config(self.config_path)
            files_cfg = cfg.get("files") or {}
            themes = load_themes(files_cfg.get("themes_path", "themes.yaml"))
            db_path = (cfg.get("database") or {}).get("path", "data/tw4d_cache.db")
            reports_dir = files_cfg.get("reports_dir", "reports")

            ai_client = AIClient(
                cfg,
                provider_override=ai_provider,
                model_override=ai_model,
                logger=task_logger,
            )
            if export_prompt:
                ai_client.export_prompt_file = True

            with CacheDB(db_path) as db:
                pm = PortfolioManager(
                    portfolio_path=files_cfg.get("portfolio_path", "portfolio.json"),
                    journal_path=files_cfg.get("trade_journal_path", "trade_journal.csv"),
                    db=db,
                )
                mgr = SyncManager(cfg, db, logger=task_logger)
                positions = pm.load_positions()

                report_file = ""
                summary = ""

                if mode == "sync":
                    self._append_log(task_id, "[1/5] 同步全體上市櫃 MOPS 月營收彙總...")
                    mgr.sync_monthly_revenue_all()
                    self._append_log(task_id, "[2/5] 同步每日全市場收盤、法人、融資、類股與重訊...")
                    mgr.sync_daily_market(include_mops_news=True)
                    self._append_log(task_id, "[3/5] 確認加權指數 TAIEX 歷史日 K...")
                    mgr.ensure_taiex_history()
                    self._append_log(task_id, "[4/5] 正在下載 TDCC 全市場集保 CSV（約 30–45 秒，請稍候）...")
                    mgr.sync_weekly_tdcc_all()
                    if not skip_news:
                        self._append_log(task_id, "[5/5] 同步鉅亨網新聞與 PTT 股板輿情...")
                        SentimentFetcher(cfg, db, mgr.http, logger=task_logger).sync_all()
                    if positions:
                        self._append_log(task_id, f"增量補齊 {len(positions)} 檔持股歷史快取...")
                        mgr.ensure_ticker_history([p["ticker"] for p in positions])
                    summary = "全市場價量、法人、融資、集保、月營收與輿情同步完成"

                elif mode == "news":
                    self._append_log(task_id, "[1/1] 同步鉅亨網新聞、PTT 股板（與選配巴哈串）...")
                    res = SentimentFetcher(cfg, db, mgr.http, logger=task_logger).sync_all()
                    summary = f"輿情更新完成（鉅亨 {res.get('cnyes', 0)}、PTT {res.get('ptt_stock', 0)}、巴哈 {res.get('bahamut', 0)}）"

                elif mode == "monitor":
                    if not no_sync:
                        fresh = None if force_refresh else self._is_daily_market_fresh(db)
                        if fresh:
                            self._append_log(task_id, f"[1/2] ⚡ 智慧快取命中（行情於 {fresh} 已同步），直接讀本地快取")
                        else:
                            self._append_log(task_id, "[1/2] 同步大盤與持股最新行情...")
                            mgr.ensure_taiex_history()
                            if positions:
                                mgr.sync_daily_market(include_mops_news=False)
                                mgr.ensure_ticker_history([p["ticker"] for p in positions])
                    self._append_log(task_id, "[2/2] 計算大盤燈號與持股三層出場監控...")
                    regime = evaluate_market_regime(db, cfg)
                    mon = monitor_portfolio(db, cfg, pm, regime, update_highest=True)
                    p = write_monitor_report(regime, mon, reports_dir=reports_dir)
                    report_file = p.name
                    summary = f"大盤 {regime.light_label}｜監控 {len(mon)} 檔持股"

                elif mode in ("hunter", "daily"):
                    self._append_log(task_id, "[1/4] 檢查本地行情與題材成分股歷史快取...")
                    if not no_sync:
                        mkt_fresh = None if force_refresh else self._is_daily_market_fresh(db)
                        if not mkt_fresh:
                            mgr.sync_daily_market(include_mops_news=True)
                            mgr.ensure_taiex_history()
                        # 優先補齊題材表成分股中尚未有日K的標的（限批 25 檔保護額度）
                        theme_tks = sorted({t for arr in themes.values() for t in arr})
                        need_hist = []
                        for tk in theme_tks:
                            if len(db.get_daily_prices(tk, limit=65)) < 60:
                                need_hist.append(tk)
                        if need_hist:
                            batch = need_hist[:25]
                            self._append_log(task_id, f"增量補齊 {len(batch)} 檔題材主線個股歷史日 K...")
                            mgr.ensure_ticker_history(batch)
                    if not skip_news:
                        news_fresh = None if force_refresh else self._is_within_hours(db, "news_cnyes", 1.0)
                        if not news_fresh:
                            self._append_log(task_id, "[2/4] 同步鉅亨網新聞與 PTT 股板以更新生命週期溫度計...")
                            SentimentFetcher(cfg, db, mgr.http, logger=task_logger).sync_all()
                        else:
                            self._append_log(task_id, f"[2/4] ⚡ 新聞與 PTT 快取命中（{news_fresh}），略過重抓")
                    self._append_log(task_id, f"[3/4] 抓取美股領先對標池並啟動 AI 聯網深度查證（{ai_client.describe()}）...")
                    snap = run_ai_deep_research(
                        cfg=cfg,
                        db=db,
                        themes=themes,
                        ai_client=ai_client,
                        force_us_refresh=force_refresh,
                    )
                    self._append_log(task_id, "[4/4] 產出《超級趨勢股獵人》Markdown 週報...")
                    rep_dir = resolve_path(reports_dir)
                    rep_dir.mkdir(parents=True, exist_ok=True)
                    rep_path = rep_dir / f"{datetime.date.today().isoformat()}_hunter.md"
                    ai_r = snap.get("ai_research") or {}
                    md_lines = [
                        f"# 超級趨勢股獵人週報（{snap.get('trade_date')}）",
                        "",
                        f"- 產出時間：`{snap.get('updated_at')}`",
                        f"- 大盤位階：`{(snap.get('market_regime') or {}).get('light_label')}`",
                        f"- AI 查證狀態：`{ai_r.get('status') or 'N/A'}`",
                        "",
                        "## 一、五關真偽檢定主線排行（滿分 100，≥ 75 分晉升核心主線）",
                        "",
                        "| 排名 | 主線題材 | 總分 | 等級 | 美股對標 | PTT 溫度 | 甦醒檔數 | 領頭羊 |",
                        "| ---: | :--- | ---: | :--- | :--- | :--- | ---: | :--- |",
                    ]
                    for idx_c, card in enumerate(snap.get("theme_cards") or [], start=1):
                        ldrs = "、".join(f"{l['ticker']}{l['name']}" for l in (card.get("leaders") or [])[:3]) or "-"
                        md_lines.append(
                            f"| {idx_c} | {card['theme_name']} | **{card['total_score']}** | {card['tier_label']} | "
                            f"{(card.get('us_peers') or {}).get('status') or 'N/A'} | {(card.get('forum_temp') or {}).get('stage_label') or 'N/A'} | "
                            f"{card['awake_count']} | {ldrs} |"
                        )
                    if ai_r.get("markdown"):
                        md_lines.extend(["", "## 二、AI 聯網深度研究備忘錄", "", ai_r["markdown"]])
                    if ai_r.get("sources"):
                        md_lines.extend(["", "## 三、聯網查證來源清單（Google Search Grounding）", ""])
                        for src in ai_r["sources"][:15]:
                            md_lines.append(f"- [{src['title']}]({src['uri']})")
                    rep_path.write_text("\n".join(md_lines) + "\n", encoding="utf-8")
                    report_file = rep_path.name
                    core_cnt = sum(1 for c in (snap.get("theme_cards") or []) if c["tier_code"] == "CORE")
                    summary = f"趨勢獵人完成：核心主線 {core_cnt} 個｜冷門甦醒 {snap.get('awakening_total', 0)} 檔"

                else:
                    raise ValueError(f"不支援的任務模式：{mode}")

            self._append_log(task_id, f"✅ 任務完成：{summary}")
            with self._lock:
                self._tasks[task_id]["status"] = "done"
                self._tasks[task_id]["finished_at"] = datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")
                self._tasks[task_id]["_finished_monotonic"] = time.monotonic()
                self._tasks[task_id]["report_file"] = report_file
                self._tasks[task_id]["summary"] = summary
        except Exception as exc:
            self._append_log(task_id, f"❌ 任務失敗：{exc}")
            with self._lock:
                self._tasks[task_id]["status"] = "error"
                self._tasks[task_id]["finished_at"] = datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")
                self._tasks[task_id]["_finished_monotonic"] = time.monotonic()
                self._tasks[task_id]["error"] = str(exc)
        finally:
            task_logger.removeHandler(handler)
            with self._lock:
                if self._active_task_id == task_id:
                    self._active_task_id = None
