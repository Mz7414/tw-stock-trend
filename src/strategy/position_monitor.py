"""持股追蹤與三層結構式出場監控引擎（純規則計算＋SQLite 載入整合）。"""

from __future__ import annotations

import datetime
from typing import Any, Dict, List, Optional, Sequence, Tuple

from src.portfolio.manager import PortfolioManager
from src.storage.db import CacheDB
from src.strategy.market_regime import MarketRegime, compute_sma

# 視為電子類股的關鍵字（用於區分非電單族群 vs 電腦週邊過熱門檻）
ELECTRONICS_KEYWORDS = (
    "電子",
    "半導體",
    "電腦",
    "光電",
    "通信",
    "網路",
    "資訊",
    "零組件",
    "通路",
)


def _is_pc_sector(sector_name: str) -> bool:
    return "電腦" in (sector_name or "")


def _is_electronics_sector(sector_name: str) -> bool:
    s = sector_name or ""
    return any(k in s for k in ELECTRONICS_KEYWORDS)


def _days_until(target_date_str: str, ref_date: datetime.date) -> Optional[int]:
    if not target_date_str:
        return None
    try:
        td = datetime.date.fromisoformat(target_date_str)
        return (td - ref_date).days
    except ValueError:
        return None


def _check_tdcc_distribution(tdcc_rows: Sequence[Dict[str, Any]]) -> Tuple[Optional[bool], str]:
    """檢查是否出現「400 張大戶連 3 週減持且 20 張以下散戶增加」。"""
    valid = [
        r
        for r in tdcc_rows
        if r.get("big400_pct") is not None and r.get("retail20_pct") is not None
    ]
    if len(valid) < 4:
        return None, f"集保歷史僅 {len(valid)} 週（需滿 4 週），待累積／N/A（待人工確認）"

    recent = valid[-4:]
    big_diffs = [
        float(recent[i]["big400_pct"]) - float(recent[i - 1]["big400_pct"])
        for i in range(1, 4)
    ]
    retail_change = float(recent[-1]["retail20_pct"]) - float(recent[0]["retail20_pct"])
    if all(d < 0 for d in big_diffs) and retail_change > 0:
        return (
            True,
            f"400張大戶連3週減持（{recent[0]['big400_pct']}%→{recent[-1]['big400_pct']}%）"
            f"且20張以下散戶增加（+{retail_change:.2f}%）",
        )
    return (
        False,
        f"近4週400張大戶 {recent[0]['big400_pct']}%→{recent[-1]['big400_pct']}%，"
        f"20張以下散戶 {recent[0]['retail20_pct']}%→{recent[-1]['retail20_pct']}%",
    )


def _check_trust_selling_3d(inst_rows: Sequence[Dict[str, Any]]) -> Tuple[Optional[bool], str]:
    """檢查投信是否連續 3 個交易日賣超。"""
    valid = [r for r in inst_rows if r.get("trust_net_shares") is not None]
    if len(valid) < 3:
        return None, f"投信紀錄僅 {len(valid)} 日，N/A（待人工確認）"
    last3 = valid[-3:]
    vals = [int(r["trust_net_shares"]) for r in last3]
    if all(v < 0 for v in vals):
        lots_str = ", ".join(f"{v / 1000:+.0f}張" for v in vals)
        return True, f"投信連 3 日賣超（{lots_str}）"
    return False, f"投信近 3 日買賣超（{', '.join(f'{v / 1000:+.0f}張' for v in vals)}）"


def _check_revenue_red_light(
    revs: Sequence[Dict[str, Any]],
    prices: Sequence[Dict[str, Any]],
    ma20_vol: Optional[float],
    blowoff_mult: float,
    min_yoy_healthy: float,
) -> Dict[str, Any]:
    """紅燈 1：營收連 2 月月減且年增失速，或營收創高當日／近 3 日爆量收黑。"""
    valid_revs = [r for r in revs if r.get("revenue_thousand") is not None]
    if len(valid_revs) < 3:
        return {
            "id": 1,
            "name": "營收失速／見光死",
            "status": None,
            "detail": f"月營收歷史僅 {len(valid_revs)} 期，N/A（待人工確認）",
        }

    latest = valid_revs[-1]
    prev = valid_revs[-2]
    mom_latest = latest.get("mom_pct")
    mom_prev = prev.get("mom_pct")
    yoy_latest = latest.get("yoy_pct")
    yoy_prev = prev.get("yoy_pct")

    two_month_decline = (
        mom_latest is not None
        and mom_prev is not None
        and float(mom_latest) < 0
        and float(mom_prev) < 0
    )
    yoy_stalling = yoy_latest is not None and (
        float(yoy_latest) < min_yoy_healthy
        or (yoy_prev is not None and float(yoy_latest) < float(yoy_prev))
    )

    if two_month_decline and yoy_stalling:
        return {
            "id": 1,
            "name": "營收失速／見光死",
            "status": True,
            "detail": (
                f"{latest['year_month']} 連 2 月月減（MoM {mom_prev:+.1f}% / {mom_latest:+.1f}%）"
                f"且年增失速（YoY {yoy_latest:+.1f}%）"
            ),
        }

    # 檢查是否創近 12 月新高且近期出現爆量收黑
    window_revs = valid_revs[-12:]
    is_12m_high = len(window_revs) >= 6 and float(latest["revenue_thousand"]) >= max(
        float(r["revenue_thousand"]) for r in window_revs
    )
    if is_12m_high and ma20_vol and ma20_vol > 0 and prices:
        recent_bars = prices[-3:]
        for bar in recent_bars:
            op = bar.get("open")
            cl = bar.get("close")
            vol = bar.get("volume_shares")
            if (
                op is not None
                and cl is not None
                and vol is not None
                and float(cl) < float(op)
                and float(vol) >= ma20_vol * blowoff_mult
            ):
                return {
                    "id": 1,
                    "name": "營收失速／見光死",
                    "status": True,
                    "detail": (
                        f"{latest['year_month']} 營收創近 12 月新高，但 {bar['trade_date']} "
                        f"爆量（{float(vol) / ma20_vol:.1f}x 均量）收黑 K（疑似利多出盡）"
                    ),
                }

    yoy_txt = f"{float(yoy_latest):+.1f}%" if yoy_latest is not None else "N/A"
    mom_txt = f"{float(mom_latest):+.1f}%" if mom_latest is not None else "N/A"
    return {
        "id": 1,
        "name": "營收失速／見光死",
        "status": False,
        "detail": f"最新 {latest['year_month']} 營收 YoY {yoy_txt}、MoM {mom_txt}（正常）",
    }


def evaluate_position(
    position: Dict[str, Any],
    prices: Sequence[Dict[str, Any]],
    revs: Sequence[Dict[str, Any]],
    inst_rows: Sequence[Dict[str, Any]],
    tdcc_rows: Sequence[Dict[str, Any]],
    sector_flow: Optional[Dict[str, Any]],
    disposal_ann: Optional[Dict[str, Any]],
    market_regime: MarketRegime,
    cfg: Dict[str, Any],
    news_surge_ratio: Optional[float] = None,
    as_of_date: Optional[datetime.date] = None,
) -> Dict[str, Any]:
    """純規則評估單檔持股的三層出場價位、加碼資格、五大紅燈與運維提醒。"""
    st_cfg = cfg.get("strategy") or {}
    news_cfg = cfg.get("news_sentiment") or {}

    ticker = position["ticker"]
    name = position.get("name") or ""
    track = position.get("track") or "A"
    sector = position.get("sector") or ""
    stage = int(position.get("stage") or 1)
    avg_cost = float(position.get("avg_cost") or 0.0)
    entry_date = str(position.get("entry_date") or "")
    breakout_low = position.get("breakout_low")
    recorded_high = float(position.get("highest_close_since_entry") or avg_cost)

    valid_prices = [p for p in prices if p.get("close") is not None]
    ref_date = as_of_date or (
        datetime.date.fromisoformat(valid_prices[-1]["trade_date"])
        if valid_prices
        else datetime.date.today()
    )

    if not valid_prices or avg_cost <= 0:
        return {
            "ticker": ticker,
            "name": name,
            "track": track,
            "sector": sector,
            "stage": stage,
            "avg_cost": avg_cost,
            "current_price": None,
            "trade_date": "N/A",
            "unrealized_pct": None,
            "highest_close_since_entry": recorded_high,
            "max_favorable_pct": None,
            "stage_signal": "N/A（待人工確認：缺乏最新收盤資料）",
            "active_layer": "N/A",
            "exit_levels": {},
            "alerts": ["⚠️ 抓不到最新收盤價，請人工確認或先執行資料同步"],
            "red_lights": [],
            "red_light_count": 0,
            "disposal_status": "正常",
            "reminders": [],
            "updated_highest_close": recorded_high,
        }

    latest_bar = valid_prices[-1]
    prev_bar = valid_prices[-2] if len(valid_prices) >= 2 else None
    trade_date = str(latest_bar["trade_date"])
    close = float(latest_bar["close"])
    open_p = float(latest_bar["open"]) if latest_bar.get("open") is not None else close
    high_p = float(latest_bar["high"]) if latest_bar.get("high") is not None else close
    vol = int(latest_bar["volume_shares"]) if latest_bar.get("volume_shares") is not None else None

    closes = [float(p["close"]) for p in valid_prices]
    vols = [float(p["volume_shares"]) for p in valid_prices if p.get("volume_shares") is not None]

    ma5 = compute_sma(closes, 5)
    ma10 = compute_sma(closes, 10)
    ma20 = compute_sma(closes, 20)
    prev_ma20 = compute_sma(closes[:-1], 20) if len(closes) >= 21 else None
    ma60 = compute_sma(closes, 60)
    ma100 = compute_sma(closes, 100)  # 約等於週線 20MA（20 週均線）
    ma240 = compute_sma(closes, 240)
    ma20_vol = compute_sma(vols, 20)

    # 更新進場以來最高收盤價
    after_entry_closes = [
        float(p["close"])
        for p in valid_prices
        if not entry_date or str(p["trade_date"]) >= entry_date
    ]
    highest_close = max([recorded_high, close] + after_entry_closes)
    unrealized_pct = round(((close - avg_cost) / avg_cost) * 100.0, 2)
    max_fav_pct = round(((highest_close - avg_cost) / avg_cost) * 100.0, 2)

    alerts: List[str] = []
    reminders: List[str] = []

    # ==================== 1. 籌碼快速檢核（供加碼與紅燈共用） ====================
    tdcc_bad, tdcc_desc = _check_tdcc_distribution(tdcc_rows)
    trust_bad, trust_desc = _check_trust_selling_3d(inst_rows)
    chips_intact = (tdcc_bad is not True) and (trust_bad is not True)

    # ==================== 2. 階段加碼訊號偵測 ====================
    add_min = float(st_cfg.get("stage2_add_min_profit_pct", 6.0))
    add_max = float(st_cfg.get("stage2_add_max_profit_pct", 10.0))
    if stage == 1:
        if unrealized_pct < 0:
            stage_signal = "🚫 禁止攤平（帳面虧損）"
        elif add_min <= unrealized_pct <= add_max:
            if ma10 is None:
                stage_signal = "⏳ 獲利達加碼區，但 10MA 歷史不足（待人工確認）"
            elif close >= ma10 and chips_intact:
                stage_signal = "✅ 符合確認加碼條件（可評估升 Stage 2）"
                alerts.append(f"📈 {ticker} {name} 符合 Stage 1 → Stage 2 確認加碼條件（未實現 {unrealized_pct:+.2f}%、守穩 10MA）")
            else:
                reason = "跌破 10MA" if close < ma10 else "籌碼出現鬆動"
                stage_signal = f"⏸️ 獲利達加碼區但暫緩加碼（{reason}）"
        elif unrealized_pct > add_max:
            stage_signal = "➡️ 已脫離試單加碼區（> +10%，勿追高加碼）"
        else:
            stage_signal = f"👀 試單觀察中（尚未達 +{add_min:g}% 加碼門檻）"
    else:
        stage_signal = "🔒 Stage 2 已確認加碼部位"

    # ==================== 3. 第一層＆第二層出場價位計算（支援 A甲軌寬鬆 / H趨勢獵人 / TOP5月換股 / B乙軌） ====================
    track_norm = str(track or "A").strip().upper()
    hard_stop_pct = float(
        st_cfg.get("track_b_hard_stop_pct", -6.0)
        if track_norm == "B"
        else (-10.0 if track_norm == "H" else st_cfg.get("track_a_hard_stop_pct", -8.0))
    )
    low_buf_pct = float(st_cfg.get("breakout_low_buffer_pct", -2.0))
    cloud_stop_pct = float(st_cfg.get("cloud_emergency_stop_pct", -10.0))
    tier1_max = float(st_cfg.get("tier1_max_profit_pct", 10.0))

    # 甲軌寬鬆大波段黃金版棘輪參數（經 160 檔 7 年實測定版）
    wide_be_trigger_pct = float(st_cfg.get("track_a_wide_be_trigger_pct", 7.0))
    wide_be_floor_pct = float(st_cfg.get("track_a_wide_be_floor_pct", 1.2))
    wide_trend_trigger_pct = float(st_cfg.get("track_a_wide_trend_trigger_pct", 15.0))
    wide_pullback_pct = float(st_cfg.get("track_a_wide_pullback_pct", -15.0))
    wide_tight_trigger_pct = float(st_cfg.get("track_a_wide_tight_trigger_pct", 80.0))
    wide_tight_pullback_pct = float(st_cfg.get("track_a_wide_tight_pullback_pct", -10.0))

    cost_stop = round(avg_cost * (1.0 + hard_stop_pct / 100.0), 2)
    low_stop = (
        round(float(breakout_low) * (1.0 + low_buf_pct / 100.0), 2)
        if breakout_low is not None and float(breakout_low) > 0
        else None
    )
    hard_stop_price = max(cost_stop, low_stop) if low_stop is not None else cost_stop
    cloud_emergency_price = round(avg_cost * (1.0 + cloud_stop_pct / 100.0), 2)
    breakeven_price = round(avg_cost * (1.0 + wide_be_floor_pct / 100.0), 2)
    pullback_15_price = round(highest_close * (1.0 + wide_pullback_pct / 100.0), 2)
    pullback_10_price = round(highest_close * (1.0 + wide_tight_pullback_pct / 100.0), 2)
    pullback_20_price = round(highest_close * 0.80, 2)
    catastrophe_20_price = round(avg_cost * 0.80, 2)

    # 動態計算目前實際生效的單向棘輪防守價
    ratchet_stop_price = hard_stop_price
    ratchet_rule_label = f"硬停損 {hard_stop_pct:g}%"
    trailing_ref_price = pullback_15_price

    if track_norm == "H":
        # 趨勢獵人長波段 H3 黃金版（301 檔 7 年實證 PF 2.98 -> 3.67 / 12 主線 3.98 -> 4.80）：
        # 連 2 日收盤確認跌破防守線才出場（防主力單日假洗盤），唯初期單日極端重挫 <= -13% 立即災難停損
        prev_close = float(closes[-2]) if len(closes) >= 2 else None
        catastrophe_h_price = round(avg_cost * 0.87, 2)
        if max_fav_pct < 30.0:
            anchor_stop = round(ma240, 2) if (ma240 is not None and ma240 < avg_cost * 1.02) else None
            ratchet_stop_price = max(cost_stop, anchor_stop) if anchor_stop else cost_stop
            ratchet_rule_label = "趨勢獵人 H3 初期（連 2 日收破年線／-10% 出場｜單日 -13% 災難直出）"
            active_layer = "趨勢獵人・拐點試單期（< +30%，連 2 日收破年線／-10% 認錯｜-13% 災難直出）"
            if close <= catastrophe_h_price:
                alerts.append(
                    f"🚨 趨勢獵人觸及 -13% 單日災難保護底線！收盤 {close:.2f} <= {catastrophe_h_price:.2f}（建議立即認錯出場）"
                )
            elif close <= ratchet_stop_price:
                prev_below = prev_close is not None and prev_close <= ratchet_stop_price
                if prev_below:
                    alerts.append(
                        f"🚨 趨勢獵人連 2 日收盤確認跌破認錯底線！連兩日收 {prev_close:.2f} / {close:.2f} <= {ratchet_stop_price:.2f}（建議依紀律出場）"
                    )
                else:
                    alerts.append(
                        f"⚠️ 趨勢獵人跌破認錯底線第 1 日警戒（收 {close:.2f} <= {ratchet_stop_price:.2f}｜防單日洗盤，明日收盤仍站不回即確認出場）"
                    )
        else:
            candidates_h = [breakeven_price, pullback_20_price]
            if ma100 is not None:
                candidates_h.append(round(ma100, 2))
            ratchet_stop_price = max(candidates_h)
            trailing_ref_price = ratchet_stop_price
            ratchet_rule_label = "H3 長波段（連 2 日收破週線 20MA／回檔 20% 出場）"
            active_layer = "趨勢獵人・長波段抱單期（≥+30%，連 2 日收破週線 20MA／回檔 20% 出場，無視單日洗盤）"
            if close < ratchet_stop_price:
                prev_below = prev_close is not None and prev_close < ratchet_stop_price
                if prev_below:
                    alerts.append(
                        f"🚨 趨勢獵人連 2 日收盤確認跌破長波段防守線 {ratchet_stop_price:.2f}（收 {prev_close:.2f} / {close:.2f}），建議依紀律出場"
                    )
                else:
                    alerts.append(
                        f"⚠️ 趨勢獵人跌破長波段防守線第 1 日警戒（收 {close:.2f} < {ratchet_stop_price:.2f}｜若明日收盤站不回即確認停利出場）"
                    )
    elif track_norm == "TOP5":
        # Top 5 月換股黃金版：月中不設緊停損洗出，以每月 11 日進 5 出 8 與大盤 60MA 為主
        ratchet_stop_price = catastrophe_20_price
        trailing_ref_price = catastrophe_20_price
        ratchet_rule_label = "月換股制（跌出前 8 或大盤破 60MA 賣｜極端災難 -20%）"
        active_layer = "Top 5 月換股・續抱緩衝期（每月 11 日檢核前 8 緩衝帶與大盤 60MA）"
        if market_regime.light_code in ("YELLOW", "RED"):
            alerts.append(
                f"🚨 大盤已轉 {market_regime.light_label}（破 60MA），Top 5 月換股建議切現金防守！"
            )
        if close <= catastrophe_20_price:
            alerts.append(
                f"⚠️ Top 5 持股觸及 -20% 極端災難警戒價（{catastrophe_20_price:.2f}），請人工檢查是否出現重大利空"
            )
    elif track_norm == "B":
        if unrealized_pct < tier1_max:
            active_layer = f"第一層（乙軌）：硬停損防守（獲利 < +{tier1_max:g}%）"
            if close <= hard_stop_price:
                alerts.append(
                    f"🚨 觸及乙軌第一層硬停損！收盤 {close:.2f} <= 停損價 {hard_stop_price:.2f}（建議依紀律出場）"
                )
        else:
            active_layer = f"第二層（乙軌）：10MA 移動停利（獲利 >= +{tier1_max:g}%）"
            if ma10 is not None:
                ratchet_stop_price = round(ma10, 2)
                trailing_ref_price = round(ma10, 2)
                ratchet_rule_label = "乙軌 10MA 移動停利"
            week_surge_thr = float(st_cfg.get("track_b_weekly_surge_lock_pct", 25.0))
            if len(closes) >= 6 and closes[-6] > 0:
                weekly_gain = ((close - closes[-6]) / closes[-6]) * 100.0
                if weekly_gain > week_surge_thr:
                    alerts.append(
                        f"🎯 乙軌單週急漲 {weekly_gain:+.1f}%（> {week_surge_thr:g}%），提示可先部分鎖利"
                    )
            shadow_ratio_min = float(st_cfg.get("upper_shadow_ratio_min", 2.0))
            upper_shadow = high_p - max(open_p, close)
            body = max(abs(close - open_p), close * 0.005)
            if (
                ma20_vol
                and vol is not None
                and vol >= ma20_vol * 2.0
                and upper_shadow >= body * shadow_ratio_min
            ):
                alerts.append(
                    f"🎯 乙軌高檔爆量（{vol / ma20_vol:.1f}x 均量）長上影線，提示可先部分鎖利"
                )
            if ma10 is not None and close < ma10:
                alerts.append(
                    f"🚨 乙軌收盤 {close:.2f} 跌破 10MA（{ma10:.2f}），提示全數出場"
                )
    else:
        # 甲軌寬鬆大波段黃金版（A）：四階單向棘輪防守（-8%/-10% -> +7%保本+1.2% -> >=15% 60MA/回檔15% -> >=80% 回檔10%）
        if max_fav_pct < wide_be_trigger_pct:
            active_layer = f"第一階（甲軌寬鬆）：硬停損 -8%／盤中保命 -10%（最高浮盈 < +{wide_be_trigger_pct:g}%）"
            ratchet_stop_price = hard_stop_price
            ratchet_rule_label = "收盤 -8% 硬停損／盤中 -10% 雲端保命單"
            if close <= hard_stop_price:
                alerts.append(
                    f"🚨 觸及甲軌硬停損！收盤 {close:.2f} <= {hard_stop_price:.2f}（建議依紀律出場）"
                )
        elif max_fav_pct < wide_trend_trigger_pct:
            active_layer = f"第二階（甲軌寬鬆）：提早保本防守 +{wide_be_floor_pct:g}%（曾漲 +{wide_be_trigger_pct:g}%～+{wide_trend_trigger_pct:g}%）"
            ratchet_stop_price = max(hard_stop_price, breakeven_price)
            trailing_ref_price = ratchet_stop_price
            ratchet_rule_label = f"提早保本 +{wide_be_floor_pct:g}%（{breakeven_price:.2f}）"
            if close <= ratchet_stop_price:
                alerts.append(
                    f"🚨 甲軌觸及提早保本防守線！收盤 {close:.2f} <= {ratchet_stop_price:.2f}（保本撤退）"
                )
        elif max_fav_pct < wide_tight_trigger_pct:
            cands = [breakeven_price, pullback_15_price]
            if ma60 is not None:
                cands.append(round(ma60, 2))
            ratchet_stop_price = max(cands)
            trailing_ref_price = ratchet_stop_price
            active_layer = f"第三階（甲軌寬鬆大波段）：守 60MA／高點回檔 15%（最高浮盈 +{max_fav_pct:.1f}%）"
            ratchet_rule_label = f"max(60MA, 高點回檔 15%) = {ratchet_stop_price:.2f}"
            if close <= ratchet_stop_price:
                reason_txt = (
                    f"跌破 60MA ({ma60:.2f})"
                    if (ma60 is not None and ratchet_stop_price == round(ma60, 2))
                    else f"自最高收盤 {highest_close:.2f} 回檔 15% ({pullback_15_price:.2f})"
                )
                alerts.append(f"🚨 甲軌大波段觸及棘輪出場線（{reason_txt}，收 {close:.2f}），建議出場鎖利")
        else:
            cands = [breakeven_price, pullback_10_price]
            if ma60 is not None:
                cands.append(round(ma60, 2))
            ratchet_stop_price = max(cands)
            trailing_ref_price = ratchet_stop_price
            active_layer = f"第四階（甲軌倍數收緊）：守 60MA／高點回檔 10%（最高浮盈 +{max_fav_pct:.1f}%）"
            ratchet_rule_label = f"大賺收緊 max(60MA, 高點回檔 10%) = {ratchet_stop_price:.2f}"
            if close <= ratchet_stop_price:
                alerts.append(
                    f"🚨 甲軌倍數大波段觸及 10% 右肩鎖利線（{ratchet_stop_price:.2f}，收 {close:.2f}），建議鎖利出場！"
                )

    exit_levels: Dict[str, Any] = {
        "hard_stop_price": hard_stop_price,
        "cost_stop_price": cost_stop,
        "breakout_low_stop_price": low_stop,
        "cloud_emergency_price": cloud_emergency_price,
        "breakeven_guard_price": breakeven_price,
        "ma10": round(ma10, 2) if ma10 is not None else None,
        "ma20": round(ma20, 2) if ma20 is not None else None,
        "ma60": round(ma60, 2) if ma60 is not None else None,
        "ma100_weekly20": round(ma100, 2) if ma100 is not None else None,
        "ma240": round(ma240, 2) if ma240 is not None else None,
        "trailing_pullback_price": trailing_ref_price,
        "ratchet_stop_price": ratchet_stop_price,
        "ratchet_rule_label": ratchet_rule_label,
    }

    if low_stop is None and track_norm in ("A", "B"):
        reminders.append("尚未填寫 `breakout_low`（突破日低點），目前硬停損僅以成本比例計算")

    # ==================== 4. 處置股與出關日監控 ====================
    eff_disposal_level = int(position.get("disposal_level") or 0)
    disposal_status = "正常"
    if disposal_ann:
        ann_lvl = int(disposal_ann.get("disposal_level") or 1)
        start_d = str(disposal_ann.get("start_date") or "")
        end_d = str(disposal_ann.get("end_date") or "")
        match_min = disposal_ann.get("match_minutes")
        match_txt = f"每 {match_min} 分鐘撮合" if match_min else "分盤撮合"

        if start_d and end_d and start_d <= trade_date <= end_d:
            eff_disposal_level = max(eff_disposal_level, ann_lvl)
            disposal_status = f"處置中（第 {eff_disposal_level} 次｜{start_d}～{end_d}｜{match_txt}）"
            reminders.append(f"目前處置期間至 {end_d}（預估出關日為 {end_d} 次一交易日），留意出關當日開盤走勢")
        elif end_d and prev_bar and str(prev_bar["trade_date"]) <= end_d < trade_date:
            disposal_status = f"今日出關（前次處置至 {end_d}）"
            latest_yoy = revs[-1].get("yoy_pct") if revs else None
            weak_fundamental = latest_yoy is None or float(latest_yoy) < float(
                st_cfg.get("track_a_min_rev_yoy", 15.0)
            )
            prev_close = float(prev_bar["close"])
            if weak_fundamental and open_p > prev_close and close < open_p:
                alerts.append(
                    f"🚨 處置出關當日開高走低跌破開盤價（開 {open_p:.2f} → 收 {close:.2f}）且缺乏強營收支撐，提示立即出場！"
                )
            else:
                reminders.append(f"今日為處置出關首日（前次處置至 {end_d}），請密切關注量價承接")
    elif eff_disposal_level > 0:
        disposal_status = f"人工標記處置等級 {eff_disposal_level}（公告表無進行中紀錄，請確認是否已出關）"

    # ==================== 5. 第三層：高檔派發五大紅燈 ====================
    red_lights: List[Dict[str, Any]] = []

    # 紅燈 1：營收
    red_lights.append(
        _check_revenue_red_light(
            revs=revs,
            prices=valid_prices,
            ma20_vol=ma20_vol,
            blowoff_mult=float(st_cfg.get("blowoff_vol_mult", 2.5)),
            min_yoy_healthy=float(st_cfg.get("track_a_min_rev_yoy", 15.0)),
        )
    )

    # 紅燈 2：籌碼（400張大戶連3週減且20張散戶增 OR 投信連3日賣超）
    if tdcc_bad is True or trust_bad is True:
        chip_status: Optional[bool] = True
    elif tdcc_bad is None and trust_bad is None:
        chip_status = None
    else:
        chip_status = False
    red_lights.append(
        {
            "id": 2,
            "name": "籌碼高檔鬆動",
            "status": chip_status,
            "detail": f"投信：{trust_desc}；集保：{tdcc_desc}",
        }
    )

    # 紅燈 3：類股成交比重過熱 OR 新聞暴增 3 倍
    sector_overheat = False
    sector_note = "類股比重 N/A（待人工確認）"
    if sector_flow and sector_flow.get("turnover_ratio_pct") is not None:
        ratio = float(sector_flow["turnover_ratio_pct"])
        sec_name = str(sector_flow.get("sector_name") or sector)
        if _is_pc_sector(sec_name):
            thr = float(st_cfg.get("sector_red_light_pc_pct", 40.0))
            sector_overheat = ratio > thr
            sector_note = f"{sec_name} 成交比重 {ratio:.1f}%（過熱線 > {thr:g}%）"
        elif not _is_electronics_sector(sec_name):
            thr = float(st_cfg.get("sector_red_light_non_elec_pct", 40.0))
            sector_overheat = ratio > thr
            sector_note = f"非電族群 {sec_name} 成交比重 {ratio:.1f}%（過熱線 > {thr:g}%）"
        else:
            sector_note = f"{sec_name} 成交比重 {ratio:.1f}%"

    news_thr = float(news_cfg.get("news_surge_ratio", 3.0))
    news_overheat = news_surge_ratio is not None and news_surge_ratio >= news_thr
    news_note = (
        f"近 7 日新聞倍數 {news_surge_ratio:.1f}x（過熱線 >= {news_thr:g}x）"
        if news_surge_ratio is not None
        else "新聞 30 日基準待建立（N/A）"
    )
    if sector_overheat or news_overheat:
        heat_status: Optional[bool] = True
    elif sector_flow is None and news_surge_ratio is None:
        heat_status = None
    else:
        heat_status = False
    red_lights.append(
        {
            "id": 3,
            "name": "族群過熱／輿情暴增",
            "status": heat_status,
            "detail": f"{sector_note}；{news_note}",
        }
    )

    # 紅燈 4：上游報價轉折（手動旗標）
    rev_sectors = [str(s).strip() for s in (st_cfg.get("manual_quote_reversal_sectors") or []) if str(s).strip()]
    rev_tickers = [str(t).strip() for t in (st_cfg.get("manual_quote_reversal_tickers") or []) if str(t).strip()]
    quote_hit = (ticker in rev_tickers) or any(s in sector for s in rev_sectors if sector)
    red_lights.append(
        {
            "id": 4,
            "name": "上游報價轉折（手動旗標）",
            "status": quote_hit,
            "detail": "已於 config.yaml 標記上游報價轉折警訊" if quote_hit else "未設定報價轉折警訊",
        }
    )

    # 紅燈 5：大盤跌破 60MA / 120MA
    red_lights.append(
        {
            "id": 5,
            "name": "大盤破季線／半年線",
            "status": None if market_regime.light_code == "UNKNOWN" else market_regime.is_red_light_triggered,
            "detail": market_regime.light_label,
        }
    )

    red_light_count = sum(1 for rl in red_lights if rl["status"] is True)
    red_trigger_thr = int(st_cfg.get("red_light_trigger_count", 2))
    if red_light_count >= red_trigger_thr:
        hit_names = "、".join(rl["name"] for rl in red_lights if rl["status"] is True)
        alerts.append(
            f"🚨 第三層高檔派發紅燈亮起（{red_light_count}/5 項：{hit_names}），強制發出減碼／出場警示！"
        )

    # ==================== 6. 運維提醒（提前 7 天） ====================
    rem_days = int(st_cfg.get("reminder_days_before", 7))
    expiry_str = str(position.get("cloud_order_expiry") or "")
    d_exp = _days_until(expiry_str, ref_date)
    if d_exp is not None and d_exp <= rem_days:
        if d_exp < 0:
            reminders.append(f"❗ 雲端智慧單已過期 {abs(d_exp)} 天（到期日 {expiry_str}），請立即重新設定！")
        else:
            reminders.append(f"⏰ 雲端智慧單將於 {d_exp} 天後到期（{expiry_str}），請提前續掛！")

    exdiv_str = str(position.get("ex_dividend_date") or "")
    d_exdiv = _days_until(exdiv_str, ref_date)
    if d_exdiv is not None and 0 <= d_exdiv <= rem_days:
        reminders.append(
            f"⏰ 距離除權息日（{exdiv_str}）僅剩 {d_exdiv} 天：除權息前一日務必撤除雲端單，並於除權息後重設價位與確認成本！"
        )

    return {
        "ticker": ticker,
        "name": name,
        "track": track,
        "sector": sector,
        "stage": stage,
        "avg_cost": avg_cost,
        "current_price": round(close, 2),
        "trade_date": trade_date,
        "unrealized_pct": unrealized_pct,
        "highest_close_since_entry": round(highest_close, 2),
        "max_favorable_pct": max_fav_pct,
        "stage_signal": stage_signal,
        "active_layer": active_layer,
        "exit_levels": exit_levels,
        "alerts": alerts,
        "red_lights": red_lights,
        "red_light_count": red_light_count,
        "disposal_status": disposal_status,
        "reminders": reminders,
        "updated_highest_close": round(highest_close, 4),
    }


def _find_sector_flow(db: CacheDB, market: str, sector: str) -> Optional[Dict[str, Any]]:
    if not sector:
        return None
    cur = db.conn.execute(
        """
        SELECT * FROM sector_flows
        WHERE market = ? AND trade_date = (SELECT MAX(trade_date) FROM sector_flows WHERE market = ?)
        """,
        (market, market),
    )
    rows = [dict(r) for r in cur.fetchall()]
    if not rows:
        return None

    # 精準比對或去尾詞比對（例：「電腦及週邊設備業」對應「電腦及週邊設備類指數」）
    norm_target = sector.replace("業", "").replace("工業", "").replace("類指數", "").strip()
    for r in rows:
        sec_name = str(r["sector_name"])
        if sec_name == sector:
            return r
    for r in rows:
        sec_name = str(r["sector_name"])
        norm_sec = sec_name.replace("類指數", "").replace("工業", "").replace("業", "").strip()
        if norm_target and (norm_target in norm_sec or norm_sec in norm_target):
            return r
    return None


def _find_latest_disposal(db: CacheDB, ticker: str) -> Optional[Dict[str, Any]]:
    cur = db.conn.execute(
        """
        SELECT * FROM announcements
        WHERE ticker = ? AND kind = 'disposal'
        ORDER BY announce_date DESC
        LIMIT 1
        """,
        (ticker,),
    )
    row = cur.fetchone()
    return dict(row) if row else None


def _compute_news_surge_ratio(db: CacheDB, ticker: str) -> Optional[float]:
    """若 news_articles 已累積足夠資料，計算近 7 日相對近 30 日週均篇數倍數。"""
    cur = db.conn.execute("SELECT MIN(published_at), MAX(published_at) FROM news_articles")
    row = cur.fetchone()
    if not row or not row[0] or not row[1]:
        return None
    try:
        min_d = datetime.date.fromisoformat(str(row[0])[:10])
        max_d = datetime.date.fromisoformat(str(row[1])[:10])
    except ValueError:
        return None
    if (max_d - min_d).days < 14:
        return None

    d7 = (max_d - datetime.timedelta(days=7)).isoformat()
    d30 = (max_d - datetime.timedelta(days=30)).isoformat()
    like_pat = f'%"{ticker}"%'

    c7 = int(
        db.conn.execute(
            "SELECT COUNT(*) FROM news_articles WHERE published_at >= ? AND tickers_json LIKE ?",
            (d7, like_pat),
        ).fetchone()[0]
    )
    c30 = int(
        db.conn.execute(
            "SELECT COUNT(*) FROM news_articles WHERE published_at >= ? AND tickers_json LIKE ?",
            (d30, like_pat),
        ).fetchone()[0]
    )
    avg_7d_in_30d = (c30 / 30.0) * 7.0
    if avg_7d_in_30d <= 0:
        return None
    return round(c7 / avg_7d_in_30d, 2)


def monitor_portfolio(
    db: CacheDB,
    cfg: Dict[str, Any],
    portfolio_mgr: PortfolioManager,
    market_regime: MarketRegime,
    update_highest: bool = True,
) -> List[Dict[str, Any]]:
    """載入所有持股，批次執行三層出場監控並可自動回寫進場後最高收盤價。"""
    positions = portfolio_mgr.load_positions()
    results: List[Dict[str, Any]] = []
    highest_updates: Dict[str, float] = {}

    for pos in positions:
        ticker = pos["ticker"]
        info = db.get_stock_info(ticker) or {}
        if not pos.get("name") and info.get("name"):
            pos["name"] = info["name"]
        if not pos.get("sector") and info.get("industry"):
            pos["sector"] = info["industry"]
        market = info.get("market") or "TWSE"

        prices, _applied_ca = db.get_daily_prices_adjusted(ticker, limit=260, ascending=True)
        revs = db.get_monthly_revenues(ticker, limit=14, ascending=True)
        inst_rows = db.get_institutional_history(ticker, limit=10, ascending=True)
        tdcc_rows = db.get_tdcc_history(ticker, limit=6, ascending=True)
        sector_flow = _find_sector_flow(db, market, pos.get("sector") or "")
        disposal_ann = _find_latest_disposal(db, ticker)
        news_ratio = _compute_news_surge_ratio(db, ticker)

        res = evaluate_position(
            position=pos,
            prices=prices,
            revs=revs,
            inst_rows=inst_rows,
            tdcc_rows=tdcc_rows,
            sector_flow=sector_flow,
            disposal_ann=disposal_ann,
            market_regime=market_regime,
            cfg=cfg,
            news_surge_ratio=news_ratio,
        )
        results.append(res)
        if res.get("updated_highest_close") is not None:
            highest_updates[ticker] = float(res["updated_highest_close"])

    if update_highest and highest_updates:
        portfolio_mgr.sync_highest_closes(highest_updates)

    return results
