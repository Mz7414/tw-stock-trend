"""桌面端 ↔ Android App Wi-Fi 區網雙向同步 API 路由。

安全設計：
1. 僅允許本機或私有區網 IP（RFC1918：127.0.0.1 / 192.168.x.x / 10.x.x.x / 172.16-31.x.x）。
2. 所有資料庫下載與狀態雙向同步均強制驗證 6 位數 X-Sync-Pin 配對碼（自動產生並保存在 config.yaml）。
3. SQLite 資料庫採用線上 backup() API 產出一致性快照後即時 gzip 串流，避免邊讀邊寫損毀。
4. Gemini ADC 憑證僅於使用者在手機端明確勾選「從電腦安全匯入憑證」且 PIN 驗證通過時傳輸。
"""

from __future__ import annotations

import csv
import gzip
import io
import ipaddress
import json
import secrets
import socket
import sqlite3
import tempfile
from pathlib import Path
from typing import Any, Dict, List, Optional

import yaml
from fastapi import APIRouter, Header, HTTPException, Request
from fastapi.responses import StreamingResponse
from pydantic import BaseModel

from src.ai.ai_client import find_adc_credentials_path, inspect_adc_status
from src.data_sources.fed_rate_client import FedRateClient
from src.portfolio.manager import PortfolioManager
from src.portfolio.watchlist import WatchlistManager
from src.storage.db import CacheDB
from src.strategy.trend_hunter import load_hunter_snapshot
from src.utils.config_loader import load_config, resolve_path

router = APIRouter(prefix="/api/mobile/sync", tags=["mobile-sync"])
CONFIG_PATH = "config.yaml"


class MobileSyncStateReq(BaseModel):
    positions: List[Dict[str, Any]] = []
    watchlist: List[Dict[str, Any]] = []
    journal: List[Dict[str, Any]] = []
    include_finmind_token: bool = False
    include_adc: bool = False


def get_lan_ips() -> List[str]:
    """偵測本機對外區網 IPv4 位址，方便顯示給手機配對。"""
    ips: List[str] = []
    try:
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s.settimeout(0.5)
        try:
            s.connect(("8.8.8.8", 80))
            ip = s.getsockname()[0]
            if ip and not ip.startswith("127."):
                ips.append(ip)
        finally:
            s.close()
    except Exception:
        pass
    try:
        for info in socket.getaddrinfo(socket.gethostname(), None, socket.AF_INET):
            ip = info[4][0]
            if ip and not ip.startswith("127.") and not ip.startswith("169.254.") and ip not in ips:
                ips.append(ip)
    except Exception:
        pass
    return ips or ["127.0.0.1"]


def _is_private_client(request: Request) -> bool:
    host = (request.client.host if request.client else "") or ""
    if not host:
        return True
    try:
        addr = ipaddress.ip_address(host)
        return addr.is_loopback or addr.is_private or addr.is_link_local
    except ValueError:
        return host in ("localhost", "testclient")


def _ensure_sync_pin() -> str:
    """確保 config.yaml 存在 6 位數 mobile_sync.pin；若無則自動產生並寫回。"""
    cfg_file = resolve_path(CONFIG_PATH)
    raw: Dict[str, Any] = {}
    if cfg_file.exists():
        raw = yaml.safe_load(cfg_file.read_text(encoding="utf-8")) or {}
    ms = raw.setdefault("mobile_sync", {})
    pin = str(ms.get("pin") or "").strip()
    if len(pin) < 4:
        pin = f"{secrets.randbelow(900000) + 100000}"
        ms["pin"] = pin
        cfg_file.write_text(
            yaml.safe_dump(raw, allow_unicode=True, sort_keys=False),
            encoding="utf-8",
        )
    return pin


def _verify_lan_and_pin(request: Request, x_sync_pin: Optional[str]) -> str:
    if not _is_private_client(request):
        raise HTTPException(status_code=403, detail="僅允許區域網路裝置進行雙向同步")
    expected = _ensure_sync_pin()
    got = str(x_sync_pin or "").strip()
    if not got or not secrets.compare_digest(got, expected):
        raise HTTPException(status_code=401, detail="同步配對碼（PIN）錯誤，請至電腦版設定頁確認 6 位數配對碼")
    return expected


@router.get("/info")
def sync_info(request: Request):
    """回傳本機區網同步資訊（配對碼僅回傳給本機 localhost，遠端僅驗證連線存活）。"""
    if not _is_private_client(request):
        raise HTTPException(status_code=403, detail="僅允許區網連線")
    cfg = load_config(CONFIG_PATH)
    files = cfg.get("files") or {}
    db_path = resolve_path(str(files.get("db_path", "data/tw4d_cache.db")))
    pin = _ensure_sync_pin()

    is_localhost = (request.client.host if request.client else "") in ("127.0.0.1", "::1", "localhost", "testclient")
    db = CacheDB(db_path)
    try:
        stocks_240d = int(
            db.conn.execute(
                "SELECT COUNT(*) FROM (SELECT ticker FROM daily_prices GROUP BY ticker HAVING COUNT(*) >= 240)"
            ).fetchone()[0]
        )
        latest_date = db.get_latest_date("daily_prices", "trade_date") or "N/A"
        ca_cnt = int(db.conn.execute("SELECT COUNT(*) FROM corporate_actions").fetchone()[0])
    finally:
        db.close()

    snap = load_hunter_snapshot() or {}
    adc = inspect_adc_status()
    lan_ips = get_lan_ips()

    return {
        "ok": True,
        "lan_ips": lan_ips,
        "recommended_url": f"http://{lan_ips[0]}:8000",
        "pin": pin if is_localhost else "******",
        "db_size_mb": round(db_path.stat().st_size / (1024 * 1024), 2) if db_path.exists() else 0.0,
        "stocks_240d": stocks_240d,
        "latest_price_date": latest_date,
        "corporate_actions": ca_cnt,
        "hunter_updated_at": snap.get("updated_at") or "",
        "adc_available": bool(adc.get("exists")),
        "adc_project": adc.get("detected_project_id") or "",
    }


@router.get("/db.gz")
def sync_download_db(
    request: Request,
    x_sync_pin: Optional[str] = Header(default=None, alias="X-Sync-Pin"),
):
    """以 SQLite 線上備份產出一致性 651 檔快取快照並 gzip 串流下載。"""
    _verify_lan_and_pin(request, x_sync_pin)
    cfg = load_config(CONFIG_PATH)
    files = cfg.get("files") or {}
    db_path = resolve_path(str(files.get("db_path", "data/tw4d_cache.db")))
    if not db_path.exists():
        raise HTTPException(status_code=404, detail="電腦端尚未建立資料庫")

    tmp_file = Path(tempfile.mktemp(suffix=".db"))
    try:
        src_conn = sqlite3.connect(str(db_path))
        dst_conn = sqlite3.connect(str(tmp_file))
        try:
            src_conn.backup(dst_conn)
        finally:
            dst_conn.close()
            src_conn.close()

        buf = io.BytesIO()
        with tmp_file.open("rb") as f_in, gzip.GzipFile(fileobj=buf, mode="wb", compresslevel=6) as gz:
            while True:
                chunk = f_in.read(256 * 1024)
                if not chunk:
                    break
                gz.write(chunk)
        buf.seek(0)
        return StreamingResponse(
            buf,
            media_type="application/gzip",
            headers={"Content-Disposition": 'attachment; filename="tw4d_cache.db.gz"'},
        )
    finally:
        try:
            if tmp_file.exists():
                tmp_file.unlink()
        except Exception:
            pass


def _merge_positions(desktop: List[Dict[str, Any]], mobile: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    merged: Dict[str, Dict[str, Any]] = {}
    for p in desktop:
        tk = str(p.get("ticker") or "").strip()
        if tk:
            merged[tk] = dict(p)
    for mp in mobile:
        tk = str(mp.get("ticker") or "").strip()
        if not tk:
            continue
        if tk not in merged:
            merged[tk] = dict(mp)
        else:
            dp = merged[tk]
            d_ts = str(dp.get("updated_at") or dp.get("entry_date") or "")
            m_ts = str(mp.get("updated_at") or mp.get("entry_date") or "")
            winner = dict(mp) if m_ts > d_ts else dict(dp)
            # 保留較高的進場後最高收盤價
            h_max = max(
                float(dp.get("highest_close_since_entry") or 0.0),
                float(mp.get("highest_close_since_entry") or 0.0),
            )
            if h_max > 0:
                winner["highest_close_since_entry"] = h_max
            merged[tk] = winner
    return list(merged.values())


def _merge_watchlist(desktop: List[Dict[str, Any]], mobile: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    merged: Dict[str, Dict[str, Any]] = {}
    for item in desktop:
        tk = str(item.get("ticker") or "").strip()
        if tk:
            merged[tk] = dict(item)
    for item in mobile:
        tk = str(item.get("ticker") or "").strip()
        if tk and tk not in merged:
            merged[tk] = dict(item)
    return list(merged.values())


@router.post("/state")
def sync_state(
    req: MobileSyncStateReq,
    request: Request,
    x_sync_pin: Optional[str] = Header(default=None, alias="X-Sync-Pin"),
):
    """雙向合併持股、自選與交易紀錄，並回傳最新趨勢獵人快照（含 AI 備忘錄）與選配憑證。"""
    _verify_lan_and_pin(request, x_sync_pin)
    cfg = load_config(CONFIG_PATH)
    files = cfg.get("files") or {}

    pm = PortfolioManager(
        portfolio_path=resolve_path(str(files.get("portfolio_path", "portfolio.json"))),
        journal_path=resolve_path(str(files.get("journal_path", "trade_journal.csv"))),
    )
    wl = WatchlistManager(resolve_path("watchlist.json"))

    # 1. 雙向合併持股
    merged_pos = _merge_positions(pm.load_positions(), req.positions)
    pm.save_positions(merged_pos)

    # 2. 雙向合併自選
    merged_wl = _merge_watchlist(wl.load(), req.watchlist)
    wl.save(merged_wl)

    # 3. 讀取並合併歷史平倉紀錄
    desktop_journal: List[Dict[str, Any]] = []
    if pm.journal_path.exists():
        with pm.journal_path.open("r", encoding="utf-8-sig", newline="") as f:
            desktop_journal = [dict(r) for r in csv.DictReader(f)]
    seen_j = {
        (str(r.get("trade_id") or ""), str(r.get("ticker") or ""), str(r.get("exit_date") or ""))
        for r in desktop_journal
    }
    added_j = False
    for jr in req.journal:
        key = (str(jr.get("trade_id") or ""), str(jr.get("ticker") or ""), str(jr.get("exit_date") or ""))
        if key not in seen_j and jr.get("ticker"):
            desktop_journal.append(dict(jr))
            seen_j.add(key)
            added_j = True
    if added_j and desktop_journal:
        fieldnames = list(desktop_journal[0].keys())
        with pm.journal_path.open("w", encoding="utf-8-sig", newline="") as f:
            w = csv.DictWriter(f, fieldnames=fieldnames)
            w.writeheader()
            w.writerows(desktop_journal)

    # 4. 打包最新快照、主題與 Fed 升息資料
    snap = load_hunter_snapshot() or {}
    themes_path = resolve_path(str(files.get("themes_path", "themes.yaml")))
    themes_yaml = themes_path.read_text(encoding="utf-8") if themes_path.exists() else ""
    fed_data: Dict[str, Any] = {}
    try:
        fed_data = FedRateClient().get_fed_rate_monitor(force_refresh=False) or {}
    except Exception:
        fed_data = {}

    gemini_cfg = ((cfg.get("ai") or {}).get("gemini") or {})
    adc_info = inspect_adc_status()
    gemini_project_id = str(
        gemini_cfg.get("project_id") or adc_info.get("detected_project_id") or ""
    ).strip()

    resp: Dict[str, Any] = {
        "ok": True,
        "positions": merged_pos,
        "watchlist": merged_wl,
        "journal": desktop_journal,
        "hunter_snapshot": snap,
        "fed_rate": fed_data,
        "themes_yaml": themes_yaml,
        "gemini_model": str(gemini_cfg.get("model") or "gemini-4-neon"),
        "gemini_project_id": gemini_project_id,
    }

    if req.include_finmind_token:
        resp["finmind_token"] = str((cfg.get("api") or {}).get("finmind_api_token") or "")

    if req.include_adc:
        adc_path = find_adc_credentials_path()
        if adc_path.exists():
            resp["adc_json"] = adc_path.read_text(encoding="utf-8")
        else:
            resp["adc_json"] = ""

    return resp
