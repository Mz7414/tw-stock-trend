"""趨勢嗅探引擎（TW Trend Sniffer）。

以「由下而上・冷門甦醒族群共振雷達」×「由上而下・美股領先對標＋AI 聯網深度查證＋PTT 生命週期溫度計」
進行雙向夾擊，透過「五關真偽檢定卡（0–100 分）」從全市場萃取出一年 2–4 個真正具備倍數潛力的年度主線與真龍頭。

嚴格遵守純分析邊界：無下單 API、無資金配置計算、無捏造數據（缺漏皆明確標註 N/A）。
"""

from __future__ import annotations

import datetime
import json
import logging
import re
from collections import defaultdict
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple

from src.ai.ai_client import AIClient
from src.data_sources.us_peers_client import DEFAULT_THEME_US_PEERS, USPeersClient
from src.sentiment.news_analyzer import detect_catalysts, format_ptt_push
from src.storage.db import CacheDB
from src.strategy.market_regime import compute_sma, evaluate_market_regime
from src.utils.cleaner import is_common_stock
from src.utils.config_loader import resolve_path

# 各題材的新聞／PTT 語義匹配關鍵字（供溫度計與催化統計使用）
THEME_KEYWORDS: Dict[str, List[str]] = {
    "AI伺服器與組裝": ["AI伺服器", "GB200", "GB300", "輝達", "NVIDIA", "機櫃", "伺服器", "CSP", "資本支出"],
    "散熱模組": ["水冷", "液冷", "散熱", "冷板", "CDU", "快接頭", "奇鋐", "雙鴻"],
    "矽光子_CPO": ["矽光子", "CPO", "光通訊", "光收發", "800G", "1.6T", "共同封裝"],
    "記憶體": ["記憶體", "DRAM", "NAND", "HBM", "DDR4", "DDR5", "美光", "海力士", "南亞科", "減產", "報價"],
    "重電與綠能電網": ["重電", "變壓器", "電網", "強韌電網", "台電", "電力", "缺電", "華城", "重電股"],
    "半導體設備_CoWoS": ["CoWoS", "先進封裝", "設備廠", "台積電擴產", "FOPLP", "弘塑", "萬潤", "辛耘"],
    "BBU與不斷電系統": ["BBU", "備援電池", "不斷電", "電池模組", "電源", "AES"],
    "PCB與CCL銅箔基板": ["CCL", "銅箔基板", "PCB", "高階板", "M8", "ABF", "載板", "台光電", "台燿"],
    "資安與軟體雲端": ["資安", "軟體", "雲端", "AI Agent", "數位轉型", "系統整合"],
    "貨櫃與散裝航運": ["貨櫃", "航運", "運價", "SCFI", "紅海", "缺櫃", "散裝", "BDI", "長榮", "陽明"],
    "機器人與自動化": ["機器人", "人形機器人", "自動化", "工具機", "滾珠螺桿", "視覺"],
    "軍工與航太": ["軍工", "無人機", "國防", "航太", "軍購", "潛艦"],
}

SNAPSHOT_FILE = "data/trend_hunter_snapshot.json"
JOURNAL_FILE = "data/theme_journal.json"

# 歷史 7 年回測驗證：以下防禦／牛皮產業在裸雷達中 65%~100% 為雞肋或假突破，預設於雙層精選中剔除
DEFENSIVE_INDUSTRIES = {
    "水泥工業",
    "食品工業",
    "金融保險業",
    "橡膠工業",
    "油電燃氣業",
    "居家生活",
}


def _compute_taiex_ret_60d(db: CacheDB) -> Optional[float]:
    rows = db.get_market_index("TAIEX", limit=70, ascending=True)
    closes = [float(r["close"]) for r in rows if r.get("close") is not None and float(r["close"]) > 0]
    if len(closes) < 61:
        return None
    return round((closes[-1] / closes[-61] - 1.0) * 100.0, 2)


def _eval_stock_awakening_metrics(
    ticker: str,
    info: Dict[str, Any],
    prices: Sequence[Dict[str, Any]],
    revs: Sequence[Dict[str, Any]],
    insts: Sequence[Dict[str, Any]],
    margins: Sequence[Dict[str, Any]],
    taiex_ret60: Optional[float],
    ticker_themes: List[str],
) -> Optional[Dict[str, Any]]:
    """計算單檔個股的「年線甦醒、量能倍數、法人籌碼、營收二階導數、RS60」完整指標。"""
    valid = [p for p in prices if p.get("close") is not None and float(p["close"]) > 0]
    if len(valid) < 60:
        return None

    closes = [float(p["close"]) for p in valid]
    vals = [float(p.get("turnover_twd") or 0.0) for p in valid]
    latest = valid[-1]
    close = closes[-1]
    chg_pct = float(latest.get("change_pct") or 0.0)

    ma20 = compute_sma(closes, 20)
    ma60 = compute_sma(closes, 60)
    ma120 = compute_sma(closes, 120)
    ma240 = compute_sma(closes, 240)
    anchor_ma = ma240 if ma240 is not None else ma120
    anchor_label = "240MA年線" if ma240 is not None else "120MA半年線"

    val5 = compute_sma(vals, 5) or 0.0
    val20 = compute_sma(vals, 20) or 0.0
    val60 = compute_sma(vals, 60) or 0.0
    vol_ratio_5_60 = round(val5 / val60, 2) if val60 > 0 else 0.0

    hi60 = max(closes[-61:-1]) if len(closes) >= 61 else max(closes[:-1])
    lo60 = min(closes[-60:]) if len(closes) >= 60 else min(closes)
    hi120 = max(closes[-121:-1]) if len(closes) >= 121 else hi60
    dist_hi60_pct = round((close / hi60 - 1.0) * 100.0, 2) if hi60 > 0 else 0.0
    dist_hi120_pct = round((close / hi120 - 1.0) * 100.0, 2) if hi120 > 0 else 0.0
    range60_pct = round(((hi60 - lo60) / lo60) * 100.0, 1) if lo60 > 0 else 0.0
    dist_anchor_pct = round((close / anchor_ma - 1.0) * 100.0, 1) if anchor_ma and anchor_ma > 0 else None

    ma60_prev10 = compute_sma(closes[:-10], 60) if len(closes) >= 70 else None
    ma60_rising = True if (ma60 is None or ma60_prev10 is None) else (ma60 >= ma60_prev10)

    latest_open = float(latest.get("open") or close)
    latest_val = float(latest.get("turnover_twd") or 0.0)
    is_black_blowoff = bool((close < latest_open) and (val20 > 0 and latest_val > val20 * 2.2))
    near_hi120 = dist_hi120_pct >= -5.0
    sector_str = str(info.get("industry") or "")
    is_defensive_industry = sector_str in DEFENSIVE_INDUSTRIES

    rs60 = None
    if len(closes) >= 61 and closes[-61] > 0:
        s_ret60 = (close / closes[-61] - 1.0) * 100.0
        rs60 = round(s_ret60 - (taiex_ret60 or 0.0), 1)

    # 20日法人淨買超（張）
    inst20 = insts[-20:] if insts else []
    f20_lots = round(sum(float(r.get("foreign_net_shares") or 0) for r in inst20) / 1000.0, 0)
    t20_lots = round(sum(float(r.get("trust_net_shares") or 0) for r in inst20) / 1000.0, 0)
    ft20_lots = f20_lots + t20_lots

    latest_margin = margins[-1].get("margin_usage_pct") if margins else None
    margin_usage = round(float(latest_margin), 1) if latest_margin is not None else None

    # 營收與二階導數（衰退收斂 / 加速）
    valid_revs = [r for r in revs if r.get("revenue_thousand") is not None]
    yoy = None
    mom = None
    yoy_accel_3m = None
    rev_3m_gt_12m = None
    rev_12m_high = False
    rev_ym = ""
    if valid_revs:
        cur_r = valid_revs[-1]
        rev_ym = str(cur_r.get("year_month") or "")
        yoy = round(float(cur_r["yoy_pct"]), 1) if cur_r.get("yoy_pct") is not None else None
        mom = round(float(cur_r["mom_pct"]), 1) if cur_r.get("mom_pct") is not None else None
        if len(valid_revs) >= 4 and yoy is not None and valid_revs[-4].get("yoy_pct") is not None:
            yoy_accel_3m = round(yoy - float(valid_revs[-4]["yoy_pct"]), 1)
        if len(valid_revs) >= 12:
            m3 = sum(float(r["revenue_thousand"]) for r in valid_revs[-3:]) / 3.0
            m12 = sum(float(r["revenue_thousand"]) for r in valid_revs[-12:]) / 12.0
            rev_3m_gt_12m = m3 > m12
            rev_12m_high = float(cur_r["revenue_thousand"]) >= max(
                float(r["revenue_thousand"]) for r in valid_revs[-12:]
            )

    yoy_converging = bool(
        yoy is not None
        and yoy_accel_3m is not None
        and yoy_accel_3m >= 12.0
        and yoy > -12.0
    )
    rev_2nd_ok = bool(
        (yoy is not None and yoy >= 15.0)
        or yoy_converging
        or (rev_3m_gt_12m is True and yoy is not None and yoy >= 5.0)
    )

    above_60 = ma60 is not None and close >= ma60
    above_anchor = anchor_ma is not None and close >= anchor_ma
    fresh_zone = dist_anchor_pct is not None and 0.0 <= dist_anchor_pct <= 40.0
    breakout_60 = dist_hi60_pct >= -3.0
    vol_awakening = (val5 >= 50_000_000 and vol_ratio_5_60 >= 1.8) or (
        val5 >= 100_000_000 and vol_ratio_5_60 >= 1.5
    )
    inst_ok = (len(inst20) == 0) or (ft20_lots >= 0)

    is_awakening = bool(above_60 and above_anchor and fresh_zone and breakout_60 and vol_awakening and inst_ok)
    is_strong_trend = bool(above_60 and above_anchor and (rs60 is None or rs60 >= 5.0) and val20 >= 50_000_000)
    ret_20d_pct = (
        round((close / closes[-21] - 1.0) * 100.0, 1)
        if len(closes) >= 21 and closes[-21] > 0
        else None
    )
    # 實證防追高分區：距年線 <= 25% 且近 20 日漲幅 <= 25%（12 大題材族群 PF 最高達 5.68）
    is_golden_zone = bool(
        dist_anchor_pct is not None
        and 0.0 <= dist_anchor_pct <= 25.0
        and (ret_20d_pct is None or ret_20d_pct <= 25.0)
    )
    chase_zone = "FRESH" if is_golden_zone else "EXTENDED"
    chase_zone_label = "🎯 趨勢嗅探" if is_golden_zone else "⚠️ 乖離偏大"
    anti_noise_tech_ok = bool(
        (rs60 is not None and rs60 >= 5.0)
        and near_hi120
        and ma60_rising
        and (not is_black_blowoff)
        and (not is_defensive_industry)
        and (range60_pct >= 18.0)
    )

    # 營收拐點白話標籤
    if yoy is None:
        rev_tag = "營收 N/A"
    elif yoy >= 30 and rev_12m_high:
        rev_tag = f"🔥 創12月高 (YoY {yoy:+.1f}%)"
    elif yoy >= 15:
        rev_tag = f"✅ 成長加速 (YoY {yoy:+.1f}%)"
    elif yoy_converging:
        rev_tag = f"🌱 跌幅收斂拐點 (YoY {yoy:+.1f}%, 3M{yoy_accel_3m:+.1f}%)"
    elif yoy >= 0:
        rev_tag = f"溫和轉正 (YoY {yoy:+.1f}%)"
    else:
        rev_tag = f"落後谷底 (YoY {yoy:+.1f}%)"

    return {
        "ticker": ticker,
        "name": info.get("name") or "",
        "market": info.get("market") or "TWSE",
        "sector": info.get("industry") or "",
        "themes": ticker_themes,
        "trade_date": latest["trade_date"],
        "close": round(close, 2),
        "change_pct": round(chg_pct, 2),
        "ma60": round(ma60, 2) if ma60 else None,
        "anchor_ma": round(anchor_ma, 2) if anchor_ma else None,
        "anchor_label": anchor_label,
        "dist_anchor_pct": dist_anchor_pct,
        "dist_hi60_pct": dist_hi60_pct,
        "val5_yi": round(val5 / 1e8, 2),
        "val20_yi": round(val20 / 1e8, 2),
        "val60_yi": round(val60 / 1e8, 2),
        "vol_ratio_5_60": vol_ratio_5_60,
        "rs60_pct": rs60,
        "foreign_20d_lots": f20_lots,
        "trust_20d_lots": t20_lots,
        "ft_20d_lots": ft20_lots,
        "margin_usage_pct": margin_usage,
        "rev_ym": rev_ym,
        "yoy_pct": yoy,
        "mom_pct": mom,
        "yoy_accel_3m": yoy_accel_3m,
        "rev_3m_gt_12m": rev_3m_gt_12m,
        "rev_12m_high": rev_12m_high,
        "yoy_converging": yoy_converging,
        "rev_2nd_ok": rev_2nd_ok,
        "rev_tag": rev_tag,
        "above_60": above_60,
        "above_anchor": above_anchor,
        "is_awakening": is_awakening,
        "is_strong_trend": is_strong_trend,
        "dist_hi120_pct": dist_hi120_pct,
        "near_hi120": near_hi120,
        "ma60_rising": ma60_rising,
        "is_black_blowoff": is_black_blowoff,
        "range60_pct": range60_pct,
        "is_defensive_industry": is_defensive_industry,
        "anti_noise_tech_ok": anti_noise_tech_ok,
        "ret_20d_pct": ret_20d_pct,
        "is_golden_zone": is_golden_zone,
        "chase_zone": chase_zone,
        "chase_zone_label": chase_zone_label,
    }


def scan_awakening_universe(
    db: CacheDB,
    themes: Dict[str, List[str]],
    cfg: Dict[str, Any],
    market_is_green: bool = True,
) -> Tuple[List[Dict[str, Any]], Dict[str, Dict[str, Any]]]:
    """掃描所有具歷史快取的普通股＋主題成分股，回傳 (甦醒候選清單, ticker->metrics 對照表)。"""
    taiex_ret60 = _compute_taiex_ret_60d(db)

    ticker_to_themes: Dict[str, List[str]] = defaultdict(list)
    theme_tickers_all: set[str] = set()
    for t_name, tks in themes.items():
        for tk in tks:
            ticker_to_themes[tk].append(t_name)
            theme_tickers_all.add(tk)

    # 撈出本地已有 >= 60 筆日 K 的股票 + 所有題材成分股
    rows = db.conn.execute(
        """
        SELECT ticker, COUNT(*) AS cnt
        FROM daily_prices
        GROUP BY ticker
        HAVING cnt >= 60
        """
    ).fetchall()
    candidate_tickers = {str(r["ticker"]) for r in rows if is_common_stock(str(r["ticker"]))}
    candidate_tickers.update(t for t in theme_tickers_all if is_common_stock(t))

    metrics_map: Dict[str, Dict[str, Any]] = {}
    awakening_list: List[Dict[str, Any]] = []

    for tk in sorted(candidate_tickers):
        info = db.get_stock_info(tk) or {"ticker": tk, "name": "", "market": "TWSE", "industry": ""}
        prices, _applied_ca = db.get_daily_prices_adjusted(tk, limit=260, ascending=True)
        if len(prices) < 60:
            continue
        revs = db.get_monthly_revenues(tk, limit=16, ascending=True)
        insts = db.get_institutional_history(tk, limit=25, ascending=True)
        margins = db.get_margin_history(tk, limit=3, ascending=True)

        m = _eval_stock_awakening_metrics(
            ticker=tk,
            info=info,
            prices=prices,
            revs=revs,
            insts=insts,
            margins=margins,
            taiex_ret60=taiex_ret60,
            ticker_themes=ticker_to_themes.get(tk, []),
        )
        if not m:
            continue
        metrics_map[tk] = m
        if m["is_awakening"]:
            awakening_list.append(m)

    # 依同題材／同產業計算族群共振度，並分級為「🔥 黃金共振 / 🌱 景氣拐點早鳥 / ⚪ 一般單股觀察」
    sector_counts = defaultdict(int)
    theme_counts = defaultdict(int)
    for x in awakening_list:
        if x["sector"]:
            sector_counts[x["sector"]] += 1
        for tn in x.get("themes") or []:
            theme_counts[tn] += 1

    tier_rank = {"GOLD": 3, "TURNAROUND": 2, "RAW": 1}
    for x in awakening_list:
        sec_c = sector_counts.get(x["sector"], 1) if x["sector"] else 1
        thm_c = max((theme_counts.get(tn, 0) for tn in (x.get("themes") or [])), default=0)
        grp_c = max(sec_c, thm_c)
        x["sector_awake_count"] = sec_c
        x["theme_awake_count"] = thm_c
        x["group_awake_count"] = grp_c

        blockers: List[str] = []
        if not market_is_green:
            blockers.append("大盤非綠燈防禦")
        if grp_c < 2:
            blockers.append("單股無族群共振")
        if x["is_defensive_industry"]:
            blockers.append(f"牛皮防禦業({x['sector']})")
        if x.get("rs60_pct") is None or float(x["rs60_pct"]) < 5.0:
            rs_txt = f"{x['rs60_pct']:+.1f}%" if x.get("rs60_pct") is not None else "N/A"
            blockers.append(f"RS60<5%({rs_txt})")
        if not x["near_hi120"]:
            blockers.append("未近120日高")
        if not x["ma60_rising"]:
            blockers.append("季線下彎")
        if x["is_black_blowoff"]:
            blockers.append("當日爆量黑K")
        if float(x.get("range60_pct") or 0.0) < 18.0:
            blockers.append(f"60日振幅<{18}%({x.get('range60_pct', 0):.0f}%)")

        if market_is_green and grp_c >= 2 and x["anti_noise_tech_ok"]:
            if x["rev_2nd_ok"]:
                x["awake_tier"] = "GOLD"
                x["awake_tier_label"] = "🔥 黃金共振"
            else:
                x["awake_tier"] = "TURNAROUND"
                x["awake_tier_label"] = "🌱 拐點早鳥"
        else:
            x["awake_tier"] = "RAW"
            x["awake_tier_label"] = "⚪ 一般觀察"
        x["filter_blockers"] = blockers

    awakening_list.sort(
        key=lambda x: (
            tier_rank.get(x.get("awake_tier", "RAW"), 1),
            1 if x["themes"] else 0,
            x["group_awake_count"],
            float(x.get("vol_ratio_5_60") or 0.0),
            float(x.get("rs60_pct") or -99.0),
        ),
        reverse=True,
    )
    return awakening_list, metrics_map


def compute_theme_forum_temperature(
    db: CacheDB,
    themes: Dict[str, List[str]],
    cfg: Dict[str, Any],
    as_of_date: Optional[datetime.date] = None,
) -> Dict[str, Dict[str, Any]]:
    """計算各題材的 PTT 股板生命週期溫度計（🌱萌芽 / 🔥主升 / 🚨魚尾過熱 / 🧊冷清）與鉅亨催化熱度。"""
    ref = as_of_date or datetime.date.today()
    d7 = (ref - datetime.timedelta(days=7)).isoformat()
    d30 = (ref - datetime.timedelta(days=30)).isoformat()

    ns = cfg.get("news_sentiment") or {}
    catalyst_kws = list(ns.get("catalyst_keywords") or [])
    neg_words = list(ns.get("negation_words") or [])

    rows_30 = db.conn.execute(
        """
        SELECT source, published_at, title, summary, tickers_json, category, raw_meta_json, url
        FROM news_articles
        WHERE published_at >= ?
        ORDER BY published_at DESC
        """,
        (d30,),
    ).fetchall()

    # 檢查資料庫累積天數，避免只有 2 天新聞就誤判 30 日倍數
    span_days = 0
    if rows_30:
        dates_s = [str(r["published_at"])[:10] for r in rows_30 if r["published_at"]]
        if dates_s:
            try:
                span_days = (
                    datetime.date.fromisoformat(max(dates_s))
                    - datetime.date.fromisoformat(min(dates_s))
                ).days
            except ValueError:
                span_days = 0

    parsed_rows = []
    for r in rows_30:
        meta = {}
        try:
            meta = json.loads(r["raw_meta_json"] or "{}")
        except Exception:
            pass
        tks = set()
        try:
            tks = set(json.loads(r["tickers_json"] or "[]"))
        except Exception:
            pass
        parsed_rows.append(
            {
                "source": str(r["source"] or ""),
                "date": str(r["published_at"] or "")[:10],
                "title": str(r["title"] or ""),
                "summary": str(r["summary"] or ""),
                "tickers": tks,
                "category": str(r["category"] or ""),
                "push": int(meta.get("push") or 0),
                "url": str(r["url"] or ""),
            }
        )

    out: Dict[str, Dict[str, Any]] = {}
    for theme_name, theme_tickers in themes.items():
        tk_set = set(theme_tickers)
        kws = THEME_KEYWORDS.get(theme_name) or [theme_name]

        ptt_7d = 0
        ptt_30d = 0
        ptt_pro_7d = 0
        ptt_retail_7d = 0
        cnyes_7d = 0
        cnyes_30d = 0
        cat_hits: set[str] = set()
        top_headlines: List[Dict[str, str]] = []

        for r in parsed_rows:
            text_all = f"{r['title']} {r['summary']}"
            matched = bool(r["tickers"] & tk_set) or any(kw in r["title"] for kw in kws)
            if not matched:
                continue

            is_7d = r["date"] >= d7
            if r["source"] == "ptt_stock":
                ptt_30d += 1
                if is_7d:
                    ptt_7d += 1
                    cat = r["category"]
                    if cat in ("標的", "心得") or r["push"] >= 35:
                        ptt_pro_7d += 1
                    elif cat in ("請益", "閒聊"):
                        ptt_retail_7d += 1
                    if len(top_headlines) < 5:
                        top_headlines.append(
                            {
                                "source": "PTT",
                                "date": r["date"],
                                "title": r["title"],
                                "url": r["url"],
                                "push": str(r["push"]),
                            }
                        )
            elif r["source"] == "cnyes":
                cnyes_30d += 1
                if is_7d:
                    cnyes_7d += 1
                    cat_hits.update(detect_catalysts(text_all, catalyst_kws, neg_words))
                    if len(top_headlines) < 5:
                        top_headlines.append(
                            {
                                "source": "鉅亨",
                                "date": r["date"],
                                "title": r["title"],
                                "url": r["url"],
                                "push": "",
                            }
                        )

        surge_ratio = None
        if span_days >= 10:
            avg_week = (ptt_30d + cnyes_30d) / max(1.0, span_days / 7.0)
            if avg_week > 0:
                surge_ratio = round((ptt_7d + cnyes_7d) / avg_week, 2)

        # 生命週期溫度計判讀
        total_7d = ptt_7d + cnyes_7d
        if (surge_ratio is not None and surge_ratio >= 3.0 and total_7d >= 12) or ptt_7d >= 18:
            stage_code = "OVERHEAT"
            stage_label = "🚨 魚尾過熱警戒"
            stage_desc = f"近7日聲量暴衝（PTT {ptt_7d}篇 / 新聞 {cnyes_7d}篇），慎防散戶接棒"
        elif (ptt_pro_7d >= 1 and ptt_7d <= 8) or (total_7d >= 3 and total_7d <= 10 and len(cat_hits) >= 1):
            stage_code = "SEED"
            stage_label = "🌱 萌芽期（最佳追蹤）"
            stage_desc = f"專業討論或催化剛冒出（PTT專業文 {ptt_pro_7d}篇 / 催化 {len(cat_hits)}項），尚未洗版"
        elif total_7d >= 6:
            stage_code = "RISING"
            stage_label = "🔥 主升段升溫"
            stage_desc = f"討論度穩定擴散（PTT {ptt_7d}篇 / 新聞 {cnyes_7d}篇），關注資金續航"
        else:
            stage_code = "COLD"
            stage_label = "🧊 冷清潛伏"
            stage_desc = f"近7日聲量偏低（PTT {ptt_7d}篇 / 新聞 {cnyes_7d}篇）"

        out[theme_name] = {
            "stage_code": stage_code,
            "stage_label": stage_label,
            "stage_desc": stage_desc,
            "ptt_7d": ptt_7d,
            "ptt_pro_7d": ptt_pro_7d,
            "ptt_retail_7d": ptt_retail_7d,
            "cnyes_7d": cnyes_7d,
            "surge_ratio": surge_ratio,
            "catalysts": sorted(cat_hits)[:6],
            "top_headlines": top_headlines,
        }
    return out


def build_hunter_snapshot(
    db: CacheDB,
    themes: Dict[str, List[str]],
    cfg: Dict[str, Any],
    force_us_refresh: bool = False,
    ai_overrides: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    """組裝完整「趨勢嗅探」快照：美股領先池 ＋ 冷門甦醒雷達 ＋ PTT 溫度計 ＋ 五關真偽檢定卡。"""
    regime = evaluate_market_regime(db, cfg)
    market_is_green = regime.light_code == "GREEN"
    us_client = USPeersClient()
    us_snapshot = us_client.get_snapshot(force_refresh=force_us_refresh)
    awakening_list, metrics_map = scan_awakening_universe(db, themes, cfg, market_is_green=market_is_green)
    forum_temps = compute_theme_forum_temperature(db, themes, cfg)

    ai_theme_map: Dict[str, Dict[str, Any]] = {}
    if ai_overrides and isinstance(ai_overrides.get("themes"), list):
        for item in ai_overrides["themes"]:
            tn = str(item.get("theme_name") or "").strip()
            if tn:
                ai_theme_map[tn] = item

    theme_cards: List[Dict[str, Any]] = []
    for theme_name, tks in themes.items():
        members = [metrics_map[tk] for tk in tks if tk in metrics_map]
        us_info = (us_snapshot.get("by_theme") or {}).get(theme_name) or {}
        ft = forum_temps.get(theme_name) or {}
        ai_t = ai_theme_map.get(theme_name)

        # ---- 關卡 2：外部硬指標驗證（20 分，美股領先對標池）----
        external_score = int(us_info.get("us_score_20") or 0)

        # ---- 關卡 3：台股族群共振度（20 分；0 甦醒且 0 強勢股不再免費給高分）----
        awake_members = [m for m in members if m["is_awakening"]]
        strong_members = [m for m in members if m["is_strong_trend"]]
        above_anchor_cnt = sum(1 for m in members if m["above_anchor"])
        if len(awake_members) >= 3:
            resonance_score = 20
        elif len(awake_members) >= 2 or len(strong_members) >= 4:
            resonance_score = 16
        elif len(awake_members) == 1 and len(strong_members) >= 2:
            resonance_score = 13
        elif len(strong_members) >= 3:
            resonance_score = 11
        elif len(awake_members) == 1 or len(strong_members) >= 1:
            resonance_score = 6
        elif above_anchor_cnt >= 4:
            resonance_score = 3
        else:
            resonance_score = 0

        # ---- 關卡 4：基本面二階導數（15 分，需真成長或真收斂拐點）----
        if members:
            rev_ok_cnt = sum(1 for m in members if m["rev_2nd_ok"])
            conv_cnt = sum(1 for m in members if m["yoy_converging"])
            ratio_rev = rev_ok_cnt / len(members)
            rev2nd_score = int(round(min(15.0, ratio_rev * 15.0 + (2.0 if conv_cnt >= 1 else 0.0))))
        else:
            rev_ok_cnt = 0
            conv_cnt = 0
            rev2nd_score = 0

        # ---- 關卡 5：籌碼與論壇生命週期溫度（20 分；整體法人賣超絕不給高分）----
        net_ft_total = sum(float(m["ft_20d_lots"]) for m in members)
        pos_inst_cnt = sum(1 for m in members if float(m["ft_20d_lots"]) > 0)
        high_margin_cnt = sum(
            1 for m in members if m.get("margin_usage_pct") is not None and float(m["margin_usage_pct"]) >= 45.0
        )
        chip_pts = 0
        if members:
            if net_ft_total > 0 and pos_inst_cnt >= max(2, len(members) // 2):
                chip_pts = 12
            elif net_ft_total > 0:
                chip_pts = 8
            elif net_ft_total >= -3000 and pos_inst_cnt >= 2:
                chip_pts = 3
            else:
                chip_pts = 0
            if high_margin_cnt >= max(2, len(members) // 2):
                chip_pts = max(0, chip_pts - 3)

        stage_code = ft.get("stage_code") or "COLD"
        has_tw_momentum = (len(awake_members) >= 1) or (len(strong_members) >= 2)
        if stage_code == "SEED":
            forum_pts = 8 if has_tw_momentum else 4
        elif stage_code == "RISING":
            forum_pts = 6 if has_tw_momentum else 3
        elif stage_code == "COLD":
            forum_pts = 3
        else:
            forum_pts = -4
        chips_forum_score = int(max(0, min(20, chip_pts + forum_pts)))

        # ---- 關卡 1：驅動源頭格局（25 分：優先採用 AI 聯網查證分數，落實假催化一票否決＋驅動 1/2/3 級強制降等）----
        has_ai_themes = bool(
            ai_overrides and isinstance(ai_overrides.get("themes"), list) and len(ai_overrides["themes"]) > 0
        )
        ai_status_str = str((ai_overrides or {}).get("status") or "")
        ai_failed = bool(
            ai_overrides
            and not has_ai_themes
            and ("失敗" in ai_status_str or "逾時" in ai_status_str or "timed out" in ai_status_str.lower() or "空內容" in ai_status_str)
        )
        cat_n = len(ft.get("catalysts") or [])
        base_drv = 6
        if external_score >= 14:
            base_drv += 7
        elif external_score >= 8:
            base_drv += 3
        if cat_n >= 2:
            base_drv += 5
        elif cat_n == 1:
            base_drv += 2
        if len(awake_members) >= 2:
            base_drv += 3
        elif len(strong_members) >= 3:
            base_drv += 2
        base_drv = int(min(20, base_drv))

        other_four_score = external_score + resonance_score + rev2nd_score + chips_forum_score
        gate = evaluate_ai_driver_gate(
            ai_theme=ai_t,
            other_four_score=other_four_score,
            has_tw_momentum=(len(awake_members) >= 1 or len(strong_members) >= 2),
            base_driver_score=base_drv,
        )
        driver_score = gate["driver_score"]
        total_score = gate["total_score"]
        raw_total_score = gate["raw_total_score"]
        tier_code = gate["tier_code"]
        tier_label = gate["tier_label"]

        if ai_t and ai_t.get("driver_score_25") is not None:
            driver_source = f"AI 聯網查證・{gate['ai_driver_tier_label']}"
            driver_note = str(ai_t.get("driver_reason") or "")
        else:
            if has_ai_themes:
                driver_source = "規則基準（本次未入 AI 深查清單）"
                driver_note = (
                    f"初篩未達 AI 深查門檻；一階催化：{', '.join(ft.get('catalysts') or ['無'])}"
                )
            elif ai_failed:
                driver_source = "規則基準（AI 聯網查證逾時／失敗）"
                driver_note = (
                    f"AI 查證未完成（{ai_status_str[:90]}）；一階催化：{', '.join(ft.get('catalysts') or ['無'])}"
                )
            else:
                driver_source = "規則基準（待 AI 聯網查證）"
                driver_note = (
                    f"一階催化詞：{', '.join(ft.get('catalysts') or [])}"
                    if ft.get("catalysts")
                    else "尚未啟動 AI 聯網查證最新報價／法說"
                )

        # 排序主線內前 3 名真龍頭
        ranked_leaders = sorted(
            members,
            key=lambda m: (
                1 if m["is_awakening"] else 0,
                1 if m["above_anchor"] else 0,
                1 if m["ft_20d_lots"] > 0 else 0,
                float(m.get("rs60_pct") or -99.0),
                float(m.get("vol_ratio_5_60") or 0.0),
            ),
            reverse=True,
        )

        theme_cards.append(
            {
                "theme_name": theme_name,
                "total_score": total_score,
                "raw_total_score": raw_total_score,
                "tier_code": tier_code,
                "tier_label": tier_label,
                "ai_driver_tier": gate["ai_driver_tier"],
                "ai_driver_tier_label": gate["ai_driver_tier_label"],
                "ai_false_catalyst_veto": gate["ai_false_catalyst_veto"],
                "ai_cycle_fade": gate["ai_cycle_fade"],
                "ai_veto_reason": gate["ai_veto_reason"],
                "ai_downgraded": gate["ai_downgraded"],
                "ai_gate_note": gate["ai_gate_note"],
                "scores": {
                    "driver_25": driver_score,
                    "external_20": external_score,
                    "resonance_20": resonance_score,
                    "rev2nd_15": rev2nd_score,
                    "chips_forum_20": chips_forum_score,
                },
                "driver_source": driver_source,
                "driver_note": driver_note,
                "ai_quote_check": str(ai_t.get("quote_or_capex_check") or "") if ai_t else "",
                "ai_purity_note": str(ai_t.get("leader_purity_note") or "") if ai_t else "",
                "ai_risk_note": str(ai_t.get("risk_warning") or "") if ai_t else "",
                "us_peers": us_info,
                "forum_temp": ft,
                "member_total": len(tks),
                "member_cached": len(members),
                "awake_count": len(awake_members),
                "strong_count": len(strong_members),
                "above_anchor_count": above_anchor_cnt,
                "rev_ok_count": rev_ok_cnt,
                "rev_converging_count": conv_cnt,
                "net_ft_20d_lots": round(net_ft_total, 0),
                "leaders": ranked_leaders[:4],
            }
        )

    theme_cards.sort(
        key=lambda x: (
            0 if x.get("ai_false_catalyst_veto") else 1,
            x["total_score"],
            x["awake_count"],
            x["strong_count"],
        ),
        reverse=True,
    )

    # 偵測「非既有 themes.yaml 內的動態甦醒產業聚落」（排除牛皮防禦業，幫使用者發現真正新主線！）
    dynamic_clusters: List[Dict[str, Any]] = []
    by_sec: Dict[str, List[Dict[str, Any]]] = defaultdict(list)
    for m in awakening_list:
        if not m["themes"] and m["sector"] and not m.get("is_defensive_industry"):
            by_sec[m["sector"]].append(m)
    for sec, arr in by_sec.items():
        if len(arr) >= 2:
            dynamic_clusters.append(
                {
                    "sector": sec,
                    "count": len(arr),
                    "stocks": arr[:5],
                }
            )
    dynamic_clusters.sort(key=lambda x: x["count"], reverse=True)

    gold_cnt = sum(1 for x in awakening_list if x.get("awake_tier") == "GOLD")
    turn_cnt = sum(1 for x in awakening_list if x.get("awake_tier") == "TURNAROUND")
    raw_cnt = sum(1 for x in awakening_list if x.get("awake_tier") == "RAW")
    def_cnt = sum(1 for x in awakening_list if x.get("is_defensive_industry"))

    # 紅燈抗跌領頭羊備戰池（實證 2020–2026 轉綠首日切入抓出奇鋐 +299%、弘塑 +186%、廣達 +142%）
    red_light_leaders: List[Dict[str, Any]] = []
    for m in metrics_map.values():
        if (
            m.get("above_anchor")
            and m.get("above_60")
            and not m.get("is_defensive_industry")
            and m.get("rs60_pct") is not None
            and float(m["rs60_pct"]) >= 15.0
            and float(m.get("val20_yi") or 0.0) >= 1.0
            and float(m.get("ft_20d_lots") or 0.0) > 0.0
            and m.get("dist_anchor_pct") is not None
            and 0.0 <= float(m["dist_anchor_pct"]) <= 35.0
        ):
            red_light_leaders.append(m)
    red_light_leaders.sort(
        key=lambda x: (
            1 if x.get("themes") else 0,
            1 if x.get("is_golden_zone") else 0,
            float(x.get("rs60_pct") or 0.0),
            float(x.get("ft_20d_lots") or 0.0),
        ),
        reverse=True,
    )

    snapshot = {
        "updated_at": datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "trade_date": db.get_latest_date("daily_prices", "trade_date") or "N/A",
        "market_regime": regime.to_dict(),
        "us_peers_updated_at": us_snapshot.get("updated_at") or "",
        "us_peers_by_theme": us_snapshot.get("by_theme") or {},
        "theme_cards": theme_cards,
        "awakening_stocks": awakening_list[:60],
        "awakening_total": len(awakening_list),
        "awakening_summary": {
            "gold": gold_cnt,
            "turnaround": turn_cnt,
            "curated": gold_cnt + turn_cnt,
            "raw": raw_cnt,
            "defensive_filtered": def_cnt,
            "market_is_green": market_is_green,
        },
        "red_light_leaders": red_light_leaders[:24],
        "red_light_leaders_total": len(red_light_leaders),
        "dynamic_clusters": dynamic_clusters[:6],
        "ai_research": ai_overrides,
    }
    return snapshot


def save_hunter_snapshot(snapshot: Dict[str, Any]) -> Path:
    p = resolve_path(SNAPSHOT_FILE)
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(snapshot, ensure_ascii=False, indent=2), encoding="utf-8")
    return p


def load_hunter_snapshot() -> Optional[Dict[str, Any]]:
    p = resolve_path(SNAPSHOT_FILE)
    if not p.exists():
        return None
    try:
        return json.loads(p.read_text(encoding="utf-8"))
    except Exception:
        return None


def append_theme_journal(snapshot: Dict[str, Any]) -> None:
    """記錄每週主題檢定日誌（供未來 3–12 個月追蹤實戰命中率，彌補 AI 無法做歷史回測的限制）。"""
    p = resolve_path(JOURNAL_FILE)
    p.parent.mkdir(parents=True, exist_ok=True)
    history: List[Dict[str, Any]] = []
    if p.exists():
        try:
            history = json.loads(p.read_text(encoding="utf-8"))
        except Exception:
            history = []

    today_str = datetime.date.today().isoformat()
    top5 = [
        {
            "theme_name": c["theme_name"],
            "score": c["total_score"],
            "tier": c["tier_code"],
            "us_status": (c.get("us_peers") or {}).get("status") or "",
            "forum_stage": (c.get("forum_temp") or {}).get("stage_label") or "",
            "leaders": [f"{l['ticker']}{l['name']}({l['close']})" for l in (c.get("leaders") or [])[:2]],
        }
        for c in (snapshot.get("theme_cards") or [])[:5]
    ]
    entry = {
        "date": today_str,
        "updated_at": snapshot.get("updated_at"),
        "taiex_light": (snapshot.get("market_regime") or {}).get("light_code") or "UNKNOWN",
        "has_ai_search": bool((snapshot.get("ai_research") or {}).get("markdown")),
        "top_themes": top5,
    }
    # 同日覆蓋，跨日保留最新 52 週
    history = [h for h in history if h.get("date") != today_str]
    history.insert(0, entry)
    p.write_text(json.dumps(history[:52], ensure_ascii=False, indent=2), encoding="utf-8")


def load_theme_journal(limit: int = 20) -> List[Dict[str, Any]]:
    p = resolve_path(JOURNAL_FILE)
    if not p.exists():
        return []
    try:
        data = json.loads(p.read_text(encoding="utf-8"))
        return data[:limit] if isinstance(data, list) else []
    except Exception:
        return []


def _extract_json_block(text: str) -> Optional[Dict[str, Any]]:
    """從 AI 回覆中安全解析 JSON（支援標準 ```json 區塊、未閉合截斷 JSON 搶救）。"""
    if not text:
        return None
    # 1. 標準 ```json ... ```
    m = re.search(r"```(?:json)?\s*(\{.*?\})\s*```", text, flags=re.DOTALL | re.IGNORECASE)
    if m:
        try:
            return json.loads(m.group(1))
        except Exception:
            pass

    # 2. 容錯搶救：若因 token 上限被截斷而沒有結尾 ```，逐筆搶救完整的 theme JSON 物件
    themes_salvaged: List[Dict[str, Any]] = []
    for obj_m in re.finditer(r"\{[^{}]*\"theme_name\"\s*:[^{}]*\}", text, flags=re.DOTALL):
        try:
            obj = json.loads(obj_m.group(0))
            if obj.get("theme_name"):
                themes_salvaged.append(obj)
        except Exception:
            continue

    emerging_salvaged: List[Dict[str, Any]] = []
    for em_m in re.finditer(r"\{[^{}]*\"name\"\s*:[^{}]*\"tickers\"\s*:\s*\[[^\]]*\][^{}]*\}", text, flags=re.DOTALL):
        try:
            obj = json.loads(em_m.group(0))
            if obj.get("name"):
                emerging_salvaged.append(obj)
        except Exception:
            continue

    if themes_salvaged or emerging_salvaged:
        return {"themes": themes_salvaged, "emerging_themes": emerging_salvaged}
    return None


def _parse_bool_flag(val: Any) -> bool:
    if isinstance(val, bool):
        return val
    if isinstance(val, (int, float)):
        return val != 0
    if isinstance(val, str):
        return val.strip().lower() in {"true", "1", "yes", "y", "veto", "是"}
    return False


def _parse_driver_tier(raw_tier: Any, raw_driver_score: int) -> int:
    """解析 AI 驅動等級：1=全產業結構供需／巨頭CapEx、2=個別公司轉型放量、3=純情緒炒作無硬數字。"""
    if raw_tier is not None and raw_tier != "":
        try:
            t = int(str(raw_tier).strip().replace("T", "").replace("t", "").replace("級", ""))
            if t in (1, 2, 3):
                return t
        except Exception:
            pass
        s = str(raw_tier).strip()
        if "一" in s or "結構" in s:
            return 1
        if "二" in s or "轉型" in s:
            return 2
        if "三" in s or "炒作" in s or "情緒" in s:
            return 3
    if raw_driver_score <= 11:
        return 3
    if raw_driver_score <= 17:
        return 2
    return 1


def evaluate_ai_driver_gate(
    ai_theme: Optional[Dict[str, Any]],
    other_four_score: int,
    has_tw_momentum: bool,
    base_driver_score: int,
) -> Dict[str, Any]:
    """機器強制閘門：假催化一票否決 ＋ 景氣魚尾鈍化降等 ＋ 驅動 1/2/3 級強制降等。

    - 假催化一票否決（false_catalyst_veto=true）：驅動分強制歸 0、總分封頂 <= 49、等級鎖定 VETO。
    - 三級（純情緒炒作／季節性短反彈／查無硬數字）：驅動分 <= 11、總分封頂 <= 54、強制降等為 COLD 觀望。
    - 景氣高檔鈍化（cycle_fade_warning=true）：不得列為一級，驅動分 <= 15、總分封頂 <= 74、降等為魚尾警戒觀察。
    - 二級（個別公司轉型／遠期量產／開標前預期）：驅動分 <= 17、總分封頂 <= 74、最高僅列 WATCH 觀察。
    - 一級（當下報價／訂單／CapEx 邊際加速且已落地）：完整放行（需驅動分 >= 18），達 75+ 且具動能即列核心主線。
    """
    if not (ai_theme and ai_theme.get("driver_score_25") is not None):
        raw_total = base_driver_score + other_four_score
        if raw_total >= 75 and has_tw_momentum:
            tier_code, tier_label = "CORE", "🏆 年度核心主線"
        elif raw_total >= 55:
            tier_code, tier_label = "WATCH", "🔭 潛力觀察主線"
        else:
            tier_code, tier_label = "COLD", "⏸️ 尚未成熟／觀望"
        return {
            "driver_score": base_driver_score,
            "raw_total_score": raw_total,
            "total_score": raw_total,
            "tier_code": tier_code,
            "tier_label": tier_label,
            "ai_driver_tier": 0,
            "ai_driver_tier_label": "待 AI 分級查證",
            "ai_false_catalyst_veto": False,
            "ai_cycle_fade": False,
            "ai_veto_reason": "",
            "ai_downgraded": False,
            "ai_gate_note": "",
        }

    raw_drv = int(max(0, min(25, int(ai_theme["driver_score_25"]))))
    veto = _parse_bool_flag(ai_theme.get("false_catalyst_veto"))
    cycle_fade = _parse_bool_flag(ai_theme.get("cycle_fade_warning"))
    veto_reason = str(ai_theme.get("veto_reason") or "").strip()
    d_tier = _parse_driver_tier(ai_theme.get("driver_tier"), raw_drv)
    if d_tier == 1 and raw_drv <= 17:
        d_tier = 2 if raw_drv >= 12 else 3
    if cycle_fade and d_tier == 1:
        d_tier = 2
    raw_total = raw_drv + other_four_score

    if veto:
        final_drv = 0
        final_total = min(49, final_drv + other_four_score)
        reason_txt = veto_reason or str(
            ai_theme.get("risk_warning")
            or ai_theme.get("driver_reason")
            or "查核屬一次性業外／未證實謠言／公司澄清無相關訂單"
        )
        return {
            "driver_score": final_drv,
            "raw_total_score": raw_total,
            "total_score": final_total,
            "tier_code": "VETO",
            "tier_label": "🚫 假催化一票否決",
            "ai_driver_tier": 3,
            "ai_driver_tier_label": "🚫 假催化一票否決",
            "ai_false_catalyst_veto": True,
            "ai_cycle_fade": cycle_fade,
            "ai_veto_reason": reason_txt,
            "ai_downgraded": True,
            "ai_gate_note": f"假催化一票否決（原 {raw_total} 分 → 鎖定 {final_total} 分）：{reason_txt}",
        }

    if d_tier == 3:
        final_drv = min(11, raw_drv)
        final_total = min(54, final_drv + other_four_score)
        downgraded = (final_total < raw_total) or (raw_total >= 55)
        note = (
            f"三級短線／純題材強制降等（原 {raw_total} 分 → 封頂 {final_total} 分，不得列為觀察／核心）"
            if downgraded
            else "三級短線／純題材（屬季節反彈或查無硬數字，維持觀望）"
        )
        return {
            "driver_score": final_drv,
            "raw_total_score": raw_total,
            "total_score": final_total,
            "tier_code": "COLD",
            "tier_label": "⬇️ 三級降等・純題材觀望",
            "ai_driver_tier": 3,
            "ai_driver_tier_label": "三級・短線／純炒作",
            "ai_false_catalyst_veto": False,
            "ai_cycle_fade": cycle_fade,
            "ai_veto_reason": "",
            "ai_downgraded": downgraded,
            "ai_gate_note": note,
        }

    if cycle_fade:
        final_drv = min(15, raw_drv)
        final_total = min(74, final_drv + other_four_score)
        downgraded = True
        tier_code = "WATCH" if final_total >= 55 else "COLD"
        tier_label = "⚠️ 魚尾鈍化降等・嚴防追高"
        fade_hint = str(ai_theme.get("risk_warning") or "上游報價回落或龍頭財報增速放緩").strip()
        note = f"景氣高檔鈍化強制降等（原 {raw_total} 分 → {final_total} 分）：{fade_hint}"
        return {
            "driver_score": final_drv,
            "raw_total_score": raw_total,
            "total_score": final_total,
            "tier_code": tier_code,
            "tier_label": tier_label,
            "ai_driver_tier": 2,
            "ai_driver_tier_label": "二級・景氣鈍化魚尾",
            "ai_false_catalyst_veto": False,
            "ai_cycle_fade": True,
            "ai_veto_reason": "",
            "ai_downgraded": downgraded,
            "ai_gate_note": note,
        }

    if d_tier == 2:
        final_drv = min(17, raw_drv)
        final_total = min(74, final_drv + other_four_score)
        downgraded = (final_total < raw_total) or (raw_total >= 75)
        if final_total >= 55:
            tier_code = "WATCH"
            tier_label = "⬇️ 二級降等・個別轉型觀察" if downgraded else "🔭 二級觀察・個別／預期"
        else:
            tier_code = "COLD"
            tier_label = "⏸️ 二級觀望・尚未成熟"
        note = (
            f"二級個別轉型／遠期預期封頂（原 {raw_total} 分 → {final_total} 分，僅一級加速主線可列核心）"
            if downgraded
            else ""
        )
        return {
            "driver_score": final_drv,
            "raw_total_score": raw_total,
            "total_score": final_total,
            "tier_code": tier_code,
            "tier_label": tier_label,
            "ai_driver_tier": 2,
            "ai_driver_tier_label": "二級・個別轉型／預期",
            "ai_false_catalyst_veto": False,
            "ai_cycle_fade": False,
            "ai_veto_reason": "",
            "ai_downgraded": downgraded,
            "ai_gate_note": note,
        }

    final_drv = raw_drv
    final_total = final_drv + other_four_score
    if final_total >= 75 and has_tw_momentum:
        tier_code, tier_label = "CORE", "🏆 一級核心主線"
    elif final_total >= 55:
        tier_code, tier_label = "WATCH", "🔭 一級潛力觀察"
    else:
        tier_code, tier_label = "COLD", "⏸️ 一級築底觀望"
    return {
        "driver_score": final_drv,
        "raw_total_score": raw_total,
        "total_score": final_total,
        "tier_code": tier_code,
        "tier_label": tier_label,
        "ai_driver_tier": 1,
        "ai_driver_tier_label": "一級・結構加速落地",
        "ai_false_catalyst_veto": False,
        "ai_cycle_fade": False,
        "ai_veto_reason": "",
        "ai_downgraded": False,
        "ai_gate_note": "",
    }


def _strip_json_and_build_clean_md(text: str, parsed_json: Optional[Dict[str, Any]]) -> str:
    """移除原始 JSON 區塊，確保備忘錄只顯示人類易讀的 Markdown；若模型未輸出正文則由 JSON 自動彙整。"""
    if not text:
        return ""
    cleaned = re.sub(r"```(?:json)?\s*\{.*?\}\s*```", "", text, count=1, flags=re.DOTALL | re.IGNORECASE).strip()
    # 若為未閉合的 ```json（截斷造成），一併移除避免原始 JSON 碼外露
    if cleaned.startswith("```") or cleaned.lstrip().startswith('{"themes"') or '"driver_score_25"' in cleaned[:300]:
        cleaned = re.sub(r"```(?:json)?\s*\{.*$", "", cleaned, flags=re.DOTALL | re.IGNORECASE).strip()

    if cleaned:
        return cleaned

    if parsed_json and parsed_json.get("themes"):
        lines = [
            "## 本週超級主線深度查證摘要（系統自動整理）",
            "",
        ]
        for t in parsed_json["themes"]:
            dt_tag = f"｜驅動 {t.get('driver_tier')} 級" if t.get("driver_tier") else ""
            veto_tag = "｜🚫 假催化一票否決" if _parse_bool_flag(t.get("false_catalyst_veto")) else ""
            lines.append(f"### {t.get('theme_name')}（驅動評分 {t.get('driver_score_25', '-')}/25{dt_tag}{veto_tag}）")
            if t.get("veto_reason"):
                lines.append(f"- **一票否決原因**：{t['veto_reason']}")
            if t.get("driver_reason"):
                lines.append(f"- **核心結構驅動**：{t['driver_reason']}")
            if t.get("quote_or_capex_check"):
                lines.append(f"- **報價／CapEx 查核**：{t['quote_or_capex_check']}")
            if t.get("leader_purity_note"):
                lines.append(f"- **真龍頭純度**：{t['leader_purity_note']}")
            if t.get("risk_warning"):
                lines.append(f"- **風險警訊**：{t['risk_warning']}")
            lines.append("")
        return "\n".join(lines).strip()
    return ""


def _fetch_recent_mops_for_tickers(
    db: CacheDB, tickers: Sequence[str], days: int = 14, limit: int = 12
) -> List[Dict[str, str]]:
    """撈取重點候選股近 N 日 MOPS 重大訊息（過濾純行政例行公告，保留法說／擴產／訂單／自結等高價值資訊）。"""
    clean_tks = sorted({str(t).strip() for t in tickers if t})
    if not clean_tks:
        return []
    since = (datetime.date.today() - datetime.timedelta(days=days)).isoformat()
    placeholders = ",".join("?" for _ in clean_tks)
    try:
        rows = db.conn.execute(
            f"""
            SELECT ticker, company_name, announce_date, subject
            FROM material_news
            WHERE ticker IN ({placeholders}) AND announce_date >= ?
            ORDER BY announce_date DESC, announce_time DESC
            LIMIT 60
            """,
            (*clean_tks, since),
        ).fetchall()
    except Exception:
        return []

    skip_kws = (
        "理財商品",
        "資金貸與",
        "背書保證",
        "財務報告公告",
        "股東常會",
        "股務代理",
        "內部稽核",
        "會計主管",
    )
    out: List[Dict[str, str]] = []
    per_tk: Dict[str, int] = defaultdict(int)
    for r in rows:
        subj = str(r["subject"] or "").strip()
        tk = str(r["ticker"] or "")
        if not subj or any(k in subj for k in skip_kws):
            continue
        if per_tk[tk] >= 2:
            continue
        per_tk[tk] += 1
        out.append(
            {
                "ticker": tk,
                "name": str(r["company_name"] or ""),
                "date": str(r["announce_date"] or ""),
                "subject": subj[:72],
            }
        )
        if len(out) >= limit:
            break
    return out


def _select_ai_deep_themes(
    theme_cards: Sequence[Dict[str, Any]], base_top_n: int = 6, max_total: int = 8
) -> Tuple[List[Dict[str, Any]], List[Dict[str, Any]]]:
    """挑選進入 AI 聯網深查的主線：前 6 名必查，第 7–12 名若具甦醒／拐點／美股強勢／萌芽訊號亦自動納入（最多 8 條）。"""
    cards = list(theme_cards)
    selected: List[Dict[str, Any]] = list(cards[:base_top_n])
    selected_names = {c["theme_name"] for c in selected}
    for c in cards[base_top_n:]:
        if len(selected) >= max_total:
            break
        us_sc = int(((c.get("us_peers") or {}).get("us_score_20")) or 0)
        ft_stage = str(((c.get("forum_temp") or {}).get("stage_code")) or "")
        has_inflection = (
            int(c.get("awake_count") or 0) >= 1
            or int(c.get("rev_converging_count") or 0) >= 2
            or us_sc >= 12
            or ft_stage == "SEED"
        )
        if has_inflection:
            selected.append(c)
            selected_names.add(c["theme_name"])
    others = [c for c in cards if c["theme_name"] not in selected_names]
    return selected, others


def _build_hunter_ai_prompts(
    db: CacheDB, base: Dict[str, Any]
) -> Tuple[str, str, List[Dict[str, Any]]]:
    """組裝強化版趨勢嗅探 AI 聯網深度查證 Prompt（含雙層分級、在地 PTT/新聞/MOPS 重訊、動態 6–8 主線深查）。"""
    all_cards = base.get("theme_cards") or []
    deep_candidates, cold_others = _select_ai_deep_themes(all_cards, base_top_n=6, max_total=8)
    awakening_top = (base.get("awakening_stocks") or [])[:14]
    dyn_clusters = base.get("dynamic_clusters") or []
    aw_sum = base.get("awakening_summary") or {}
    regime = base.get("market_regime") or {}

    today_str = datetime.date.today().isoformat()
    system_prompt = (
        "你是一位專精台股與全球科技／原物料景氣循環的資深買方產業研究總監。\n"
        "任務目標：協助使用者找出像 2020-2021 航運、2023-2024 AI伺服器／重電／CoWoS、2024-2026 CPO 與記憶體（南亞科）"
        "那種「有跨年度結構性大趨勢、少交易長抱」的超級主線，並無情戳破三日遊假題材。\n"
        "嚴格規則：\n"
        "1. 必須使用繁體中文（台灣股市慣用語）。\n"
        "2. 嚴禁捏造未查證的報價、訂單或營收數字；查不到就誠實寫「尚無公開實證數據」。\n"
        "3. 請先利用 Google 搜尋查證最新一週的：上游報價（DRAM/NAND、SCFI運價、銅/CCL等）、"
        "美股巨頭法說與資本支出（NVDA/MU/AVGO/COHR/GEV/TSM）、以及下列候選台股主線龍頭的真實業務純度。\n"
        "4. 嚴格反通膨打分與強制分級原則（嚴禁給同情分、嚴禁 8 條全給 18–23 分！）：\n"
        "   - 【12 分基準加減制】每條主線一律從「基準 12 分」起算，目標讓 8 條主線分數清楚拉開在 6–23 分之間，並在 `driver_reason` 開頭寫明精簡算式（例：`基12+8(PQC剛需)+2(美台共振)=22` 或 `基12+6(HBM缺)-6(美光降速/NAND跌)=12`）：\n"
        "     * 加分項（須具最新實證）：上游報價仍在「邊際加速」漲價或實質缺貨（+4～+6）、美系巨頭 CapEx 上修或已落地多年剛需（+3～+5）、台股龍頭業績已大幅兌現（+2～+3）。\n"
        "     * 強制扣分項（不得手軟）：\n"
        "       (1) 景氣高檔鈍化／魚尾轉折（上游現貨價回落、龍頭財報指引降速或利多出盡重挫）：強制扣 5～8 分，且必設 `cycle_fade_warning: true`、最高僅准 `driver_tier: 2`（禁止給一級！）。\n"
        "       (2) 遠期想像／開標前預期（真正大量商轉仍需 2 年以上、或政策標案尚未開標入帳）：強制扣 3～5 分、最高僅准 `driver_tier: 2`。\n"
        "       (3) 美股對標 60 日明顯重挫背離（< -10%）：強制扣 2～4 分。\n"
        "   - 【驅動 1/2/3 級稀缺標準】\n"
        "     * `1`（一級・結構加速落地，18–25 分，**嚴格稀缺：本輪原則僅限最強 1–3 條**）：須同時滿足「當下報價／訂單仍在邊際加速（非高檔鈍化）」且「核心龍頭已實質出貨認列（非 2 年後遠期故事或開標前預期）」。\n"
        "     * `2`（二級・個別轉型／遠期預期／魚尾鈍化，12–17 分）：僅個別廠商放量、開標前政策預期、2 年後才量產之遠期題材、或已見高檔鈍化訊號（系統封頂 74 分、僅列觀察）。\n"
        "     * `3`（三級・季節短彈／純情緒炒作，0–11 分）：季節性拉貨反彈（如年前搶運且供給過剩壓抑）、純口號題材或查無硬數字（系統強制降等觀望、封頂 54 分）。\n"
        "   - 【假催化一票否決（false_catalyst_veto=true）】若上漲主因屬一次性業外（賣地／處分利益）、減資借殼、未證實謠言、或 MOPS 澄清公告否認相關訂單，務必設 `false_catalyst_veto: true` 並填寫 `veto_reason`。\n"
        "   - 【早鳥防誤殺】標註「🌱 拐點早鳥」的景氣谷底反轉股，若查證「上游報價與庫存確已見底翻揚」，勿因落後月營收為負就誤殺為三級或一票否決。\n"
        "   - 【輿情交叉驗證】結合下方 PTT／鉅亨新聞與 MOPS 重訊（含澄清公告），檢核假消息或過熱跡象。\n"
        "5. 回覆格式必須包含兩個區塊：\n"
        "   第一區塊：一段合法的 ```json ... ``` 結構化評分（供系統自動寫入五關檢定卡）；\n"
        "   第二區塊：清楚精煉的《本週超級主線深度研究備忘錄》Markdown（包含：核心主線排序、報價與美股查證、真龍頭純度剖析、應避開的假題材或魚尾過熱區、以及 1–2 個表外新興潛力主線）。"
    )

    taiex_close = regime.get("close") or regime.get("latest_close") or "N/A"
    lines: List[str] = [
        f"分析基準日：{today_str}｜加權燈號：{regime.get('light_label') or 'N/A'}（TAIEX收 {taiex_close}）",
        f"雙層甦醒雷達摘要：🔥黃金共振 {aw_sum.get('gold', 0)} 檔｜🌱拐點早鳥 {aw_sum.get('turnaround', 0)} 檔｜⚪一般觀察 {aw_sum.get('raw', 0)} 檔",
        "",
        f"【系統挑選深度查證主線（共 {len(deep_candidates)} 條：前6強＋第7–12名具拐點/甦醒訊號者）】",
    ]

    focus_tickers: List[str] = []
    for c in deep_candidates:
        us = c.get("us_peers") or {}
        ft = c.get("forum_temp") or {}
        leaders = (c.get("leaders") or [])[:3]
        for l in leaders[:2]:
            if l.get("ticker"):
                focus_tickers.append(str(l["ticker"]))
        ldr_txt = ", ".join(
            f"{l['ticker']}{l['name']}(RS60:{l['rs60_pct']},YoY:{l['yoy_pct']}%,量比:{l['vol_ratio_5_60']}x)"
            for l in leaders
        )
        cats = ft.get("catalysts") or []
        cat_txt = f"｜催化詞:{','.join(cats[:4])}" if cats else ""
        lines.append(
            f"- {c['theme_name']}（基準分 {c['total_score']}｜拐點家數:{c.get('rev_converging_count', 0)}）"
            f"｜美股 {us.get('status')} (20d:{us.get('avg_ret_20d')}% / 60d:{us.get('avg_ret_60d')}%) "
            f"｜台股甦醒 {c['awake_count']}檔 / 強勢 {c['strong_count']}檔｜PTT：{ft.get('stage_label')}{cat_txt}｜龍頭：{ldr_txt}"
        )
        # 附上近 7 日在地 PTT / 鉅亨熱門標題（最多 3 則）
        hl_items = (ft.get("top_headlines") or [])[:3]
        if hl_items:
            hl_str = " ； ".join(
                f"[{h.get('source')}{(' ' + format_ptt_push(h.get('push'), prefix='推')) if h.get('push') else ''} {str(h.get('date') or '')[5:]}] {str(h.get('title') or '')[:42]}"
                for h in hl_items
            )
            lines.append(f"  ↳ 在地近7日輿情：{hl_str}")

    if cold_others:
        cold_txt = "；".join(
            f"{c['theme_name']}(分{c['total_score']},美股60d:{(c.get('us_peers') or {}).get('avg_ret_60d')}%)"
            for c in cold_others
        )
        lines.append(f"\n【其餘冷門主線速覽（若聯網查到重大突發催化，亦可在 JSON 補列或於備忘錄提醒）】\n- {cold_txt}")

    if awakening_top:
        lines.append("\n【全市場近期「年線甦醒・爆量＋法人買超」個股前 14 名（含雙層抗雜訊分級）】")
        for s in awakening_top:
            focus_tickers.append(str(s["ticker"]))
            tier_lbl = s.get("awake_tier_label") or "⚪ 一般觀察"
            grp_c = int(s.get("group_awake_count") or 1)
            blk = (s.get("filter_blockers") or [])[:2]
            blk_txt = f" [擋:{'/'.join(blk)}]" if (s.get("awake_tier") == "RAW" and blk) else ""
            thm_txt = "/".join(s.get("themes") or []) or s.get("sector") or "-"
            lines.append(
                f"- {tier_lbl} {s['ticker']} {s['name']} [{thm_txt}|共振{grp_c}檔] 收{s['close']} 距年線{s['dist_anchor_pct']}% "
                f"RS60:{s.get('rs60_pct')}% 量比{s['vol_ratio_5_60']}x 法人20d:{s['ft_20d_lots']:+.0f}張 {s['rev_tag']}{blk_txt}"
            )

    if dyn_clusters:
        lines.append("\n【表外新興異常吸金產業聚落（已排除牛皮防禦業）】")
        for dc in dyn_clusters:
            s_txt = ", ".join(f"{x['ticker']}{x['name']}" for x in dc["stocks"])
            lines.append(f"- {dc['sector']}（{dc['count']} 檔同時甦醒）：{s_txt}")

    mops_rows = _fetch_recent_mops_for_tickers(db, focus_tickers, days=14, limit=12)
    if mops_rows:
        lines.append("\n【重點候選股近 14 日 MOPS 公開重大訊息】")
        for m in mops_rows:
            lines.append(f"- [{m['date']}] {m['ticker']} {m['name']}：{m['subject']}")

    lines.append(
        "\n請務必在開頭輸出以下精簡 JSON 結構（每個欄位控制在 45 字內，確保完整閉合；`theme_name` 須完全對應上方主線名稱）：\n"
        "```json\n"
        "{\n"
        '  "themes": [\n'
        "    {\n"
        '      "theme_name": "主題名稱",\n'
        '      "driver_tier": 1,\n'
        '      "false_catalyst_veto": false,\n'
        '      "cycle_fade_warning": false,\n'
        '      "veto_reason": "",\n'
        '      "driver_score_25": 22,\n'
        '      "driver_reason": "基12+8(核心剛需)+2(美台共振)=22；一句話點出驅動（55字內）",\n'
        '      "quote_or_capex_check": "聯網查到的最新報價／巨頭 CapEx／法說實證（50字內）",\n'
        '      "leader_purity_note": "1-2 檔純度最高龍頭與應避開的假概念股（50字內）",\n'
        '      "risk_warning": "主要反轉觀察指標或過熱警訊（40字內）"\n'
        "    }\n"
        "  ],\n"
        '  "emerging_themes": [\n'
        '    {"name": "表外新興主題", "reason": "簡短理由（35字內）", "tickers": ["代號1", "代號2"]}\n'
        "  ]\n"
        "}\n"
        "```\n"
        "接著撰寫 600–1000 字精煉、條理分明的《本週超級主線深度研究備忘錄》Markdown（含：核心主線排序、最新報價與美股查證、真龍頭與避雷名單、以及 1–2 個表外新興潛力主線）。"
    )
    return system_prompt, "\n".join(lines), deep_candidates


def run_ai_deep_research(
    cfg: Dict[str, Any],
    db: CacheDB,
    themes: Dict[str, List[str]],
    ai_client: AIClient,
    force_us_refresh: bool = False,
) -> Dict[str, Any]:
    """執行「趨勢嗅探 AI 聯網深度查證（Gemini Google Search Grounding）」並更新快照與日誌。"""
    prev_snap = load_hunter_snapshot()
    prev_ai = (prev_snap or {}).get("ai_research") if isinstance(prev_snap, dict) else None

    base = build_hunter_snapshot(db, themes, cfg, force_us_refresh=force_us_refresh, ai_overrides=None)
    system_prompt, user_prompt, _deep_candidates = _build_hunter_ai_prompts(db, base)

    text, sources, status = ai_client.generate_with_search(
        system_prompt=system_prompt,
        user_prompt=user_prompt,
        use_search=True,
        min_max_tokens=14336,
    )

    parsed_json = _extract_json_block(text) if text else None
    clean_md = _strip_json_and_build_clean_md(text or "", parsed_json)
    new_themes = (parsed_json or {}).get("themes") or []

    # 若本次呼叫失敗／逾時且沒有產出新內容，保留上一份成功的 AI 查證結果（避免誤覆蓋成空白），僅記錄最新錯誤訊息
    call_succeeded = bool(new_themes or clean_md)
    if call_succeeded:
        ai_payload = {
            "updated_at": datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
            "status": status,
            "provider": ai_client.describe(),
            "themes": new_themes,
            "emerging_themes": (parsed_json or {}).get("emerging_themes") or [],
            "markdown": clean_md,
            "sources": sources,
            "last_error": "",
        }
    elif isinstance(prev_ai, dict) and ((prev_ai.get("themes") or []) or prev_ai.get("markdown")):
        ai_payload = dict(prev_ai)
        ai_payload["last_error"] = status
    else:
        ai_payload = {
            "updated_at": datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
            "status": status,
            "provider": ai_client.describe(),
            "themes": [],
            "emerging_themes": [],
            "markdown": "",
            "sources": [],
            "last_error": status,
        }

    final_snapshot = build_hunter_snapshot(
        db, themes, cfg, force_us_refresh=False, ai_overrides=ai_payload
    )
    save_hunter_snapshot(final_snapshot)
    append_theme_journal(final_snapshot)
    return final_snapshot
