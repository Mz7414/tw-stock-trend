"""台股資料格式清洗與安全數值轉換工具。

處理 TWSE / TPEx / TDCC / MOPS 常見格式地雷：
- 民國年日期（115/12/10、1151210、115年12月10日）轉西元 YYYY-MM-DD
- 民國年月（11510、115/10）轉西元 YYYY-MM
- 千分位逗號、正負號、百分號、無成交符號（--、---、X0.00、除息等）
- 安全除零與一般個股代碼驗證
"""

from __future__ import annotations

import datetime
import re
from typing import Any, Optional

INVALID_NUM_TOKENS = {
    "",
    "-",
    "--",
    "---",
    "----",
    "n/a",
    "na",
    "null",
    "none",
    "nan",
    "x",
    "除息",
    "除權",
    "除權息",
    "暫停交易",
}

ROC_SLASH_RE = re.compile(r"^(\d{2,3})[/\-.](\d{1,2})[/\-.](\d{1,2})$")
AD_SLASH_RE = re.compile(r"^(\d{4})[/\-.](\d{1,2})[/\-.](\d{1,2})$")
ROC_CN_RE = re.compile(r"(\d{2,3})\s*年\s*(\d{1,2})\s*月\s*(\d{1,2})\s*日")
DIGITS_ONLY_RE = re.compile(r"^\d+$")
COMMON_STOCK_RE = re.compile(r"^[1-9]\d{3}$")


def parse_tw_date(value: Any) -> Optional[str]:
    """將各式台股日期字串轉為 ISO 格式 YYYY-MM-DD；無法解析回傳 None。"""
    if value is None:
        return None
    if isinstance(value, datetime.datetime):
        return value.strftime("%Y-%m-%d")
    if isinstance(value, datetime.date):
        return value.strftime("%Y-%m-%d")

    s = str(value).strip()
    if not s:
        return None

    # 去除時間尾巴（例如 "2026-12-10 13:30:00"）
    if " " in s and ("-" in s or "/" in s):
        s = s.split(" ")[0].strip()

    # 西元 YYYY-MM-DD / YYYY/MM/DD
    m = AD_SLASH_RE.match(s)
    if m:
        return _validate_date(int(m.group(1)), int(m.group(2)), int(m.group(3)))

    # 民國 YYY/MM/DD 或 YYY-MM-DD
    m = ROC_SLASH_RE.match(s)
    if m:
        return _validate_date(int(m.group(1)) + 1911, int(m.group(2)), int(m.group(3)))

    # 中文民國年「115年12月10日」
    m = ROC_CN_RE.search(s)
    if m:
        return _validate_date(int(m.group(1)) + 1911, int(m.group(2)), int(m.group(3)))

    # 純數字：8 碼西元 YYYYMMDD 或 7 碼民國 YYYMMDD（亦相容 6 碼 YYMMDD）
    if DIGITS_ONLY_RE.match(s):
        if len(s) == 8:
            return _validate_date(int(s[:4]), int(s[4:6]), int(s[6:8]))
        if len(s) == 7:
            return _validate_date(int(s[:3]) + 1911, int(s[3:5]), int(s[5:7]))
        if len(s) == 6:
            return _validate_date(int(s[:2]) + 1911, int(s[2:4]), int(s[4:6]))

    return None


def parse_tw_year_month(value: Any) -> Optional[str]:
    """將民國年月（11510、115/10）或西元年月（202610、2026-10）轉為 YYYY-MM。"""
    if value is None:
        return None
    s = str(value).strip()
    if not s:
        return None

    m = re.match(r"^(\d{4})[/\-.](\d{1,2})$", s)
    if m:
        y, mo = int(m.group(1)), int(m.group(2))
        return f"{y:04d}-{mo:02d}" if 1 <= mo <= 12 else None

    m = re.match(r"^(\d{2,3})[/\-.](\d{1,2})$", s)
    if m:
        y, mo = int(m.group(1)) + 1911, int(m.group(2))
        return f"{y:04d}-{mo:02d}" if 1 <= mo <= 12 else None

    if DIGITS_ONLY_RE.match(s):
        if len(s) == 6:
            y, mo = int(s[:4]), int(s[4:6])
            return f"{y:04d}-{mo:02d}" if 1990 <= y <= 2100 and 1 <= mo <= 12 else None
        if len(s) == 5:
            y, mo = int(s[:3]) + 1911, int(s[3:5])
            return f"{y:04d}-{mo:02d}" if 1 <= mo <= 12 else None
        if len(s) == 4:
            y, mo = int(s[:2]) + 1911, int(s[2:4])
            return f"{y:04d}-{mo:02d}" if 1 <= mo <= 12 else None

    return None


def _validate_date(year: int, month: int, day: int) -> Optional[str]:
    try:
        d = datetime.date(year, month, day)
        if 1990 <= d.year <= 2100:
            return d.strftime("%Y-%m-%d")
    except ValueError:
        return None
    return None


def parse_float(value: Any) -> Optional[float]:
    """安全轉換含逗號、正負號、百分號之數值；異常符號一律回傳 None。"""
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        if value != value:  # NaN check
            return None
        return float(value)

    s = str(value).strip()
    if not s:
        return None

    low = s.lower()
    if low in INVALID_NUM_TOKENS:
        return None

    # TWSE 偶爾在漲跌價差帶 HTML 或前綴 X（例如 "X0.00" 表示無比較基準）
    if low.startswith("x"):
        return None

    cleaned = (
        s.replace(",", "")
        .replace("%", "")
        .replace("％", "")
        .replace("+", "")
        .replace(" ", "")
        .replace("元", "")
    )
    if cleaned.lower() in INVALID_NUM_TOKENS:
        return None

    try:
        val = float(cleaned)
        if val != val:
            return None
        return val
    except ValueError:
        return None


def parse_int(value: Any) -> Optional[int]:
    """安全轉換整數（先經 parse_float 清洗千分位逗號）。"""
    f = parse_float(value)
    if f is None:
        return None
    return int(round(f))


def safe_div(numerator: Optional[float], denominator: Optional[float]) -> Optional[float]:
    """安全除法，避免 None 或除以零。"""
    if numerator is None or denominator is None or denominator == 0:
        return None
    return numerator / denominator


def normalize_ticker(value: Any) -> str:
    """正規化股票代號（去除空白與 .TW/.TWO 後綴）。"""
    s = str(value or "").strip().upper()
    if s.endswith(".TWO"):
        s = s[:-4]
    elif s.endswith(".TW"):
        s = s[:-3]
    return s


def is_common_stock(ticker: str) -> bool:
    """是否為台灣一般普通股 4 碼代碼（1000–9999，排除 00 開頭 ETF 與 6 碼權證）。"""
    return bool(COMMON_STOCK_RE.match(normalize_ticker(ticker)))


def to_roc_date_slash(date_str: str) -> str:
    """西元 YYYY-MM-DD 轉民國 YYY/MM/DD。"""
    d = datetime.date.fromisoformat(date_str)
    return f"{d.year - 1911}/{d.month:02d}/{d.day:02d}"


def to_ad_yyyymmdd(date_str: str) -> str:
    """西元 YYYY-MM-DD 轉 YYYYMMDD。"""
    return date_str.replace("-", "")
