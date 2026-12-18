"""LINE Messaging API 推播模組（官方 Push API + 手機版戰情摘要 + 防重複推播）。

官方端點：POST https://api.line.me/v2/bot/message/push
免費方案每月提供 200 則免費推播訊息，搭配每日／每週／每月排程綽綽有餘。
"""

from __future__ import annotations

import datetime
import json
import logging
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import requests

from src.strategy.market_regime import MarketRegime
from src.utils.config_loader import resolve_path

LINE_PUSH_URL = "https://api.line.me/v2/bot/message/push"
LINE_MAX_TEXT_LEN = 4500  # LINE 單則上限 5000 字，留安全緩衝


def _split_line_messages(text: str, max_len: int = LINE_MAX_TEXT_LEN) -> List[str]:
    """依換行優先將長訊息安全切分為最多 5 則 LINE 文字訊息。"""
    clean = (text or "").strip()
    if not clean:
        return []
    if len(clean) <= max_len:
        return [clean]

    chunks: List[str] = []
    buf: List[str] = []
    buf_len = 0
    for line in clean.splitlines():
        add_len = len(line) + (1 if buf else 0)
        if buf and buf_len + add_len > max_len:
            chunks.append("\n".join(buf))
            buf = [line[:max_len]]
            buf_len = len(buf[0])
        else:
            buf.append(line[:max_len])
            buf_len += add_len
    if buf:
        chunks.append("\n".join(buf))
    return chunks[:5]


def _extract_ai_snippet(report_path: Optional[Path], max_chars: int = 480) -> str:
    """從剛產出的 Markdown 報告擷取 AI 解讀精華前段（若無或已略過則回傳空字串）。"""
    if not report_path or not report_path.exists():
        return ""
    try:
        content = report_path.read_text(encoding="utf-8")
    except Exception:
        return ""
    marker = "## AI 輿情與題材輔助解讀"
    idx = content.find(marker)
    if idx < 0:
        return ""
    tail = content[idx:].splitlines()[1:]
    body_lines = [ln.strip() for ln in tail if ln.strip() and not ln.strip().startswith("---")]
    body = "\n".join(body_lines).strip()
    if not body or body.startswith("> AI 模式未啟用") or body.startswith("> 今日無甲／乙軌新進候選股"):
        return ""
    if len(body) > max_chars:
        return body[:max_chars].rstrip() + "…"
    return body


class LineNotifier:
    """LINE Messaging API 推播客戶端與防重複狀態管理。"""

    def __init__(
        self,
        cfg: Dict[str, Any],
        state_path: str | Path = "data/line_notify_state.json",
        logger: Optional[logging.Logger] = None,
    ) -> None:
        self.cfg = cfg
        self.logger = logger or logging.getLogger("tw4d.line")
        self.state_path = resolve_path(str(state_path))

        line_cfg = (cfg.get("notifications") or {}).get("line") or {}
        self.enabled: bool = bool(line_cfg.get("enabled", False))
        self.channel_access_token: str = str(line_cfg.get("channel_access_token") or "").strip()
        self.user_id: str = str(line_cfg.get("user_id") or "").strip()
        self.notify_on_modes: List[str] = [
            str(m).strip().lower() for m in (line_cfg.get("notify_on_modes") or ["daily", "weekly", "monthly"])
        ]
        self.include_ai_summary: bool = bool(line_cfg.get("include_ai_summary", True))
        self.only_when_actionable: bool = bool(line_cfg.get("only_when_actionable", False))
        self.timeout_sec: int = int((cfg.get("api") or {}).get("request_timeout", 15))

    @property
    def is_configured(self) -> bool:
        return bool(self.channel_access_token and self.user_id)

    def _load_state(self) -> Dict[str, str]:
        if not self.state_path.exists():
            return {}
        try:
            data = json.loads(self.state_path.read_text(encoding="utf-8"))
            return data if isinstance(data, dict) else {}
        except Exception:
            return {}

    def _save_state(self, state: Dict[str, str]) -> None:
        self.state_path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.state_path.with_suffix(".json.tmp")
        tmp.write_text(json.dumps(state, ensure_ascii=False, indent=2), encoding="utf-8")
        tmp.replace(self.state_path)

    def already_notified(self, mode: str, period_key: str) -> bool:
        """檢查指定模式與資料日期／週次是否已推播過，避免開機補跑重複洗版。"""
        state = self._load_state()
        return state.get(mode) == period_key

    def mark_notified(self, mode: str, period_key: str) -> None:
        state = self._load_state()
        state[mode] = period_key
        state[f"{mode}_at"] = datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        self._save_state(state)

    def should_notify(self, mode: str, has_actionable: bool = True, force: bool = False) -> Tuple[bool, str]:
        if not self.is_configured:
            return False, "尚未設定 LINE Channel Access Token 或 User ID"
        if not force:
            if not self.enabled:
                return False, "LINE 推播未啟用"
            if mode.lower() not in self.notify_on_modes:
                return False, f"模式 {mode} 未勾選推播"
            if self.only_when_actionable and not has_actionable:
                return False, "本次無持股警示或新進候選股（依省則數設定略過推播）"
        return True, "OK"

    def push_text(self, text: str) -> Tuple[bool, str]:
        """發送文字推播至指定 LINE User ID（絕不印出 Token，失敗優雅回傳不崩潰）。"""
        if not self.is_configured:
            return False, "尚未填寫 LINE Channel Access Token 或 User ID"

        chunks = _split_line_messages(text)
        if not chunks:
            return False, "推播內容為空"

        headers = {
            "Authorization": f"Bearer {self.channel_access_token}",
            "Content-Type": "application/json",
        }
        payload = {
            "to": self.user_id,
            "messages": [{"type": "text", "text": c} for c in chunks],
        }
        try:
            resp = requests.post(LINE_PUSH_URL, headers=headers, json=payload, timeout=self.timeout_sec)
            if resp.status_code == 200:
                self.logger.info("[OK] LINE 推播成功（%d 則訊息）", len(chunks))
                return True, f"LINE 推播成功（{len(chunks)} 則訊息）"
            if resp.status_code == 401:
                return False, "LINE Token 無效或已過期（HTTP 401）"
            if resp.status_code == 429:
                return False, "LINE 本月免費推播額度已達上限或請求過快（HTTP 429）"
            return False, f"LINE 推播失敗（HTTP {resp.status_code}）：{resp.text[:180]}"
        except Exception as exc:
            self.logger.warning("LINE 推播連線失敗：%s", exc)
            return False, f"LINE 推播連線異常：{exc}"

    def send_test_message(self) -> Tuple[bool, str]:
        now_str = datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        msg = (
            "📊【趨勢股挑選工具｜LINE 推播測試】\n"
            f"測試時間：{now_str}\n"
            "✅ 連線設定正常！後續排程跑完每日盤後／每週體檢／每月換股時，將自動把重點戰情推送至此。"
        )
        return self.push_text(msg)

    # ==================== 三模式手機重點摘要格式化 ====================

    def build_daily_message(
        self,
        regime: MarketRegime,
        monitor_results: List[Dict[str, Any]],
        screener_result: Dict[str, Any],
        report_path: Optional[Path] = None,
    ) -> Tuple[str, bool]:
        date_str = screener_result.get("trade_date") or regime.trade_date
        track_a = screener_result.get("track_a") or []
        track_b = screener_result.get("track_b") or []
        early = screener_result.get("early_radar") or []
        resonant = screener_result.get("resonant_themes") or []

        alert_lines: List[str] = []
        for r in monitor_results:
            for a in r.get("alerts") or []:
                alert_lines.append(f"• {r['ticker']} {r.get('name') or ''}: {a}")
            for rem in r.get("reminders") or []:
                if "到期" in rem or "除權息" in rem or "過期" in rem:
                    alert_lines.append(f"• {r['ticker']} {r.get('name') or ''}: {rem}")

        has_actionable = bool(alert_lines or track_a or track_b)
        chg_txt = f"{regime.change:+.1f} ({regime.change_pct:+.2f}%)" if regime.change is not None and regime.change_pct is not None else ""
        lines = [
            f"📊【台股四維每日盤後｜{date_str}】",
            f"大盤：{regime.light_label}",
            f"TAIEX：{regime.close:,.2f} {chg_txt}" if regime.close else "TAIEX：N/A",
        ]

        if alert_lines:
            lines.append("\n🚨 持股警示與提醒")
            lines.extend(alert_lines[:8])
        elif monitor_results:
            lines.append(f"\n🛡️ 現有持股 {len(monitor_results)} 檔：今日無觸發出場警示")

        if track_a:
            lines.append(f"\n🎯 甲軌主流候選（{len(track_a)} 檔）")
            for c in track_a[:6]:
                pf = c.get("preflight") or {}
                lines.append(
                    f"• {c['ticker']} {c['name']} 收{c['close']:.2f}({c['change_pct']:+.1f}%) "
                    f"| 不追高≤{pf.get('max_open_price', 'N/A')} | 停損{pf.get('initial_stop_price', 'N/A')}"
                )
        if track_b:
            lines.append(f"\n⚡ 乙軌強勢短波（{len(track_b)} 檔）")
            for c in track_b[:6]:
                pf = c.get("preflight") or {}
                lines.append(
                    f"• {c['ticker']} {c['name']} 收{c['close']:.2f}({c['change_pct']:+.1f}%) "
                    f"| 不追高≤{pf.get('max_open_price', 'N/A')} | 停損{pf.get('initial_stop_price', 'N/A')}"
                )
        if not track_a and not track_b:
            lines.append("\n🎯 新進候選：今日 0 檔（嚴守紀律觀望）")

        if early:
            e_str = "、".join(f"{e['ticker']}{e['name']}" for e in early[:6])
            lines.append(f"\n👀 早鳥潛伏觀察（{len(early)} 檔）：{e_str}")

        if resonant:
            r_str = "、".join(f"{rt['theme_name']}({rt['surged_count']}/{rt['total_members']})" for rt in resonant[:4])
            lines.append(f"🔥 共振題材：{r_str}")

        if self.include_ai_summary:
            ai_snip = _extract_ai_snippet(report_path, max_chars=420)
            if ai_snip:
                lines.append(f"\n🤖 AI 摘要\n{ai_snip}")

        return "\n".join(lines), has_actionable

    def build_weekly_message(
        self,
        regime: MarketRegime,
        monitor_results: List[Dict[str, Any]],
        buzz_summary: Dict[str, Any],
        report_path: Optional[Path] = None,
    ) -> Tuple[str, bool]:
        date_str = regime.trade_date if regime.trade_date != "N/A" else datetime.date.today().isoformat()
        lines = [
            f"📅【台股四維每週體檢｜{date_str}】",
            f"大盤週位階：{regime.light_label}",
            f"TAIEX：{regime.close:,.2f}（季線乖離 {regime.bias_ma60_pct:+.2f}%）" if regime.close and regime.bias_ma60_pct is not None else "",
        ]
        lines = [ln for ln in lines if ln]

        red_pos = [r for r in monitor_results if (r.get("red_light_count") or 0) >= 2]
        if red_pos:
            lines.append(f"\n🚨 高檔派發紅燈持股（{len(red_pos)} 檔）")
            for r in red_pos[:6]:
                lines.append(f"• {r['ticker']} {r.get('name') or ''}（紅燈 {r['red_light_count']}/5｜{r['unrealized_pct']:+.1f}%）")
        elif monitor_results:
            lines.append(f"\n🛡️ 追蹤持股 {len(monitor_results)} 檔：本週無 2 項以上派發紅燈")

        top_ptt = (buzz_summary.get("top_ptt_tickers") or [])[:5]
        if top_ptt:
            lines.append("\n💬 PTT 本週熱議：" + "、".join(f"{x['ticker']}{x['name']}({x['count']})" for x in top_ptt))

        if self.include_ai_summary:
            ai_snip = _extract_ai_snippet(report_path, max_chars=520)
            if ai_snip:
                lines.append(f"\n🤖 AI 本週題材重點\n{ai_snip}")

        return "\n".join(lines), True

    def build_monthly_message(
        self,
        regime: MarketRegime,
        monthly_pool: Dict[str, Any],
        portfolio_rev_check: List[Dict[str, Any]],
        report_path: Optional[Path] = None,
    ) -> Tuple[str, bool]:
        ym = monthly_pool.get("latest_year_month") or "最新"
        bull = monthly_pool.get("strong_bull") or []
        lurk = monthly_pool.get("lurking_watch") or []

        lines = [
            f"🗓️【台股每月營收換股｜{ym}】",
            f"大盤：{regime.light_label}",
        ]

        bad_revs = [p for p in portfolio_rev_check if "🔴" in str(p.get("rev_red_light") or "")]
        if bad_revs:
            lines.append("\n🚨 持股營收失速警示")
            for p in bad_revs[:6]:
                lines.append(f"• {p['ticker']} {p['name']}：{p['rev_red_light']}")

        if bull:
            lines.append(f"\n⭐ 甲軌營收強勢多頭池（前 {min(8, len(bull))}/{len(bull)} 檔）")
            for x in bull[:8]:
                hi = "★創高" if x.get("is_12m_high") else ""
                lines.append(f"• {x['ticker']} {x['name']} YoY {x['yoy_pct']:+.1f}% {hi}")
        else:
            lines.append("\n⭐ 甲軌營收強勢多頭池：0 檔")

        if lurk:
            l_str = "、".join(f"{x['ticker']}{x['name']}({x['yoy_pct']:+.0f}%)" for x in lurk[:6])
            lines.append(f"\n👀 高成長潛伏觀察（{len(lurk)} 檔）：{l_str}")

        if self.include_ai_summary:
            ai_snip = _extract_ai_snippet(report_path, max_chars=450)
            if ai_snip:
                lines.append(f"\n🤖 AI 營收品質摘要\n{ai_snip}")

        return "\n".join(lines), True
