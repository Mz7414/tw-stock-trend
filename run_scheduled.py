#!/usr/bin/env python3
"""Windows 本機排程入口：定時執行趨勢獵人更新與 H3 持股監控。"""

from __future__ import annotations

import subprocess
import sys


def main() -> int:
    args = sys.argv[1:] or ["--mode", "hunter"]
    return subprocess.call([sys.executable, "main.py", *args])


if __name__ == "__main__":
    sys.exit(main())
