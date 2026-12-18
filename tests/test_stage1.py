"""Stage 1 單元與資料快取健檢測試。"""

from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from src.storage.db import CacheDB
from src.utils.cleaner import (
    is_common_stock,
    normalize_ticker,
    parse_float,
    parse_int,
    parse_tw_date,
    parse_tw_year_month,
    safe_div,
)


def test_cleaner() -> None:
    assert parse_tw_date("115/12/10") == "2026-12-10"
    assert parse_tw_date("1151210") == "2026-12-10"
    assert parse_tw_date("20261210") == "2026-12-10"
    assert parse_tw_date("115年12月9日") == "2026-12-09"
    assert parse_tw_date("") is None

    assert parse_tw_year_month("11510") == "2026-10"
    assert parse_tw_year_month("115/09") == "2026-09"
    assert parse_tw_year_month("2026-11") == "2026-11"

    assert parse_float("2,160.00") == 2160.0
    assert parse_float("+15.4%") == 15.4
    assert parse_float("-3.25％") == -3.25
    assert parse_float("--") is None
    assert parse_float("X0.00") is None
    assert parse_float("除息") is None
    assert parse_int("16,240,902") == 16240902

    assert safe_div(10, 0) is None
    assert safe_div(10, 4) == 2.5

    assert normalize_ticker("2330.TW") == "2330"
    assert normalize_ticker("8299.TWO") == "8299"
    assert is_common_stock("2330") is True
    assert is_common_stock("0050") is False
    assert is_common_stock("074198") is False
    print("[PASS] cleaner 單元測試全部通過")


def test_db_sanity() -> None:
    db_path = ROOT / "data" / "tw4d_cache.db"
    assert db_path.exists(), f"找不到資料庫：{db_path}"

    with CacheDB(db_path) as db:
        counts = db.get_table_counts()
        for key in (
            "stocks",
            "daily_prices",
            "market_index",
            "institutional_trades",
            "margin_trading",
            "sector_flows",
            "tdcc_holdings",
            "monthly_revenue",
            "material_news",
        ):
            assert counts[key] > 0, f"資料表 {key} 為空！"

        # 抽檢 TAIEX 歷史筆數應足夠計算 120MA
        taiex = db.get_market_index("TAIEX", limit=200)
        assert len(taiex) >= 120, f"TAIEX 歷史不足 120 筆：{len(taiex)}"
        print(f"[PASS] TAIEX 歷史日 K 共 {len(taiex)} 筆，最新：{taiex[-1]['trade_date']} 收 {taiex[-1]['close']}")

        # 抽檢上市（2330、3017）與上櫃（8299）完整四維基礎資料
        for code in ("2330", "3017", "8299"):
            info = db.get_stock_info(code)
            prices = db.get_daily_prices(code, limit=300)
            revs = db.get_monthly_revenues(code, limit=18)
            insts = db.get_institutional_history(code, limit=15)
            tdcc = db.get_tdcc_history(code, limit=6)
            margin = db.get_margin_history(code, limit=5)

            assert info is not None, f"缺少股票基本資料：{code}"
            assert len(prices) >= 200, f"{code} 日 K 不足 200 筆：{len(prices)}"
            assert len(revs) >= 12, f"{code} 月營收不足 12 個月：{len(revs)}"
            assert len(insts) >= 1, f"{code} 缺少三大法人紀錄"
            assert len(tdcc) >= 1, f"{code} 缺少集保資料"
            print(
                f"[PASS] {code} {info['name']} ({info['market']}/{info['industry']}) | "
                f"日K={len(prices)} (收 {prices[-1]['close']}) | "
                f"月營收={len(revs)} (最新 {revs[-1]['year_month']} YoY={revs[-1]['yoy_pct']}%) | "
                f"法人={len(insts)} | 融資={len(margin)} | "
                f"集保={len(tdcc)} (最新 {tdcc[-1]['data_date']} 400張+={tdcc[-1]['big400_pct']}%)"
            )

        # 抽檢類股比重合理性（TWSE + TPEX 前 3 名）
        for mkt in ("TWSE", "TPEX"):
            cur = db.conn.execute(
                """
                SELECT sector_name, turnover_ratio_pct, trade_date
                FROM sector_flows
                WHERE market = ? AND trade_date = (SELECT MAX(trade_date) FROM sector_flows WHERE market = ?)
                ORDER BY turnover_ratio_pct DESC
                LIMIT 5
                """,
                (mkt, mkt),
            )
            top5 = [(r["sector_name"], r["turnover_ratio_pct"]) for r in cur.fetchall()]
            print(f"[PASS] {mkt} 類股成交比重前 5：{top5}")


if __name__ == "__main__":
    test_cleaner()
    test_db_sanity()
    print("\n=== Stage 1 全部驗證通過 ===")
