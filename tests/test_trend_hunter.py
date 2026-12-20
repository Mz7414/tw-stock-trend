"""趨勢嗅探專版核心測試：兩日確認停損、官方還原引擎、Gemini Grounding 解析與 Web API。"""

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
from src.utils.price_adjuster import apply_backward_adjustment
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


def test_h3_exit_and_price_adjuster() -> None:
    cfg = load_config("config.yaml")
    green = MarketRegime("2026-12-14", 23000.0, 100.0, 0.4, 22800.0, 22000.0, 21000.0, 4.5, 9.5, "GREEN", "綠燈", "正常", False)

    # 獲利 >= +30% 改守 100MA 或回檔 20%
    p_h = _dummy_prices([100.0] * 100 + [150.0, 130.0])
    r_h = evaluate_position(
        {"ticker": "3450", "name": "聯鈞", "track": "H", "avg_cost": 100.0, "entry_date": "2025-04-01", "highest_close_since_entry": 150.0},
        p_h, [], [], [], None, None, green, cfg,
    )
    assert "趨勢嗅探" in r_h["active_layer"]
    assert r_h["exit_levels"]["ratchet_stop_price"] == 120.0

    # Day 1 僅警戒
    p_h1 = _dummy_prices([95.0] * 60 + [100.0, 89.0])
    r_h1 = evaluate_position(
        {"ticker": "2408", "name": "南亞科", "track": "H", "avg_cost": 100.0, "entry_date": "2025-05-01", "highest_close_since_entry": 100.0},
        p_h1, [], [], [], None, None, green, cfg,
    )
    assert any("第 1 日警戒" in a for a in r_h1["alerts"])

    # Day 2 連 2 日確認跌破
    p_h2 = _dummy_prices([95.0] * 60 + [89.5, 89.0])
    r_h2 = evaluate_position(
        {"ticker": "2408", "name": "南亞科", "track": "H", "avg_cost": 100.0, "entry_date": "2025-05-01", "highest_close_since_entry": 100.0},
        p_h2, [], [], [], None, None, green, cfg,
    )
    assert any("連 2 日收盤確認跌破" in a for a in r_h2["alerts"])

    # 單日 -13% 災難直出
    p_hcat = _dummy_prices([95.0] * 60 + [100.0, 86.5])
    r_hcat = evaluate_position(
        {"ticker": "2408", "name": "南亞科", "track": "H", "avg_cost": 100.0, "entry_date": "2025-05-01", "highest_close_since_entry": 100.0},
        p_hcat, [], [], [], None, None, green, cfg,
    )
    assert any("-13%" in a for a in r_hcat["alerts"])

    # 官方 1 拆 4 還原驗證
    raw_split = [
        {"trade_date": "2025-08-22", "open": 540.0, "high": 550.0, "low": 538.0, "close": 546.0},
        {"trade_date": "2025-08-25", "open": 138.0, "high": 145.0, "low": 136.5, "close": 143.0},
    ]
    adj_p, applied = apply_backward_adjustment(
        raw_split,
        [{"action_date": "2025-08-25", "action_type": "split", "before_price": 546.0, "after_price": 136.5}],
    )
    assert len(applied) == 1 and adj_p[0]["close"] == 136.5 and abs(adj_p[1]["change_pct"] - 4.76) < 0.05
    print("[PASS] 兩日確認停損與官方還原引擎正確")


def test_ai_grounding_parser() -> None:
    sample = {
        "candidates": [
            {
                "content": {"parts": [{"text": "結論"}]},
                "groundingMetadata": {
                    "groundingChunks": [
                        {"web": {"uri": "https://example.com/a", "title": "報價走揚"}},
                        {"web": {"uri": "https://example.com/a", "title": "重複"}},
                    ]
                },
            }
        ]
    }
    srcs = AIClient._extract_grounding_sources(sample)
    assert len(srcs) == 1 and srcs[0]["title"] == "報價走揚"
    print("[PASS] Gemini Google Search Grounding 來源解析正確")


def test_web_trend_hunter_endpoints() -> None:
    client = TestClient(app)

    r_home = client.get("/")
    assert r_home.status_code == 200
    html = r_home.text
    assert 'data-tab="hunter"' in html
    assert 'data-tab="screener"' not in html
    assert 'data-tab="backtest"' not in html

    assert client.get("/api/screener").status_code == 404
    assert client.get("/api/monthly-pool").status_code == 404
    assert client.post("/api/backtest/run", json={"ticker": "2330"}).status_code == 404

    r_h = client.get("/api/hunter?force_us=false")
    assert r_h.status_code == 200, r_h.text
    dh = r_h.json()
    assert len(dh["theme_cards"]) >= 10
    assert "awakening_stocks" in dh

    r_d = client.get("/api/dashboard")
    assert r_d.status_code == 200, r_d.text
    assert "market_regime" in r_d.json()
    print(f"[PASS] 純趨勢嗅探 Web API 全過（主線 {len(dh['theme_cards'])} 個 / 甦醒 {dh['awakening_total']} 檔）")


def test_ai_veto_and_driver_tier_gate() -> None:
    from src.strategy.trend_hunter import evaluate_ai_driver_gate

    g_veto = evaluate_ai_driver_gate(
        {"driver_score_25": 22, "driver_tier": 1, "false_catalyst_veto": True, "veto_reason": "重訊澄清無訂單"},
        other_four_score=66,
        has_tw_momentum=True,
        base_driver_score=14,
    )
    assert g_veto["driver_score"] == 0 and g_veto["total_score"] <= 49 and g_veto["tier_code"] == "VETO"

    g_t3 = evaluate_ai_driver_gate(
        {"driver_score_25": 15, "driver_tier": 3, "false_catalyst_veto": False},
        other_four_score=65,
        has_tw_momentum=True,
        base_driver_score=14,
    )
    assert g_t3["driver_score"] == 11 and g_t3["total_score"] == 54 and g_t3["tier_code"] == "COLD" and g_t3["ai_downgraded"]

    g_fade = evaluate_ai_driver_gate(
        {"driver_score_25": 20, "driver_tier": 1, "cycle_fade_warning": True, "risk_warning": "NAND 現貨回落 20%"},
        other_four_score=64,
        has_tw_momentum=True,
        base_driver_score=14,
    )
    assert g_fade["driver_score"] == 15 and g_fade["total_score"] == 74 and g_fade["tier_code"] == "WATCH" and g_fade["ai_cycle_fade"]

    g_t2 = evaluate_ai_driver_gate(
        {"driver_score_25": 21, "driver_tier": 2, "false_catalyst_veto": False},
        other_four_score=64,
        has_tw_momentum=True,
        base_driver_score=14,
    )
    assert g_t2["driver_score"] == 17 and g_t2["total_score"] == 74 and g_t2["tier_code"] == "WATCH" and g_t2["ai_downgraded"]

    g_t1 = evaluate_ai_driver_gate(
        {"driver_score_25": 23, "driver_tier": 1, "false_catalyst_veto": False},
        other_four_score=64,
        has_tw_momentum=True,
        base_driver_score=14,
    )
    assert g_t1["driver_score"] == 23 and g_t1["total_score"] == 87 and g_t1["tier_code"] == "CORE" and not g_t1["ai_downgraded"]
    print("[PASS] 假催化一票否決與驅動 1/2/3 級強制降等規則正確")


if __name__ == "__main__":
    test_h3_exit_and_price_adjuster()
    test_ai_grounding_parser()
    test_web_trend_hunter_endpoints()
    test_ai_veto_and_driver_tier_gate()
    print("\n=== ALL TREND SNIFFER TESTS PASSED ===")
