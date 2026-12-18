"""個人自選觀察清單（watchlist.json）管理與每日突破追蹤模組。"""

from __future__ import annotations

import datetime
import json
from pathlib import Path
from typing import Any, Dict, List, Optional

from src.storage.db import CacheDB
from src.strategy.market_regime import compute_sma
from src.utils.cleaner import normalize_ticker, parse_float
from src.utils.config_loader import resolve_path


class WatchlistManager:
    """管理個人早鳥／自選觀察清單，並每日自動核對是否突破觀察價。"""

    def __init__(
        self,
        watchlist_path: str | Path = "watchlist.json",
        db: Optional[CacheDB] = None,
    ) -> None:
        self.watchlist_path = resolve_path(str(watchlist_path))
        self.db = db

    def load(self) -> List[Dict[str, Any]]:
        if not self.watchlist_path.exists():
            return []
        with self.watchlist_path.open("r", encoding="utf-8") as f:
            raw = json.load(f)
        if not isinstance(raw, list):
            return []
        out: List[Dict[str, Any]] = []
        for item in raw:
            if not isinstance(item, dict) or not item.get("ticker"):
                continue
            out.append(
                {
                    "ticker": normalize_ticker(item["ticker"]),
                    "name": str(item.get("name") or "").strip(),
                    "sector": str(item.get("sector") or "").strip(),
                    "watch_price": parse_float(item.get("watch_price")),
                    "added_date": str(item.get("added_date") or "").strip(),
                    "note": str(item.get("note") or "").strip(),
                }
            )
        return out

    def save(self, items: List[Dict[str, Any]]) -> None:
        self.watchlist_path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.watchlist_path.with_suffix(".json.tmp")
        with tmp.open("w", encoding="utf-8") as f:
            json.dump(items, f, ensure_ascii=False, indent=2)
            f.write("\n")
        tmp.replace(self.watchlist_path)

    def add_or_update(
        self,
        ticker: str,
        watch_price: Optional[float] = None,
        note: str = "",
        name: str = "",
        sector: str = "",
    ) -> Dict[str, Any]:
        code = normalize_ticker(ticker)
        if not code:
            raise ValueError("股票代號不可為空")

        if self.db and (not name or not sector):
            info = self.db.get_stock_info(code)
            if info:
                name = name or str(info.get("name") or "")
                sector = sector or str(info.get("industry") or "")

        items = self.load()
        now_d = datetime.date.today().isoformat()
        existing = next((x for x in items if x["ticker"] == code), None)
        if existing:
            if watch_price is not None:
                existing["watch_price"] = round(float(watch_price), 2)
            if note:
                existing["note"] = note.strip()
            if name:
                existing["name"] = name
            if sector:
                existing["sector"] = sector
            self.save(items)
            return existing

        rec = {
            "ticker": code,
            "name": name,
            "sector": sector,
            "watch_price": round(float(watch_price), 2) if watch_price is not None else None,
            "added_date": now_d,
            "note": note.strip(),
        }
        items.append(rec)
        self.save(items)
        return rec

    def remove(self, ticker: str) -> bool:
        code = normalize_ticker(ticker)
        items = self.load()
        new_items = [x for x in items if x["ticker"] != code]
        if len(new_items) == len(items):
            return False
        self.save(new_items)
        return True

    def evaluate_all(self) -> List[Dict[str, Any]]:
        """結合本地 SQLite 最新行情，自動標示每檔自選股距離突破觀察價的狀態。"""
        items = self.load()
        results: List[Dict[str, Any]] = []
        for it in items:
            code = it["ticker"]
            prices = self.db.get_daily_prices(code, limit=30, ascending=True) if self.db else []
            valid = [p for p in prices if p.get("close") is not None]
            latest = valid[-1] if valid else None

            close = float(latest["close"]) if latest else None
            chg_pct = float(latest["change_pct"]) if latest and latest.get("change_pct") is not None else None
            trade_date = str(latest["trade_date"]) if latest else "N/A"

            vols = [float(p["volume_shares"]) for p in valid if p.get("volume_shares") is not None]
            ma20_vol = compute_sma(vols, 20)
            vol_ratio = (
                round(vols[-1] / ma20_vol, 2)
                if vols and ma20_vol and ma20_vol > 0
                else None
            )

            wp = it.get("watch_price")
            if wp is None and len(valid) >= 5:
                # 若未填觀察價，提供近 20 日收盤高點作參考
                wp = round(max(float(p["close"]) for p in valid[-20:]), 2)

            gap_pct = (
                round(((close - wp) / wp) * 100.0, 2)
                if close is not None and wp and wp > 0
                else None
            )
            is_broken_out = bool(close is not None and wp is not None and close >= wp)
            if is_broken_out and vol_ratio is not None and vol_ratio >= 1.5:
                status = "🚀 放量突破觀察價"
            elif is_broken_out:
                status = "✅ 已站上觀察價"
            elif gap_pct is not None and gap_pct >= -3.0:
                status = "👀 逼近突破（3% 內）"
            else:
                status = "⏳ 整理觀察中"

            results.append(
                {
                    **it,
                    "effective_watch_price": wp,
                    "trade_date": trade_date,
                    "close": round(close, 2) if close is not None else None,
                    "change_pct": round(chg_pct, 2) if chg_pct is not None else None,
                    "vol_ratio": vol_ratio,
                    "gap_to_watch_pct": gap_pct,
                    "is_broken_out": is_broken_out,
                    "status": status,
                }
            )
        # 已突破者排最前面
        results.sort(key=lambda x: (1 if x["is_broken_out"] else 0, x["gap_to_watch_pct"] or -999.0), reverse=True)
        return results
