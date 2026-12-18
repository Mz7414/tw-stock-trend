"""透過真實本機 FastAPI 伺服器端對端實測 weekly 與 monthly 完整背景任務。"""

from __future__ import annotations

import subprocess
import sys
import time
from pathlib import Path

import requests

ROOT = Path(__file__).resolve().parents[1]
PORT = 18768
BASE = f"http://127.0.0.1:{PORT}"


def wait_server() -> None:
    for _ in range(40):
        try:
            if requests.get(f"{BASE}/", timeout=1.5).status_code == 200:
                return
        except Exception:
            time.sleep(0.25)
    raise RuntimeError("測試伺服器啟動逾時")


def run_and_verify(mode: str, pool_size: int = 20) -> None:
    print(f"\n=== 開始端對端實測 [{mode}] ===", flush=True)
    t0 = time.monotonic()
    resp = requests.post(
        f"{BASE}/api/tasks/run",
        json={"mode": mode, "ai_provider": "none", "pool_size": pool_size},
        timeout=5,
    )
    assert resp.status_code == 200, f"啟動 {mode} 失敗：{resp.status_code} {resp.text}"
    task = resp.json()
    tid = task["task_id"]
    assert isinstance(task.get("elapsed_sec"), int) and task["elapsed_sec"] <= 2

    last_log_idx = 0
    prev_elapsed = -1
    while True:
        time.sleep(2)
        wall = int(round(time.monotonic() - t0))
        r = requests.get(f"{BASE}/api/tasks/{tid}", timeout=4)
        assert r.status_code == 200
        cur = r.json()
        elapsed = cur["elapsed_sec"]
        assert elapsed >= prev_elapsed, f"elapsed_sec 倒退：{prev_elapsed} -> {elapsed}"
        assert abs(elapsed - wall) <= 3, f"elapsed_sec 誤差過大：backend={elapsed}s vs wall={wall}s"
        prev_elapsed = elapsed

        logs = cur.get("logs") or []
        for ln in logs[last_log_idx:]:
            print(f"  [{elapsed:3d}s] {ln}", flush=True)
        last_log_idx = len(logs)

        if cur["status"] != "running":
            assert cur["status"] == "done", f"{mode} 任務失敗：{cur.get('error')}"
            rep_name = cur.get("report_file")
            assert rep_name, f"{mode} 未產出報告檔名"
            rep = requests.get(f"{BASE}/api/reports/{rep_name}", timeout=5)
            assert rep.status_code == 200 and len(rep.json().get("content", "")) > 200
            print(
                f"[PASS] {mode} 成功完成！耗時 {elapsed}s（牆鐘 {wall}s）｜"
                f"摘要：{cur['summary']}｜報告：{rep_name} ({len(rep.json()['content'])} 字)",
                flush=True,
            )
            return

        if wall > 150:
            raise TimeoutError(f"{mode} 超過 150 秒未完成")


def main() -> None:
    proc = subprocess.Popen(
        [sys.executable, "-m", "uvicorn", "src.web.api:app", "--host", "127.0.0.1", "--port", str(PORT)],
        cwd=str(ROOT),
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    try:
        wait_server()
        run_and_verify("weekly")
        run_and_verify("monthly", pool_size=20)
        print("\n=== weekly 與 monthly Web 端對端實測全部通過 ===", flush=True)
    finally:
        proc.terminate()
        try:
            proc.wait(timeout=5)
        except Exception:
            proc.kill()


if __name__ == "__main__":
    main()
