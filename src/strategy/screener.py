"""雙軌四維選股、題材共振、禁區排除與月營收換股篩選器。

採兩階段漏斗設計以保護 FinMind 免費額度：
1. 第一階段（0 FinMind 請求）：使用本地 SQLite 全市場當日行情、最新月營收與題材表做初篩。
2. 第二階段（僅對精選池增量補歷史）：針對精選候選股執行完整甲軌／乙軌四維檢核、族群 RS 領頭羊排序、禁區排除與防呆價位計算。
"""

from __future__ import annotations

import logging
from collections import defaultdict
from typing import Any, Dict, List, Optional, Sequence, Tuple

from src.data_sources.sync_manager import SyncManager
from src.sentiment.news_analyzer import NewsAnalyzer
from src.storage.db import CacheDB
from src.strategy.market_regime import compute_sma
from src.strategy.position_monitor import _is_electronics_sector, _is_pc_sector
from src.utils.cleaner import is_common_stock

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
    """偵測乙軌強勢題材共振：同族群當日漲幅 >= 5% 家數 >= 3 且佔比 >= 15%。"""
    st_cfg = cfg.get("strategy") or {}
    surge_pct = float(st_cfg.get("track_b_surge_pct", 5.0))
    min_cnt = int(st_cfg.get("track_b_min_theme_up_count", 3))
    min_ratio = float(st_cfg.get("track_b_min_theme_up_ratio", 0.15))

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
        surged = [x for x in active if float(x["change_pct"]) >= surge_pct]
        ratio = len(surged) / len(active)
        if len(surged) >= min_cnt and ratio >= min_ratio:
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


def check_forbidden_zone(
    prices: Sequence[Dict[str, Any]], cfg: Dict[str, Any]
) -> List[str]:
    """檢查絕對禁區（命中任一即回傳原因清單）。"""
    st_cfg = cfg.get("strategy") or {}
    limit_down = float(st_cfg.get("limit_down_pct", -9.5))
    consec_lu_days = int(st_cfg.get("consecutive_limit_up_days", 2))
    blowoff_mult = float(st_cfg.get("blowoff_vol_mult", 2.5))
    max_20d_surge = float(st_cfg.get("max_20d_surge_pct", 60.0))

    valid = [p for p in prices if p.get("close") is not None]
    if not valid:
        return []

    reasons: List[str] = []
    latest = valid[-1]
    close = float(latest["close"])
    open_p = float(latest["open"]) if latest.get("open") is not None else close
    high_p = float(latest["high"]) if latest.get("high") is not None else close
    low_p = float(latest["low"]) if latest.get("low") is not None else close
    chg_pct = float(latest["change_pct"]) if latest.get("change_pct") is not None else None
    vol = float(latest["volume_shares"]) if latest.get("volume_shares") is not None else None

    closes = [float(p["close"]) for p in valid]
    vols = [float(p["volume_shares"]) for p in valid if p.get("volume_shares") is not None]
    ma60 = compute_sma(closes, 60)
    ma20_vol = compute_sma(vols, 20)

    # 1. 跌停或季線負乖離抄底
    if chg_pct is not None and chg_pct <= limit_down:
        reasons.append(f"跌停禁區（日跌幅 {chg_pct:+.1f}%）")
    if ma60 is not None and close < ma60:
        reasons.append(f"季線負乖離禁區（收 {close:.2f} < 60MA {ma60:.2f}）")

    # 2. 連續 N 日以上一字漲停後首次打開
    if len(valid) >= consec_lu_days + 1:
        prev_window = valid[-(consec_lu_days + 1) : -1]
        all_locked_lu = True
        for bar in prev_window:
            b_o = bar.get("open")
            b_h = bar.get("high")
            b_l = bar.get("low")
            b_c = bar.get("close")
            b_chg = bar.get("change_pct")
            if (
                None in (b_o, b_h, b_l, b_c, b_chg)
                or not (float(b_o) == float(b_h) == float(b_l) == float(b_c))
                or float(b_chg) < 9.5
            ):
                all_locked_lu = False
                break
        if all_locked_lu and low_p < high_p:
            reasons.append(f"連 {consec_lu_days} 日一字漲停後首次打開")

    # 3. 當日爆天量收長黑
    if vol is not None and ma20_vol and ma20_vol > 0 and vol >= ma20_vol * blowoff_mult and close < open_p:
        reasons.append(f"爆天量收黑 K（量 {vol / ma20_vol:.1f}x 20日均量）")

    # 4. 近 20 日急漲超過 60%
    if len(closes) >= 21 and closes[-21] > 0:
        surge_20d = ((close - closes[-21]) / closes[-21]) * 100.0
        if surge_20d > max_20d_surge:
            reasons.append(f"近 20 日急漲過熱（+{surge_20d:.1f}% > +{max_20d_surge:g}%）")

    return reasons


def _eval_preflight(
    ticker: str,
    close: float,
    low: float,
    track: str,
    ann_map: Dict[str, Dict[str, Any]],
    cfg: Dict[str, Any],
) -> Dict[str, Any]:
    """下單前快速防呆檢核資訊。"""
    st_cfg = cfg.get("strategy") or {}
    chase_pct = float(st_cfg.get("max_open_chase_pct", 4.0))
    hard_pct = float(
        st_cfg.get("track_a_hard_stop_pct", -8.0)
        if track == "A"
        else st_cfg.get("track_b_hard_stop_pct", -6.0)
    )
    cloud_pct = float(st_cfg.get("cloud_emergency_stop_pct", -10.0))

    ann = ann_map.get(ticker)
    if ann and ann.get("kind") == "disposal":
        disp_txt = f"⚠️ 處置中（至 {ann.get('end_date') or '見公告'}）"
    elif ann and ann.get("kind") == "notice":
        disp_txt = "⚠️ 注意股（留意可能進入處置）"
    else:
        disp_txt = "正常"

    cost_stop = round(close * (1.0 + hard_pct / 100.0), 2)
    low_stop = round(low * 0.98, 2)
    init_stop = max(cost_stop, low_stop)

    return {
        "not_forbidden": True,
        "disposal_alert": disp_txt,
        "max_open_price": round(close * (1.0 + chase_pct / 100.0), 2),
        "initial_stop_price": init_stop,
        "cloud_stop_price": round(close * (1.0 + cloud_pct / 100.0), 2),
    }


def _evaluate_candidate_core(
    ticker: str,
    info: Dict[str, Any],
    prices: Sequence[Dict[str, Any]],
    revs: Sequence[Dict[str, Any]],
    insts: Sequence[Dict[str, Any]],
    margin: Optional[Dict[str, Any]],
    tdcc: Sequence[Dict[str, Any]],
    top_sector_norms: Dict[str, Dict[str, Any]],
    resonant_ticker_themes: Dict[str, List[str]],
    sentiment: Dict[str, Any],
    ann_map: Dict[str, Dict[str, Any]],
    cfg: Dict[str, Any],
    margins: Optional[Sequence[Dict[str, Any]]] = None,
) -> Dict[str, Any]:
    """針對單檔精選池股票執行禁區檢核、甲軌與乙軌四維評定。"""
    st_cfg = cfg.get("strategy") or {}
    valid_p = [p for p in prices if p.get("close") is not None]
    if len(valid_p) < 20:
        return {"ticker": ticker, "status": "insufficient_data"}

    latest = valid_p[-1]
    close = float(latest["close"])
    open_p = float(latest["open"]) if latest.get("open") is not None else close
    low_p = float(latest["low"]) if latest.get("low") is not None else close
    vol = float(latest["volume_shares"]) if latest.get("volume_shares") is not None else 0.0
    chg_pct = float(latest["change_pct"]) if latest.get("change_pct") is not None else 0.0

    closes = [float(p["close"]) for p in valid_p]
    highs = [float(p["high"]) if p.get("high") is not None else float(p["close"]) for p in valid_p]
    lows = [float(p["low"]) if p.get("low") is not None else float(p["close"]) for p in valid_p]
    vols = [float(p["volume_shares"]) for p in valid_p if p.get("volume_shares") is not None]
    vals = [float(p["turnover_twd"]) for p in valid_p if p.get("turnover_twd") is not None]

    ma5 = compute_sma(closes, 5)
    ma10 = compute_sma(closes, 10)
    ma20 = compute_sma(closes, 20)
    ma60 = compute_sma(closes, 60)
    ma120 = compute_sma(closes, 120)
    ma5_vol = compute_sma(vols, 5)
    ma20_vol = compute_sma(vols, 20)
    ma20_val = compute_sma(vals, 20)
    avg_vol_lots = (ma20_vol / 1000.0) if ma20_vol is not None else 0.0
    avg_val_twd = ma20_val if ma20_val is not None else 0.0

    rs_20d = (
        round(((close - closes[-21]) / closes[-21]) * 100.0, 2)
        if len(closes) >= 21 and closes[-21] > 0
        else None
    )

    # 1. 禁區檢核
    forbidden_reasons = check_forbidden_zone(valid_p, cfg)
    base_card = {
        "ticker": ticker,
        "name": info.get("name") or "",
        "market": info.get("market") or "TWSE",
        "sector": info.get("industry") or "",
        "trade_date": latest["trade_date"],
        "close": round(close, 2),
        "change_pct": round(chg_pct, 2),
        "avg_vol_lots": round(avg_vol_lots, 0),
        "avg_val_yi": round(avg_val_twd / 1e8, 2),
        "rs_20d_pct": rs_20d,
        "sentiment": sentiment,
    }
    if forbidden_reasons:
        return {
            **base_card,
            "status": "forbidden",
            "forbidden_reasons": forbidden_reasons,
        }

    # 2. 月營收指標
    valid_revs = [r for r in revs if r.get("revenue_thousand") is not None]
    latest_rev = valid_revs[-1] if valid_revs else None
    rev_yoy = float(latest_rev["yoy_pct"]) if latest_rev and latest_rev.get("yoy_pct") is not None else None
    rev_mom = float(latest_rev["mom_pct"]) if latest_rev and latest_rev.get("mom_pct") is not None else None
    cum_rev_yoy = float(latest_rev["cum_yoy_pct"]) if latest_rev and latest_rev.get("cum_yoy_pct") is not None else None
    rev_3m_gt_12m: Optional[bool] = None
    rev_12m_high = False
    if len(valid_revs) >= 12:
        avg3 = sum(float(r["revenue_thousand"]) for r in valid_revs[-3:]) / 3.0
        avg12 = sum(float(r["revenue_thousand"]) for r in valid_revs[-12:]) / 12.0
        rev_3m_gt_12m = avg3 > avg12
        rev_12m_high = float(latest_rev["revenue_thousand"]) >= max(
            float(r["revenue_thousand"]) for r in valid_revs[-12:]
        )

    # 3. 法人與融資與集保指標
    inst_10d = insts[-int(st_cfg.get("track_a_inst_lookback_days", 10)) :] if insts else []
    inst_5d = insts[-int(st_cfg.get("track_b_inst_lookback_days", 5)) :] if insts else []
    trust_10d_net = sum(int(r.get("trust_net_shares") or 0) for r in inst_10d)
    trust_5d_net = sum(int(r.get("trust_net_shares") or 0) for r in inst_5d)
    ft_10d_net = sum(
        int(r.get("foreign_net_shares") or 0) + int(r.get("trust_net_shares") or 0) for r in inst_10d
    )
    total_5d_net = sum(int(r.get("total_net_shares") or 0) for r in inst_5d)
    today_inst_net = int(insts[-1].get("total_net_shares") or 0) if insts else 0

    max_margin = float(st_cfg.get("max_margin_usage_pct", 40.0))
    track_b_max_margin = float(st_cfg.get("track_b_max_margin_usage_pct", 55.0))
    margin_5d_surge_max = float(st_cfg.get("margin_5d_surge_max_pct", 10.0))
    allow_no_margin = bool(st_cfg.get("allow_no_margin_stocks", True))

    latest_margin = margin
    if latest_margin is None and margins:
        latest_margin = margins[-1]
    margin_usage = (
        float(latest_margin["margin_usage_pct"])
        if latest_margin and latest_margin.get("margin_usage_pct") is not None
        else None
    )

    # 計算近 5 日融資餘額增幅（%）以供乙軌／早鳥 40%~55% 分級判定
    margin_5d_chg_pct: Optional[float] = None
    if margins and len(margins) >= 2:
        valid_m = [m for m in margins if m.get("margin_balance_lots") is not None]
        if len(valid_m) >= 2:
            old_m = float(valid_m[max(0, len(valid_m) - 6)]["margin_balance_lots"])
            new_m = float(valid_m[-1]["margin_balance_lots"])
            if old_m > 0:
                margin_5d_chg_pct = round(((new_m - old_m) / old_m) * 100.0, 2)

    # 甲軌嚴格融資上限（< 40%）
    margin_ok_a = (margin_usage < max_margin) if margin_usage is not None else allow_no_margin
    # 乙軌與早鳥分級融資上限：< 40% 直接通過；40%~55% 須法人 5 日買超且融資 5 日未暴增
    high_margin_warning = False
    if margin_usage is None:
        margin_ok_b = allow_no_margin
    elif margin_usage < max_margin:
        margin_ok_b = True
    elif margin_usage < track_b_max_margin:
        not_surging = (margin_5d_chg_pct is None) or (margin_5d_chg_pct < margin_5d_surge_max)
        margin_ok_b = (total_5d_net > 0) and not_surging
        high_margin_warning = margin_ok_b
    else:
        margin_ok_b = False

    # 集保 4 週變化（誠實標註資料不足）
    valid_tdcc = [t for t in tdcc if t.get("big400_pct") is not None]
    tdcc_note = "N/A（集保 4 週歷史累積中，待人工確認）"
    tdcc_positive: Optional[bool] = None
    tdcc_3w_drop = False
    if len(valid_tdcc) >= 4:
        w = valid_tdcc[-4:]
        big_chg = float(w[-1]["big400_pct"]) - float(w[0]["big400_pct"])
        r10_chg = (
            float(w[-1]["retail10_pct"]) - float(w[0]["retail10_pct"])
            if w[-1].get("retail10_pct") is not None and w[0].get("retail10_pct") is not None
            else None
        )
        tdcc_positive = (big_chg > 0) or (r10_chg is not None and r10_chg < 0)
        tdcc_3w_drop = all(
            float(w[i]["big400_pct"]) < float(w[i - 1]["big400_pct"]) for i in range(1, 4)
        )
        r10_txt = f"{r10_chg:+.2f}%" if r10_chg is not None else "N/A"
        tdcc_note = f"400張大戶4週{big_chg:+.2f}% / 10張散戶{r10_txt}"
    elif valid_tdcc:
        tdcc_note = f"最新400張大戶 {valid_tdcc[-1]['big400_pct']}%（4週變化累積中／待人工確認）"

    # 4. 技術型態偵測
    high_lb = int(st_cfg.get("high_lookback_days", 260))
    near_high_ratio = float(st_cfg.get("near_high_min_ratio", 0.90))
    brk_lb = int(st_cfg.get("breakout_lookback_days", 40))
    brk_vol_mult = float(st_cfg.get("breakout_vol_mult", 1.5))
    pb_tol = float(st_cfg.get("pullback_ma_tolerance_pct", 1.5)) / 100.0
    tangle_max = float(st_cfg.get("ma_tangle_max_spread_pct", 5.0)) / 100.0
    tb_gain_min = float(st_cfg.get("track_b_breakout_min_gain_pct", 3.0))

    period_high = max(highs[-high_lb:]) if highs else close
    period_low = min(lows[-high_lb:]) if lows else close
    near_1y_high = close >= period_high * near_high_ratio

    # 高位階乖離風險偵測（距 120MA > 45% 或 距近一年低點漲幅 > 150%）
    bias_120ma_pct = (
        round(((close / ma120) - 1.0) * 100.0, 1) if ma120 is not None and ma120 > 0 else None
    )
    gain_from_260d_low_pct = (
        round(((close / period_low) - 1.0) * 100.0, 1) if period_low > 0 else None
    )
    hl_bias_lim = float(st_cfg.get("high_level_bias_120ma_pct", 45.0))
    hl_gain_lim = float(st_cfg.get("high_level_gain_260d_low_pct", 150.0))
    high_level_warning = (
        (bias_120ma_pct is not None and bias_120ma_pct > hl_bias_lim)
        or (gain_from_260d_low_pct is not None and gain_from_260d_low_pct > hl_gain_lim)
    )
    high_level_msg = ""
    if high_level_warning:
        parts = []
        if bias_120ma_pct is not None:
            parts.append(f"距半年線{bias_120ma_pct:+.1f}%")
        if gain_from_260d_low_pct is not None:
            parts.append(f"距年低{gain_from_260d_low_pct:+.0f}%")
        high_level_msg = f"⚠️高位階風險（{'／'.join(parts)}，僅適輕倉短打）"

    # 流動性門檻判定（預設以 20 日均成交值為主，避免高價成長股遭張數門檻誤殺）
    liq_by_val = bool(st_cfg.get("liquidity_by_value_primary", True))
    min_sanity_lots = float(st_cfg.get("min_sanity_avg_vol_lots", 20))

    def _liq_pass(min_lots: float, min_val: float) -> bool:
        if liq_by_val:
            return avg_val_twd >= min_val and avg_vol_lots >= min_sanity_lots
        return avg_vol_lots >= min_lots and avg_val_twd >= min_val

    prev_box_high = max(closes[-(brk_lb + 1) : -1]) if len(closes) > brk_lb else max(closes[:-1])
    vol_breakout = (
        close >= prev_box_high
        and ma20_vol is not None
        and ma20_vol > 0
        and vol >= ma20_vol * brk_vol_mult
        and close >= open_p
    )

    pullback_stabilize = False
    if ma5 and ma10 and ma5_vol and close > open_p and vol < ma5_vol:
        touch_ma5 = low_p <= ma5 * (1.0 + pb_tol) and close >= ma5
        touch_ma10 = low_p <= ma10 * (1.0 + pb_tol) and close >= ma10
        pullback_stabilize = touch_ma5 or touch_ma10

    bull_ma_stack = (
        ma20 is not None
        and ma60 is not None
        and ma120 is not None
        and close >= ma20 > ma60 > ma120
    )

    ma_tangle_breakout = False
    if ma5 and ma10 and ma20 and ma60 and ma20_vol:
        mas = [ma5, ma10, ma20, ma60]
        spread = (max(mas) - min(mas)) / min(mas)
        if spread <= tangle_max and chg_pct >= tb_gain_min and close > open_p and vol >= ma20_vol * brk_vol_mult:
            ma_tangle_breakout = True

    # ==================== 判定甲軌（Track A） ====================
    track_a_hit = None
    norm_sec = _norm_sector_name(info.get("industry") or "")
    top_sec_info = top_sector_norms.get(norm_sec)

    a_liq_ok = _liq_pass(
        float(st_cfg.get("track_a_min_avg_vol_lots", 500)),
        float(st_cfg.get("track_a_min_avg_val_twd", 100_000_000)),
    )
    a_rev_ok = (
        rev_yoy is not None
        and rev_yoy >= float(st_cfg.get("track_a_min_rev_yoy", 15.0))
        and (rev_3m_gt_12m is True)
    )
    a_chip_ok = (
        (trust_10d_net > 0 or ft_10d_net > 0)
        and margin_ok_a
        and (tdcc_positive is not False)
    )
    # 高位階區縮量回測收緊：須近 5 日法人仍站買方（投信 5 日買超或三大法人 5 日買超），避免頭部轉賣假回測
    pullback_ok_a = pullback_stabilize and (
        (not high_level_warning) or (trust_5d_net > 0 or total_5d_net > 0)
    )
    a_tech_ok = bull_ma_stack and near_1y_high and (vol_breakout or pullback_ok_a)

    if a_liq_ok and a_rev_ok and a_chip_ok and a_tech_ok:
        pattern = "放量突破整理高點" if vol_breakout else "縮量回測5/10MA止穩收紅"
        sec_tag = (
            f"前{top_sec_info['rank']}強勢類股({top_sec_info['turnover_ratio_pct']}%)"
            + (" ⚠️過熱" if top_sec_info["overheat"] else "")
            if top_sec_info
            else "非前5類股（個股強勢）"
        )
        a_warnings: List[str] = []
        if high_level_msg:
            a_warnings.append(high_level_msg)
        track_a_hit = {
            **base_card,
            "track": "A",
            "in_top_sector": top_sec_info is not None,
            "sector_tag": sec_tag,
            "rev_yoy": rev_yoy,
            "rev_12m_high": rev_12m_high,
            "inst_summary": f"投信10日{trust_10d_net / 1000:+.0f}張 / 外+投{ft_10d_net / 1000:+.0f}張",
            "margin_usage_pct": margin_usage,
            "tdcc_note": tdcc_note,
            "pattern": pattern,
            "is_sector_leader": False,
            "high_level_warning": high_level_warning,
            "high_margin_warning": False,
            "bias_120ma_pct": bias_120ma_pct,
            "gain_from_260d_low_pct": gain_from_260d_low_pct,
            "risk_warnings": a_warnings,
            "preflight": _eval_preflight(ticker, close, low_p, "A", ann_map, cfg),
        }

    # ==================== 判定乙軌（Track B：族群共振 + 方案 C 單兵領頭羊） ====================
    track_b_hit = None
    hit_themes = resonant_ticker_themes.get(ticker) or []
    b_liq_ok = _liq_pass(
        float(st_cfg.get("track_b_min_avg_vol_lots", 300)),
        float(st_cfg.get("track_b_min_avg_val_twd", 50_000_000)),
    )
    b_rev_ok = (
        (rev_yoy is not None and rev_yoy > float(st_cfg.get("track_b_min_rev_yoy", 0.0)))
        and (cum_rev_yoy is None or cum_rev_yoy >= float(st_cfg.get("track_b_min_cum_rev_yoy", -15.0)))
    )
    b_chip_ok = total_5d_net > 0 and not tdcc_3w_drop and margin_ok_b
    b_tech_ok = vol_breakout or ma_tangle_breakout

    # 方案 C：不在 themes.yaml 內，但營收＋法人＋放量長紅突破的「單兵領頭羊」
    solo_enabled = bool(st_cfg.get("track_b_solo_enabled", True))
    solo_rev_ok = (
        rev_yoy is not None
        and rev_yoy >= float(st_cfg.get("track_b_solo_min_rev_yoy", 10.0))
        and (cum_rev_yoy is None or cum_rev_yoy >= float(st_cfg.get("track_b_solo_min_cum_rev_yoy", 0.0)))
    )
    solo_gain_ok = chg_pct >= float(st_cfg.get("track_b_solo_min_gain_pct", 3.5))
    solo_tech_ok = (vol_breakout and solo_gain_ok) or ma_tangle_breakout
    solo_hit = solo_enabled and not hit_themes and b_liq_ok and solo_rev_ok and b_chip_ok and today_inst_net > 0 and solo_tech_ok

    if (hit_themes and b_liq_ok and b_rev_ok and b_chip_ok and b_tech_ok) or solo_hit:
        pattern = "均線糾結放量長紅" if ma_tangle_breakout else "放量突破箱型高點"
        b_mode = "族群共振" if hit_themes else "單兵領頭羊"
        b_warnings: List[str] = []
        if high_margin_warning and margin_usage is not None:
            b_warnings.append(f"⚠️高融資注意（使用率{margin_usage:.1f}%）")
        if high_level_msg:
            b_warnings.append(high_level_msg)
        track_b_hit = {
            **base_card,
            "track": "B",
            "b_mode": b_mode,
            "themes": hit_themes if hit_themes else [info.get("industry") or "獨立突圍"],
            "rev_yoy": rev_yoy,
            "cum_rev_yoy": cum_rev_yoy,
            "inst_summary": f"三大法人5日{total_5d_net / 1000:+.0f}張",
            "margin_usage_pct": margin_usage,
            "tdcc_note": tdcc_note,
            "pattern": pattern,
            "high_level_warning": high_level_warning,
            "high_margin_warning": high_margin_warning,
            "bias_120ma_pct": bias_120ma_pct,
            "gain_from_260d_low_pct": gain_from_260d_low_pct,
            "risk_warnings": b_warnings,
            "preflight": _eval_preflight(ticker, close, low_p, "B", ann_map, cfg),
        }

    # ==================== 判定方案 A：早鳥起漲雷達（Stage 0 獨立觀察池，絕不與甲／乙軌混列） ====================
    early_radar_hit = None
    if bool(st_cfg.get("early_radar_enabled", True)) and track_a_hit is None and track_b_hit is None:
        e_liq_ok = _liq_pass(
            float(st_cfg.get("early_min_avg_vol_lots", 300)),
            float(st_cfg.get("early_min_avg_val_twd", 50_000_000)),
        )
        e_min_yoy = float(st_cfg.get("early_min_rev_yoy", 15.0))
        e_min_cum = float(st_cfg.get("early_min_cum_rev_yoy", 0.0))
        e_rev_ok = (
            rev_yoy is not None
            and rev_yoy >= e_min_yoy
            and (rev_mom is None or rev_mom > 0.0)
            and (cum_rev_yoy is None or cum_rev_yoy >= e_min_cum)
        )
        e_chip_ok = total_5d_net > 0 and margin_ok_b and not tdcc_3w_drop
        e_above_ma = ma20 is not None and ma60 is not None and close >= ma20 and close >= ma60

        if e_liq_ok and e_rev_ok and e_chip_ok and e_above_ma and ma20_vol:
            # 早鳥型態 1：量縮逼近近 20 日高點（0% ~ 3.5%）
            high_20d = max(closes[-20:])
            gap_pct = ((high_20d - close) / close) * 100.0 if close > 0 else 999.0
            ma3_vol = compute_sma(vols, 3)
            near_gap_max = float(st_cfg.get("early_near_high_gap_pct", 3.5))
            near_breakout = (
                0.0 <= gap_pct <= near_gap_max
                and ma3_vol is not None
                and ma3_vol < ma20_vol
                and (ma5 is None or close >= ma5 * 0.99)
            )

            # 早鳥型態 2：近 5 日內剛站回 60MA 放量轉強第一根
            reclaim_mult = float(st_cfg.get("early_reclaim_vol_mult", 1.3))
            had_below_ma60 = False
            if len(closes) >= 65:
                for back in range(2, 6):
                    past_ma60 = compute_sma(closes[:-back], 60)
                    if past_ma60 is not None and closes[-back] < past_ma60:
                        had_below_ma60 = True
                        break
            reclaim_ma60 = (
                had_below_ma60
                and close > open_p
                and vol >= ma20_vol * reclaim_mult
            )

            if near_breakout or reclaim_ma60:
                if near_breakout:
                    e_pattern = f"量縮逼近20日高點（差 {gap_pct:.1f}%）"
                    watch_price = round(high_20d, 2)
                else:
                    e_pattern = "初站季線放量轉強"
                    watch_price = round(max(highs[-20:]), 2)

                e_warnings: List[str] = []
                if high_margin_warning and margin_usage is not None:
                    e_warnings.append(f"⚠️高融資注意（使用率{margin_usage:.1f}%）")
                if high_level_msg:
                    e_warnings.append(high_level_msg)
                early_radar_hit = {
                    **base_card,
                    "stage_label": "Stage 0 預備觀察",
                    "rev_yoy": rev_yoy,
                    "rev_mom": rev_mom,
                    "cum_rev_yoy": cum_rev_yoy,
                    "inst_summary": f"三大法人5日{total_5d_net / 1000:+.0f}張",
                    "margin_usage_pct": margin_usage,
                    "tdcc_note": tdcc_note,
                    "pattern": e_pattern,
                    "watch_breakout_price": watch_price,
                    "distance_to_breakout_pct": round(gap_pct, 2),
                    "high_level_warning": high_level_warning,
                    "high_margin_warning": high_margin_warning,
                    "bias_120ma_pct": bias_120ma_pct,
                    "gain_from_260d_low_pct": gain_from_260d_low_pct,
                    "risk_warnings": e_warnings,
                }

    return {
        **base_card,
        "status": "evaluated",
        "track_a": track_a_hit,
        "track_b": track_b_hit,
        "early_radar": early_radar_hit,
    }


def run_daily_screener(
    db: CacheDB,
    cfg: Dict[str, Any],
    themes: Dict[str, List[str]],
    sync_mgr: Optional[SyncManager] = None,
    max_pool_size: int = 45,
    no_sync: bool = False,
    logger: Optional[logging.Logger] = None,
) -> Dict[str, Any]:
    """執行每日雙軌四維選股、獨立早鳥雷達與禁區排查。

    初篩漏斗升級：
    - 四桶獨立配額（共振題材桶／甲軌＆早鳥潛力桶／方案C單兵強漲桶／熱門禁區桶），不再讓無營收大權值股擠掉中小型好股。
    - 本地 SQLite 已有完整歷史（>=130日K）之股票不佔 FinMind 配額，全部免費納入掃描；
      `max_pool_size` 僅限制本次對「新面孔」向 FinMind 補齊歷史的上限。
    """
    log = logger or logging.getLogger("tw4d.screener")
    latest_date = db.get_latest_date("daily_prices", "trade_date") or ""
    top_sectors = get_top_sectors(db, cfg)
    resonant_themes = detect_resonant_themes(db, themes, cfg)

    top_sector_norms: Dict[str, Dict[str, Any]] = {}
    for mkt in ("TWSE", "TPEX"):
        for sec in top_sectors.get(mkt) or []:
            top_sector_norms[sec["norm_name"]] = sec

    resonant_ticker_themes: Dict[str, List[str]] = defaultdict(list)
    for rt in resonant_themes:
        for t in rt["all_tickers"]:
            resonant_ticker_themes[t].append(rt["theme_name"])

    # 查詢本地已存有足夠歷史日 K（>= 130 日）的股票集合（0 次 FinMind 請求即可掃描）
    cached_hist_tickers: set[str] = {
        str(r[0])
        for r in db.conn.execute(
            "SELECT ticker FROM daily_prices GROUP BY ticker HAVING COUNT(*) >= 130"
        ).fetchall()
    }

    # ---- Stage A：全市場 0 FinMind 請求四桶初篩（帶入免費本地法人與融資） ----
    cur = db.conn.execute(
        """
        SELECT p.ticker, s.name, s.market, s.industry,
               p.close, p.change_pct, p.volume_shares, p.turnover_twd,
               r.yoy_pct AS latest_yoy,
               r.mom_pct AS latest_mom,
               r.cum_yoy_pct AS latest_cum_yoy,
               i.total_net_shares AS inst_net,
               m.margin_usage_pct AS margin_usage
        FROM daily_prices p
        JOIN stocks s ON p.ticker = s.ticker
        LEFT JOIN (
            SELECT m1.ticker, m1.yoy_pct, m1.mom_pct, m1.cum_yoy_pct
            FROM monthly_revenue m1
            INNER JOIN (
                SELECT ticker, MAX(year_month) AS max_ym FROM monthly_revenue GROUP BY ticker
            ) m2 ON m1.ticker = m2.ticker AND m1.year_month = m2.max_ym
        ) r ON p.ticker = r.ticker
        LEFT JOIN institutional_trades i ON p.ticker = i.ticker AND i.trade_date = p.trade_date
        LEFT JOIN margin_trading m ON p.ticker = m.ticker AND m.trade_date = p.trade_date
        WHERE p.trade_date = ?
        """,
        (latest_date,),
    )

    bucket_resonant: List[Dict[str, Any]] = []
    bucket_growth: List[Dict[str, Any]] = []
    bucket_solo: List[Dict[str, Any]] = []
    bucket_hot_forbidden: List[Dict[str, Any]] = []
    all_by_ticker: Dict[str, Dict[str, Any]] = {}

    for row in cur.fetchall():
        d = dict(row)
        code = str(d["ticker"])
        if not is_common_stock(code):
            continue
        vol_lots = (float(d["volume_shares"] or 0)) / 1000.0
        val_twd = float(d["turnover_twd"] or 0.0)
        if vol_lots < 200 and val_twd < 30_000_000:
            continue

        all_by_ticker[code] = d
        norm_ind = _norm_sector_name(d.get("industry") or "")
        yoy = float(d["latest_yoy"]) if d.get("latest_yoy") is not None else None
        cum_yoy = float(d["latest_cum_yoy"]) if d.get("latest_cum_yoy") is not None else None
        chg = float(d.get("change_pct") or 0.0)
        inst_net = int(d.get("inst_net") or 0)
        in_top_sec = norm_ind in top_sector_norms
        in_res_theme = code in resonant_ticker_themes

        # 桶 1：共振題材股（保送）
        if in_res_theme:
            bucket_resonant.append(d)

        # 桶 2：甲軌與早鳥潛力桶（營收 YoY >= 15%，不因成交值小於權值股就被擠掉）
        if yoy is not None and yoy >= 15.0 and (inst_net > 0 or in_top_sec or val_twd >= 60_000_000):
            bucket_growth.append(d)

        # 桶 3：方案 C 單兵突圍桶（強漲 >= 3.5% 且營收 YoY >= 10% 且法人當日買超）
        if (
            chg >= 3.5
            and yoy is not None
            and yoy >= 10.0
            and (cum_yoy is None or cum_yoy >= 0.0)
            and inst_net > 0
            and val_twd >= 40_000_000
        ):
            bucket_solo.append(d)

        # 桶 4：高熱度禁區偵測桶（獨立名額，不搶甲軌／早鳥配額）
        if val_twd >= 500_000_000 or chg >= 6.0 or chg <= -9.5:
            bucket_hot_forbidden.append(d)

    bucket_resonant.sort(key=lambda x: float(x.get("turnover_twd") or 0.0), reverse=True)
    # 桶 2 依「當日法人買超優先 → 營收成長度 → 成交值」排序，避免純權值股霸榜
    bucket_growth.sort(
        key=lambda x: (
            1 if int(x.get("inst_net") or 0) > 0 else 0,
            min(float(x.get("latest_yoy") or 0.0), 300.0),
            float(x.get("turnover_twd") or 0.0),
        ),
        reverse=True,
    )
    bucket_solo.sort(
        key=lambda x: (float(x.get("change_pct") or 0.0), float(x.get("turnover_twd") or 0.0)),
        reverse=True,
    )
    bucket_hot_forbidden.sort(key=lambda x: float(x.get("turnover_twd") or 0.0), reverse=True)

    # 合併候選對象：
    # 1) 所有「已在本地快取有 >=130 日 K」的活躍普通股 -> 0 次 FinMind 請求，全部免費掃描！
    # 2) 「尚無本地完整歷史」的新面孔 -> 按四桶獨立配額，合計最多補齊 max_pool_size 檔！
    cached_pool_codes: set[str] = {
        code for code in all_by_ticker.keys() if code in cached_hist_tickers
    }

    new_fetch_codes: List[str] = []
    seen_new: set[str] = set()

    def _take_new(bucket: List[Dict[str, Any]], quota: int) -> None:
        taken = 0
        for item in bucket:
            if len(new_fetch_codes) >= max_pool_size or taken >= quota:
                break
            c = item["ticker"]
            if c in cached_pool_codes or c in seen_new:
                continue
            seen_new.add(c)
            new_fetch_codes.append(c)
            taken += 1

    # 分桶配額：共振全收 → 單兵突圍最多 30% → 甲軌與早鳥潛力最多 55% → 高熱度禁區最多 15% → 剩餘回填桶 2
    _take_new(bucket_resonant, max_pool_size)
    _take_new(bucket_solo, max(6, int(max_pool_size * 0.30)))
    _take_new(bucket_growth, max(12, int(max_pool_size * 0.55)))
    _take_new(bucket_hot_forbidden, max(5, int(max_pool_size * 0.15)))
    _take_new(bucket_growth, max_pool_size)

    # ---- Stage B：只對新面孔向 FinMind 增量補歷史 ----
    if sync_mgr and not no_sync and new_fetch_codes:
        sync_mgr.ensure_ticker_history(new_fetch_codes)

    scan_codes = list(cached_pool_codes) + (new_fetch_codes if not no_sync else [])
    # 若 no_sync=True，仍補掃目前資料庫有 >=20 日K 的桶內股票（避免漏掃）
    if no_sync:
        for b in (bucket_resonant, bucket_solo, bucket_growth[:40], bucket_hot_forbidden[:15]):
            for item in b:
                if item["ticker"] not in cached_pool_codes:
                    scan_codes.append(item["ticker"])
        scan_codes = list(dict.fromkeys(scan_codes))

    pool = [all_by_ticker[c] for c in scan_codes if c in all_by_ticker]
    log.info(
        "第一階段分桶初篩完成：本地快取免費掃 %d 檔 ＋ 新面孔補齊 %d 檔 ＝ 共掃描 %d 檔（交易日 %s）",
        len(cached_pool_codes),
        len(new_fetch_codes) if not no_sync else 0,
        len(pool),
        latest_date,
    )

    # 預先載入最新注意／處置公告
    ann_map: Dict[str, Dict[str, Any]] = {}
    for row in db.conn.execute(
        """
        SELECT ticker, kind, start_date, end_date, disposal_level, reason
        FROM announcements
        ORDER BY announce_date ASC
        """
    ).fetchall():
        d = dict(row)
        prev = ann_map.get(d["ticker"])
        if not prev or d["kind"] == "disposal" or prev["kind"] != "disposal":
            ann_map[d["ticker"]] = d

    analyzer = NewsAnalyzer(cfg, db)
    track_a_list: List[Dict[str, Any]] = []
    track_b_list: List[Dict[str, Any]] = []
    early_radar_list: List[Dict[str, Any]] = []
    forbidden_list: List[Dict[str, Any]] = []
    sector_rs_groups: Dict[str, List[Tuple[str, float]]] = defaultdict(list)

    for item in pool:
        code = item["ticker"]
        info = db.get_stock_info(code) or item
        prices = db.get_daily_prices(code, limit=280, ascending=True)
        revs = db.get_monthly_revenues(code, limit=18, ascending=True)
        insts = db.get_institutional_history(code, limit=15, ascending=True)
        margins = db.get_margin_history(code, limit=6, ascending=True)
        tdcc = db.get_tdcc_history(code, limit=6, ascending=True)
        sent = analyzer.analyze_ticker(code)

        ev = _evaluate_candidate_core(
            ticker=code,
            info=info,
            prices=prices,
            revs=revs,
            insts=insts,
            margin=margins[-1] if margins else None,
            margins=margins,
            tdcc=tdcc,
            top_sector_norms=top_sector_norms,
            resonant_ticker_themes=resonant_ticker_themes,
            sentiment=sent,
            ann_map=ann_map,
            cfg=cfg,
        )
        if ev.get("rs_20d_pct") is not None and ev.get("sector"):
            sector_rs_groups[ev["sector"]].append((code, float(ev["rs_20d_pct"])))

        if ev.get("status") == "forbidden":
            forbidden_list.append(ev)
        elif ev.get("status") == "evaluated":
            if ev.get("track_a"):
                track_a_list.append(ev["track_a"])
            if ev.get("track_b"):
                track_b_list.append(ev["track_b"])
            if ev.get("early_radar"):
                early_radar_list.append(ev["early_radar"])

    # 標記族群內 RS 前 N 名領頭羊
    leader_n = int((cfg.get("strategy") or {}).get("sector_leader_top_n", 2))
    leaders_by_sector: Dict[str, set[str]] = {}
    for sec, pairs in sector_rs_groups.items():
        pairs.sort(key=lambda x: x[1], reverse=True)
        leaders_by_sector[sec] = {code for code, _ in pairs[:leader_n]}

    for cand in track_a_list:
        if cand["ticker"] in leaders_by_sector.get(cand["sector"], set()):
            cand["is_sector_leader"] = True

    # 甲軌排序：強勢類股 > 族群領頭羊 > 營收創 12 月新高 > RS 20日
    track_a_list.sort(
        key=lambda x: (
            1 if x["in_top_sector"] else 0,
            1 if x["is_sector_leader"] else 0,
            1 if x["rev_12m_high"] else 0,
            float(x.get("rs_20d_pct") or -999.0),
        ),
        reverse=True,
    )
    # 乙軌排序：族群共振優先於單兵領頭羊，再依日漲幅排序
    track_b_list.sort(
        key=lambda x: (
            1 if x.get("b_mode") == "族群共振" else 0,
            float(x.get("change_pct") or 0.0),
        ),
        reverse=True,
    )
    # 早鳥雷達排序：距突破點越近＋營收成長越高排越前
    early_radar_list.sort(
        key=lambda x: (
            -float(x.get("distance_to_breakout_pct") if x.get("distance_to_breakout_pct") is not None else 99.0),
            float(x.get("rev_yoy") or 0.0),
        ),
        reverse=True,
    )
    forbidden_list.sort(key=lambda x: float(x.get("avg_val_yi") or 0.0), reverse=True)

    return {
        "trade_date": latest_date,
        "pool_size": len(pool),
        "cached_scanned": len(cached_pool_codes),
        "newly_fetched": len(new_fetch_codes) if not no_sync else 0,
        "top_sectors": top_sectors,
        "resonant_themes": resonant_themes,
        "track_a": track_a_list,
        "track_b": track_b_list,
        "early_radar": early_radar_list[:20],
        "forbidden": forbidden_list[:15],
    }


def screen_monthly_revenue_pool(
    db: CacheDB,
    cfg: Dict[str, Any],
    sync_mgr: Optional[SyncManager] = None,
    max_candidates: int = 60,
    no_sync: bool = False,
    current_holdings: Optional[Sequence[Dict[str, Any]]] = None,
) -> Dict[str, Any]:
    """每月 10 日營收換股池 ＋ Top 5 月換股黃金版（RS60 封頂 60% ＋ 進前 5 買、跌出前 8 緩衝帶才賣 ＋ 大盤破 60MA 切現金）。"""
    from src.strategy.market_regime import evaluate_market_regime

    st_cfg = cfg.get("strategy") or {}
    min_yoy = float(st_cfg.get("track_a_min_rev_yoy", 15.0))
    latest_date = db.get_latest_date("daily_prices", "trade_date") or ""
    latest_ym = db.get_latest_date("monthly_revenue", "year_month") or ""

    regime = evaluate_market_regime(db, cfg)
    taiex_rows = db.get_market_index("TAIEX", limit=70, ascending=True)
    taiex_closes = [float(r["close"]) for r in taiex_rows if r.get("close") is not None and float(r["close"]) > 0]
    taiex_ret60 = (
        round((taiex_closes[-1] / taiex_closes[-61] - 1.0) * 100.0, 2)
        if len(taiex_closes) >= 61
        else 0.0
    )

    cur = db.conn.execute(
        """
        SELECT r.ticker, s.name, s.market, s.industry,
               r.year_month, r.revenue_thousand, r.mom_pct, r.yoy_pct, r.cum_yoy_pct,
               p.close, p.turnover_twd, p.volume_shares
        FROM monthly_revenue r
        INNER JOIN (
            SELECT ticker, MAX(year_month) AS max_ym FROM monthly_revenue GROUP BY ticker
        ) m ON r.ticker = m.ticker AND r.year_month = m.max_ym
        JOIN stocks s ON r.ticker = s.ticker
        LEFT JOIN daily_prices p ON r.ticker = p.ticker AND p.trade_date = ?
        WHERE r.yoy_pct >= ?
        ORDER BY p.turnover_twd DESC
        """,
        (latest_date, min_yoy),
    )

    pool: List[Dict[str, Any]] = []
    for row in cur.fetchall():
        d = dict(row)
        if not is_common_stock(d["ticker"]):
            continue
        if float(d.get("turnover_twd") or 0.0) < 50_000_000:
            continue
        pool.append(d)
        if len(pool) >= max_candidates:
            break

    if sync_mgr and not no_sync and pool:
        sync_mgr.ensure_ticker_history([x["ticker"] for x in pool])

    strong_bull: List[Dict[str, Any]] = []
    lurking_watch: List[Dict[str, Any]] = []
    top5_candidates: List[Dict[str, Any]] = []

    for item in pool:
        code = item["ticker"]
        revs = db.get_monthly_revenues(code, limit=14, ascending=True)
        prices = db.get_daily_prices(code, limit=130, ascending=True)
        insts = db.get_institutional_history(code, limit=20, ascending=True)

        valid_revs = [r for r in revs if r.get("revenue_thousand") is not None]
        is_3m_gt_12m: Optional[bool] = None
        is_12m_high = False
        if len(valid_revs) >= 12:
            avg3 = sum(float(r["revenue_thousand"]) for r in valid_revs[-3:]) / 3.0
            avg12 = sum(float(r["revenue_thousand"]) for r in valid_revs[-12:]) / 12.0
            is_3m_gt_12m = avg3 > avg12
            is_12m_high = float(valid_revs[-1]["revenue_thousand"]) >= max(
                float(r["revenue_thousand"]) for r in valid_revs[-12:]
            )

        if is_3m_gt_12m is False:
            continue

        valid_p = [p for p in prices if p.get("close") is not None and float(p["close"]) > 0]
        closes = [float(p["close"]) for p in valid_p]
        vals = [float(p.get("turnover_twd") or 0.0) for p in valid_p]
        close = closes[-1] if closes else item.get("close")
        ma20 = compute_sma(closes, 20)
        ma60 = compute_sma(closes, 60)
        ma120 = compute_sma(closes, 120)
        ma20_val = compute_sma(vals, 20) if len(vals) >= 20 else float(item.get("turnover_twd") or 0.0)
        rs60 = (
            round(((closes[-1] / closes[-61] - 1.0) * 100.0) - taiex_ret60, 1)
            if len(closes) >= 61 and closes[-61] > 0
            else None
        )
        ft_20d_lots = round(
            sum(float(r.get("foreign_net_shares") or 0) + float(r.get("trust_net_shares") or 0) for r in insts)
            / 1000.0,
            0,
        )

        yoy_val = float(valid_revs[-1]["yoy_pct"]) if (valid_revs and valid_revs[-1].get("yoy_pct") is not None) else float(item.get("yoy_pct") or 0.0)

        entry = {
            "ticker": code,
            "name": item.get("name") or "",
            "market": item.get("market") or "",
            "sector": item.get("industry") or "",
            "year_month": valid_revs[-1]["year_month"] if valid_revs else item["year_month"],
            "yoy_pct": round(yoy_val, 1),
            "mom_pct": valid_revs[-1]["mom_pct"] if valid_revs else item["mom_pct"],
            "cum_yoy_pct": valid_revs[-1]["cum_yoy_pct"] if valid_revs else item["cum_yoy_pct"],
            "is_12m_high": is_12m_high,
            "is_3m_gt_12m": is_3m_gt_12m,
            "close": round(float(close), 2) if close is not None else None,
            "ma60": round(ma60, 2) if ma60 is not None else None,
            "ma20_val_yi": round((ma20_val or 0.0) / 1e8, 2),
            "rs60_pct": rs60,
            "ft_20d_lots": ft_20d_lots,
        }

        if close is not None and ma20 and ma60 and ma120 and close >= ma20 > ma60 > ma120:
            strong_bull.append(entry)
        else:
            lurking_watch.append(entry)

        # Top 5 月換股黃金版硬條件：均額 >= 1億、YoY >= 20%、3M>12M(或歷史未滿12期先保留並標註)、收>=60MA、RS60>0、20日法人買超
        if (
            close is not None
            and ma60 is not None
            and close >= ma60
            and (ma20_val or 0.0) >= 100_000_000
            and yoy_val >= 20.0
            and rs60 is not None
            and rs60 > 0
            and (len(insts) == 0 or ft_20d_lots > 0)
        ):
            yoy_cap = min(yoy_val, 150.0)
            rs60_cap = min(rs60, 60.0)
            gold_score = round(yoy_cap * 0.4 + (30.0 if is_12m_high else 0.0) + rs60_cap * 0.8, 1)
            top5_candidates.append(
                {
                    **entry,
                    "rs60_capped": round(rs60_cap, 1),
                    "rs60_was_capped": rs60 > 60.0,
                    "gold_score": gold_score,
                }
            )

    strong_bull.sort(key=lambda x: (1 if x["is_12m_high"] else 0, float(x.get("yoy_pct") or 0.0)), reverse=True)
    lurking_watch.sort(key=lambda x: (1 if x["is_12m_high"] else 0, float(x.get("yoy_pct") or 0.0)), reverse=True)
    top5_candidates.sort(key=lambda x: (x["gold_score"], x["yoy_pct"]), reverse=True)

    # 標記 Top 5 買進區 vs 6~8 名續抱緩衝帶 vs 9+ 觀察區
    held_top5 = {
        str(p["ticker"])
        for p in (current_holdings or [])
        if str(p.get("track") or "").upper() == "TOP5"
    }
    held_all = {str(p["ticker"]) for p in (current_holdings or [])}

    ranked_top5: List[Dict[str, Any]] = []
    for idx, c in enumerate(top5_candidates[:20], start=1):
        if idx <= 5:
            zone = "BUY_TOP5"
            zone_label = "🏆 Top 5 買進／續抱區"
        elif idx <= 8:
            zone = "BUFFER_6_8"
            zone_label = "🛡️ 6–8 名續抱緩衝帶"
        else:
            zone = "OUTSIDE"
            zone_label = "觀察區（跌出前 8）"
        ranked_top5.append(
            {
                **c,
                "rank": idx,
                "zone": zone,
                "zone_label": zone_label,
                "is_held": c["ticker"] in held_all,
                "is_held_top5": c["ticker"] in held_top5,
            }
        )

    # 產生本月換股對照建議（針對現有 track=TOP5 持股）
    cash_defense = regime.light_code in ("YELLOW", "RED")
    rebalance_actions: List[Dict[str, str]] = []
    top8_codes = {x["ticker"] for x in ranked_top5[:8]}
    if cash_defense:
        for tk in sorted(held_top5):
            rebalance_actions.append(
                {"ticker": tk, "action": "SELL_CASH", "reason": f"大盤轉 {regime.light_label}（破 60MA），全面轉現金空手防守"}
            )
    else:
        kept: List[str] = []
        for tk in sorted(held_top5):
            if tk in top8_codes:
                kept.append(tk)
                rk = next((x["rank"] for x in ranked_top5 if x["ticker"] == tk), 0)
                rebalance_actions.append(
                    {"ticker": tk, "action": "HOLD", "reason": f"仍在第 #{rk} 名（前 8 緩衝帶內），續抱省換手費"}
                )
            else:
                rebalance_actions.append(
                    {"ticker": tk, "action": "SELL", "reason": "跌出前 8 緩衝帶或條件不符，建議汰弱賣出"}
                )
        slots_needed = max(0, 5 - len(kept))
        for x in ranked_top5[:5]:
            if slots_needed <= 0:
                break
            if x["ticker"] not in kept:
                rebalance_actions.append(
                    {"ticker": x["ticker"], "action": "BUY", "reason": f"新晉第 #{x['rank']} 名（黃金分 {x['gold_score']}｜YoY {x['yoy_pct']:+.1f}%）"}
                )
                slots_needed -= 1

    return {
        "trade_date": latest_date,
        "latest_year_month": latest_ym,
        "market_regime": regime.to_dict(),
        "top5_gold": {
            "cash_defense": cash_defense,
            "status_label": (
                f"🚨 大盤破季線（{regime.light_label}）— 本月切現金空手防守"
                if cash_defense
                else f"🟢 大盤多頭綠燈（站穩 60MA）— 正常執行 Top 5 換股"
            ),
            "rule_summary": "評分 = min(YoY,150)×0.4 + 創12月高(+30) + min(RS60,60)×0.8｜進前 5 買、跌出前 8 緩衝帶才賣｜大盤破 60MA 全現金",
            "taiex_ret60_pct": taiex_ret60,
            "ranked": ranked_top5,
            "rebalance_actions": rebalance_actions,
        },
        "strong_bull": strong_bull[:20],
        "lurking_watch": lurking_watch[:20],
    }
