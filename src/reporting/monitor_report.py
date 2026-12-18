"""大盤位階與持股三層出場監控 Markdown 報告產出器（Stage 2 即可獨立使用，Stage 3 複用）。"""

from __future__ import annotations

import datetime
from pathlib import Path
from typing import Any, Dict, List, Optional

from src.strategy.market_regime import MarketRegime
from src.utils.config_loader import resolve_path


def _fmt_num(val: Optional[float], suffix: str = "", signed: bool = False) -> str:
    if val is None:
        return "N/A"
    if signed:
        return f"{val:+.2f}{suffix}"
    return f"{val:,.2f}{suffix}"


def render_market_regime_section(regime: MarketRegime) -> str:
    lines = [
        "## 一、大盤位階燈號（TAIEX）",
        "",
        f"- **資料日期**：`{regime.trade_date}`",
        f"- **位階燈號**：**{regime.light_label}**",
        f"- **操作建議**：{regime.action_advice}",
        "",
        "| 收盤指數 | 日漲跌 | 20MA | 60MA（季線） | 季線乖離 | 120MA（半年線） | 半年線乖離 |",
        "| ---: | ---: | ---: | ---: | ---: | ---: | ---: |",
        (
            f"| {_fmt_num(regime.close)} | {_fmt_num(regime.change, signed=True)} "
            f"({_fmt_num(regime.change_pct, '%', signed=True)}) | {_fmt_num(regime.ma20)} | "
            f"{_fmt_num(regime.ma60)} | {_fmt_num(regime.bias_ma60_pct, '%', signed=True)} | "
            f"{_fmt_num(regime.ma120)} | {_fmt_num(regime.bias_ma120_pct, '%', signed=True)} |"
        ),
        "",
    ]
    return "\n".join(lines)


def render_portfolio_monitor_section(results: List[Dict[str, Any]]) -> str:
    lines = ["## 二、現有持股三層出場監控", ""]
    if not results:
        lines.append("> 目前 `portfolio.json` 無追蹤中持股。可使用 `python main.py --mode log --action add` 新增買進紀錄。")
        lines.append("")
        return "\n".join(lines)

    lines.extend(
        [
            "| 代號 | 名稱 | 軌道 | 階段 | 成本 | 現價 | 未實現(%) | 最高浮盈(%) | 硬停損 / 保命單 | 移動停利參考 | 紅燈 | 狀態摘要 |",
            "| :---: | :--- | :---: | :---: | ---: | ---: | ---: | ---: | :--- | :--- | :---: | :--- |",
        ]
    )

    for r in results:
        lvl = r.get("exit_levels") or {}
        hard_txt = f"{_fmt_num(lvl.get('hard_stop_price'))} / {_fmt_num(lvl.get('cloud_emergency_price'))}"
        trail_parts = []
        if lvl.get("ma10") is not None:
            trail_parts.append(f"10MA:{lvl['ma10']:.2f}")
        if lvl.get("ma20") is not None:
            trail_parts.append(f"20MA:{lvl['ma20']:.2f}")
        if lvl.get("trailing_pullback_price") is not None:
            trail_parts.append(f"-7%:{lvl['trailing_pullback_price']:.2f}")
        trail_txt = " / ".join(trail_parts) if trail_parts else "N/A"

        red_cnt = r.get("red_light_count", 0)
        red_txt = f"🔴 {red_cnt}/5" if red_cnt >= 2 else f"{red_cnt}/5"
        summary = "；".join(r.get("alerts") or []) or r.get("stage_signal", "")

        lines.append(
            f"| `{r['ticker']}` | {r.get('name') or '-'} | {r['track']} | S{r['stage']} | "
            f"{_fmt_num(r.get('avg_cost'))} | {_fmt_num(r.get('current_price'))} | "
            f"{_fmt_num(r.get('unrealized_pct'), '%', signed=True)} | "
            f"{_fmt_num(r.get('max_favorable_pct'), '%', signed=True)} | "
            f"{hard_txt} | {trail_txt} | {red_txt} | {summary} |"
        )

    lines.append("")
    lines.append("### 逐檔細項檢核與防呆提醒")
    lines.append("")

    for r in results:
        lines.append(f"#### `{r['ticker']}` {r.get('name') or ''}（{r['track']} 軌｜{r.get('sector') or '未分類'}｜Stage {r['stage']}）")
        lines.append(f"- **目前層級**：{r.get('active_layer')}")
        lines.append(f"- **加碼檢核**：{r.get('stage_signal')}")
        lines.append(f"- **處置狀態**：{r.get('disposal_status')}")

        lvl = r.get("exit_levels") or {}
        if lvl:
            lines.append(
                f"- **關鍵價位**：收盤硬停損 `{_fmt_num(lvl.get('hard_stop_price'))}`｜"
                f"雲端保命單(-10%) `{_fmt_num(lvl.get('cloud_emergency_price'))}`｜"
                f"保本防守(+3%) `{_fmt_num(lvl.get('breakeven_guard_price'))}`｜"
                f"10MA `{_fmt_num(lvl.get('ma10'))}`｜20MA `{_fmt_num(lvl.get('ma20'))}`｜"
                f"高點回檔7% `{_fmt_num(lvl.get('trailing_pullback_price'))}`"
            )

        if r.get("alerts"):
            lines.append("- **⚡ 觸發警示**：")
            for a in r["alerts"]:
                lines.append(f"  - {a}")

        if r.get("reminders"):
            lines.append("- **🔔 運維與防呆提醒**：")
            for rem in r["reminders"]:
                lines.append(f"  - {rem}")

        if r.get("red_lights"):
            lines.append(f"- **第三層高檔派發五大紅燈（命中 {r.get('red_light_count', 0)}/5 項）**：")
            for rl in r["red_lights"]:
                icon = "🔴" if rl["status"] is True else ("⚪" if rl["status"] is None else "🟢")
                lines.append(f"  - {icon} **{rl['id']}. {rl['name']}**：{rl['detail']}")
        lines.append("")

    return "\n".join(lines)


def write_monitor_report(
    regime: MarketRegime,
    results: List[Dict[str, Any]],
    reports_dir: str | Path = "reports",
    report_date: Optional[str] = None,
) -> Path:
    date_str = report_date or (
        regime.trade_date if regime.trade_date and regime.trade_date != "N/A" else datetime.date.today().isoformat()
    )
    out_dir = resolve_path(str(reports_dir))
    out_dir.mkdir(parents=True, exist_ok=True)
    out_path = out_dir / f"{date_str}_monitor.md"

    header = [
        f"# 台股四維持股監控報告（{date_str}）",
        "",
        f"> 產出時間：{datetime.datetime.now().strftime('%Y-%m-%d %H:%M:%S')}｜純分析與防呆監控（無下單、無資金計算）",
        "",
    ]
    content = "\n".join(header) + render_market_regime_section(regime) + render_portfolio_monitor_section(results)
    out_path.write_text(content, encoding="utf-8")
    return out_path
