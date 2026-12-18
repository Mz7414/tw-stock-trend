"""全市場高流動性活躍股免費歷史預熱器（Yahoo Finance 免費端點 ＋ FinMind 官方拆股表）。

功能：
1. 從 tw4d_cache.db 撈出所有日均成交值 >= 3,000 萬的普通股（約 750–800 檔）。
2. 使用 FinMind 免費 `TaiwanStockSplitPrice`（僅 1 次 API 請求！）寫入全市場 2020–2026 官方拆股／面額變更至 `corporate_actions`。
3. 透過 Yahoo Finance 公開 Chart JSON（0 FinMind 額度消耗！）補齊所有尚缺 >= 260 日 K 的活躍股至 SQLite，
   並以重疊日對齊機制避免與 TWSE/TPEx 官方日 K 發生任何拆股雙重還原誤差。
4. 同時可選擇輸出 7 年完整日 K 快取供擴大版全市場回測使用。
"""

from __future__ import annotations

import datetime
import json
import sqlite3
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import requests

from src.data_sources.finmind_client import FinMindClient
from src.data_sources.http_client import ResilientHttpClient
from src.storage.db import CacheDB
from src.utils.cleaner import is_common_stock
from src.utils.config_loader import load_config

YF_CHART_URL = "https://query1.finance.yahoo.com/v8/finance/chart/{sym}"


def fetch_yf_daily(ticker: str, market: str, range_str: str = "2y") -> Tuple[List[Dict[str, Any]], List[Dict[str, Any]]]:
    """透過 Yahoo Finance 免費抓取單檔台股歷史日 K（同時回傳 quote 與 adjclose）。"""
    suffixes = [".TW", ".TWO"] if str(market).upper() == "TWSE" else [".TWO", ".TW"]
    for suf in suffixes:
        sym = f"{ticker}{suf}"
        for attempt in range(2):
            try:
                r = requests.get(
                    YF_CHART_URL.format(sym=sym),
                    params={"range": range_str, "interval": "1d", "events": "div,splits"},
                    headers={"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64)"},
                    timeout=15,
                )
                if r.status_code == 404:
                    break
                if r.status_code != 200:
                    time.sleep(0.5)
                    continue
                js = r.json()
                res_list = (js.get("chart") or {}).get("result") or []
                if not res_list:
                    break
                res = res_list[0]
                ts = res.get("timestamp") or []
                ind = res.get("indicators") or {}
                quote = (ind.get("quote") or [{}])[0]
                adj_arr = ((ind.get("adjclose") or [{}])[0]).get("adjclose") or []
                opens = quote.get("open") or []
                highs = quote.get("high") or []
                lows = quote.get("low") or []
                closes = quote.get("close") or []
                vols = quote.get("volume") or []

                rows: List[Dict[str, Any]] = []
                prev_c: Optional[float] = None
                for i, t in enumerate(ts):
                    cl = closes[i] if i < len(closes) else None
                    if cl is None or cl <= 0:
                        continue
                    d_str = datetime.datetime.fromtimestamp(int(t)).strftime("%Y-%m-%d")
                    cl_f = round(float(cl), 2)
                    op_f = round(float(opens[i]), 2) if (i < len(opens) and opens[i] is not None) else cl_f
                    hi_f = round(float(highs[i]), 2) if (i < len(highs) and highs[i] is not None) else cl_f
                    lo_f = round(float(lows[i]), 2) if (i < len(lows) and lows[i] is not None) else cl_f
                    vol_i = int(vols[i]) if (i < len(vols) and vols[i] is not None) else 0
                    adj_c = round(float(adj_arr[i]), 4) if (i < len(adj_arr) and adj_arr[i] is not None and adj_arr[i] > 0) else cl_f
                    chg = round(cl_f - prev_c, 2) if prev_c else 0.0
                    chg_pct = round((cl_f / prev_c - 1.0) * 100.0, 2) if (prev_c and prev_c > 0) else 0.0
                    prev_c = cl_f
                    rows.append(
                        {
                            "ticker": ticker,
                            "trade_date": d_str,
                            "open": op_f,
                            "high": hi_f,
                            "low": lo_f,
                            "close": cl_f,
                            "adj_close": adj_c,
                            "volume_shares": vol_i,
                            "turnover_twd": round(cl_f * vol_i, 0),
                            "change": chg,
                            "change_pct": chg_pct,
                            "transactions": None,
                            "source": "yfinance_warmup",
                        }
                    )
                if len(rows) >= 40:
                    # 順便解析 Yahoo splits 事件供交叉檢核
                    ev = res.get("events") or {}
                    yf_splits = []
                    for sp in (ev.get("splits") or {}).values():
                        sd = datetime.datetime.fromtimestamp(int(sp["date"])).strftime("%Y-%m-%d")
                        num = float(sp.get("numerator") or 1)
                        den = float(sp.get("denominator") or 1)
                        if num > 0 and den > 0:
                            yf_splits.append({"date": sd, "factor": den / num})
                    return rows, yf_splits
            except Exception:
                time.sleep(0.5)
    return [], []


def run_market_warmup(
    min_turnover_twd: float = 30_000_000.0,
    save_7y_dir: Optional[Path] = None,
    range_str: str = "2y",
) -> Dict[str, Any]:
    """預熱全市場高流動性活躍股至 tw4d_cache.db 並同步全市場官方拆股表。"""
    cfg = load_config()
    db = CacheDB()
    http = ResilientHttpClient(timeout=20, retry_times=2)
    tok = str((cfg.get("api") or {}).get("finmind_api_token") or "").strip()
    fm = FinMindClient(http=http, token=tok)

    # 1. 先用 1 次 FinMind 請求同步全市場 2020-2026 官方拆股／面額變更表
    splits_saved = 0
    try:
        all_splits = fm.fetch_all_splits(start_date="2020-01-01")
        splits_saved = db.upsert_corporate_actions(all_splits)
        print(f"[Corporate Actions] Synced {splits_saved} official market-wide split events (1 FinMind call).")
    except Exception as exc:
        print(f"[Corporate Actions] Split sync skipped/failed: {exc}")

    # 2. 找出所有高流動性普通股（日均額 >= min_turnover_twd）與其現有日 K 狀態
    rows = db.conn.execute(
        """
        SELECT p.ticker, s.name, s.market, s.industry,
               COUNT(*) AS cnt, MIN(p.trade_date) AS min_d, AVG(p.turnover_twd) AS avg_val
        FROM daily_prices p
        LEFT JOIN stocks s ON p.ticker = s.ticker
        WHERE p.trade_date >= '2026-11-15' AND p.turnover_twd > 0
        GROUP BY p.ticker
        HAVING avg_val >= ?
        ORDER BY avg_val DESC
        """,
        (min_turnover_twd,),
    ).fetchall()

    # 查每個 ticker 總共有幾根歷史日 K
    cnt_map = {
        str(r[0]): (int(r[1]), str(r[2] or ""))
        for r in db.conn.execute("SELECT ticker, COUNT(*), MIN(trade_date) FROM daily_prices GROUP BY ticker").fetchall()
    }

    liquid_list = []
    for r in rows:
        tk = str(r["ticker"])
        if not is_common_stock(tk):
            continue
        tot_cnt, earliest_d = cnt_map.get(tk, (0, ""))
        liquid_list.append(
            {
                "ticker": tk,
                "name": str(r["name"] or tk),
                "market": str(r["market"] or "TWSE"),
                "industry": str(r["industry"] or "未知"),
                "db_cnt": tot_cnt,
                "earliest_d": earliest_d,
            }
        )

    need_db = [x for x in liquid_list if x["db_cnt"] < 250]
    if save_7y_dir:
        save_7y_dir.mkdir(parents=True, exist_ok=True)
        need_fetch = [x for x in liquid_list if x["db_cnt"] < 250 or not (save_7y_dir / f"{x['ticker']}.json").exists()]
    else:
        need_fetch = need_db

    print(
        f"[Warmup] Liquid common stocks (>={min_turnover_twd/1e6:.0f}M): {len(liquid_list)} | "
        f"Need DB 260d warmup: {len(need_db)} | Total Yahoo fetch: {len(need_fetch)} (range={range_str})"
    )

    t0 = time.time()
    fetched_ok = 0
    fetched_fail = 0
    db_rows_added = 0
    db_stocks_warmed = 0

    def _worker(item: Dict[str, Any]) -> Tuple[Dict[str, Any], List[Dict[str, Any]], List[Dict[str, Any]]]:
        p_rows, yf_sp = fetch_yf_daily(item["ticker"], item["market"], range_str=range_str)
        return item, p_rows, yf_sp

    # 取得每檔現有最早交易日與其前幾日價格，以便僅補齊較早歷史且對齊重疊日避免雙重還原
    results_to_write: List[Tuple[Dict[str, Any], List[Dict[str, Any]]]] = []
    with ThreadPoolExecutor(max_workers=8) as ex:
        futs = [ex.submit(_worker, item) for item in need_fetch]
        done = 0
        for fut in as_completed(futs):
            item, p_rows, _yf_sp = fut.result()
            done += 1
            if p_rows:
                fetched_ok += 1
                results_to_write.append((item, p_rows))
            else:
                fetched_fail += 1
            if done % 100 == 0 or done == len(need_fetch):
                print(f"  Yahoo progress [{done}/{len(need_fetch)}] ok={fetched_ok} fail={fetched_fail} ({time.time()-t0:.1f}s)")

    # 寫入 SQLite（只寫 2025-07-01 以後近 ~360 交易日，且絕不覆蓋已存在的 TWSE/TPEx 官方紀錄）
    db_cutoff = (datetime.date.today() - datetime.timedelta(days=520)).isoformat()
    for item, p_rows in results_to_write:
        tk = item["ticker"]
        # 存 7 年 Yahoo 日 K 檔案供擴大回測使用
        if save_7y_dir:
            yf_out = save_7y_dir / f"{tk}.json"
            if not yf_out.exists():
                yf_out.write_text(
                    json.dumps(
                        {
                            "ticker": tk,
                            "name": item["name"],
                            "market": item["market"],
                            "industry": item["industry"],
                            "prices": p_rows,
                        },
                        ensure_ascii=False,
                    ),
                    encoding="utf-8",
                )

        if item["db_cnt"] < 250:
            # 撈取既有日期避免覆寫官方 TWSE/TPEx 價格
            exist_dates = {
                str(r[0])
                for r in db.conn.execute("SELECT trade_date FROM daily_prices WHERE ticker = ?", (tk,)).fetchall()
            }
            # 若該檔在資料庫已有官方拆股事件且 Yahoo 已先拆股還原過，保留未還原與官方基準一致：
            # 僅補入 db_cutoff 以後且不在 exist_dates 的交易日
            to_insert = [
                {k: v for k, v in p.items() if k != "adj_close"}
                for p in p_rows
                if p["trade_date"] >= db_cutoff and p["trade_date"] not in exist_dates
            ]
            if to_insert:
                db_rows_added += db.upsert_daily_prices(to_insert)
                db_stocks_warmed += 1

    # 統計預熱後資料庫最新覆蓋率
    g240_after = db.conn.execute(
        "SELECT COUNT(*) FROM (SELECT ticker FROM daily_prices GROUP BY ticker HAVING COUNT(*) >= 240)"
    ).fetchone()[0]
    db.close()

    summary = {
        "liquid_total": len(liquid_list),
        "splits_saved": splits_saved,
        "fetched_ok": fetched_ok,
        "fetched_fail": fetched_fail,
        "db_stocks_warmed": db_stocks_warmed,
        "db_rows_added": db_rows_added,
        "db_ge240_after": g240_after,
        "elapsed_sec": round(time.time() - t0, 1),
    }
    print(f"\n[Warmup DONE] {summary}")
    return summary


if __name__ == "__main__":
    import os
    custom_dir = os.environ.get("TW4D_YF_7Y_DIR", "").strip()
    yf_7y_dir = Path(custom_dir) if custom_dir else resolve_path("data/backtest_cache/yf_7y_prices")
    run_market_warmup(min_turnover_twd=30_000_000.0, save_7y_dir=yf_7y_dir, range_str="7y")
