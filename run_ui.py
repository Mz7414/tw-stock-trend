#!/usr/bin/env python3
"""TW-4D-Momentum-Tracker Web UI 一鍵啟動腳本。

使用方式：
  python run_ui.py
  python run_ui.py --port 8088 --no-browser
"""

from __future__ import annotations

import argparse
import ctypes
import socket
import sys
import threading
import time
import webbrowser

import uvicorn


def _is_port_in_use(host: str, port: int) -> bool:
    try:
        with socket.create_connection((host, port), timeout=0.6):
            return True
    except OSError:
        return False


def _disable_windows_quick_edit() -> None:
    """關閉 Windows 控制台快速編輯模式，防止誤點黑色視窗導致整個伺服器凍結。"""
    if sys.platform != "win32":
        return
    try:
        kernel32 = ctypes.windll.kernel32
        std_input_handle = -10
        handle = kernel32.GetStdHandle(std_input_handle)
        mode = ctypes.c_uint32()
        if kernel32.GetConsoleMode(handle, ctypes.byref(mode)):
            enable_quick_edit = 0x0040
            enable_extended_flags = 0x0080
            new_mode = (mode.value & ~enable_quick_edit) | enable_extended_flags
            kernel32.SetConsoleMode(handle, new_mode)
    except Exception:
        pass


def _open_browser(url: str) -> None:
    time.sleep(1.2)
    try:
        webbrowser.open(url)
    except Exception:
        pass


def main() -> None:
    _disable_windows_quick_edit()
    parser = argparse.ArgumentParser(description="啟動 TW-4D-Momentum-Tracker Web 戰情室 UI")
    parser.add_argument("--host", default="0.0.0.0", help="監聽主機（預設 0.0.0.0 支援家中 Wi-Fi 手機 App 雙向同步）")
    parser.add_argument("--port", type=int, default=8000, help="監聽埠號（預設 8000）")
    parser.add_argument("--no-browser", action="store_true", help="啟動後不自動開啟瀏覽器")
    args = parser.parse_args()

    check_host = "127.0.0.1" if args.host in ("0.0.0.0", "::") else args.host
    url = f"http://{check_host}:{args.port}"
    if _is_port_in_use(check_host, args.port):
        print(f"=== 偵測到伺服器已在執行中，直接為您開啟瀏覽器：{url} ===")
        if not args.no_browser:
            webbrowser.open(url)
        return

    print(f"=== 趨勢股挑選工具 Web 戰情室啟動中：{url} ===")
    try:
        from src.web.mobile_sync import _ensure_sync_pin, get_lan_ips
        ips = get_lan_ips()
        pin = _ensure_sync_pin()
        print(f"=== 手機 App Wi-Fi 區網同步位址：http://{ips[0]}:{args.port} ｜ 配對碼 PIN：{pin} ===")
    except Exception:
        pass
    print("提示：按 Ctrl+C 即可停止伺服器。")

    if not args.no_browser:
        threading.Thread(target=_open_browser, args=(url,), daemon=True).start()

    uvicorn.run("src.web.api:app", host=args.host, port=args.port, log_level="info")


if __name__ == "__main__":
    main()
