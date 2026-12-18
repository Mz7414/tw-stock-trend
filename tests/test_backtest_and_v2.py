"""v2 策略三項微調與單支股票回測 API 整合測試。"""

from __future__ import annotations

import datetime
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from fastapi.testclient import TestClient

from src.strategy.screener import _evaluate_candidate_core
from src.utils.config_loader import load_config
from src.web.api import app


def _make_bull_prices(n: int = 150, start_price: float = 220.0, daily_step: float = 0.5, vol_lots: int = 220):
    """建立多頭排列、最後一日放量突破高點的高價股合成日 K。"""
    rows = []
    base_d = datetime.date(2025, 1, 2)
    for i in range(n):
        d = (base_d + datetime.timedelta(days=i)).isoformat()
        c = start_price + i * daily_step
        o = c - 0.5
        h = c + 0.5
        l = o - 0.5
        vol = vol_lots * 1000
        chg = 0.5
        if i == n - 1:
            # 最後一日放量長紅突破（+4.5%，2 倍均量）
            prev_c = rows[-1]["close"]
            o = round(prev_c * 1.002, 2)
            c = round(prev_c * 1.045, 2)
            h = c
            l = o
            vol = int(vol_lots * 1000 * 2.1)
            chg = 4.5
        rows.append(
            {
                "trade_date": d,
                "open": round(o, 2),
                "high": round(h, 2),
                "low": round(l, 2),
                "close": round(c, 2),
                "volume_shares": vol,
                "turnover_twd": round(c * vol, 2),
                "change_pct": chg,
            }
        )
    return rows


def _make_revs(n: int = 14, yoy: float = 35.0):
    rows = []
    for i in range(n):
        y = 2024 + (i // 12)
        m = (i % 12) + 1
        rows.append(
            {
                "year_month": f"{y:04d}-{m:02d}",
                "revenue_thousand": 100000 + i * 5000,
                "mom_pct": 5.0,
                "yoy_pct": yoy,
                "cum_yoy_pct": yoy,
            }
        )
    return rows


def _make_insts(n: int = 12, net_per_day: int = 500_000):
    base_d = datetime.date(2025, 5, 1)
    return [
        {
            "trade_date": (base_d + datetime.timedelta(days=i)).isoformat(),
            "foreign_net_shares": net_per_day // 2,
            "trust_net_shares": net_per_day // 2,
            "dealer_net_shares": 0,
            "total_net_shares": net_per_day,
        }
        for i in range(n)
    ]


def test_v2_liquidity_by_value_primary():
    """高價股均量僅 220 張（<300），但 20 日均成交值 ~6,600 萬（>=5,000 萬），v2 須放行乙軌單兵！"""
    cfg = load_config(ROOT / "config.yaml")
    prices = _make_bull_prices(vol_lots=220, start_price=240.0, daily_step=0.4)
    revs = _make_revs(yoy=32.0)
    insts = _make_insts(net_per_day=300_000)
    info = {"ticker": "7765", "name": "中華資安", "market": "TWSE", "industry": "數位雲端"}

    ev = _evaluate_candidate_core(
        ticker="7765",
        info=info,
        prices=prices,
        revs=revs,
        insts=insts,
        margin={"margin_usage_pct": 12.0, "margin_balance_lots": 500},
        tdcc=[],
        top_sector_norms={},
        resonant_ticker_themes={},
        sentiment={},
        ann_map={},
        cfg=cfg,
    )
    assert ev["status"] == "evaluated"
    assert ev["track_b"] is not None, f"高價股成交值達標應通過乙軌單兵：{ev}"
    print("[PASS] v2 流動性以成交值為主（高價股 220 張／0.66 億順利放行）")


def test_v2_margin_tiered():
    """融資使用率 48%：甲軌須被擋；乙軌在近 5 日融資未暴增時放行並掛 ⚠️高融資注意；暴增 >=10% 須被擋。"""
    cfg = load_config(ROOT / "config.yaml")
    prices = _make_bull_prices(vol_lots=600, start_price=200.0, daily_step=0.5)
    revs = _make_revs(yoy=40.0)
    insts = _make_insts(net_per_day=500_000)
    info = {"ticker": "3450", "name": "聯鈞", "market": "TWSE", "industry": "半導體業"}

    # 情境 1：融資 48%，近 5 日僅 +3% -> 甲軌擋、乙軌放行並帶警示
    margins_calm = [
        {"trade_date": f"2025-05-0{i}", "margin_balance_lots": 10000 + i * 50, "margin_usage_pct": 48.0}
        for i in range(1, 7)
    ]
    ev1 = _evaluate_candidate_core(
        ticker="3450", info=info, prices=prices, revs=revs, insts=insts,
        margin=margins_calm[-1], margins=margins_calm, tdcc=[],
        top_sector_norms={}, resonant_ticker_themes={}, sentiment={}, ann_map={}, cfg=cfg,
    )
    assert ev1["track_a"] is None, "融資 48% 甲軌應維持嚴格封鎖"
    assert ev1["track_b"] is not None, "融資 48% 且未暴增，乙軌應放行"
    assert ev1["track_b"]["high_margin_warning"] is True
    assert any("高融資注意" in w for w in ev1["track_b"]["risk_warnings"])

    # 情境 2：融資 48%，近 5 日暴增 +15% -> 乙軌也應封鎖
    margins_surge = [
        {"trade_date": "2025-05-01", "margin_balance_lots": 10000, "margin_usage_pct": 42.0},
        {"trade_date": "2025-05-06", "margin_balance_lots": 11500, "margin_usage_pct": 48.0},
    ]
    ev2 = _evaluate_candidate_core(
        ticker="3450", info=info, prices=prices, revs=revs, insts=insts,
        margin=margins_surge[-1], margins=margins_surge, tdcc=[],
        top_sector_norms={}, resonant_ticker_themes={}, sentiment={}, ann_map={}, cfg=cfg,
    )
    assert ev2["track_b"] is None, "融資 48% 且 5 日暴增 15% 應封鎖"
    print("[PASS] v2 融資分軌分級（甲軌嚴守<40%、乙軌40~55%依增速放行並加註警示）")


def test_v2_high_level_warning_and_pullback_tightening():
    """高位階風險（距年低 > 150%）應標註警示，且甲軌縮量回測須近 5 日法人續買才放行。"""
    cfg = load_config(ROOT / "config.yaml")
    # 建構從 100 漲到 310（+210%）且最後一日縮量回測 5MA 收紅的序列
    prices = []
    base_d = datetime.date(2025, 1, 2)
    for i in range(150):
        d = (base_d + datetime.timedelta(days=i)).isoformat()
        c = 100.0 + i * 1.4
        o = c - 0.5
        h = c + 0.8
        l = o - 0.5
        vol = 1000 * 1000
        chg = 0.6
        if i == 149:
            # 最後一日縮量回測 5MA 止穩收紅
            ma5_approx = sum(p["close"] for p in prices[-4:]) / 4.0
            l = round(ma5_approx * 0.995, 2)
            o = round(ma5_approx * 1.001, 2)
            c = round(ma5_approx * 1.008, 2)
            h = round(c * 1.003, 2)
            vol = 700 * 1000
            chg = 0.5
        prices.append(
            {
                "trade_date": d, "open": round(o, 2), "high": round(h, 2),
                "low": round(l, 2), "close": round(c, 2),
                "volume_shares": vol, "turnover_twd": round(c * vol, 2), "change_pct": chg,
            }
        )
    revs = _make_revs(yoy=50.0)
    info = {"ticker": "2408", "name": "南亞科", "market": "TWSE", "industry": "半導體業"}

    # 10 日投信合計為正，但近 5 日轉為賣超 -> 高位階縮量回測應被擋下！
    insts_selling_5d = []
    for i in range(10):
        net = 1_000_000 if i < 5 else -100_000
        insts_selling_5d.append(
            {
                "trade_date": f"2025-05-{i+1:02d}",
                "foreign_net_shares": 0,
                "trust_net_shares": net,
                "dealer_net_shares": 0,
                "total_net_shares": net,
            }
        )
    ev_blocked = _evaluate_candidate_core(
        ticker="2408", info=info, prices=prices, revs=revs, insts=insts_selling_5d,
        margin={"margin_usage_pct": 15.0}, tdcc=[],
        top_sector_norms={}, resonant_ticker_themes={}, sentiment={}, ann_map={}, cfg=cfg,
    )
    assert ev_blocked["track_a"] is None, "高位階且近 5 日法人轉賣，甲軌縮量回測應被擋下"

    # 若近 5 日法人續買 -> 放行但必須帶 ⚠️高位階風險 警示！
    insts_buying = _make_insts(n=10, net_per_day=500_000)
    ev_pass = _evaluate_candidate_core(
        ticker="2408", info=info, prices=prices, revs=revs, insts=insts_buying,
        margin={"margin_usage_pct": 15.0}, tdcc=[],
        top_sector_norms={}, resonant_ticker_themes={}, sentiment={}, ann_map={}, cfg=cfg,
    )
    assert ev_pass["track_a"] is not None
    assert ev_pass["track_a"]["high_level_warning"] is True
    assert any("高位階風險" in w for w in ev_pass["track_a"]["risk_warnings"])
    print("[PASS] v2 高位階風險警示與高檔縮量回測法人收緊規則正確")


def test_web_backtest_api_and_sidebar():
    """測試 /api/backtest/run 端點與首頁側邊欄『回測』按鈕位置（須在『設定』上方）。"""
    client = TestClient(app)

    # 1. 檢查側邊欄順序：歷史報告 -> 回測 -> 設定
    r_home = client.get("/")
    assert r_home.status_code == 200
    html = r_home.text
    pos_reports = html.index('data-tab="reports"')
    pos_backtest = html.index('data-tab="backtest"')
    pos_settings = html.index('data-tab="settings"')
    assert pos_reports < pos_backtest < pos_settings, "側邊欄『回測』按鈕必須位於『設定』上方"
    assert "<span>回測</span>" in html
    print("[PASS] 首頁側邊欄『回測』按鈕正確位於『設定』上方")

    # 2. 測試 /api/backtest/run（命中剛才快取的 6446、7765、2498，毫秒回應）
    r_6446 = client.post("/api/backtest/run", json={"ticker": "6446", "start_date": "2022-01-01", "end_date": "2026-12-11"})
    assert r_6446.status_code == 200, r_6446.text
    d6446 = r_6446.json()
    assert d6446["meta"]["ticker"] == "6446"
    assert len(d6446["series"]) > 500
    assert len(d6446["key_signals"]) > 10
    assert "GREEN" in d6446["regime_breakdown"]
    assert len(d6446["block_summary"]) > 0

    r_2498 = client.post("/api/backtest/run", json={"ticker": "2498", "start_date": "2022-01-01", "end_date": "2026-12-11"})
    assert r_2498.status_code == 200
    assert len(r_2498.json()["key_signals"]) == 0, "2498 宏達電 2022-2026 應為 0 訊號"

    # 3. 錯誤日期應回傳 400
    r_bad = client.post("/api/backtest/run", json={"ticker": "6446", "start_date": "2026-12-01", "end_date": "2025-01-01"})
    assert r_bad.status_code == 400
    print(f"[PASS] /api/backtest/run 實測通過（6446 訊號 {len(d6446['key_signals'])} 筆、2498 空頭 0 筆、錯誤日期 400 防呆）")


if __name__ == "__main__":
    test_v2_liquidity_by_value_primary()
    test_v2_margin_tiered()
    test_v2_high_level_warning_and_pullback_tightening()
    test_web_backtest_api_and_sidebar()
    print("\n=== v2 策略與單股回測 Web API 全部測試通過 ===")
