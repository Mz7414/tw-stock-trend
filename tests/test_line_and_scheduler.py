"""LINE Messaging API 推播與 Windows 本機排程端對端測試。"""

from __future__ import annotations

import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from src.notifications.line_notifier import LineNotifier, _split_line_messages
from src.scheduler.win_scheduler import (
    build_task_xml,
    get_scheduler_status,
    install_schedules,
)
from src.strategy.market_regime import MarketRegime
from src.utils.config_loader import load_config


def test_line_notifier_logic() -> None:
    # 1. 長訊息自動分段
    long_txt = "\n".join(f"第 {i} 行測試訊息" * 10 for i in range(200))
    chunks = _split_line_messages(long_txt, max_len=1000)
    assert len(chunks) >= 2 and all(len(c) <= 1000 for c in chunks)

    # 2. 訊息組裝 + only_when_actionable + 去重鎖
    with tempfile.TemporaryDirectory() as tmp:
        cfg = {
            "notifications": {
                "line": {
                    "enabled": True,
                    "channel_access_token": "dummy_token",
                    "user_id": "U1234567890",
                    "notify_on_modes": ["daily", "weekly", "monthly"],
                    "include_ai_summary": True,
                    "only_when_actionable": True,
                }
            }
        }
        notifier = LineNotifier(cfg, state_path=Path(tmp) / "state.json")
        regime = MarketRegime(
            "2026-12-11", 36814.39, -500.0, -1.34, 39000.0, 44000.0, 44500.0, -16.3, -17.2,
            "RED", "🔴 紅燈（破半年線防禦）", "防禦", True
        )

        # 無候選股且無警示 -> actionable=False -> should_notify=False
        msg0, act0 = notifier.build_daily_message(
            regime, [], {"trade_date": "2026-12-11", "track_a": [], "track_b": [], "early_radar": [], "resonant_themes": []}
        )
        assert act0 is False
        ok0, _ = notifier.should_notify("daily", has_actionable=act0)
        assert ok0 is False

        # 有乙軌候選股 -> actionable=True -> should_notify=True
        msg1, act1 = notifier.build_daily_message(
            regime,
            [],
            {
                "trade_date": "2026-12-11",
                "track_a": [],
                "track_b": [
                    {
                        "ticker": "4576",
                        "name": "大銀微系統",
                        "close": 256.0,
                        "change_pct": 9.9,
                        "preflight": {"max_open_price": 266.24, "initial_stop_price": 240.64},
                    }
                ],
                "early_radar": [{"ticker": "3017", "name": "奇鋐"}],
                "resonant_themes": [{"theme_name": "機器人", "surged_count": 5, "total_members": 8}],
            },
        )
        assert act1 is True and "4576" in msg1 and "266.24" in msg1
        ok1, _ = notifier.should_notify("daily", has_actionable=act1)
        assert ok1 is True

        # 防重複鎖測試
        assert notifier.already_notified("daily", "2026-12-11") is False
        notifier.mark_notified("daily", "2026-12-11")
        assert notifier.already_notified("daily", "2026-12-11") is True
    print("[PASS] LINE 推播分段、摘要格式化、省則數過濾與防重複鎖全數通過")


def test_windows_scheduler_real() -> None:
    # 1. 驗證三種排程 XML 皆含 StartWhenAvailable=true
    for mode in ("daily", "weekly", "monthly"):
        xml = build_task_xml(mode, "16:30", monthly_day=11, start_when_available=True)
        assert "<StartWhenAvailable>true</StartWhenAvailable>" in xml
        assert "run_scheduled.py" in xml
    print("[PASS] Windows 排程 XML（daily / weekly / monthly + StartWhenAvailable）結構正確")

    # 2. 實機向 Windows Task Scheduler 註冊並驗證狀態
    cfg = load_config("config.yaml")
    res = install_schedules(cfg)
    assert res["ok"] is True, f"安裝排程失敗：{res}"

    status = get_scheduler_status()
    assert status["supported"] is True
    tasks = status["tasks"]
    assert len(tasks) == 3
    for t in tasks:
        assert t["installed"] is True, f"{t['task_name']} 未安裝成功"
        assert t["start_when_available"] is True, f"{t['task_name']} 未開啟 StartWhenAvailable"
        assert t["next_run"], f"{t['task_name']} 缺少下次執行時間"
        print(
            f"[PASS] Windows 排程已就緒：{t['task_name']:<14} | 狀態={t['state']} | "
            f"開機補跑={t['start_when_available']} | 下次執行={t['next_run']}"
        )


if __name__ == "__main__":
    test_line_notifier_logic()
    test_windows_scheduler_real()
    print("\n=== LINE 推播與 Windows 本機排程全部驗證通過 ===")
