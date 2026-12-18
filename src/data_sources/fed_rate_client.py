"""聯準會（Fed）利率監測模組：NY Fed 官方利率 + Fed FOMC 行事曆 + CME ZQ 期貨隱含機率。

資料來源（100% 官方／公開免費，無反爬蟲阻擋）：
1. 紐約聯準銀行官方 API（EFFR & 目標利率區間歷史）
2. 美國聯準會官網（FOMC 官方會議行事曆與點陣圖會議標記）
3. CME 30 天期聯邦基金期貨（ZQ 月合約報價）＋官方 FedWatch 隱含機率演算法

內建本地 JSON 快取（預設 4 小時 TTL），支援手動強制刷新，並對缺漏資料優雅降級標註 N/A。
"""

from __future__ import annotations

import calendar
import datetime
import json
import logging
import math
import re
import time
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import requests
from bs4 import BeautifulSoup

from src.utils.config_loader import resolve_path

NYFED_EFFR_URL = "https://markets.newyorkfed.org/api/rates/unsecured/effr/last/365.json"
FOMC_CALENDAR_URL = "https://www.federalreserve.gov/monetarypolicy/fomccalendars.htm"
YAHOO_CHART_URL = "https://query1.finance.yahoo.com/v8/finance/chart/{symbol}?range=5d&interval=1d"
INVESTING_REF_URL = "https://m.hk.investing.com/central-banks/fed-rate-monitor"

DEFAULT_UA = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36"}

# CME 30-Day Fed Funds Futures 月份代碼（1~12 月）
CME_MONTH_CODES = {
    1: "F",
    2: "G",
    3: "H",
    4: "J",
    5: "K",
    6: "M",
    7: "N",
    8: "Q",
    9: "U",
    10: "V",
    11: "X",
    12: "Z",
}

MONTH_NAME_MAP = {
    "january": 1,
    "jan": 1,
    "february": 2,
    "feb": 2,
    "march": 3,
    "mar": 3,
    "april": 4,
    "apr": 4,
    "may": 5,
    "june": 6,
    "jun": 6,
    "july": 7,
    "jul": 7,
    "august": 8,
    "aug": 8,
    "september": 9,
    "sep": 9,
    "october": 10,
    "oct": 10,
    "november": 11,
    "nov": 11,
    "december": 12,
    "dec": 12,
}


def format_steps_label(bps: int) -> str:
    """將基點變動（bps）轉為台灣慣用「升息／降息幾碼」中文描述（1 碼 = 25 bps）。"""
    if bps == 0:
        return "維持不變（0 碼）"
    steps = abs(bps) / 25.0
    step_txt = f"{int(steps)}" if steps.is_integer() else f"{steps:.1f}"
    if bps > 0:
        return f"升息 {step_txt} 碼（+{bps} bp）"
    return f"降息 {step_txt} 碼（{bps} bp）"


def format_rate_range(low: float, high: float) -> str:
    return f"{low:.2f}%–{high:.2f}%"


def cme_zq_symbol(year: int, month: int) -> str:
    """產生 Yahoo Finance 對應之 CME 30 天聯邦基金期貨代號（如 2027/01 -> ZQF27.CBT）。"""
    code = CME_MONTH_CODES[month]
    return f"ZQ{code}{year % 100:02d}.CBT"


def compute_rate_probabilities(
    implied_after_rate: float,
    baseline_effr: float,
    current_low: float,
    current_high: float,
) -> List[Dict[str, Any]]:
    """依 CME FedWatch 概念，將會後隱含有效利率拆解為鄰近兩個 25bp（1 碼）目標區間的機率。"""
    delta_bps = (implied_after_rate - baseline_effr) * 100.0
    # 換算成相對於現行區間的 25bp 步數（如 +0.8 步代表 80% 升 1 碼 + 20% 維持不變）
    step_float = delta_bps / 25.0
    low_step = math.floor(step_float)
    high_step = low_step + 1

    prob_high = round((step_float - low_step) * 100.0, 1)
    prob_low = round(100.0 - prob_high, 1)

    outcomes: List[Dict[str, Any]] = []
    for step_idx, prob in ((low_step, prob_low), (high_step, prob_high)):
        if prob <= 0.0:
            continue
        bps_diff = step_idx * 25
        shift = bps_diff / 100.0
        rng_low = round(current_low + shift, 2)
        rng_high = round(current_high + shift, 2)
        outcomes.append(
            {
                "target_low": rng_low,
                "target_high": rng_high,
                "range_label": format_rate_range(rng_low, rng_high),
                "delta_bps": bps_diff,
                "steps": step_idx,
                "action_label": format_steps_label(bps_diff),
                "probability_pct": prob,
            }
        )

    outcomes.sort(key=lambda x: x["probability_pct"], reverse=True)
    return outcomes


def _parse_fomc_date(year: int, month_text: str, date_text: str) -> Optional[Tuple[str, bool]]:
    """解析 FOMC 行事曆單列（例如 'January', '26-27' 或 'Jan/Feb', '31-1'），回傳 (決議日 ISO, 是否含點陣圖)。"""
    has_sep = "*" in date_text
    clean_date = date_text.replace("*", "").strip()
    m_parts = [p.strip().lower() for p in re.split(r"[/\-]", month_text.strip()) if p.strip()]
    if not m_parts:
        return None

    # 若跨月（如 Jan/Feb 31-1），決議日落在第二個月
    decision_month_name = m_parts[-1]
    month_num = MONTH_NAME_MAP.get(decision_month_name)
    if not month_num:
        return None

    nums = re.findall(r"\d+", clean_date)
    if not nums:
        return None
    decision_day = int(nums[-1])

    try:
        d = datetime.date(year, month_num, decision_day)
        return d.isoformat(), has_sep
    except ValueError:
        return None


class FedRateClient:
    """整合聯準會現行利率、歷次調整、FOMC 行事曆與期貨市場機率之客戶端。"""

    def __init__(
        self,
        cache_path: str | Path = "data/fed_rate_cache.json",
        ttl_hours: float = 4.0,
        timeout: int = 12,
        logger: Optional[logging.Logger] = None,
    ) -> None:
        self.cache_path = resolve_path(str(cache_path))
        self.ttl_sec = max(60.0, float(ttl_hours) * 3600.0)
        self.timeout = timeout
        self.logger = logger or logging.getLogger("tw4d.fed")

    def _read_cache(self) -> Optional[Dict[str, Any]]:
        if not self.cache_path.exists():
            return None
        try:
            data = json.loads(self.cache_path.read_text(encoding="utf-8"))
            if isinstance(data, dict) and data.get("fetched_ts"):
                return data
        except Exception:
            return None
        return None

    def _write_cache(self, payload: Dict[str, Any]) -> None:
        self.cache_path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.cache_path.with_suffix(".json.tmp")
        tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
        tmp.replace(self.cache_path)

    def fetch_nyfed_rates(self) -> Dict[str, Any]:
        """抓取紐約聯準銀行官方 EFFR 與目標利率區間歷史。"""
        r = requests.get(NYFED_EFFR_URL, headers=DEFAULT_UA, timeout=self.timeout)
        r.raise_for_status()
        rates = r.json().get("refRates") or []
        valid = [
            x
            for x in rates
            if x.get("targetRateFrom") is not None and x.get("targetRateTo") is not None
        ]
        if not valid:
            raise RuntimeError("NY Fed API 未回傳有效的目標利率資料")

        # NY Fed 回傳由新到舊，反轉為由舊到新追蹤歷次變動
        valid_asc = list(reversed(valid))
        latest = valid_asc[-1]

        changes: List[Dict[str, Any]] = []
        prev_rng: Optional[Tuple[float, float]] = None
        for row in valid_asc:
            rng = (float(row["targetRateFrom"]), float(row["targetRateTo"]))
            if rng != prev_rng:
                delta_bps: Optional[int] = None
                if prev_rng is not None:
                    delta_bps = int(round((rng[0] - prev_rng[0]) * 100))
                changes.append(
                    {
                        "effective_date": str(row.get("effectiveDate") or ""),
                        "target_low": rng[0],
                        "target_high": rng[1],
                        "range_label": format_rate_range(rng[0], rng[1]),
                        "prev_range_label": format_rate_range(prev_rng[0], prev_rng[1]) if prev_rng else "",
                        "delta_bps": delta_bps,
                        "action_label": format_steps_label(delta_bps) if delta_bps is not None else "基準期初",
                    }
                )
                prev_rng = rng

        return {
            "effective_date": str(latest.get("effectiveDate") or ""),
            "effr": float(latest["percentRate"]) if latest.get("percentRate") is not None else None,
            "target_low": float(latest["targetRateFrom"]),
            "target_high": float(latest["targetRateTo"]),
            "range_label": format_rate_range(float(latest["targetRateFrom"]), float(latest["targetRateTo"])),
            "history_changes": changes,
        }

    def fetch_fomc_meetings(self) -> List[Dict[str, Any]]:
        """解析美國聯準會官網 FOMC 會議日期清單（回傳依日期排序之清單）。"""
        r = requests.get(FOMC_CALENDAR_URL, headers=DEFAULT_UA, timeout=self.timeout)
        r.raise_for_status()
        soup = BeautifulSoup(r.text, "html.parser")

        meetings: List[Dict[str, Any]] = []
        for panel in soup.select("div.panel.panel-default"):
            heading = panel.select_one(".panel-heading")
            if not heading:
                continue
            ym = re.search(r"(20\d{2})\s+FOMC\s+Meetings", heading.get_text(" ", strip=True))
            if not ym:
                continue
            year = int(ym.group(1))
            for row in panel.select(".fomc-meeting"):
                mo_el = row.select_one(".fomc-meeting__month")
                dt_el = row.select_one(".fomc-meeting__date")
                if not mo_el or not dt_el:
                    continue
                parsed = _parse_fomc_date(year, mo_el.get_text(strip=True), dt_el.get_text(strip=True))
                if parsed:
                    iso_d, has_sep = parsed
                    meetings.append({"decision_date": iso_d, "has_sep": has_sep})

        # 去重並排序
        uniq = {m["decision_date"]: m for m in meetings}
        return [uniq[k] for k in sorted(uniq.keys())]

    def _fetch_zq_price(self, year: int, month: int) -> Optional[Dict[str, Any]]:
        sym = cme_zq_symbol(year, month)
        try:
            r = requests.get(YAHOO_CHART_URL.format(symbol=sym), headers=DEFAULT_UA, timeout=self.timeout)
            if r.status_code != 200:
                return None
            result = (r.json().get("chart") or {}).get("result") or []
            if not result:
                return None
            meta = result[0].get("meta") or {}
            price = meta.get("regularMarketPrice")
            if price is None:
                return None
            p = float(price)
            return {
                "symbol": sym,
                "price": round(p, 4),
                "implied_rate": round(100.0 - p, 4),
            }
        except Exception as exc:
            self.logger.warning("抓取 CME 期貨 %s 失敗：%s", sym, exc)
            return None

    def get_fed_rate_monitor(self, force_refresh: bool = False) -> Dict[str, Any]:
        """取得完整 Fed 利率監測資料（含快取與異常優雅降級）。"""
        cached = self._read_cache()
        if cached and not force_refresh:
            if (time.time() - float(cached.get("fetched_ts", 0))) < self.ttl_sec:
                return {**cached, "from_cache": True}

        errors: List[str] = []
        nyfed: Optional[Dict[str, Any]] = None
        meetings: List[Dict[str, Any]] = []

        try:
            nyfed = self.fetch_nyfed_rates()
        except Exception as exc:
            errors.append(f"NY Fed 利率抓取失敗：{exc}")
            self.logger.warning("NY Fed 利率抓取失敗：%s", exc)

        try:
            meetings = self.fetch_fomc_meetings()
        except Exception as exc:
            errors.append(f"FOMC 行事曆抓取失敗：{exc}")
            self.logger.warning("FOMC 行事曆抓取失敗：%s", exc)

        if not nyfed:
            # 若連線失敗但有舊快取，回傳舊快取並標記降級提醒
            if cached:
                return {**cached, "from_cache": True, "warning": "；".join(errors)}
            return {
                "ok": False,
                "error": "；".join(errors) or "無法取得聯準會利率資料",
                "reference_url": INVESTING_REF_URL,
                "fetched_at": datetime.datetime.now().strftime("%Y-%m-%d %H:%M"),
            }

        today = datetime.date.today()
        today_iso = today.isoformat()
        past_meetings = [m for m in meetings if m["decision_date"] <= today_iso]
        upcoming_meetings = [m for m in meetings if m["decision_date"] > today_iso]
        meeting_ym_set = {m["decision_date"][:7] for m in meetings}

        # 判斷「上次 FOMC 決議」實際升／降息幾碼
        changes = nyfed["history_changes"]
        real_changes = [c for c in changes if c.get("delta_bps") is not None]
        last_rate_change = real_changes[-1] if real_changes else None
        last_meeting = past_meetings[-1] if past_meetings else None

        last_decision: Dict[str, Any] = {
            "meeting_date": last_meeting["decision_date"] if last_meeting else (last_rate_change["effective_date"] if last_rate_change else ""),
            "effective_date": last_rate_change["effective_date"] if last_rate_change else nyfed["effective_date"],
            "delta_bps": 0,
            "steps": 0,
            "action_label": "維持不變（0 碼）",
            "from_range": nyfed["range_label"],
            "to_range": nyfed["range_label"],
            "note": "",
        }
        if last_rate_change:
            # 若最近一次實際調整生效日在上次 FOMC 會議後 5 天內（或無行事曆），該次調整即為上次會議決議
            matched_last_meeting = True
            if last_meeting:
                d_meet = datetime.date.fromisoformat(last_meeting["decision_date"])
                d_eff = datetime.date.fromisoformat(last_rate_change["effective_date"])
                matched_last_meeting = -1 <= (d_eff - d_meet).days <= 5

            if matched_last_meeting:
                bps = int(last_rate_change["delta_bps"])
                last_decision.update(
                    {
                        "delta_bps": bps,
                        "steps": bps / 25.0,
                        "action_label": format_steps_label(bps),
                        "from_range": last_rate_change["prev_range_label"],
                        "to_range": last_rate_change["range_label"],
                        "note": f"上次決議（{last_decision['meeting_date']}）由 {last_rate_change['prev_range_label']} 調整至 {last_rate_change['range_label']}",
                    }
                )
            else:
                last_decision["note"] = (
                    f"上次會議（{last_meeting['decision_date']}）按兵不動；"
                    f"前一次實際調整為 {last_rate_change['effective_date']} {last_rate_change['action_label']}"
                )

        # 推算未來最多 3 場 FOMC 會議的市場預期機率（使用 CME ZQ 期貨報價）
        current_low = nyfed["target_low"]
        current_high = nyfed["target_high"]
        effr = nyfed["effr"]
        # 基準有效利率（若 EFFR 落在現行目標區間內直接採用，否則用中點）
        baseline_effr = (
            effr
            if effr is not None and current_low <= effr <= current_high
            else round((current_low + current_high) / 2.0, 4)
        )

        # 預先抓取接下來 5 個月的 ZQ 合約報價（快取於 dict 避免重複抓）
        zq_cache: Dict[Tuple[int, int], Optional[Dict[str, Any]]] = {}

        def _get_zq(y: int, mo: int) -> Optional[Dict[str, Any]]:
            if (y, mo) not in zq_cache:
                zq_cache[(y, mo)] = self._fetch_zq_price(y, mo)
            return zq_cache[(y, mo)]

        upcoming_forecasts: List[Dict[str, Any]] = []
        running_rate = baseline_effr

        for mtg in upcoming_meetings[:3]:
            dec_d = datetime.date.fromisoformat(mtg["decision_date"])
            days_left = (dec_d - today).days
            y, mo = dec_d.year, dec_d.month
            next_y, next_mo = (y + 1, 1) if mo == 12 else (y, mo + 1)
            next_ym = f"{next_y:04d}-{next_mo:02d}"

            implied_after: Optional[float] = None
            used_contract = ""
            method_note = ""

            # 優先法：若下個月沒有 FOMC 會議，下個月 ZQ 合約整月皆反映本次會後利率（最精準）
            if next_ym not in meeting_ym_set:
                zq_next = _get_zq(next_y, next_mo)
                if zq_next:
                    implied_after = zq_next["implied_rate"]
                    used_contract = f"{zq_next['symbol']} ({zq_next['price']})"
                    method_note = f"依無會議次月合約 {zq_next['symbol']} 隱含利率推算"

            # 備援法：依開會當月 ZQ 合約按天數加權反推會後利率
            if implied_after is None:
                zq_cur = _get_zq(y, mo)
                if zq_cur:
                    days_in_month = calendar.monthrange(y, mo)[1]
                    days_after = days_in_month - dec_d.day
                    if days_after >= 3:
                        r_month = zq_cur["implied_rate"]
                        implied_after = round(
                            (days_in_month * r_month - dec_d.day * running_rate) / days_after, 4
                        )
                        used_contract = f"{zq_cur['symbol']} ({zq_cur['price']})"
                        method_note = f"依當月合約 {zq_cur['symbol']} 會議前後天數加權反推"
                    else:
                        # 會議落在月底最後 1-2 天，改看次月合約估算
                        zq_next = _get_zq(next_y, next_mo)
                        if zq_next:
                            implied_after = zq_next["implied_rate"]
                            used_contract = f"{zq_next['symbol']} ({zq_next['price']})"
                            method_note = f"會議近月底，依 {zq_next['symbol']} 隱含利率推算"

            probabilities: List[Dict[str, Any]] = []
            if implied_after is not None:
                probabilities = compute_rate_probabilities(
                    implied_after_rate=implied_after,
                    baseline_effr=baseline_effr,
                    current_low=current_low,
                    current_high=current_high,
                )
                running_rate = implied_after

            upcoming_forecasts.append(
                {
                    "decision_date": mtg["decision_date"],
                    "days_until": days_left,
                    "has_sep": mtg["has_sep"],
                    "implied_after_rate": round(implied_after, 3) if implied_after is not None else None,
                    "contract_used": used_contract or "N/A",
                    "method_note": method_note or "期貨報價暫缺（N/A）",
                    "probabilities": probabilities,
                }
            )

        payload: Dict[str, Any] = {
            "ok": True,
            "fetched_ts": time.time(),
            "fetched_at": datetime.datetime.now().strftime("%Y-%m-%d %H:%M"),
            "from_cache": False,
            "sources": "NY Fed 官方利率 + Fed FOMC 行事曆 + CME 聯邦基金期貨 (ZQ)",
            "reference_url": INVESTING_REF_URL,
            "current": {
                "effective_date": nyfed["effective_date"],
                "effr": effr,
                "target_low": current_low,
                "target_high": current_high,
                "range_label": nyfed["range_label"],
            },
            "last_decision": last_decision,
            "recent_changes": list(reversed(real_changes[-5:])),
            "upcoming_meetings": upcoming_forecasts,
            "warning": "；".join(errors) if errors else "",
        }
        self._write_cache(payload)
        return payload
