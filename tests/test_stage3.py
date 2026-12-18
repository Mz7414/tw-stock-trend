"""Stage 3 單元測試：輿情催化否定詞過濾、禁區偵測、雙軌選股與多後端 AI 切換。"""

from __future__ import annotations

import datetime
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from src.ai.ai_client import AIClient, build_vertex_gemini_url, inspect_adc_status
from src.sentiment.news_analyzer import detect_catalysts
from src.sentiment.news_fetcher import _extract_tickers_from_text
from src.strategy.screener import _evaluate_candidate_core, check_forbidden_zone
from src.utils.config_loader import load_config


def test_catalyst_negation() -> None:
    kws = ["漲價", "減產", "大單", "擴產"]
    negs = ["未漲價", "不漲價", "無減產", "取消", "流失", "澄清"]

    assert "漲價" in detect_catalysts("記憶體報價喊漲，大廠啟動新一輪漲價潮", kws, negs)
    assert detect_catalysts("公司澄清目前並未漲價且無減產計畫", kws, negs) == []
    assert detect_catalysts("傳遭客戶取消大單，股價重挫", kws, negs) == []
    assert "大單" in detect_catalysts("接獲北美雲端大廠散熱大單，積極擴產", kws, negs)
    print("[PASS] 新聞催化關鍵字與否定詞過濾正確")


def test_forbidden_zone() -> None:
    cfg = load_config("config.yaml")
    base = datetime.date(2026, 9, 1)

    def mk(closes, opens=None, highs=None, lows=None, vols=None, chgs=None):
        rows = []
        for i, c in enumerate(closes):
            rows.append(
                {
                    "trade_date": (base + datetime.timedelta(days=i)).isoformat(),
                    "open": opens[i] if opens else c,
                    "high": highs[i] if highs else c,
                    "low": lows[i] if lows else c,
                    "close": c,
                    "volume_shares": vols[i] if vols else 1_000_000,
                    "change_pct": chgs[i] if chgs else 0.0,
                }
            )
        return rows

    # 1. 爆天量收黑 K
    closes = [100.0] * 65 + [98.0]
    opens = [100.0] * 65 + [104.0]
    vols = [1_000_000] * 65 + [3_000_000]
    reasons1 = check_forbidden_zone(mk(closes, opens=opens, vols=vols), cfg)
    assert any("爆天量收黑" in r for r in reasons1)

    # 2. 連 2 日一字漲停後首次打開
    c2 = [100.0] * 63 + [110.0, 121.0, 125.0]
    o2 = [100.0] * 63 + [110.0, 121.0, 128.0]
    h2 = [100.0] * 63 + [110.0, 121.0, 130.0]
    l2 = [100.0] * 63 + [110.0, 121.0, 122.0]
    ch2 = [0.0] * 63 + [10.0, 10.0, 3.3]
    reasons2 = check_forbidden_zone(mk(c2, opens=o2, highs=h2, lows=l2, chgs=ch2), cfg)
    assert any("一字漲停後首次打開" in r for r in reasons2)

    # 3. 近 20 日急漲超過 60%
    c3 = [100.0] * 50 + [100.0 + i * 3.5 for i in range(21)]
    reasons3 = check_forbidden_zone(mk(c3), cfg)
    assert any("急漲過熱" in r for r in reasons3)

    print("[PASS] 絕對禁區規則（爆量長黑／一字漲停打開／20日急漲>60%）全數正確")


def test_track_a_and_b_eval() -> None:
    cfg = load_config("config.yaml")
    base = datetime.date(2026, 3, 1)

    # 構造標準甲軌多頭突破走勢（265 日、多頭排列、最後一日帶量創 40 日新高）
    prices = []
    for i in range(265):
        c = 100.0 + i * 0.25
        if i == 264:
            c = 170.0
        vol = 3_500_000 if i == 264 else 1_200_000
        prices.append(
            {
                "trade_date": (base + datetime.timedelta(days=i)).isoformat(),
                "open": c - 1.0,
                "high": c + 0.5,
                "low": c - 1.5,
                "close": c,
                "volume_shares": vol,
                "turnover_twd": c * vol,
                "change_pct": 4.5 if i == 264 else 0.3,
            }
        )

    revs = [
        {
            "year_month": f"2025-{m:02d}",
            "revenue_thousand": 100000 + m * 5000,
            "yoy_pct": 20.0 + m,
            "cum_yoy_pct": 22.0,
        }
        for m in range(1, 13)
    ] + [
        {
            "year_month": "2026-01",
            "revenue_thousand": 195000,
            "yoy_pct": 42.5,
            "cum_yoy_pct": 42.5,
        }
    ]
    insts = [{"foreign_net_shares": 200_000, "trust_net_shares": 150_000, "total_net_shares": 350_000}] * 10
    margin = {"margin_usage_pct": 18.5}
    tdcc = [
        {"data_date": f"2026-11-{d:02d}", "big400_pct": 50.0 + i, "retail10_pct": 20.0 - i * 0.5}
        for i, d in enumerate((6, 13, 20, 27))
    ]
    info = {"ticker": "3017", "name": "奇鋐", "market": "TWSE", "industry": "電腦及週邊設備業"}
    top_sec = {"電腦及週邊設備": {"rank": 2, "turnover_ratio_pct": 12.5, "overheat": False}}
    res_themes = {"3017": ["散熱模組"]}
    sent = {"summary_tag": "一階催化(大單)", "headlines": [], "ptt_titles": []}

    ev = _evaluate_candidate_core(
        "3017", info, prices, revs, insts, margin, tdcc, top_sec, res_themes, sent, {}, cfg
    )
    assert ev["status"] == "evaluated"
    assert ev["track_a"] is not None, "應通過甲軌四維篩選"
    assert ev["track_a"]["rev_12m_high"] is True
    assert ev["track_b"] is not None, "應同時通過乙軌共振篩選"
    assert ev["track_b"]["b_mode"] == "族群共振"
    assert ev["early_radar"] is None, "已入選甲／乙軌者不可同時混入早鳥觀察池"
    assert ev["track_a"]["preflight"]["max_open_price"] == round(170.0 * 1.04, 2)
    print("[PASS] 甲軌與乙軌核心評定及下單前防呆價位計算正確")


def test_early_radar_and_solo_track_b() -> None:
    cfg = load_config("config.yaml")
    base = datetime.date(2026, 3, 1)

    # 1. 方案 C：不在 themes.yaml 內（resonant_ticker_themes={}），放量突破長紅 + 營收 YoY>=10% + 法人買超 -> 單兵領頭羊
    p_solo = []
    for i in range(130):
        c = 100.0 + (i % 5) * 0.5
        if i == 129:
            c = 109.0
        vol = 2_500_000 if i == 129 else 900_000
        p_solo.append(
            {
                "trade_date": (base + datetime.timedelta(days=i)).isoformat(),
                "open": 103.0 if i == 129 else c - 0.5,
                "high": c + 0.5,
                "low": 102.5 if i == 129 else c - 1.0,
                "close": c,
                "volume_shares": vol,
                "turnover_twd": c * vol,
                "change_pct": 6.5 if i == 129 else 0.2,
            }
        )
    rev_solo = [{"year_month": "2026-11", "revenue_thousand": 200000, "yoy_pct": 18.0, "mom_pct": 5.0, "cum_yoy_pct": 12.0}]
    inst_ok = [{"foreign_net_shares": 100_000, "trust_net_shares": 50_000, "total_net_shares": 150_000}] * 5
    info_solo = {"ticker": "9998", "name": "測試單兵", "market": "TWSE", "industry": "電機機械"}
    ev_solo = _evaluate_candidate_core(
        "9998", info_solo, p_solo, rev_solo, inst_ok, {"margin_usage_pct": 15.0}, [], {}, {}, {"summary_tag": "無"}, {}, cfg
    )
    assert ev_solo["track_b"] is not None and ev_solo["track_b"]["b_mode"] == "單兵領頭羊"
    assert ev_solo["early_radar"] is None

    # 2. 方案 A：營收 YoY>=15% & MoM>0%，站上 20/60MA，近 3 日量縮逼近 20 日高點（未突破）-> 進早鳥觀察池，且不進甲／乙軌
    p_early = []
    for i in range(130):
        c = 100.0 + i * 0.15
        if i == 120:
            c = 121.0  # 20日高點 121
        elif i >= 127:
            c = 119.5  # 距 121 僅差 1.25%
        vol = 500_000 if i >= 127 else 1_200_000  # 近3日量縮 < 20日均量
        p_early.append(
            {
                "trade_date": (base + datetime.timedelta(days=i)).isoformat(),
                "open": c - 0.3,
                "high": c + 0.5,
                "low": c - 0.5,
                "close": c,
                "volume_shares": vol,
                "turnover_twd": c * vol,
                "change_pct": 0.4,
            }
        )
    rev_early = [{"year_month": "2026-11", "revenue_thousand": 220000, "yoy_pct": 28.0, "mom_pct": 8.5, "cum_yoy_pct": 14.0}]
    info_early = {"ticker": "9997", "name": "測試早鳥", "market": "TPEX", "industry": "電子零組件業"}
    ev_early = _evaluate_candidate_core(
        "9997", info_early, p_early, rev_early, inst_ok, {"margin_usage_pct": 20.0}, [], {}, {}, {"summary_tag": "無"}, {}, cfg
    )
    assert ev_early["track_a"] is None and ev_early["track_b"] is None
    assert ev_early["early_radar"] is not None
    assert ev_early["early_radar"]["watch_breakout_price"] == 121.0
    assert "量縮逼近20日高點" in ev_early["early_radar"]["pattern"]
    print("[PASS] 方案 A 早鳥雷達隔離與方案 C 乙軌單兵領頭羊全部正確")


def test_ai_client_switching_and_fallback() -> None:
    cfg = load_config("config.yaml")
    with tempfile.TemporaryDirectory() as tmp:
        # 1. none 模式 + prompt 匯出
        c_none = AIClient(cfg, provider_override="none")
        c_none.export_prompt_file = True
        p_file = Path(tmp) / "p.txt"
        txt, status = c_none.generate("sys", "usr", export_path=p_file)
        assert txt is None and p_file.exists()

        # 2. 模型名稱覆蓋
        c_ollama = AIClient(cfg, provider_override="ollama", model_override="gemma3:12b")
        assert c_ollama.provider == "ollama" and c_ollama.model == "gemma3:12b"

        c_llama = AIClient(cfg, provider_override="llama_cpp", model_override="local-qwen")
        assert c_llama.provider == "llama_cpp" and c_llama.model == "local-qwen"

        # 3. 連線失敗優雅降級（指向不存在本地埠）
        bad_cfg = load_config("config.yaml")
        bad_cfg["ai"]["timeout_sec"] = 2
        bad_cfg["ai"]["ollama"]["base_url"] = "http://127.0.0.1:19999"
        c_bad = AIClient(bad_cfg, provider_override="ollama", model_override="test")
        txt2, status2 = c_bad.generate("sys", "usr")
        assert txt2 is None and "優雅降級" in status2
        # 4. Vertex AI ADC URL 組合與 ADC 狀態檢查
        u_global = build_vertex_gemini_url("my-proj", "global", "gemini-2.5-flash")
        assert u_global == "https://aiplatform.googleapis.com/v1/projects/my-proj/locations/global/publishers/google/models/gemini-2.5-flash:generateContent"
        u_reg = build_vertex_gemini_url("my-proj", "us-central1", "gemini-2.5-pro")
        assert u_reg == "https://us-central1-aiplatform.googleapis.com/v1/projects/my-proj/locations/us-central1/publishers/google/models/gemini-2.5-pro:generateContent"
        adc_st = inspect_adc_status()
        assert "exists" in adc_st and "detected_project_id" in adc_st

        print("[PASS] 多後端 AI 模型切換、ADC 端點組合、Prompt 匯出與失敗優雅降級全部正確")


def test_ticker_extraction_precision() -> None:
    valid = {"2027", "2025", "2029", "1210", "1259", "1459", "2454", "2330", "4576", "7461"}
    name_to_tk = {
        "大成鋼": "2027",
        "盛餘": "2029",
        "聯發科": "2454",
        "台積電": "2330",
        "大銀微系統": "4576",
    }
    tk_to_name = {
        "2027": "大成鋼",
        "2025": "千興",
        "2029": "盛餘",
        "1210": "大成",
        "1259": "安心",
        "1459": "聯發",
        "2454": "聯發科",
        "2330": "台積電",
        "4576": "大銀微系統",
    }

    # 1. 年份 2027 / 2025 / 2029 與金額 7461億 不得誤配
    assert _extract_tickers_from_text("Fed暗示2027年再升息2碼 2025年通膨反彈", valid, name_to_tk, tk_to_name) == []
    assert _extract_tickers_from_text("台積電擬砸7461億德州設廠遭抗議", valid, name_to_tk, tk_to_name) == ["2330"]

    # 2. MMDD 日期 1210 不得誤配 1210 大成
    assert _extract_tickers_from_text("[情報] 1210 上市投信買賣超排行", valid, name_to_tk, tk_to_name) == []
    assert _extract_tickers_from_text("[心得] 波形1210", valid, name_to_tk, tk_to_name) == []

    # 3. 日常詞「安心」不得誤配 1259
    assert _extract_tickers_from_text("CPI月減仍難安心！美股重挫", valid, name_to_tk, tk_to_name) == []

    # 4. 長詞遮罩：「聯發科」不得順便誤中「聯發」
    # 即使暫把「聯發」放入對照表，也應被「聯發科」遮罩而不誤中
    n2t_sub = {**name_to_tk, "聯發": "1459"}
    assert _extract_tickers_from_text("[情報] 2454 聯發科 11月營收", valid, n2t_sub, tk_to_name) == ["2454"]

    # 5. 明確格式或附股名的真實個股必須精準命中
    assert _extract_tickers_from_text("營收速報 - 盛餘(2029)11月營收年增37%", valid, name_to_tk, tk_to_name) == ["2029"]
    assert _extract_tickers_from_text("大銀微系統 (4576-TW) 第二階段擴產", valid, name_to_tk, tk_to_name) == ["4576"]
    assert _extract_tickers_from_text("[標的] 2027 大成鋼 鋼鐵反彈", valid, name_to_tk, tk_to_name) == ["2027"]
    print("[PASS] 新聞與 PTT 個股精準歸戶（防年份／日期／撞詞／子字串誤配）全部正確")


if __name__ == "__main__":
    test_catalyst_negation()
    test_ticker_extraction_precision()
    test_forbidden_zone()
    test_track_a_and_b_eval()
    test_early_radar_and_solo_track_b()
    test_ai_client_switching_and_fallback()
    print("\n=== Stage 3 全部單元測試通過 ===")
