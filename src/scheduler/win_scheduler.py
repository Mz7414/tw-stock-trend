"""Windows 原生工作排程器管理模組（免系統管理員、背景靜默、錯過排程開機立即補跑）。

使用標準 Windows Task Scheduler XML 註冊三個使用者層級排程：
  - TW4D-Daily   : 週一至週五 16:30（預設）
  - TW4D-Weekly  : 週六 10:00（預設）
  - TW4D-Monthly : 每月 11 日 16:40（預設）

關鍵防遺漏設定：
  - <StartWhenAvailable>true</StartWhenAvailable>  => 錯過排程時，下次開機／喚醒立即自動補跑
  - <DisallowStartIfOnBatteries>false</DisallowStartIfOnBatteries> => 筆電用電池也照常執行
  - <RestartOnFailure> => 開機剛連網若瞬間斷線，間隔 5 分鐘自動重試最多 2 次
  - 優先使用 pythonw.exe 靜默執行，不彈出黑色終端視窗打擾日常使用
"""

from __future__ import annotations

import datetime
import json
import os
import subprocess
import sys
from pathlib import Path
from typing import Any, Dict, List
from xml.sax.saxutils import escape as xml_escape

from src.utils.config_loader import PROJECT_ROOT, load_config

TASK_PREFIX = "TW4D"
TASK_DEFS = {
    "daily": {"name": f"{TASK_PREFIX}-Daily", "label": "每日盤後分析與 LINE 推播"},
    "weekly": {"name": f"{TASK_PREFIX}-Weekly", "label": "每週集保籌碼體檢與 LINE 推播"},
    "monthly": {"name": f"{TASK_PREFIX}-Monthly", "label": "每月 10 日營收換股與 LINE 推播"},
}


def _find_silent_python() -> str:
    """優先尋找與目前 Python 同目錄的 pythonw.exe（靜默無黑框），找不到則回退 sys.executable。"""
    exe = Path(sys.executable)
    pythonw = exe.with_name("pythonw.exe")
    if pythonw.exists():
        return str(pythonw)
    return str(exe)


def _parse_hhmm(time_str: str, fallback: str) -> tuple[int, int]:
    s = (time_str or fallback).strip()
    try:
        parts = s.split(":")
        h, m = int(parts[0]), int(parts[1])
        if 0 <= h <= 23 and 0 <= m <= 59:
            return h, m
    except Exception:
        pass
    fh, fm = fallback.split(":")
    return int(fh), int(fm)


def build_task_xml(
    mode: str,
    start_time_hhmm: str,
    monthly_day: int = 11,
    start_when_available: bool = True,
) -> str:
    """產生 Windows Task Scheduler 1.2 標準 XML（支援週一至五、週六、每月指定日與 StartWhenAvailable）。"""
    h, m = _parse_hhmm(start_time_hhmm, "16:30")
    today = datetime.date.today()
    start_boundary = f"{today.isoformat()}T{h:02d}:{m:02d}:00"
    user_id = os.environ.get("USERDOMAIN", "") + "\\" + os.environ.get("USERNAME", "")
    user_id = user_id.lstrip("\\")

    python_exe = _find_silent_python()
    script_path = str(PROJECT_ROOT / "run_scheduled.py")
    args_str = f'"{script_path}" --mode {mode}'
    work_dir = str(PROJECT_ROOT)

    if mode == "daily":
        trigger_xml = f"""    <CalendarTrigger>
      <StartBoundary>{start_boundary}</StartBoundary>
      <Enabled>true</Enabled>
      <ScheduleByWeek>
        <DaysOfWeek>
          <Monday />
          <Tuesday />
          <Wednesday />
          <Thursday />
          <Friday />
        </DaysOfWeek>
        <WeeksInterval>1</WeeksInterval>
      </ScheduleByWeek>
    </CalendarTrigger>"""
    elif mode == "weekly":
        trigger_xml = f"""    <CalendarTrigger>
      <StartBoundary>{start_boundary}</StartBoundary>
      <Enabled>true</Enabled>
      <ScheduleByWeek>
        <DaysOfWeek>
          <Saturday />
        </DaysOfWeek>
        <WeeksInterval>1</WeeksInterval>
      </ScheduleByWeek>
    </CalendarTrigger>"""
    elif mode == "monthly":
        day = max(1, min(28, int(monthly_day)))
        trigger_xml = f"""    <CalendarTrigger>
      <StartBoundary>{start_boundary}</StartBoundary>
      <Enabled>true</Enabled>
      <ScheduleByMonth>
        <DaysOfMonth>
          <Day>{day}</Day>
        </DaysOfMonth>
        <Months>
          <January /><February /><March /><April /><May /><June />
          <July /><August /><September /><October /><November /><December />
        </Months>
      </ScheduleByMonth>
    </CalendarTrigger>"""
    else:
        raise ValueError(f"不支援的排程模式：{mode}")

    swa = "true" if start_when_available else "false"
    desc = xml_escape(f"TW-4D-Momentum-Tracker {TASK_DEFS[mode]['label']}（錯過排程時開機自動補跑）")

    return f"""<?xml version="1.0" encoding="UTF-16"?>
<Task version="1.2" xmlns="http://schemas.microsoft.com/windows/2004/02/mit/task">
  <RegistrationInfo>
    <Description>{desc}</Description>
  </RegistrationInfo>
  <Triggers>
{trigger_xml}
  </Triggers>
  <Principals>
    <Principal id="Author">
      <UserId>{xml_escape(user_id)}</UserId>
      <LogonType>InteractiveToken</LogonType>
      <RunLevel>LeastPrivilege</RunLevel>
    </Principal>
  </Principals>
  <Settings>
    <MultipleInstancesPolicy>IgnoreNew</MultipleInstancesPolicy>
    <DisallowStartIfOnBatteries>false</DisallowStartIfOnBatteries>
    <StopIfGoingOnBatteries>false</StopIfGoingOnBatteries>
    <AllowHardTerminate>true</AllowHardTerminate>
    <StartWhenAvailable>{swa}</StartWhenAvailable>
    <RunOnlyIfNetworkAvailable>false</RunOnlyIfNetworkAvailable>
    <IdleSettings>
      <StopOnIdleEnd>false</StopOnIdleEnd>
      <RestartOnIdle>false</RestartOnIdle>
    </IdleSettings>
    <AllowStartOnDemand>true</AllowStartOnDemand>
    <Enabled>true</Enabled>
    <Hidden>false</Hidden>
    <RunOnlyIfIdle>false</RunOnlyIfIdle>
    <WakeToRun>false</WakeToRun>
    <ExecutionTimeLimit>PT20M</ExecutionTimeLimit>
    <Priority>7</Priority>
    <RestartOnFailure>
      <Interval>PT5M</Interval>
      <Count>2</Count>
    </RestartOnFailure>
  </Settings>
  <Actions Context="Author">
    <Exec>
      <Command>{xml_escape(python_exe)}</Command>
      <Arguments>{xml_escape(args_str)}</Arguments>
      <WorkingDirectory>{xml_escape(work_dir)}</WorkingDirectory>
    </Exec>
  </Actions>
</Task>
"""


def _run_ps(script: str, timeout: int = 20) -> subprocess.CompletedProcess:
    return subprocess.run(
        ["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-Command", script],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=timeout,
    )


def install_schedules(cfg: Dict[str, Any]) -> Dict[str, Any]:
    """依 config.yaml 的 scheduler 區段註冊（或更新）三個 Windows 排程工作。"""
    if sys.platform != "win32":
        return {"ok": False, "message": "本機工作排程器管理僅支援 Windows 作業系統", "results": {}}

    sc_cfg = cfg.get("scheduler") or {}
    daily_time = str(sc_cfg.get("daily_time") or "16:30")
    weekly_time = str(sc_cfg.get("weekly_time") or "10:00")
    monthly_day = int(sc_cfg.get("monthly_day") or 11)
    monthly_time = str(sc_cfg.get("monthly_time") or "16:40")
    swa = bool(sc_cfg.get("start_when_available", True))

    enabled_modes = {
        "daily": bool(sc_cfg.get("daily_enabled", True)),
        "weekly": bool(sc_cfg.get("weekly_enabled", True)),
        "monthly": bool(sc_cfg.get("monthly_enabled", True)),
    }
    time_map = {"daily": daily_time, "weekly": weekly_time, "monthly": monthly_time}

    tmp_dir = PROJECT_ROOT / "data" / "tmp_tasks"
    tmp_dir.mkdir(parents=True, exist_ok=True)

    results: Dict[str, Any] = {}
    all_ok = True

    for mode, meta in TASK_DEFS.items():
        task_name = meta["name"]
        if not enabled_modes[mode]:
            # 未啟用的模式若先前已註冊則移除
            _run_ps(f"Unregister-ScheduledTask -TaskName '{task_name}' -Confirm:$false -ErrorAction SilentlyContinue")
            results[mode] = {"ok": True, "status": "disabled", "message": "未勾選啟用（已移除舊排程）"}
            continue

        xml_str = build_task_xml(
            mode=mode,
            start_time_hhmm=time_map[mode],
            monthly_day=monthly_day,
            start_when_available=swa,
        )
        xml_file = tmp_dir / f"{task_name}.xml"
        xml_file.write_text(xml_str, encoding="utf-16")

        ps_cmd = (
            f"$xml = Get-Content -LiteralPath '{xml_file}' -Raw; "
            f"Register-ScheduledTask -TaskName '{task_name}' -Xml $xml -Force | Out-Null; "
            f"Write-Output 'REGISTERED'"
        )
        res = _run_ps(ps_cmd)
        try:
            xml_file.unlink(missing_ok=True)
        except Exception:
            pass

        if res.returncode == 0 and "REGISTERED" in res.stdout:
            results[mode] = {
                "ok": True,
                "status": "installed",
                "task_name": task_name,
                "time": time_map[mode],
                "start_when_available": swa,
            }
        else:
            all_ok = False
            err_msg = (res.stderr or res.stdout or "註冊失敗").strip()
            results[mode] = {"ok": False, "status": "error", "message": err_msg[:260]}

    return {
        "ok": all_ok,
        "message": "Windows 本機排程已安裝／更新完成（已啟用錯過開機補跑）" if all_ok else "部分排程註冊失敗，請見明細",
        "results": results,
    }


def uninstall_schedules() -> Dict[str, Any]:
    """移除全部 TW4D Windows 排程工作。"""
    if sys.platform != "win32":
        return {"ok": False, "message": "僅支援 Windows 作業系統"}
    names = [m["name"] for m in TASK_DEFS.values()]
    ps_lines = [
        f"Unregister-ScheduledTask -TaskName '{n}' -Confirm:$false -ErrorAction SilentlyContinue"
        for n in names
    ]
    ps_lines.append("Write-Output 'DONE'")
    res = _run_ps("; ".join(ps_lines))
    ok = res.returncode == 0
    return {"ok": ok, "message": "已移除所有 TW4D 本機排程" if ok else (res.stderr or "移除失敗").strip()}


def get_scheduler_status() -> Dict[str, Any]:
    """查詢三個 TW4D 排程的安裝狀態、下次執行時間、上次結果與 StartWhenAvailable 狀態。"""
    if sys.platform != "win32":
        return {"supported": False, "tasks": []}

    names_ps = ",".join(f"'{m['name']}'" for m in TASK_DEFS.values())
    ps_script = f"""
$names = @({names_ps})
$out = @()
foreach ($n in $names) {{
    $t = Get-ScheduledTask -TaskName $n -ErrorAction SilentlyContinue
    if ($null -eq $t) {{
        $out += [PSCustomObject]@{{
            task_name = $n
            installed = $false
            state = 'NotInstalled'
            start_when_available = $false
            next_run = ''
            last_run = ''
            last_result = $null
        }}
    }} else {{
        $info = Get-ScheduledTaskInfo -TaskName $n -ErrorAction SilentlyContinue
        $nr = if ($info -and $info.NextRunTime -and $info.NextRunTime.Year -gt 2000) {{ $info.NextRunTime.ToString('yyyy-MM-dd HH:mm') }} else {{ '' }}
        $lr = if ($info -and $info.LastRunTime -and $info.LastRunTime.Year -gt 2000) {{ $info.LastRunTime.ToString('yyyy-MM-dd HH:mm') }} else {{ '' }}
        $out += [PSCustomObject]@{{
            task_name = $n
            installed = $true
            state = [string]$t.State
            start_when_available = [bool]$t.Settings.StartWhenAvailable
            next_run = $nr
            last_run = $lr
            last_result = if ($info) {{ [int]$info.LastTaskResult }} else {{ $null }}
        }}
    }}
}}
$out | ConvertTo-Json -Compress
"""
    res = _run_ps(ps_script)
    if res.returncode != 0 or not res.stdout.strip():
        return {"supported": True, "tasks": [], "error": (res.stderr or "查詢排程失敗").strip()}

    try:
        parsed = json.loads(res.stdout.strip())
        if isinstance(parsed, dict):
            parsed = [parsed]
    except Exception as exc:
        return {"supported": True, "tasks": [], "error": f"解析排程狀態失敗：{exc}"}

    mode_by_name = {meta["name"]: (mode, meta["label"]) for mode, meta in TASK_DEFS.items()}
    enriched: List[Dict[str, Any]] = []
    for item in parsed:
        mode, label = mode_by_name.get(item.get("task_name", ""), ("", ""))
        enriched.append({**item, "mode": mode, "label": label})
    return {"supported": True, "tasks": enriched}


if __name__ == "__main__":
    action = sys.argv[1].lower() if len(sys.argv) > 1 else "status"
    if action == "install":
        cfg = load_config("config.yaml")
        print(json.dumps(install_schedules(cfg), ensure_ascii=False, indent=2))
    elif action == "uninstall":
        print(json.dumps(uninstall_schedules(), ensure_ascii=False, indent=2))
    else:
        print(json.dumps(get_scheduler_status(), ensure_ascii=False, indent=2))
