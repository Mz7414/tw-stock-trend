"""Fed 聯準會利率監測模組單元與實線端對端測試。"""

from __future__ import annotations

import subprocess
import sys
import time
from pathlib import Path

import requests

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from src.data_sources.fed_rate_client import (
    FedRateClient,
    cme_zq_symbol,
    compute_rate_probabilities,
    format_steps_label,
)


def test_math_helpers() -> None:
    assert format_steps_label(0) == "維持不變（0 碼）"
    assert format_steps_label(25) == "升息 1 碼（+25 bp）"
    assert format_steps_label(-50) == "降息 2 碼（-50 bp）"
    assert cme_zq_symbol(2027, 1) == "ZQF27.CBT"
    assert cme_zq_symbol(2027, 12) == "ZQZ27.CBT"

    probs = compute_rate_probabilities(
        implied_after_rate=4.34,
        baseline_effr=4.14,
        current_low=4.0,
        current_high=4.25,
    )
    assert len(probs) == 2
    assert abs(sum(p["probability_pct"] for p in probs) - 100.0) <= 0.1
    assert probs[0]["delta_bps"] == 25 and probs[0]["probability_pct"] == 80.0
    assert probs[1]["delta_bps"] == 0 and probs[1]["probability_pct"] == 20.0
    print("[PASS] 升／降息碼數格式化與 CME FedWatch 機率拆解公式正確")


def test_live_client_and_api() -> None:
    client = FedRateClient()
    res = client.get_fed_rate_monitor(force_refresh=True)
    assert res["ok"] is True
    cur = res["current"]
    last = res["last_decision"]
    upcoming = res["upcoming_meetings"]

    print(
        f"[PASS] 實線抓取成功：現行 {cur['range_label']} (EFFR {cur['effr']}%, 生效 {cur['effective_date']})｜"
        f"上次決議：{last['action_label']} ({last['note']})"
    )
    assert len(upcoming) >= 2
    for m in upcoming:
        p_txt = " / ".join(f"{p['range_label']}({p['action_label']}): {p['probability_pct']}%" for p in m["probabilities"])
        print(
            f"   -> 下次會議 {m['decision_date']} ({m['days_until']}天後, 點陣圖={m['has_sep']}) | "
            f"合約 {m['contract_used']} | {p_txt or m['method_note']}"
        )

    # 測試快取命中
    res2 = client.get_fed_rate_monitor(force_refresh=False)
    assert res2["from_cache"] is True

    # 測試 Web API 端點 /api/fed-rate
    port = 18769
    proc = subprocess.Popen(
        [sys.executable, "-m", "uvicorn", "src.web.api:app", "--host", "127.0.0.1", "--port", str(port)],
        cwd=str(ROOT),
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    try:
        for _ in range(40):
            try:
                if requests.get(f"http://127.0.0.1:{port}/", timeout=1.5).status_code == 200:
                    break
            except Exception:
                time.sleep(0.25)
        r = requests.get(f"http://127.0.0.1:{port}/api/fed-rate", timeout=8)
        assert r.status_code == 200
        j = r.json()
        assert j["ok"] is True and j["from_cache"] is True
        assert j["current"]["range_label"] == cur["range_label"]
        print("[PASS] Web API /api/fed-rate 快取回傳與欄位驗證全部通過")
    finally:
        proc.terminate()
        try:
            proc.wait(timeout=5)
        except Exception:
            proc.kill()


if __name__ == "__main__":
    test_math_helpers()
    test_live_client_and_api()
    print("\n=== Fed 聯準會利率監測全部驗證通過 ===")
