"""大盤位階燈號引擎（TAIEX vs 60MA / 120MA）。"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Dict, List, Optional, Sequence

from src.storage.db import CacheDB


def compute_sma(values: Sequence[float], window: int) -> Optional[float]:
    """計算最後一筆的簡單移動平均線；資料不足時回傳 None（嚴禁估算）。"""
    if window <= 0 or len(values) < window:
        return None
    slice_vals = values[-window:]
    return sum(slice_vals) / window


@dataclass
class MarketRegime:
    """大盤位階評估結果。"""

    trade_date: str
    close: Optional[float]
    change: Optional[float]
    change_pct: Optional[float]
    ma20: Optional[float]
    ma60: Optional[float]
    ma120: Optional[float]
    bias_ma60_pct: Optional[float]
    bias_ma120_pct: Optional[float]
    light_code: str          # 'GREEN' | 'YELLOW' | 'RED' | 'UNKNOWN'
    light_label: str         # 繁體中文燈號說明
    action_advice: str       # 操作建議
    is_red_light_triggered: bool  # 是否觸發第三層紅燈第 5 項（大盤破 60MA / 120MA）

    def to_dict(self) -> Dict[str, Any]:
        return {
            "trade_date": self.trade_date,
            "close": self.close,
            "change": self.change,
            "change_pct": self.change_pct,
            "ma20": self.ma20,
            "ma60": self.ma60,
            "ma120": self.ma120,
            "bias_ma60_pct": self.bias_ma60_pct,
            "bias_ma120_pct": self.bias_ma120_pct,
            "light_code": self.light_code,
            "light_label": self.light_label,
            "action_advice": self.action_advice,
            "is_red_light_triggered": self.is_red_light_triggered,
        }


def evaluate_market_regime_from_rows(
    rows: List[Dict[str, Any]],
    ma_short: int = 60,
    ma_long: int = 120,
) -> MarketRegime:
    """由時間由舊到新排序的 TAIEX 日 K 列表判定大盤位階燈號。"""
    valid = [r for r in rows if r.get("close") is not None]
    if not valid:
        return MarketRegime(
            trade_date="N/A",
            close=None,
            change=None,
            change_pct=None,
            ma20=None,
            ma60=None,
            ma120=None,
            bias_ma60_pct=None,
            bias_ma120_pct=None,
            light_code="UNKNOWN",
            light_label="⚪ N/A（待人工確認：缺乏大盤指數資料）",
            action_advice="請先執行資料同步或人工確認加權指數與季線／半年線位置。",
            is_red_light_triggered=False,
        )

    closes = [float(r["close"]) for r in valid]
    latest = valid[-1]
    close = closes[-1]
    ma20 = compute_sma(closes, 20)
    ma60 = compute_sma(closes, ma_short)
    ma120 = compute_sma(closes, ma_long)

    bias60 = round(((close - ma60) / ma60) * 100.0, 2) if ma60 else None
    bias120 = round(((close - ma120) / ma120) * 100.0, 2) if ma120 else None

    if ma60 is None or ma120 is None:
        light_code = "UNKNOWN"
        light_label = "⚪ N/A（待人工確認：歷史天數不足 120 日）"
        advice = "大盤歷史資料不足以同時計算季線與半年線，請補齊歷史資料或人工確認。"
        red_flag = False
    elif close >= ma60:
        light_code = "GREEN"
        light_label = "🟢 綠燈（多頭常態）"
        advice = "站穩季線之上，依甲／乙軌紀律正常篩選與操作。"
        red_flag = False
    elif close >= ma120:
        light_code = "YELLOW"
        light_label = "🟡 黃燈（破季線警戒）"
        advice = "跌破季線但守住半年線；建議緊縮觀察、嚴控追價並留意持股減碼訊號。"
        red_flag = True
    else:
        light_code = "RED"
        light_label = "🔴 紅燈（破半年線防禦）"
        advice = "跌破半年線進入防禦模式；暫停積極擴張，僅留最強領頭羊並嚴格執行停利停損。"
        red_flag = True

    return MarketRegime(
        trade_date=str(latest.get("trade_date") or ""),
        close=round(close, 2),
        change=round(float(latest["change"]), 2) if latest.get("change") is not None else None,
        change_pct=round(float(latest["change_pct"]), 2) if latest.get("change_pct") is not None else None,
        ma20=round(ma20, 2) if ma20 is not None else None,
        ma60=round(ma60, 2) if ma60 is not None else None,
        ma120=round(ma120, 2) if ma120 is not None else None,
        bias_ma60_pct=bias60,
        bias_ma120_pct=bias120,
        light_code=light_code,
        light_label=light_label,
        action_advice=advice,
        is_red_light_triggered=red_flag,
    )


def evaluate_market_regime(db: CacheDB, cfg: Dict[str, Any]) -> MarketRegime:
    """由本地快取資料庫讀取 TAIEX 並判定最新大盤位階燈號。"""
    st_cfg = cfg.get("strategy") or {}
    ma_short = int(st_cfg.get("market_ma_short", 60))
    ma_long = int(st_cfg.get("market_ma_long", 120))
    rows = db.get_market_index("TAIEX", limit=max(ma_long + 30, 160), ascending=True)
    return evaluate_market_regime_from_rows(rows, ma_short=ma_short, ma_long=ma_long)
