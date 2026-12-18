"""daily / weekly / monthly 三模式完整 Markdown 報告建置器（整合多後端 AI）。"""

from __future__ import annotations

import datetime
import statistics
from pathlib import Path
from typing import Any, Dict, List, Optional

from src.ai.ai_client import AIClient
from src.reporting.monitor_report import (
    _fmt_num,
    render_market_regime_section,
    render_portfolio_monitor_section,
)
from src.sentiment.news_analyzer import format_ptt_push
from src.strategy.market_regime import MarketRegime
from src.utils.cleaner import parse_float
from src.utils.config_loader import resolve_path


def _render_sector_heat_section(
    top_sectors: Dict[str, List[Dict[str, Any]]],
    resonant_themes: List[Dict[str, Any]],
) -> str:
    lines = ["### 類股成交比重前 5 名與過熱警戒", ""]
    for market, label in (("TWSE", "上市（TWSE）"), ("TPEX", "上櫃（TPEX）")):
        rows = top_sectors.get(market) or []
        lines.append(f"#### {label}")
        if not rows:
            lines.append("> 尚無類股成交比重資料（N/A，請先執行同步）。\n")
            continue
        lines.extend(
            [
                "| 排名 | 類股名稱 | 成交比重(%) | 近5日變化 | 狀態／過熱警戒 |",
                "| :---: | :--- | ---: | :---: | :--- |",
            ]
        )
        for r in rows:
            delta = r.get("trend_delta_pct")
            trend_txt = (
                f"{delta:+.2f}%（{'攀升' if delta > 0 else '回落'}）"
                if delta is not None
                else "累積中（N/A）"
            )
            status = f"🔥 過熱警戒（{r['overheat_reason']}）" if r.get("overheat") else "正常"
            lines.append(
                f"| {r['rank']} | {r['sector_name']} | {r['turnover_ratio_pct']:.2f}% | {trend_txt} | {status} |"
            )
        lines.append("")

    lines.append("### 乙軌強勢題材族群共振（同族群 >= 3 檔漲幅 >= 5% 且佔比 >= 15%）")
    lines.append("")
    if not resonant_themes:
        lines.append("> 今日無題材族群觸發乙軌共振門檻。\n")
    else:
        lines.extend(
            [
                "| 題材族群 | 強漲家數／總數 | 共振比例 | 領漲代表股 |",
                "| :--- | :---: | ---: | :--- |",
            ]
        )
        for rt in resonant_themes:
            lines.append(
                f"| **{rt['theme_name']}** | {rt['surged_count']} / {rt['total_members']} | "
                f"{rt['surged_ratio_pct']:.1f}% | {', '.join(rt['leaders'])} |"
            )
        lines.append("")

    return "\n".join(lines)


def _render_candidates_section(
    track_a: List[Dict[str, Any]],
    track_b: List[Dict[str, Any]],
) -> str:
    lines = ["## 三、新進候選股清單（甲軌／乙軌分列）", ""]

    # 甲軌
    lines.append("### 甲軌：主流趨勢波段候選股（目標週期 1–3 個月）")
    lines.append("")
    if not track_a:
        lines.append("> 今日無標的同時通過甲軌四維嚴格篩選（屬正常現象，嚴守紀律不硬買）。\n")
    else:
        lines.extend(
            [
                "| 代號 | 名稱 | 類股與領頭羊 | 收盤(日漲跌) | 月營收 YoY | 籌碼動向 | 集保狀態 | 技術型態 | 新聞／輿情 | 不追高上限(+4%) | 初始停損參考 |",
                "| :---: | :--- | :--- | ---: | ---: | :--- | :--- | :--- | :--- | ---: | ---: |",
            ]
        )
        for c in track_a:
            pf = c["preflight"]
            leader_badge = " 🏆領頭羊" if c.get("is_sector_leader") else ""
            rev_badge = " ⭐創12月高" if c.get("rev_12m_high") else ""
            sent_tag = (c.get("sentiment") or {}).get("summary_tag", "無")
            margin_txt = (
                f"融資{c['margin_usage_pct']:.1f}%"
                if c.get("margin_usage_pct") is not None
                else "無融資"
            )
            warn_txt = (" " + " ".join(c.get("risk_warnings") or [])) if c.get("risk_warnings") else ""
            lines.append(
                f"| `{c['ticker']}` | {c['name']} | {c['sector']}（{c['sector_tag']}）{leader_badge} | "
                f"{c['close']:.2f} ({c['change_pct']:+.1f}%) | {c['rev_yoy']:+.1f}%{rev_badge} | "
                f"{c['inst_summary']}｜{margin_txt} | {c['tdcc_note']} | {c['pattern']}{warn_txt} | "
                f"{sent_tag} | `{pf['max_open_price']:.2f}` | `{pf['initial_stop_price']:.2f}` |"
            )
        lines.append("")
        # 展開各候選股命中的實際新聞／重訊／PTT 標題（若有）
        detail_lines: List[str] = []
        for c in track_a:
            sent = c.get("sentiment") or {}
            heads = sent.get("headlines") or []
            ptts = sent.get("ptt_titles") or []
            detail_lines.append(
                f"- **`{c['ticker']}` {c['name']}**（近7日鉅亨 {sent.get('cnyes_count_7d', 0)} 篇｜"
                f"重訊 {sent.get('mops_count_7d', 0)} 筆｜PTT 3日 {sent.get('ptt_count_3d', 0)} 篇）"
            )
            for h in heads[:3]:
                detail_lines.append(f"  - {h}")
            for pt in ptts[:2]:
                detail_lines.append(f"  - {pt}")
        if detail_lines:
            lines.append("#### 甲軌候選股近期新聞與論壇依據")
            lines.extend(detail_lines)
            lines.append("")

    # 乙軌
    lines.append("### 乙軌：強勢題材短波候選股（目標週期 5–20 交易日｜含族群共振與單兵領頭羊）")
    lines.append("")
    if not track_b:
        lines.append("> 今日無標的通過乙軌族群共振／單兵領頭羊＋基本面底線＋技術籌碼篩選。\n")
    else:
        lines.extend(
            [
                "| 代號 | 名稱 | 來源模式／題材 | 收盤(日漲跌) | 月營收 YoY | 法人近5日 | 技術型態 | 新聞／輿情 | 不追高上限(+4%) | 初始停損參考 |",
                "| :---: | :--- | :--- | ---: | ---: | :--- | :--- | :--- | ---: | ---: |",
            ]
        )
        for c in track_b:
            pf = c["preflight"]
            sent_tag = (c.get("sentiment") or {}).get("summary_tag", "無")
            yoy_txt = f"{c['rev_yoy']:+.1f}%" if c.get("rev_yoy") is not None else "N/A"
            mode_icon = "🔥共振" if c.get("b_mode", "族群共振") == "族群共振" else "⚡單兵"
            theme_txt = f"{mode_icon}｜{', '.join(c.get('themes') or [])}"
            warn_txt = (" " + " ".join(c.get("risk_warnings") or [])) if c.get("risk_warnings") else ""
            lines.append(
                f"| `{c['ticker']}` | {c['name']} | {theme_txt} | "
                f"{c['close']:.2f} ({c['change_pct']:+.1f}%) | {yoy_txt} | {c['inst_summary']} | "
                f"{c['pattern']}{warn_txt} | {sent_tag} | `{pf['max_open_price']:.2f}` | `{pf['initial_stop_price']:.2f}` |"
            )
        lines.append("")
        detail_b: List[str] = []
        for c in track_b:
            sent = c.get("sentiment") or {}
            heads = sent.get("headlines") or []
            ptts = sent.get("ptt_titles") or []
            detail_b.append(
                f"- **`{c['ticker']}` {c['name']}**（近7日鉅亨 {sent.get('cnyes_count_7d', 0)} 篇｜"
                f"重訊 {sent.get('mops_count_7d', 0)} 筆｜PTT 3日 {sent.get('ptt_count_3d', 0)} 篇）"
            )
            for h in heads[:3]:
                detail_b.append(f"  - {h}")
            for pt in ptts[:2]:
                detail_b.append(f"  - {pt}")
        if detail_b:
            lines.append("#### 乙軌候選股近期新聞與論壇依據")
            lines.extend(detail_b)
            lines.append("")

    return "\n".join(lines)


def _render_forbidden_section(forbidden: List[Dict[str, Any]]) -> str:
    lines = ["## 四、今日排除之熱門禁區股", ""]
    if not forbidden:
        lines.append("> 精選高熱度池中今日無觸犯絕對禁區之標的。\n")
        return "\n".join(lines)

    lines.extend(
        [
            "| 代號 | 名稱 | 類股 | 收盤(日漲跌) | 20日均成交值(億) | 排除原因 |",
            "| :---: | :--- | :--- | ---: | ---: | :--- |",
        ]
    )
    for f in forbidden:
        lines.append(
            f"| `{f['ticker']}` | {f['name']} | {f['sector'] or '-'} | "
            f"{f['close']:.2f} ({f['change_pct']:+.1f}%) | {f['avg_val_yi']:.2f} | "
            f"{'；'.join(f.get('forbidden_reasons') or [])} |"
        )
    lines.append("")
    return "\n".join(lines)


def _render_preflight_section(
    track_a: List[Dict[str, Any]],
    track_b: List[Dict[str, Any]],
) -> str:
    all_cands = track_a + track_b
    lines = ["## 五、下單前快速防呆檢核", ""]
    if not all_cands:
        lines.append("> 今日無新進候選股，免填防呆檢核表。\n")
        return "\n".join(lines)

    lines.extend(
        [
            "| 代號 | 名稱 | 軌道 | 非禁區股 | 處置／注意提醒 | 次日開盤不追高上限(+4%) | 初始收盤停損價 | 雲端保命單(-10%) | 備齊狀態 |",
            "| :---: | :--- | :---: | :---: | :--- | ---: | ---: | ---: | :---: |",
        ]
    )
    for c in all_cands:
        pf = c["preflight"]
        ready = "✅ 齊備" if all(pf.get(k) for k in ("max_open_price", "initial_stop_price", "cloud_stop_price")) else "⚠️ 缺項"
        lines.append(
            f"| `{c['ticker']}` | {c['name']} | {c['track']} | ✅ 通過 | {pf['disposal_alert']} | "
            f"`{pf['max_open_price']:.2f}` | `{pf['initial_stop_price']:.2f}` | `{pf['cloud_stop_price']:.2f}` | {ready} |"
        )
    lines.append("")
    return "\n".join(lines)


def _build_ai_section(
    ai_client: AIClient,
    mode: str,
    system_prompt: str,
    user_prompt: str,
    export_path: Path,
) -> str:
    lines = [f"## AI 輿情與題材輔助解讀（後端：{ai_client.describe()}）", ""]
    text, status = ai_client.generate(system_prompt, user_prompt, export_path=export_path)
    if text:
        lines.append(text)
        lines.append("")
    else:
        lines.append(f"> {status}")
        lines.append("")
    return "\n".join(lines)


def _render_early_radar_section(
    early_radar: List[Dict[str, Any]], regime: MarketRegime
) -> str:
    lines = ["## 六、早鳥起漲觀察雷達（Stage 0 預備觀察名單，與甲／乙軌嚴格區隔）", ""]
    lines.append(
        "> ⚠️ **使用原則**：本清單為尚未達正式突破買點的「預備觀察池」，適合提前放進看盤自選並設定突破價提醒，**請勿直接當成甲／乙軌買進訊號提前搶買**。"
    )
    if regime.light_code == "RED":
        lines.append("> 🔴 **大盤目前處於紅燈防禦期**：本清單僅供累積追蹤，等待大盤轉強或明確突破再行動。")
    lines.append("")

    if not early_radar:
        lines.append("> 今日無標的符合早鳥起漲觀察條件（營收 YoY >= 15% 且 MoM > 0%、站上 20/60MA、量縮逼近突破或初站季線）。\n")
        return "\n".join(lines)

    lines.extend(
        [
            "| 代號 | 名稱 | 類股 | 收盤(日漲跌) | 月營收 YoY / MoM | 法人近5日 | 早鳥型態 | 明日突破觀察價 | 新聞／輿情 |",
            "| :---: | :--- | :--- | ---: | ---: | :--- | :--- | ---: | :--- |",
        ]
    )
    for e in early_radar:
        yoy_txt = f"{e['rev_yoy']:+.1f}%" if e.get("rev_yoy") is not None else "N/A"
        mom_txt = f"{e['rev_mom']:+.1f}%" if e.get("rev_mom") is not None else "N/A"
        sent_tag = (e.get("sentiment") or {}).get("summary_tag", "無")
        warn_txt = (" " + " ".join(e.get("risk_warnings") or [])) if e.get("risk_warnings") else ""
        lines.append(
            f"| `{e['ticker']}` | {e['name']} | {e.get('sector') or '-'} | "
            f"{e['close']:.2f} ({e['change_pct']:+.1f}%) | {yoy_txt} / {mom_txt} | "
            f"{e['inst_summary']} | {e['pattern']}{warn_txt} | `{e['watch_breakout_price']:.2f}` | {sent_tag} |"
        )
    lines.append("")
    return "\n".join(lines)


def _render_daily_buzz_section(buzz_summary: Optional[Dict[str, Any]]) -> str:
    lines = ["## 七、當日盤面焦點新聞與 PTT 股板熱議", ""]
    if not buzz_summary:
        lines.append("> 尚無新聞與論壇快取資料。\n")
        return "\n".join(lines)

    top_cnyes = buzz_summary.get("top_cnyes_tickers") or []
    top_ptt = buzz_summary.get("top_ptt_tickers") or []
    if top_cnyes:
        lines.append(
            "- **近期鉅亨網個股曝光前 8**："
            + "、".join(f"`{x['ticker']}` {x['name']}({x['count']}篇)" for x in top_cnyes[:8])
        )
    if top_ptt:
        lines.append(
            "- **近期 PTT 股板熱議前 8**："
            + "、".join(f"`{x['ticker']}` {x['name']}({x['count']}篇)" for x in top_ptt[:8])
        )
    lines.append("")

    recent_items = buzz_summary.get("recent_cnyes_items") or []
    recent_news = buzz_summary.get("recent_cnyes_titles") or []
    if recent_items:
        lines.append("### 鉅亨網近期重要新聞")
        for it in recent_items[:10]:
            title_txt = f"[{it['date']}] {it['title']}"
            lines.append(f"- [{title_txt}]({it['url']})" if it.get("url") else f"- {title_txt}")
        lines.append("")
    elif recent_news:
        lines.append("### 鉅亨網近期重要新聞")
        for t in recent_news[:10]:
            lines.append(f"- {t}")
        lines.append("")

    top_posts = buzz_summary.get("top_ptt_posts") or []
    if top_posts:
        lines.append("### PTT 股板高關注討論（標的／情報／高推文）")
        for p in top_posts[:10]:
            t_link = f"[{p['title']}]({p['url']})" if p.get("url") else p["title"]
            lines.append(f"- `[{p['date']}]`（{format_ptt_push(p['push'], prefix='推 ')}）{t_link}")
        lines.append("")

    return "\n".join(lines)


def generate_daily_report(
    regime: MarketRegime,
    monitor_results: List[Dict[str, Any]],
    screener_result: Dict[str, Any],
    ai_client: AIClient,
    reports_dir: str | Path = "reports",
    buzz_summary: Optional[Dict[str, Any]] = None,
) -> Path:
    date_str = screener_result.get("trade_date") or regime.trade_date or datetime.date.today().isoformat()
    out_dir = resolve_path(str(reports_dir))
    out_dir.mkdir(parents=True, exist_ok=True)
    out_path = out_dir / f"{date_str}_daily.md"

    track_a = screener_result.get("track_a") or []
    track_b = screener_result.get("track_b") or []
    has_candidates = bool(track_a or track_b)

    # 僅送公開候選股新聞／重訊／PTT 給 AI，絕不送個人持股成本
    ai_lines = [f"交易日期：{date_str}｜大盤燈號：{regime.light_label}"]
    for c in (track_a + track_b)[:10]:
        sent = c.get("sentiment") or {}
        ai_lines.append(
            f"\n【{c['ticker']} {c['name']}（{c['track']}軌｜{c['sector']}）】"
            f" 規則標籤：{sent.get('summary_tag')}"
        )
        for h in (sent.get("headlines") or [])[:4]:
            ai_lines.append(f"  - {h}")
        for pt in (sent.get("ptt_titles") or [])[:3]:
            ai_lines.append(f"  - {pt}")

    if not has_candidates:
        ai_lines.append("\n今日無新進候選股，請依以下實際盤面類股比重、題材共振與焦點新聞／PTT 簡評盤面資金風向：")
        top_sec = screener_result.get("top_sectors") or {}
        for mkt, label in (("TWSE", "上市"), ("TPEX", "上櫃")):
            sec_rows = top_sec.get(mkt) or []
            if sec_rows:
                sec_txt = "、".join(
                    f"{r['sector_name']}({r['turnover_ratio_pct']:.1f}%)" for r in sec_rows[:5]
                )
                ai_lines.append(f"  - {label}前5類股比重：{sec_txt}")
        for rt in (screener_result.get("resonant_themes") or [])[:5]:
            ai_lines.append(f"  - 共振題材：{rt['theme_name']}（{', '.join(rt['leaders'])}）")
        if buzz_summary:
            recent_news = buzz_summary.get("recent_cnyes_titles") or []
            if recent_news:
                ai_lines.append("\n【近期鉅亨網重要新聞】")
                ai_lines.extend(f"  - {t}" for t in recent_news[:10])
            top_posts = buzz_summary.get("top_ptt_posts") or []
            if top_posts:
                ai_lines.append("\n【PTT 股板高關注討論】")
                ai_lines.extend(
                    f"  - ({format_ptt_push(p['push'], prefix='推')}) {p['title']}" for p in top_posts[:8]
                )

    sys_prompt = (
        "你是嚴謹的台股研究分析師。請使用繁體中文（台灣股市用語），"
        "僅依據提供的公開新聞、重訊與論壇標題做文字判讀，嚴禁捏造任何未提供的財報或股價數字。"
        + (
            "請針對每檔候選股精簡輸出：(1) 是否為真實一階催化（排除否定句與雜訊）(2) 輿情是否過熱 (3) 2句白話題材重點。"
            if has_candidates
            else "今日無候選股，請根據提供的類股比重、新聞與 PTT 討論精簡總結：(1) 今日盤面主導資金與焦點事件 (2) 市場情緒與風險提醒。"
        )
    )

    if not has_candidates and ai_client.skip_ai_when_no_candidates:
        ai_section = (
            f"## AI 輿情與題材輔助解讀（後端：{ai_client.describe()}）\n\n"
            "> 今日無甲／乙軌新進候選股，依省額度設定（`skip_ai_when_no_candidates`）自動略過 AI 分析（0 費用）。\n"
        )
    else:
        ai_section = _build_ai_section(
            ai_client,
            mode="daily",
            system_prompt=sys_prompt,
            user_prompt="\n".join(ai_lines),
            export_path=out_dir / f"{date_str}_daily_ai_prompt.txt",
        )

    sections = [
        f"# 台股四維共振每日盤後報告（{date_str}）\n",
        f"> 產出時間：{datetime.datetime.now().strftime('%Y-%m-%d %H:%M:%S')}｜"
        f"掃描總數：{screener_result.get('pool_size', 0)} 檔（本地快取免費掃 {screener_result.get('cached_scanned', 0)} ＋ 新補 {screener_result.get('newly_fetched', 0)}）｜"
        f"AI 後端：`{ai_client.describe()}`\n",
        render_market_regime_section(regime),
        _render_sector_heat_section(
            screener_result.get("top_sectors") or {},
            screener_result.get("resonant_themes") or [],
        ),
        render_portfolio_monitor_section(monitor_results),
        _render_candidates_section(track_a, track_b),
        _render_forbidden_section(screener_result.get("forbidden") or []),
        _render_preflight_section(track_a, track_b),
        _render_early_radar_section(screener_result.get("early_radar") or [], regime),
        _render_daily_buzz_section(buzz_summary),
        ai_section,
    ]
    out_path.write_text("\n".join(sections), encoding="utf-8")
    return out_path


def generate_weekly_report(
    regime: MarketRegime,
    monitor_results: List[Dict[str, Any]],
    top_sectors: Dict[str, List[Dict[str, Any]]],
    resonant_themes: List[Dict[str, Any]],
    tdcc_summary: List[Dict[str, Any]],
    buzz_summary: Dict[str, Any],
    journal_rows: List[Dict[str, str]],
    ai_client: AIClient,
    reports_dir: str | Path = "reports",
) -> Path:
    date_str = regime.trade_date if regime.trade_date != "N/A" else datetime.date.today().isoformat()
    out_dir = resolve_path(str(reports_dir))
    out_dir.mkdir(parents=True, exist_ok=True)
    out_path = out_dir / f"{date_str}_weekly.md"

    # 1. 持股集保籌碼表
    tdcc_lines = ["## 二、持股集保籌碼週體檢（TDCC 400張大戶 vs 散戶）", ""]
    if not tdcc_summary:
        tdcc_lines.append("> 目前無追蹤中持股。\n")
    else:
        tdcc_lines.extend(
            [
                "| 代號 | 名稱 | 最新集保日 | 400張+大戶(%) | 10張以下散戶(%) | 20張以下散戶(%) | 週趨勢判讀 |",
                "| :---: | :--- | :---: | ---: | ---: | ---: | :--- |",
            ]
        )
        for item in tdcc_summary:
            tdcc_lines.append(
                f"| `{item['ticker']}` | {item['name']} | {item['data_date']} | "
                f"{_fmt_num(item['big400_pct'], '%')} | {_fmt_num(item['retail10_pct'], '%')} | "
                f"{_fmt_num(item['retail20_pct'], '%')} | {item['trend_note']} |"
            )
        tdcc_lines.append("")

    # 2. 本週輿情與 PTT 熱度榜
    buzz_lines = ["## 四、本週新聞與 PTT 股板熱度排行", ""]
    top_cnyes = buzz_summary.get("top_cnyes_tickers") or []
    top_ptt = buzz_summary.get("top_ptt_tickers") or []
    buzz_lines.append("### 近 7 日鉅亨網個股曝光前 10")
    if top_cnyes:
        buzz_lines.append(
            "、".join(f"`{x['ticker']}` {x['name']}({x['count']}篇)" for x in top_cnyes[:10])
        )
    else:
        buzz_lines.append("> 尚無鉅亨網新聞快取。")
    buzz_lines.append("")

    buzz_lines.append("### 近 7 日 PTT 股板提及前 10")
    if top_ptt:
        buzz_lines.append(
            "、".join(f"`{x['ticker']}` {x['name']}({x['count']}篇)" for x in top_ptt[:10])
        )
    else:
        buzz_lines.append("> 尚無 PTT 股板快取。")
    buzz_lines.append("")

    top_posts = buzz_summary.get("top_ptt_posts") or []
    if top_posts:
        buzz_lines.append("### 高關注度 PTT 股板討論（標的／情報／高推文）")
        for p in top_posts[:12]:
            t_link = f"[{p['title']}]({p['url']})" if p.get("url") else p["title"]
            buzz_lines.append(f"- `[{p['date']}]`（{format_ptt_push(p['push'], prefix='推 ')}）{t_link}")
        buzz_lines.append("")

    # 3. 交易紀錄績效小結
    j_lines = ["## 五、歷史交易紀錄績效小結（`trade_journal.csv`）", ""]
    returns = [parse_float(r.get("return_pct")) for r in journal_rows]
    valid_rets = [x for x in returns if x is not None]
    if not valid_rets:
        j_lines.append("> 目前尚無已平倉交易紀錄。\n")
    else:
        wins = sum(1 for x in valid_rets if x > 0)
        j_lines.append(
            f"- 總平倉筆數：**{len(valid_rets)}**｜勝率：**{wins}/{len(valid_rets)} ({wins / len(valid_rets) * 100:.1f}%)**｜"
            f"平均單筆報酬：**{statistics.mean(valid_rets):+.2f}%**｜中位數：**{statistics.median(valid_rets):+.2f}%**\n"
        )

    # AI 週題材深度整理（只送公開新聞與 PTT 標題）
    ai_prompt_parts = [f"大盤週體檢日期：{date_str}｜燈號：{regime.light_label}", "\n【近期鉅亨網新聞標題】"]
    ai_prompt_parts.extend(f"- {t}" for t in (buzz_summary.get("recent_cnyes_titles") or [])[:35])
    ai_prompt_parts.append("\n【PTT 股板高關注文章】")
    ai_prompt_parts.extend(
        f"- ({format_ptt_push(p['push'], prefix='推')}) {p['title']}" for p in top_posts[:15]
    )

    sys_prompt = (
        "你是資深台股趨勢分析師。請使用繁體中文，根據以下本週公開新聞標題與 PTT 股板高關注討論，"
        "整理出：(1) 正在成形的 3 個主流／潛力爆發題材與代表股 (2) 已有散戶過熱跡象須提防派發的族群 (3) 下週觀察重點。"
        "嚴禁捏造未提供的財務數字。"
    )

    sections = [
        f"# 台股四維共振每週體檢報告（{date_str}）\n",
        f"> 產出時間：{datetime.datetime.now().strftime('%Y-%m-%d %H:%M:%S')}｜AI 後端：`{ai_client.describe()}`\n",
        render_market_regime_section(regime),
        _render_sector_heat_section(top_sectors, resonant_themes),
        "\n".join(tdcc_lines),
        render_portfolio_monitor_section(monitor_results).replace(
            "## 二、現有持股三層出場監控", "## 三、現有持股三層出場監控", 1
        ),
        "\n".join(buzz_lines),
        "\n".join(j_lines),
        _build_ai_section(
            ai_client,
            mode="weekly",
            system_prompt=sys_prompt,
            user_prompt="\n".join(ai_prompt_parts),
            export_path=out_dir / f"{date_str}_weekly_ai_prompt.txt",
        ),
    ]
    out_path.write_text("\n".join(sections), encoding="utf-8")
    return out_path


def generate_monthly_report(
    regime: MarketRegime,
    monthly_pool: Dict[str, Any],
    portfolio_rev_check: List[Dict[str, Any]],
    ai_client: AIClient,
    reports_dir: str | Path = "reports",
) -> Path:
    date_str = monthly_pool.get("trade_date") or datetime.date.today().isoformat()
    ym = monthly_pool.get("latest_year_month") or "N/A"
    out_dir = resolve_path(str(reports_dir))
    out_dir.mkdir(parents=True, exist_ok=True)
    out_path = out_dir / f"{date_str}_monthly.md"

    def _rev_table(items: List[Dict[str, Any]], empty_msg: str) -> str:
        if not items:
            return f"> {empty_msg}\n"
        tb = [
            "| 代號 | 名稱 | 產業 | 營收月份 | 單月 YoY | 單月 MoM | 累計 YoY | 創12月新高 | 現價 / 60MA |",
            "| :---: | :--- | :--- | :---: | ---: | ---: | ---: | :---: | :--- |",
        ]
        for x in items:
            tb.append(
                f"| `{x['ticker']}` | {x['name']} | {x['sector'] or '-'} | {x['year_month']} | "
                f"{_fmt_num(x.get('yoy_pct'), '%', signed=True)} | "
                f"{_fmt_num(x.get('mom_pct'), '%', signed=True)} | "
                f"{_fmt_num(x.get('cum_yoy_pct'), '%', signed=True)} | "
                f"{'⭐ 是' if x.get('is_12m_high') else '-'} | "
                f"{_fmt_num(x.get('close'))} / {_fmt_num(x.get('ma60'))} |"
            )
        tb.append("")
        return "\n".join(tb)

    # 現有持股營收體檢
    p_lines = ["## 二、現有持股月營收體檢", ""]
    if not portfolio_rev_check:
        p_lines.append("> 目前無追蹤中持股。\n")
    else:
        p_lines.extend(
            [
                "| 代號 | 名稱 | 軌道 | 最新月份 | 單月 YoY | 單月 MoM | 營收紅燈狀態 |",
                "| :---: | :--- | :---: | :---: | ---: | ---: | :--- |",
            ]
        )
        for p in portfolio_rev_check:
            p_lines.append(
                f"| `{p['ticker']}` | {p['name']} | {p['track']} | {p['year_month']} | "
                f"{_fmt_num(p.get('yoy_pct'), '%', signed=True)} | "
                f"{_fmt_num(p.get('mom_pct'), '%', signed=True)} | {p['rev_red_light']} |"
            )
        p_lines.append("")

    # AI 營收成長品質檢核
    top_bull = monthly_pool.get("strong_bull") or []
    ai_lines = [f"最新月營收期間：{ym}（大盤燈號：{regime.light_label}）", "\n【強勢高成長營收代表股】"]
    for x in top_bull[:12]:
        ai_lines.append(
            f"- {x['ticker']} {x['name']}（{x['sector']}）：{x['year_month']} YoY {x.get('yoy_pct')}% / "
            f"MoM {x.get('mom_pct')}% / 創12月高={x.get('is_12m_high')}"
        )

    sys_prompt = (
        "你是台股產業基本面研究員。請用繁體中文，根據這份最新高成長月營收清單，"
        "從產業族群集中度分析：(1) 哪幾個產業呈現集體營收加速（具延續性）(2) 哪些營建／單月暴衝股需提防一次性入帳失真 (3) 本月甲軌換股重點。"
        "嚴禁捏造清單以外的財務數字。"
    )

    sections = [
        f"# 台股四維共振每月營收換股報告（{date_str}｜資料年月 {ym}）\n",
        f"> 產出時間：{datetime.datetime.now().strftime('%Y-%m-%d %H:%M:%S')}｜AI 後端：`{ai_client.describe()}`\n",
        render_market_regime_section(regime),
        "\n".join(p_lines),
        "## 三、甲軌月營收強勢多頭池（YoY >= 15%、3月均 > 12月均、多頭排列）\n",
        _rev_table(top_bull, "目前無同時符合高成長與多頭排列之標的。"),
        "## 四、營收強勢潛伏觀察清單（基本面達標、技術面尚在整理）\n",
        _rev_table(monthly_pool.get("lurking_watch") or [], "無潛伏觀察標的。"),
        _build_ai_section(
            ai_client,
            mode="monthly",
            system_prompt=sys_prompt,
            user_prompt="\n".join(ai_lines),
            export_path=out_dir / f"{date_str}_monthly_ai_prompt.txt",
        ),
    ]
    out_path.write_text("\n".join(sections), encoding="utf-8")
    return out_path
