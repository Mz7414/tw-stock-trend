"""持股清單（portfolio.json）與歷史交易紀錄（trade_journal.csv）管理層。"""

from __future__ import annotations

import csv
import datetime
import json
from pathlib import Path
from typing import Any, Dict, List, Optional

from src.storage.db import CacheDB
from src.utils.cleaner import normalize_ticker, parse_float, parse_int, parse_tw_date
from src.utils.config_loader import resolve_path

JOURNAL_FIELDS = [
    "trade_id",
    "ticker",
    "name",
    "track",
    "entry_date",
    "exit_date",
    "entry_price",
    "exit_price",
    "return_pct",
    "max_favorable_pct",
    "exit_trigger",
    "notes",
]

PORTFOLIO_DEFAULTS: Dict[str, Any] = {
    "ticker": "",
    "name": "",
    "track": "A",
    "sector": "",
    "stage": 1,
    "avg_cost": 0.0,
    "entry_date": "",
    "breakout_low": None,
    "highest_close_since_entry": None,
    "disposal_level": 0,
    "cloud_order_expiry": "",
    "ex_dividend_date": "",
    "entry_reason": "",
}


def _normalize_position(raw: Dict[str, Any]) -> Dict[str, Any]:
    item = dict(PORTFOLIO_DEFAULTS)
    item.update(raw)
    item["ticker"] = normalize_ticker(item.get("ticker"))
    item["name"] = str(item.get("name") or "").strip()
    track = str(item.get("track") or "A").strip().upper()
    item["track"] = track if track in ("A", "B", "H", "TOP5") else "A"
    item["sector"] = str(item.get("sector") or "").strip()
    stage = parse_int(item.get("stage"))
    item["stage"] = stage if stage in (1, 2) else 1
    item["avg_cost"] = parse_float(item.get("avg_cost")) or 0.0
    item["entry_date"] = parse_tw_date(item.get("entry_date")) or str(item.get("entry_date") or "").strip()
    item["breakout_low"] = parse_float(item.get("breakout_low"))
    hc = parse_float(item.get("highest_close_since_entry"))
    item["highest_close_since_entry"] = hc if hc is not None else item["avg_cost"]
    dl = parse_int(item.get("disposal_level"))
    item["disposal_level"] = dl if dl in (0, 1, 2) else 0
    item["cloud_order_expiry"] = parse_tw_date(item.get("cloud_order_expiry")) or ""
    item["ex_dividend_date"] = parse_tw_date(item.get("ex_dividend_date")) or ""
    item["entry_reason"] = str(item.get("entry_reason") or "").strip()
    return item


class PortfolioManager:
    """管理現有持股（portfolio.json）與歷史交易明細（trade_journal.csv）。"""

    def __init__(
        self,
        portfolio_path: str | Path = "portfolio.json",
        journal_path: str | Path = "trade_journal.csv",
        db: Optional[CacheDB] = None,
    ) -> None:
        self.portfolio_path = resolve_path(str(portfolio_path))
        self.journal_path = resolve_path(str(journal_path))
        self.db = db

    # ==================== 讀寫工具 ====================

    def load_positions(self) -> List[Dict[str, Any]]:
        if not self.portfolio_path.exists():
            return []
        with self.portfolio_path.open("r", encoding="utf-8") as f:
            raw = json.load(f)
        if not isinstance(raw, list):
            raise ValueError(f"portfolio.json 格式錯誤，應為陣列：{self.portfolio_path}")
        return [_normalize_position(x) for x in raw if isinstance(x, dict) and x.get("ticker")]

    def save_positions(self, positions: List[Dict[str, Any]]) -> None:
        self.portfolio_path.parent.mkdir(parents=True, exist_ok=True)
        normalized = [_normalize_position(p) for p in positions]
        tmp_path = self.portfolio_path.with_suffix(".json.tmp")
        with tmp_path.open("w", encoding="utf-8") as f:
            json.dump(normalized, f, ensure_ascii=False, indent=2)
            f.write("\n")
        tmp_path.replace(self.portfolio_path)

    def load_journal(self) -> List[Dict[str, str]]:
        if not self.journal_path.exists():
            return []
        with self.journal_path.open("r", encoding="utf-8-sig", newline="") as f:
            reader = csv.DictReader(f)
            return [dict(row) for row in reader if row.get("ticker")]

    def _append_journal_row(self, row: Dict[str, Any]) -> None:
        self.journal_path.parent.mkdir(parents=True, exist_ok=True)
        file_exists = self.journal_path.exists() and self.journal_path.stat().st_size > 0
        with self.journal_path.open("a", encoding="utf-8", newline="") as f:
            writer = csv.DictWriter(f, fieldnames=JOURNAL_FIELDS)
            if not file_exists:
                writer.writeheader()
            writer.writerow({k: row.get(k, "") for k in JOURNAL_FIELDS})

    def _next_trade_id(self, exit_date: str) -> str:
        prefix = f"T{exit_date.replace('-', '')}"
        existing = self.load_journal()
        seq = 1
        for row in existing:
            tid = str(row.get("trade_id") or "")
            if tid.startswith(prefix + "-"):
                try:
                    seq = max(seq, int(tid.split("-")[-1]) + 1)
                except ValueError:
                    pass
        return f"{prefix}-{seq:03d}"

    # ==================== CRUD 操作 ====================

    def get_position(self, ticker: str) -> Optional[Dict[str, Any]]:
        code = normalize_ticker(ticker)
        for p in self.load_positions():
            if p["ticker"] == code:
                return p
        return None

    def add_position(
        self,
        ticker: str,
        avg_cost: float,
        track: str = "A",
        entry_date: Optional[str] = None,
        stage: int = 1,
        breakout_low: Optional[float] = None,
        name: str = "",
        sector: str = "",
        disposal_level: int = 0,
        cloud_order_expiry: str = "",
        ex_dividend_date: str = "",
        entry_reason: str = "",
    ) -> Dict[str, Any]:
        code = normalize_ticker(ticker)
        if not code:
            raise ValueError("股票代號不可為空")
        if avg_cost <= 0:
            raise ValueError("平均成本價必須大於 0")

        positions = self.load_positions()
        if any(p["ticker"] == code for p in positions):
            raise ValueError(f"持股清單已存在 {code}，若要加碼或修改請使用 update 指令")

        # 嘗試從本地快取補齊名稱與產業別
        if self.db and (not name or not sector):
            info = self.db.get_stock_info(code)
            if info:
                name = name or str(info.get("name") or "")
                sector = sector or str(info.get("industry") or "")

        iso_entry = parse_tw_date(entry_date) if entry_date else datetime.date.today().isoformat()
        if not iso_entry:
            raise ValueError(f"無法解析進場日期：{entry_date}")

        # 初始化進場後最高收盤價（若快取有進場日後收盤價則一併納入）
        highest_close = float(avg_cost)
        if self.db:
            prices = self.db.get_daily_prices(code, limit=60)
            after_entry = [
                p["close"]
                for p in prices
                if p.get("trade_date", "") >= iso_entry and p.get("close") is not None
            ]
            if after_entry:
                highest_close = max([highest_close] + [float(c) for c in after_entry])

        pos = _normalize_position(
            {
                "ticker": code,
                "name": name,
                "track": track,
                "sector": sector,
                "stage": stage,
                "avg_cost": round(float(avg_cost), 4),
                "entry_date": iso_entry,
                "breakout_low": breakout_low,
                "highest_close_since_entry": round(highest_close, 4),
                "disposal_level": disposal_level,
                "cloud_order_expiry": cloud_order_expiry,
                "ex_dividend_date": ex_dividend_date,
                "entry_reason": entry_reason,
            }
        )
        positions.append(pos)
        self.save_positions(positions)
        return pos

    def update_position(self, ticker: str, **updates: Any) -> Dict[str, Any]:
        code = normalize_ticker(ticker)
        positions = self.load_positions()
        target_idx = next((i for i, p in enumerate(positions) if p["ticker"] == code), None)
        if target_idx is None:
            raise KeyError(f"持股清單找不到 {code}")

        pos = dict(positions[target_idx])
        for key, val in updates.items():
            if val is None or key not in PORTFOLIO_DEFAULTS or key == "ticker":
                continue
            pos[key] = val

        updated = _normalize_position(pos)
        positions[target_idx] = updated
        self.save_positions(positions)
        return updated

    def sync_highest_closes(self, highest_map: Dict[str, float]) -> int:
        """將每日監控計算出的進場後最高收盤價回寫至 portfolio.json。"""
        if not highest_map:
            return 0
        positions = self.load_positions()
        changed = 0
        for p in positions:
            new_high = highest_map.get(p["ticker"])
            if new_high is not None:
                cur_high = float(p.get("highest_close_since_entry") or 0.0)
                if new_high > cur_high:
                    p["highest_close_since_entry"] = round(float(new_high), 4)
                    changed += 1
        if changed:
            self.save_positions(positions)
        return changed

    def close_position(
        self,
        ticker: str,
        exit_price: float,
        exit_date: Optional[str] = None,
        exit_trigger: str = "人工出場",
        notes: str = "",
        partial: bool = False,
    ) -> Dict[str, Any]:
        """平倉或分批獲利了結：自動計算報酬率與最高浮盈並歸檔至 trade_journal.csv。"""
        code = normalize_ticker(ticker)
        if exit_price <= 0:
            raise ValueError("出場價必須大於 0")

        positions = self.load_positions()
        target_idx = next((i for i, p in enumerate(positions) if p["ticker"] == code), None)
        if target_idx is None:
            raise KeyError(f"持股清單找不到 {code}")

        pos = positions[target_idx]
        entry_price = float(pos["avg_cost"])
        if entry_price <= 0:
            raise ValueError(f"{code} 的平均成本價異常（{entry_price}），無法計算報酬率")

        iso_exit = parse_tw_date(exit_date) if exit_date else datetime.date.today().isoformat()
        if not iso_exit:
            raise ValueError(f"無法解析出場日期：{exit_date}")

        highest = max(float(pos.get("highest_close_since_entry") or entry_price), float(exit_price))
        return_pct = round(((exit_price - entry_price) / entry_price) * 100.0, 2)
        max_fav_pct = round(((highest - entry_price) / entry_price) * 100.0, 2)

        trigger_label = f"{exit_trigger}（分批鎖利）" if partial else exit_trigger
        journal_row = {
            "trade_id": self._next_trade_id(iso_exit),
            "ticker": code,
            "name": pos.get("name") or "",
            "track": pos.get("track") or "A",
            "entry_date": pos.get("entry_date") or "",
            "exit_date": iso_exit,
            "entry_price": round(entry_price, 4),
            "exit_price": round(float(exit_price), 4),
            "return_pct": return_pct,
            "max_favorable_pct": max_fav_pct,
            "exit_trigger": trigger_label,
            "notes": notes.strip(),
        }
        self._append_journal_row(journal_row)

        if not partial:
            positions.pop(target_idx)
            self.save_positions(positions)

        return journal_row
