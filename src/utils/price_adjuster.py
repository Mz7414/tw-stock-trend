"""台股官方公司行動（拆股／面額變更／除權息／現金減資）向後還原計算工具。

設計原則：
1. 採用證交所／櫃買中心公布之精確官方前後參考價（before_price -> after_price），
   單次事件縮放係數 k = after_price / before_price。
2. 向後還原（Backward Adjustment）：最新交易日永遠維持真實市價，過去歷史 K 線
   乘上累積係數 K(t) = Π_{action_date > t} k，使 20/60/100/240MA、RS60、停損價與回測 100% 連續無縫。
3. 不改動原始輸入 dict，回傳新列表與套用明細。
"""

from __future__ import annotations

from typing import Any, Dict, List, Sequence, Tuple


def detect_unadjusted_jumps(
    prices: Sequence[Dict[str, Any]], threshold_pct: float = 12.5
) -> List[Dict[str, Any]]:
    """偵測尚未還原的隔夜異常跳空（台股漲跌幅上限 ±10%，日收盤變動 > 12.5% 幾乎必為拆股／除權息／減資）。"""
    valid = [p for p in prices if p.get("close") is not None and float(p["close"]) > 0]
    jumps: List[Dict[str, Any]] = []
    for i in range(1, len(valid)):
        c0 = float(valid[i - 1]["close"])
        c1 = float(valid[i]["close"])
        pct = (c1 / c0 - 1.0) * 100.0
        if abs(pct) >= threshold_pct:
            jumps.append(
                {
                    "date": str(valid[i].get("trade_date") or ""),
                    "prev_close": round(c0, 2),
                    "close": round(c1, 2),
                    "raw_chg_pct": round(pct, 2),
                }
            )
    return jumps


def apply_backward_adjustment(
    prices: Sequence[Dict[str, Any]],
    actions: Sequence[Dict[str, Any]],
) -> Tuple[List[Dict[str, Any]], List[Dict[str, Any]]]:
    """套用官方公司行動係數進行精確向後還原。

    Args:
        prices: 依 trade_date 升冪排序之日 K 列表。
        actions: 來自 corporate_actions 表之事件列表，須含 action_date 與 factor（或 before_price/after_price）。

    Returns:
        (adjusted_prices, applied_actions)
    """
    if not prices:
        return [], []

    # 先確認排序與時間區間
    first_date = str(prices[0].get("trade_date") or "")
    last_date = str(prices[-1].get("trade_date") or "")

    # 篩選落在區間內（strictly > first_date 且 <= last_date）的有效事件，並合併同日多重事件
    by_date: Dict[str, float] = {}
    applied: List[Dict[str, Any]] = []
    for act in sorted(actions or [], key=lambda x: str(x.get("action_date") or "")):
        ad = str(act.get("action_date") or "").strip()
        if not ad or ad <= first_date or ad > last_date:
            continue
        factor = act.get("factor")
        if factor is None:
            bp = act.get("before_price")
            ap = act.get("after_price")
            if bp and ap and float(bp) > 0 and float(ap) > 0:
                factor = float(ap) / float(bp)
        if factor is None:
            continue
        f_val = float(factor)
        if f_val <= 0 or abs(f_val - 1.0) < 1e-6:
            continue
        by_date[ad] = by_date.get(ad, 1.0) * f_val
        applied.append(
            {
                "action_date": ad,
                "action_type": str(act.get("action_type") or "event"),
                "before_price": act.get("before_price"),
                "after_price": act.get("after_price"),
                "factor": round(f_val, 6),
                "note": str(act.get("note") or ""),
            }
        )

    if not by_date:
        return [dict(p) for p in prices], []

    # 由新到舊累加還原係數（每個 K 棒乘上所有發生在該日「之後」的事件係數）
    action_dates_desc = sorted(by_date.keys(), reverse=True)
    act_ptr = 0
    cum_factor = 1.0
    n = len(prices)
    adj_rev: List[Dict[str, Any]] = []

    for i in range(n - 1, -1, -1):
        p = dict(prices[i])
        d = str(p.get("trade_date") or "")
        while act_ptr < len(action_dates_desc) and action_dates_desc[act_ptr] > d:
            cum_factor *= by_date[action_dates_desc[act_ptr]]
            act_ptr += 1

        if abs(cum_factor - 1.0) > 1e-6:
            for k in ("open", "high", "low", "close"):
                v = p.get(k)
                if v is not None:
                    p[k] = round(float(v) * cum_factor, 2)
        p["_adj_factor"] = round(cum_factor, 6)
        adj_rev.append(p)

    adj_prices = list(reversed(adj_rev))

    # 重算還原後的單日漲跌幅（讓除權息／拆股當日的 change_pct 回到真實漲跌幅）
    prev_c = None
    for p in adj_prices:
        c = p.get("close")
        if c is not None and float(c) > 0:
            c_f = float(c)
            if prev_c and prev_c > 0:
                p["change_pct"] = round((c_f / prev_c - 1.0) * 100.0, 2)
                p["change"] = round(c_f - prev_c, 2)
            prev_c = c_f

    return adj_prices, applied
