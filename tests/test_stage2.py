"""Stage 2 完整單元與實測驗證：大盤燈號、持股紀錄 CRUD、三層出場監控與報告輸出。"""

from __future__ import annotations

import datetime
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from src.portfolio.manager import PortfolioManager
from src.reporting.monitor_report import write_monitor_report
from src.storage.db import CacheDB
from src.strategy.market_regime import evaluate_market_regime, evaluate_market_regime_from_rows
from src.strategy.position_monitor import evaluate_position, monitor_portfolio
from src.utils.config_loader import load_config


def _make_prices(closes, start="2026-10-01", vol=1_000_000, opens=None, highs=None):
    base = datetime.date.fromisoformat(start)
    rows = []
    for i, c in enumerate(closes):
        d = (base + datetime.timedelta(days=i)).isoformat()
        op = opens[i] if opens else c
        hi = highs[i] if highs else max(op, c)
        rows.append(
            {
                "trade_date": d,
                "open": op,
                "high": hi,
                "low": min(op, c),
                "close": c,
                "volume_shares": vol[i] if isinstance(vol, list) else vol,
            }
        )
    return rows


def test_market_regime() -> None:
    # 綠燈：收盤 > 60MA > 120MA
    up_rows = _make_prices([20000 + i * 20 for i in range(130)])
    g = evaluate_market_regime_from_rows(up_rows)
    assert g.light_code == "GREEN" and not g.is_red_light_triggered

    # 黃燈：跌破 60MA 但高於 120MA
    yellow_closes = [20000 + i * 30 for i in range(120)] + [22200] * 10
    y = evaluate_market_regime_from_rows(_make_prices(yellow_closes))
    assert y.light_code == "YELLOW" and y.is_red_light_triggered

    # 紅燈：跌破 120MA
    red_closes = [22000 - i * 20 for i in range(130)]
    r = evaluate_market_regime_from_rows(_make_prices(red_closes))
    assert r.light_code == "RED" and r.is_red_light_triggered

    print("[PASS] 大盤綠／黃／紅燈判定全部正確")


def test_portfolio_crud() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        p_path = Path(tmp) / "portfolio.json"
        j_path = Path(tmp) / "trade_journal.csv"
        pm = PortfolioManager(portfolio_path=p_path, journal_path=j_path)

        # 新增
        pos = pm.add_position(
            ticker="3017",
            name="奇鋐",
            track="A",
            sector="電腦及週邊設備業",
            avg_cost=100.0,
            entry_date="2026-11-01",
            breakout_low=96.0,
            cloud_order_expiry="2026-12-15",
            entry_reason="測試買進",
        )
        assert pos["stage"] == 1 and pos["avg_cost"] == 100.0

        # 更新（升 Stage 2 並同步最高收盤）
        pm.update_position("3017", stage=2, avg_cost=104.0)
        pm.sync_highest_closes({"3017": 125.0})
        cur = pm.get_position("3017")
        assert cur is not None and cur["stage"] == 2 and cur["highest_close_since_entry"] == 125.0

        # 分批獲利了結（保留持股）
        rec1 = pm.close_position("3017", exit_price=120.0, exit_date="2026-12-05", exit_trigger="第二層鎖利", partial=True)
        assert rec1["return_pct"] == 15.38
        assert pm.get_position("3017") is not None

        # 全數平倉（移除持股）
        rec2 = pm.close_position("3017", exit_price=118.0, exit_date="2026-12-10", exit_trigger="第二層破月線", partial=False)
        assert rec2["max_favorable_pct"] == 20.19
        assert pm.get_position("3017") is None
        assert len(pm.load_journal()) == 2
        print("[PASS] PortfolioManager 新增／更新／分批鎖利／全數平倉全部正確")


def test_three_layer_monitor() -> None:
    cfg = load_config("config.yaml")
    green = evaluate_market_regime_from_rows(_make_prices([20000 + i * 20 for i in range(130)]))
    yellow = evaluate_market_regime_from_rows(
        _make_prices([20000 + i * 30 for i in range(120)] + [22200] * 10)
    )

    # 情境 1：Stage 1 虧損 -> 禁止攤平 + 觸及硬停損 + 到期與除權息提醒
    pos1 = {
        "ticker": "2408",
        "name": "南亞科",
        "track": "A",
        "sector": "半導體業",
        "stage": 1,
        "avg_cost": 100.0,
        "entry_date": "2026-12-01",
        "breakout_low": 97.0,
        "highest_close_since_entry": 101.0,
        "disposal_level": 0,
        "cloud_order_expiry": "2026-12-15",
        "ex_dividend_date": "2026-12-14",
    }
    p1 = _make_prices([100.0] * 25 + [91.5], start="2026-11-15")
    r1 = evaluate_position(
        pos1, p1, [], [], [], None, None, green, cfg, as_of_date=datetime.date(2026, 12, 10)
    )
    assert "禁止攤平" in r1["stage_signal"]
    assert r1["exit_levels"]["hard_stop_price"] == 95.06  # max(97*0.98=95.06, 100*0.92=92)
    assert any("觸及第一層硬停損" in a for a in r1["alerts"])
    assert any("雲端智慧單" in rem for rem in r1["reminders"])
    assert any("除權息" in rem for rem in r1["reminders"])

    # 情境 2：Stage 1 獲利 +8% 站穩 10MA -> 符合確認加碼條件
    p2 = _make_prices([100.0] * 20 + [102, 104, 106, 107, 108.0], start="2026-11-15")
    inst_ok = [{"trust_net_shares": 500_000}] * 3
    r2 = evaluate_position(pos1, p2, [], inst_ok, [], None, None, green, cfg)
    assert "符合確認加碼條件" in r2["stage_signal"]

    # 情境 3：甲軌高獲利 (+50%) 回檔跌破 7% 移動停利 + 五大紅燈命中 3 項（投信連3賣 + 報價轉折 + 大盤黃燈）
    cfg_red = load_config("config.yaml")
    cfg_red["strategy"]["manual_quote_reversal_tickers"] = ["3017"]
    pos3 = {
        "ticker": "3017",
        "name": "奇鋐",
        "track": "A",
        "sector": "電腦及週邊設備業",
        "stage": 2,
        "avg_cost": 100.0,
        "entry_date": "2026-11-01",
        "breakout_low": 95.0,
        "highest_close_since_entry": 170.0,
        "disposal_level": 0,
        "cloud_order_expiry": "",
        "ex_dividend_date": "",
    }
    p3 = _make_prices([155.0] * 20 + [168.0, 170.0, 150.0], start="2026-11-15")
    inst_sell = [{"trust_net_shares": -300_000}] * 3
    r3 = evaluate_position(pos3, p3, [], inst_sell, [], None, None, yellow, cfg_red)
    assert r3["red_light_count"] >= 3
    assert any("階梯鎖利" in a for a in r3["alerts"])
    assert any("移動停利" in a for a in r3["alerts"])
    assert any("第三層高檔派發紅燈" in a for a in r3["alerts"])

    # 情境 4：乙軌處置出關首日開高走低跌破開盤價且缺營收支撐 -> 立即出場提示
    pos4 = {
        "ticker": "8155",
        "name": "博智",
        "track": "B",
        "sector": "電子零組件業",
        "stage": 1,
        "avg_cost": 100.0,
        "entry_date": "2026-12-01",
        "breakout_low": 96.0,
        "highest_close_since_entry": 120.0,
        "disposal_level": 1,
        "cloud_order_expiry": "",
        "ex_dividend_date": "",
    }
    closes4 = [110.0] * 24 + [115.0, 117.0]
    opens4 = [110.0] * 24 + [114.0, 120.0]  # 出關日開 120 (>昨收115)，收 117 (<開盤120)
    p4 = _make_prices(closes4, start="2026-11-15", opens=opens4)
    disposal_ann = {
        "start_date": p4[-6]["trade_date"],
        "end_date": p4[-2]["trade_date"],
        "disposal_level": 1,
        "match_minutes": 5,
    }
    r4 = evaluate_position(pos4, p4, [], [], [], None, disposal_ann, green, cfg)
    assert any("處置出關當日開高走低" in a for a in r4["alerts"])

    print("[PASS] 三層出場監控所有核心情境（硬停損／加碼／甲軌高獲利／五大紅燈／處置出關／提醒）全部正確")


def test_real_db_integration() -> None:
    """使用 Stage 1 真實 SQLite 快取與範例持股驗證完整端對端監控與報告產出。"""
    cfg = load_config("config.yaml")
    db_path = ROOT / "data" / "tw4d_cache.db"
    if not db_path.exists():
        print("[SKIP] 尚無本地 SQLite 快取，略過實庫測試")
        return

    with CacheDB(db_path) as db, tempfile.TemporaryDirectory() as tmp:
        regime = evaluate_market_regime(db, cfg)
        assert regime.light_code in ("GREEN", "YELLOW", "RED")

        # 複製範例持股到暫存檔，避免改動使用者真實 portfolio.json
        sample_p = Path(tmp) / "portfolio.json"
        sample_p.write_text((ROOT / "portfolio.example.json").read_text(encoding="utf-8"), encoding="utf-8")
        pm = PortfolioManager(portfolio_path=sample_p, journal_path=Path(tmp) / "journal.csv", db=db)

        results = monitor_portfolio(db, cfg, pm, regime, update_highest=True)
        assert len(results) == 2
        rep = write_monitor_report(regime, results, reports_dir=tmp)
        text = rep.read_text(encoding="utf-8")
        assert "大盤位階燈號" in text and "3017" in text and "8299" in text
        print(
            f"[PASS] 真實快取端對端驗證成功：TAIEX={regime.close} ({regime.light_label})｜"
            f"範例持股監控 {len(results)} 檔，報告字數 {len(text)}"
        )


if __name__ == "__main__":
    test_market_regime()
    test_portfolio_crud()
    test_three_layer_monitor()
    test_real_db_integration()
    print("\n=== Stage 2 全部驗證通過 ===")
