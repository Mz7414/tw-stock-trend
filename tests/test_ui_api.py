"""Web UI FastAPI 端對端驗證測試（啟動真實臨時 Uvicorn 埠驗證所有路由與安全邊界）。"""

from __future__ import annotations

import subprocess
import sys
import time
from pathlib import Path

import requests

ROOT = Path(__file__).resolve().parents[1]
PORT = 18765
BASE = f"http://127.0.0.1:{PORT}"


def wait_ready(timeout_sec: float = 12.0) -> None:
    deadline = time.time() + timeout_sec
    while time.time() < deadline:
        try:
            r = requests.get(f"{BASE}/", timeout=1.5)
            if r.status_code == 200:
                return
        except Exception:
            pass
        time.sleep(0.3)
    raise RuntimeError("Uvicorn 測試伺服器啟動逾時")


def main() -> None:
    proc = subprocess.Popen(
        [sys.executable, "-m", "uvicorn", "src.web.api:app", "--host", "127.0.0.1", "--port", str(PORT)],
        cwd=str(ROOT),
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    try:
        wait_ready()

        # 1. 首頁與靜態資產
        r_idx = requests.get(f"{BASE}/", timeout=5)
        assert r_idx.status_code == 200 and "趨勢股挑選工具" in r_idx.text
        assert requests.get(f"{BASE}/static/styles.css", timeout=5).status_code == 200
        assert requests.get(f"{BASE}/static/app.js", timeout=5).status_code == 200
        print("[PASS] 首頁與 CSS / JS 靜態資源載入正常")

        # 2. Dashboard
        dash = requests.get(f"{BASE}/api/dashboard", timeout=10).json()
        assert dash["market_regime"]["close"] is not None
        assert len(dash["taiex_series"]) >= 100
        print(
            f"[PASS] /api/dashboard 正常：TAIEX={dash['market_regime']['close']} "
            f"({dash['market_regime']['light_code']})｜共振題材 {len(dash['resonant_themes'])} 組"
        )

        # 3. Portfolio & Journal
        pf = requests.get(f"{BASE}/api/portfolio", timeout=10).json()
        assert "monitored" in pf and "raw_positions" in pf
        jn = requests.get(f"{BASE}/api/journal", timeout=10).json()
        assert "stats" in jn and "rows" in jn
        print("[PASS] /api/portfolio 與 /api/journal 正常")

        # 4. Screener & Monthly Pool
        sc = requests.get(f"{BASE}/api/screener", timeout=15).json()
        assert "track_a" in sc and "track_b" in sc and "early_radar" in sc and "forbidden" in sc
        mp = requests.get(f"{BASE}/api/monthly-pool", timeout=15).json()
        assert "strong_bull" in mp and "lurking_watch" in mp
        print(
            f"[PASS] /api/screener 與 /api/monthly-pool 正常："
            f"掃描 {sc.get('pool_size')} 檔｜甲軌 {len(sc['track_a'])} / 乙軌 {len(sc['track_b'])} / "
            f"早鳥觀察 {len(sc['early_radar'])} / 禁區 {len(sc['forbidden'])}"
        )

        # 5. Stock Kline + Checkup + Watchlist CRUD + Sentiment
        kl = requests.get(f"{BASE}/api/stock/4576/kline", timeout=10).json()
        assert len(kl["candles"]) >= 50
        ck = requests.get(f"{BASE}/api/stock/4576/checkup", timeout=10).json()
        assert ck["checkup"]["verdict"] and len(ck["checkup"]["checks"]) == 6

        # 自選清單新增 -> 評估 -> 清理（不留測試殘留）
        w_add = requests.post(f"{BASE}/api/watchlist/add", json={"ticker": "4576", "watch_price": 240.0, "note": "測試"}, timeout=5)
        assert w_add.status_code == 200 and w_add.json()["ok"] is True
        w_list = requests.get(f"{BASE}/api/watchlist", timeout=5).json()
        hit_w = next((x for x in w_list["items"] if x["ticker"] == "4576"), None)
        assert hit_w is not None and "status" in hit_w
        w_del = requests.delete(f"{BASE}/api/watchlist/4576", timeout=5)
        assert w_del.status_code == 200 and w_del.json()["removed"] is True

        sent = requests.get(f"{BASE}/api/sentiment?q=2330", timeout=10).json()
        assert "articles" in sent and "material_news" in sent and "buzz" in sent
        print(
            f"[PASS] /api/stock/4576/checkup ({ck['checkup']['verdict']})、"
            f"/api/watchlist CRUD 與 /api/sentiment (2330 新聞/討論 {len(sent['articles'])} 則) 正常"
        )

        # 6. Settings（嚴格確認金鑰不外洩）+ Themes + Ollama + AI Test + Reports
        raw_settings = requests.get(f"{BASE}/api/settings", timeout=5)
        assert raw_settings.status_code == 200
        s_json = raw_settings.json()
        assert "has_finmind_token" in s_json and "has_gemini_key" in s_json
        assert "api_key" not in raw_settings.text and "finmind_api_token" not in raw_settings.text

        th = requests.get(f"{BASE}/api/themes", timeout=5).json()
        assert len(th["themes"]) >= 10

        ol = requests.get(f"{BASE}/api/ai/ollama-models", timeout=5).json()
        assert "reachable" in ol and "models" in ol

        ai_t = requests.post(f"{BASE}/api/ai/test", json={"provider": "none"}, timeout=5).json()
        assert ai_t["ok"] is True

        reps = requests.get(f"{BASE}/api/reports", timeout=5).json()
        assert len(reps["reports"]) >= 1
        first_rep = reps["reports"][0]["name"]
        rep_body = requests.get(f"{BASE}/api/reports/{first_rep}", timeout=5).json()
        assert len(rep_body["content"]) > 100
        # 路徑穿越防護測試
        assert requests.get(f"{BASE}/api/reports/..%5Cconfig.yaml", timeout=5).status_code in (400, 404)

        print(
            f"[PASS] /api/settings（金鑰遮罩驗證通過）、/api/themes、/api/ai/* 與 /api/reports ({len(reps['reports'])} 份) 全部正常"
        )
        print("\n=== Web UI 全端點實測驗證全部通過 ===")
    finally:
        proc.terminate()
        try:
            proc.wait(timeout=5)
        except Exception:
            proc.kill()


if __name__ == "__main__":
    main()
