"""類股成交比重與題材共振輔助查詢（供大盤趨勢頁與趨勢獵人使用）。"""

from __future__ import annotations

from typing import Any, Dict, List

from src.storage.db import CacheDB
from src.strategy.position_monitor import _is_electronics_sector, _is_pc_sector

TWSE_COMPOSITE_SECTORS = {
    "電子類指數",
    "電子工業類指數",
    "不含金融保險類指數",
    "未含金融電子類指數",
}


def _norm_sector_name(name: str) -> str:
    return (name or "").replace("類指數", "").replace("工業", "").replace("業", "").strip()


def get_top_sectors(db: CacheDB, cfg: Dict[str, Any]) -> Dict[str, List[Dict[str, Any]]]:
    """取得上市（TWSE）與上櫃（TPEX）最新交易日成交比重前 N 名類股與過熱警戒。"""
    st_cfg = cfg.get("strategy") or {}
    top_n = int(st_cfg.get("top_sector_rank", 5))
    overheat_non_elec = float(st_cfg.get("sector_overheat_non_elec_pct", 35.0))
    overheat_pc = float(st_cfg.get("sector_overheat_pc_pct", 40.0))

    result: Dict[str, List[Dict[str, Any]]] = {"TWSE": [], "TPEX": []}
    for market in ("TWSE", "TPEX"):
        dates = [
            r["trade_date"]
            for r in db.conn.execute(
                """
                SELECT DISTINCT trade_date FROM sector_flows
                WHERE market = ?
                ORDER BY trade_date DESC
                LIMIT 5
                """,
                (market,),
            ).fetchall()
        ]
        if not dates:
            continue
        latest_date = dates[0]
        oldest_date = dates[-1] if len(dates) >= 2 else None

        cur = db.conn.execute(
            """
            SELECT sector_name, turnover_twd, turnover_ratio_pct, change_pct
            FROM sector_flows
            WHERE market = ? AND trade_date = ?
            ORDER BY turnover_ratio_pct DESC
            """,
            (market, latest_date),
        )
        rows = [dict(r) for r in cur.fetchall()]

        old_map: Dict[str, float] = {}
        if oldest_date:
            for r in db.conn.execute(
                "SELECT sector_name, turnover_ratio_pct FROM sector_flows WHERE market = ? AND trade_date = ?",
                (market, oldest_date),
            ).fetchall():
                if r["turnover_ratio_pct"] is not None:
                    old_map[str(r["sector_name"])] = float(r["turnover_ratio_pct"])

        ranked: List[Dict[str, Any]] = []
        for r in rows:
            sec = str(r["sector_name"])
            if market == "TWSE" and sec in TWSE_COMPOSITE_SECTORS:
                continue
            ratio = float(r["turnover_ratio_pct"]) if r["turnover_ratio_pct"] is not None else 0.0
            old_ratio = old_map.get(sec)
            delta = round(ratio - old_ratio, 2) if old_ratio is not None else None
            rising = (delta > 0) if delta is not None else None

            overheat = False
            overheat_reason = ""
            if _is_pc_sector(sec) and ratio > overheat_pc:
                overheat = True
                overheat_reason = f"電腦週邊比重 > {overheat_pc:g}%"
            elif not _is_electronics_sector(sec) and ratio > overheat_non_elec:
                overheat = True
                overheat_reason = f"非電單族群比重 > {overheat_non_elec:g}%"

            ranked.append(
                {
                    "rank": len(ranked) + 1,
                    "market": market,
                    "trade_date": latest_date,
                    "sector_name": sec,
                    "norm_name": _norm_sector_name(sec),
                    "turnover_twd": r["turnover_twd"],
                    "turnover_ratio_pct": ratio,
                    "trend_delta_pct": delta,
                    "is_rising": rising,
                    "overheat": overheat,
                    "overheat_reason": overheat_reason,
                }
            )
            if len(ranked) >= top_n:
                break
        result[market] = ranked
    return result


def detect_resonant_themes(
    db: CacheDB,
    themes: Dict[str, List[str]],
    cfg: Dict[str, Any],
) -> List[Dict[str, Any]]:
    """偵測當日同題材族群同步轉強（漲幅 >= 5% 家數 >= 3 且佔比 >= 15%）。"""
    latest_date = db.get_latest_date("daily_prices", "trade_date")
    if not latest_date:
        return []

    price_map: Dict[str, Dict[str, Any]] = {}
    for r in db.conn.execute(
        """
        SELECT p.ticker, s.name, p.close, p.change_pct, p.turnover_twd
        FROM daily_prices p
        LEFT JOIN stocks s ON p.ticker = s.ticker
        WHERE p.trade_date = ?
        """,
        (latest_date,),
    ).fetchall():
        price_map[str(r["ticker"])] = dict(r)

    resonant: List[Dict[str, Any]] = []
    for theme_name, tickers in themes.items():
        active = [price_map[t] for t in tickers if t in price_map and price_map[t].get("change_pct") is not None]
        if not active:
            continue
        surged = [x for x in active if float(x["change_pct"]) >= 5.0]
        ratio = len(surged) / len(active)
        if len(surged) >= 3 and ratio >= 0.15:
            surged.sort(key=lambda x: float(x["change_pct"]), reverse=True)
            resonant.append(
                {
                    "theme_name": theme_name,
                    "trade_date": latest_date,
                    "total_members": len(active),
                    "surged_count": len(surged),
                    "surged_ratio_pct": round(ratio * 100.0, 1),
                    "surged_tickers": [x["ticker"] for x in surged],
                    "all_tickers": list(tickers),
                    "leaders": [
                        f"{x['ticker']}{x.get('name') or ''}({float(x['change_pct']):+.1f}%)"
                        for x in surged[:5]
                    ],
                }
            )

    resonant.sort(key=lambda x: (x["surged_count"], x["surged_ratio_pct"]), reverse=True)
    return resonant
