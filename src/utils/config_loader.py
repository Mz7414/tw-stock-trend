"""設定檔載入器與統一日誌設定。"""

from __future__ import annotations

import logging
import os
from pathlib import Path
from typing import Any, Dict, List

import yaml

PROJECT_ROOT = Path(__file__).resolve().parents[2]


def get_project_root() -> Path:
    """回傳目前專案資料根目錄（若設定環境變數 TW4D_HOME，優先使用供 Android / 行動端共用）。"""
    env_home = os.environ.get("TW4D_HOME", "").strip()
    if env_home:
        return Path(env_home)
    return PROJECT_ROOT


def resolve_path(path_str: str) -> Path:
    """將相對於專案根目錄的路徑轉為絕對路徑。"""
    p = Path(path_str)
    if p.is_absolute():
        return p
    return get_project_root() / p


def load_config(config_path: str | Path = "config.yaml") -> Dict[str, Any]:
    """讀取 config.yaml 並注入環境變數備援值。"""
    cfg_file = resolve_path(str(config_path))
    if not cfg_file.exists():
        raise FileNotFoundError(f"找不到設定檔：{cfg_file}")

    with cfg_file.open("r", encoding="utf-8") as f:
        cfg: Dict[str, Any] = yaml.safe_load(f) or {}

    # 環境變數備援：FinMind Token
    api_cfg = cfg.setdefault("api", {})
    if not str(api_cfg.get("finmind_api_token") or "").strip():
        api_cfg["finmind_api_token"] = os.environ.get("FINMIND_API_TOKEN", "").strip()

    # 環境變數備援：Gemini（預設改採 ADC 應用程式預設憑證）
    ai_cfg = cfg.setdefault("ai", {})
    gemini_cfg = ai_cfg.setdefault("gemini", {})
    if not str(gemini_cfg.get("auth_mode") or "").strip():
        gemini_cfg["auth_mode"] = "adc"
    if not str(gemini_cfg.get("location") or "").strip():
        gemini_cfg["location"] = "global"
    if not str(gemini_cfg.get("project_id") or "").strip():
        gemini_cfg["project_id"] = (
            os.environ.get("GOOGLE_CLOUD_PROJECT", "").strip()
            or os.environ.get("GCLOUD_PROJECT", "").strip()
        )
    if not str(gemini_cfg.get("api_key") or "").strip():
        gemini_cfg["api_key"] = os.environ.get("GEMINI_API_KEY", "").strip()

    # 環境變數備援：巴哈 Cookie
    news_cfg = cfg.setdefault("news_sentiment", {})
    baha_cfg = news_cfg.setdefault("bahamut", {})
    if not str(baha_cfg.get("cookie") or "").strip():
        baha_cfg["cookie"] = os.environ.get("BAHA_COOKIE", "").strip()

    # 環境變數備援：LINE Messaging API
    line_cfg = cfg.setdefault("notifications", {}).setdefault("line", {})
    if not str(line_cfg.get("channel_access_token") or "").strip():
        line_cfg["channel_access_token"] = os.environ.get("LINE_CHANNEL_ACCESS_TOKEN", "").strip()
    if not str(line_cfg.get("user_id") or "").strip():
        line_cfg["user_id"] = os.environ.get("LINE_USER_ID", "").strip()

    return cfg


def load_themes(themes_path: str | Path = "themes.yaml") -> Dict[str, List[str]]:
    """讀取題材族群對照表，回傳 {族群名: [股票代號, ...]}。"""
    t_file = resolve_path(str(themes_path))
    if not t_file.exists():
        return {}

    with t_file.open("r", encoding="utf-8") as f:
        raw = yaml.safe_load(f) or {}

    themes_raw = raw.get("themes") if isinstance(raw, dict) else {}
    if not isinstance(themes_raw, dict):
        return {}

    cleaned: Dict[str, List[str]] = {}
    for theme_name, tickers in themes_raw.items():
        if not isinstance(tickers, list):
            continue
        cleaned[str(theme_name).strip()] = [
            str(t).strip() for t in tickers if str(t).strip()
        ]
    return cleaned


def setup_logger(
    name: str = "tw4d",
    logs_dir: str | Path = "logs",
    level: int = logging.INFO,
) -> logging.Logger:
    """初始化同時輸出至終端與檔案的 Logger。"""
    logger = logging.getLogger(name)
    if logger.handlers:
        return logger

    logger.setLevel(level)
    log_dir_path = resolve_path(str(logs_dir))
    log_dir_path.mkdir(parents=True, exist_ok=True)
    log_file = log_dir_path / "tw4d.log"

    formatter = logging.Formatter(
        fmt="%(asctime)s [%(levelname)s] %(name)s - %(message)s",
        datefmt="%Y-%m-%d %H:%M:%S",
    )

    file_handler = logging.FileHandler(log_file, encoding="utf-8")
    file_handler.setLevel(level)
    file_handler.setFormatter(formatter)

    stream_handler = logging.StreamHandler()
    stream_handler.setLevel(level)
    stream_handler.setFormatter(formatter)

    logger.addHandler(file_handler)
    logger.addHandler(stream_handler)
    return logger
