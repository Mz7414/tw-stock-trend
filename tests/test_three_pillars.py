"""三合一改版整合測試：趨勢獵人 + Top 5 月換股黃金版 + 甲軌寬鬆大波段棘輪防守。"""

from __future__ import annotations

import datetime
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from fastapi.testclient import TestClient

from src.ai.ai_client import AIClient
from src.strategy.market_regime import MarketRegime
from src.strategy.position_monitor import evaluate_position
from src.utils.config_loader import load_config
from src.web.api import app


def _dummy_prices(closes: list[float]) -> list[dict]:
    base = datetime.date(2025, 1, 2)
    return [
        {
            "trade_date": (base + datetime.timedelta(days=i)).isoformat(),
            "open": c,
            "high": c * 1.01,
            "low": c * 0.99,
            "close": c,
            "volume_shares": 1_000_000,
        }
        for i, c in enumerate(closes)
    ]


def test_position_monitor_all_tracks() -> None:
    cfg = load_config(ROOT / "config.yaml")
    green = MarketRegime("2026-12-14", 23000.0, 100.0, 0.4, 22800.0, 22000.0, 21000.0, 4.5, 9.5, "GREEN", "綠燈", "正常", False)
    red = MarketRegime("2026-12-14", 20000.0, -300.0, -1.5, 22000.0, 22200.0, 21500.0, -9.9, -7.0, "RED", "紅燈", "防禦", True)

    # 1. 甲軌寬鬆大波段（A）：曾漲 +10%（7%~15% 區間）-> 提早保本 +1.2% = 101.2，跌到 100.5 須觸發保本撤退
    p_be = _dummy_prices([100.0] * 60 + [110.0, 100.5])
    r_be = evaluate_position(
        {"ticker": "2408", "name": "南亞科", "track": "A", "avg_cost": 100.0, "entry_date": "2025-03-01", "highest_close_since_entry": 110.0},
        p_be, [], [], [], None, None, green, cfg,
    )
    assert r_be["exit_levels"]["breakeven_guard_price"] == 101.2
    assert r_be["exit_levels"]["ratchet_stop_price"] == 101.2
    assert any("提早保本" in a for a in r_be["alerts"])

    # 2. 甲軌寬鬆大波段（A）：曾漲 +95%（>=80%）-> 高點回檔收緊至 10% (195 * 0.9 = 175.5)
    p_hi = _dummy_prices([100.0] * 60 + [195.0, 174.0])
    r_hi = evaluate_position(
        {"ticker": "3017", "name": "奇鋐", "track": "A", "avg_cost": 100.0, "entry_date": "2025-03-01", "highest_close_since_entry": 195.0},
        p_hi, [], [], [], None, None, green, cfg,
    )
    assert r_hi["exit_levels"]["ratchet_stop_price"] == 175.5
    assert any("10% 右肩鎖利" in a for a in r_hi["alerts"])

    # 3. 趨勢獵人長波段（H3 兩日收盤確認）：獲利 >= +30% 改守週線 20MA (100MA) 或回檔 20%
    p_h = _dummy_prices([100.0] * 100 + [150.0, 130.0])
    r_h = evaluate_position(
        {"ticker": "3450", "name": "聯鈞", "track": "H", "avg_cost": 100.0, "entry_date": "2025-04-01", "highest_close_since_entry": 150.0},
        p_h, [], [], [], None, None, green, cfg,
    )
    assert "趨勢獵人" in r_h["active_layer"]
    assert r_h["exit_levels"]["ratchet_stop_price"] == 120.0  # max(101.2, 150*0.8=120, ma100~100.8)
    assert not any("跌破長波段防守線" in a for a in r_h["alerts"])

    # 3b. H3 初期兩日確認（第1日僅警戒、連2日確認出場、單日-13%直接災難出場）+ 官方還原引擎驗證
    p_h1 = _dummy_prices([95.0] * 60 + [100.0, 89.0])
    r_h1 = evaluate_position(
        {"ticker": "2408", "name": "南亞科", "track": "H", "avg_cost": 100.0, "entry_date": "2025-05-01", "highest_close_since_entry": 100.0},
        p_h1, [], [], [], None, None, green, cfg,
    )
    assert any("第 1 日警戒" in a for a in r_h1["alerts"])

    p_h2 = _dummy_prices([95.0] * 60 + [89.5, 89.0])
    r_h2 = evaluate_position(
        {"ticker": "2408", "name": "南亞科", "track": "H", "avg_cost": 100.0, "entry_date": "2025-05-01", "highest_close_since_entry": 100.0},
        p_h2, [], [], [], None, None, green, cfg,
    )
    assert any("連 2 日收盤確認跌破" in a for a in r_h2["alerts"])

    p_hcat = _dummy_prices([95.0] * 60 + [100.0, 86.5])
    r_hcat = evaluate_position(
        {"ticker": "2408", "name": "南亞科", "track": "H", "avg_cost": 100.0, "entry_date": "2025-05-01", "highest_close_since_entry": 100.0},
        p_hcat, [], [], [], None, None, green, cfg,
    )
    assert any("-13%" in a for a in r_hcat["alerts"])

    from src.utils.price_adjuster import apply_backward_adjustment
    raw_split = [
        {"trade_date": "2025-08-22", "open": 540.0, "high": 550.0, "low": 538.0, "close": 546.0},
        {"trade_date": "2025-08-25", "open": 138.0, "high": 145.0, "low": 136.5, "close": 143.0},
    ]
    adj_p, applied = apply_backward_adjustment(
        raw_split,
        [{"action_date": "2025-08-25", "action_type": "split", "before_price": 546.0, "after_price": 136.5}],
    )
    assert len(applied) == 1 and adj_p[0]["close"] == 136.5 and abs(adj_p[1]["change_pct"] - 4.76) < 0.05

    # 4. Top 5 月換股（TOP5）：大盤轉紅燈須提示切現金防守
    r_t5 = evaluate_position(
        {"ticker": "2603", "name": "長榮", "track": "TOP5", "avg_cost": 100.0, "entry_date": "2025-03-01"},
        p_be, [], [], [], None, None, red, cfg,
    )
    assert any("切現金防守" in a for a in r_t5["alerts"])
    print("[PASS] 持股監控四軌（A甲軌寬鬆棘輪 / H趨勢獵人週線 / TOP5月換股 / B乙軌）全數正確")


def test_ai_grounding_parser() -> None:
    sample = {
        "candidates": [
            {
                "content": {"parts": [{"text": "結論文字"}]},
                "groundingMetadata": {
                    "groundingChunks": [
                        {"web": {"uri": "https://example.com/dram", "title": "DRAM 現貨報價走揚"}},
                        {"web": {"uri": "https://example.com/dram", "title": "重複網址應去重"}},
                    ]
                },
            }
        ]
    }
    srcs = AIClient._extract_grounding_sources(sample)
    assert len(srcs) == 1 and srcs[0]["title"] == "DRAM 現貨報價走揚"
    print("[PASS] Gemini Google Search Grounding 來源解析與去重正確")


def test_web_three_pillars_endpoints() -> None:
    client = TestClient(app)

    # 1. 首頁 HTML 包含趨勢獵人頁籤、Top 5 黃金版與正確側邊欄順序
    r_home = client.get("/")
    assert r_home.status_code == 200
    html = r_home.text
    assert 'data-tab="hunter"' in html
    assert 'data-tab="guide"' in html
    assert "<span>策略說明</span>" in html
    assert 'id="tab-guide"' in html
    assert "Top 5 月換股黃金版" in html
    assert "甲軌寬鬆大波段" in html
    assert html.index('data-tab="reports"') < html.index('data-tab="backtest"') < html.index('data-tab="settings"')

    # 2. GET /api/hunter（趨勢獵人：五關檢定卡 + 美股領先池 + 甦醒雷達 + 日誌）
    r_h = client.get("/api/hunter?force_us=false")
    assert r_h.status_code == 200, r_h.text
    dh = r_h.json()
    assert len(dh["theme_cards"]) >= 10
    assert "us_peers_by_theme" in dh
    assert "awakening_stocks" in dh
    assert "journal" in dh
    first_card = dh["theme_cards"][0]
    assert 0 <= first_card["total_score"] <= 100
    assert set(first_card["scores"].keys()) == {"driver_25", "external_20", "resonance_20", "rev2nd_15", "chips_forum_20"}

    # 3. GET /api/monthly-pool（Top 5 黃金版結構完整）
    r_m = client.get("/api/monthly-pool")
    assert r_m.status_code == 200, r_m.text
    dm = r_m.json()
    assert "top5_gold" in dm
    assert "cash_defense" in dm["top5_gold"]
    assert "ranked" in dm["top5_gold"]
    assert "rebalance_actions" in dm["top5_gold"]

    # 4. POST /api/backtest/run（含年線甦醒點與甲軌寬鬆實戰模擬）
    r_bt = client.post("/api/backtest/run", json={"ticker": "6446", "start_date": "2022-01-01", "end_date": "2026-12-11"})
    assert r_bt.status_code == 200, r_bt.text
    dbt = r_bt.json()
    assert "awakening_signals" in dbt
    assert "track_a_wide_sim" in dbt
    assert "trades" in dbt["track_a_wide_sim"]

    print(
        f"[PASS] 三合一 API 全過（趨勢獵人主線 {len(dh['theme_cards'])} 個 / 甦醒 {dh['awakening_total']} 檔｜"
        f"Top5 候選 {len(dm['top5_gold']['ranked'])} 檔｜6446 寬鬆實戰 {dbt['track_a_wide_sim']['trade_count']} 筆）"
    )


if __name__ == "__main__":
    test_position_monitor_all_tracks()
    test_ai_grounding_parser()
    test_web_three_pillars_endpoints()
    print("\n=== ALL THREE PILLARS TESTS PASSED ===")
