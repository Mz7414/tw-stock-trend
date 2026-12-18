"""新聞與輿情分析器：一階催化關鍵字（含否定詞過濾）、過熱倍數與論壇熱度統計。"""

from __future__ import annotations

import datetime
import json
from collections import Counter
from typing import Any, Dict, List, Optional, Sequence

from src.storage.db import CacheDB


def detect_catalysts(
    text: str,
    catalyst_keywords: Sequence[str],
    negation_words: Sequence[str],
) -> List[str]:
    """偵測文字中是否含正向一階催化關鍵字，並排除否定語境（如「未漲價」「取消大單」）。"""
    if not text:
        return []
    hits: List[str] = []
    for kw in catalyst_keywords:
        if not kw or kw not in text:
            continue
        # 檢查關鍵字前後 6 字內是否有否定詞
        idx = text.find(kw)
        window = text[max(0, idx - 6) : idx + len(kw) + 6]
        if any(neg in window for neg in negation_words):
            continue
        hits.append(kw)
    return hits


def format_ptt_push(push: Any, prefix: str = "推:") -> str:
    """將 PTT 推文數值轉回慣用顯示（100 -> 爆、-100 -> XX、負值 -> X1~X9）。"""
    try:
        n = int(push)
    except (TypeError, ValueError):
        return str(push or "")
    if n >= 100:
        return "爆"
    if n <= -100:
        return "XX"
    if n < 0:
        return f"X{max(1, abs(n) // 10)}"
    return f"{prefix}{n}"


class NewsAnalyzer:
    """整合鉅亨新聞、MOPS 重大訊息與 PTT／巴哈論壇之規則分析器。"""

    def __init__(self, cfg: Dict[str, Any], db: CacheDB) -> None:
        self.cfg = cfg
        self.db = db
        ns = cfg.get("news_sentiment") or {}
        self.catalyst_keywords: List[str] = list(ns.get("catalyst_keywords") or [])
        self.negation_words: List[str] = list(ns.get("negation_words") or [])
        self.news_surge_ratio: float = float(ns.get("news_surge_ratio", 3.0))
        self.ptt_overheat_3d: int = int((ns.get("ptt_stock") or {}).get("overheat_mentions_3d", 5))

    def _news_span_days(self) -> int:
        row = self.db.conn.execute(
            "SELECT MIN(published_at), MAX(published_at) FROM news_articles WHERE source = 'cnyes'"
        ).fetchone()
        if not row or not row[0] or not row[1]:
            return 0
        try:
            d1 = datetime.date.fromisoformat(str(row[0])[:10])
            d2 = datetime.date.fromisoformat(str(row[1])[:10])
            return max(0, (d2 - d1).days)
        except ValueError:
            return 0

    def analyze_ticker(
        self,
        ticker: str,
        lookback_days: int = 7,
        as_of_date: Optional[datetime.date] = None,
    ) -> Dict[str, Any]:
        """分析單檔個股近 N 日的新聞催化、MOPS 重訊、PTT 熱度與過熱狀態。"""
        ref = as_of_date or datetime.date.today()
        d7 = (ref - datetime.timedelta(days=lookback_days)).isoformat()
        d3 = (ref - datetime.timedelta(days=3)).isoformat()
        d30 = (ref - datetime.timedelta(days=30)).isoformat()
        like_pat = f'%"{ticker}"%'

        # 1. 近 7 日鉅亨新聞
        cnyes_rows = self.db.conn.execute(
            """
            SELECT published_at, title, summary, url
            FROM news_articles
            WHERE source = 'cnyes' AND published_at >= ? AND tickers_json LIKE ?
            ORDER BY published_at DESC
            LIMIT 20
            """,
            (d7, like_pat),
        ).fetchall()

        # 2. 近 7 日 MOPS 重大訊息
        mops_rows = self.db.conn.execute(
            """
            SELECT announce_date, subject, clause
            FROM material_news
            WHERE ticker = ? AND announce_date >= ?
            ORDER BY announce_date DESC
            LIMIT 10
            """,
            (ticker, d7),
        ).fetchall()

        # 3. 近 7 日 PTT 股板（與近 3 日過熱次數）
        ptt_rows = self.db.conn.execute(
            """
            SELECT published_at, title, category, raw_meta_json, url
            FROM news_articles
            WHERE source = 'ptt_stock' AND published_at >= ? AND tickers_json LIKE ?
            ORDER BY published_at DESC
            LIMIT 20
            """,
            (d7, like_pat),
        ).fetchall()
        ptt_3d_cnt = sum(1 for r in ptt_rows if str(r["published_at"])[:10] >= d3)

        # 4. 近 7 日巴哈提及次數（若有啟用）
        baha_cnt = int(
            self.db.conn.execute(
                """
                SELECT COUNT(*) FROM news_articles
                WHERE source = 'bahamut' AND published_at >= ? AND tickers_json LIKE ?
                """,
                (d7, like_pat),
            ).fetchone()[0]
        )

        # 收集催化關鍵字（同步保留 URL 供報告與 UI 直接點擊閱讀原文）
        catalysts: set[str] = set()
        headlines: List[str] = []
        headline_items: List[Dict[str, str]] = []
        for r in cnyes_rows:
            txt = f"{r['title']} {r['summary'] or ''}"
            catalysts.update(detect_catalysts(txt, self.catalyst_keywords, self.negation_words))
            d_str = str(r["published_at"])[:10]
            url = str(r["url"] or "")
            label = f"[鉅亨 {d_str}] {r['title']}"
            headlines.append(f"[{label}]({url})" if url else label)
            headline_items.append({"source": "cnyes", "date": d_str, "title": str(r["title"]), "url": url})

        for r in mops_rows:
            subj = str(r["subject"] or "")
            catalysts.update(detect_catalysts(subj, self.catalyst_keywords, self.negation_words))
            headlines.append(f"[重訊 {r['announce_date']}] {subj[:80]}")
            headline_items.append({"source": "mops", "date": str(r["announce_date"]), "title": subj[:80], "url": ""})

        ptt_titles: List[str] = []
        ptt_items: List[Dict[str, Any]] = []
        for r in ptt_rows:
            meta = json.loads(r["raw_meta_json"] or "{}")
            push = meta.get("push", 0)
            url = str(r["url"] or "")
            label = f"[PTT {r['published_at']} {format_ptt_push(push)}] {r['title']}"
            ptt_titles.append(f"[{label}]({url})" if url else label)
            ptt_items.append(
                {"date": str(r["published_at"]), "push": push, "title": str(r["title"]), "url": url}
            )

        # 計算新聞篇數 7 日 vs 30 日週均倍數
        span_days = self._news_span_days()
        surge_ratio: Optional[float] = None
        news_overheat = False
        if span_days >= 14:
            c7 = len(cnyes_rows)
            c30 = int(
                self.db.conn.execute(
                    """
                    SELECT COUNT(*) FROM news_articles
                    WHERE source = 'cnyes' AND published_at >= ? AND tickers_json LIKE ?
                    """,
                    (d30, like_pat),
                ).fetchone()[0]
            )
            baseline = (c30 / 30.0) * 7.0
            if baseline > 0:
                surge_ratio = round(c7 / baseline, 2)
                news_overheat = surge_ratio >= self.news_surge_ratio

        ptt_overheat = ptt_3d_cnt >= self.ptt_overheat_3d

        flags: List[str] = []
        if catalysts:
            flags.append(f"一階催化({','.join(sorted(catalysts)[:4])})")
        if news_overheat:
            flags.append(f"🔥新聞過熱({surge_ratio:.1f}x)")
        if ptt_overheat:
            flags.append(f"🔥PTT過熱(3日{ptt_3d_cnt}篇)")
        if baha_cnt > 0:
            flags.append(f"巴哈提及({baha_cnt})")

        return {
            "ticker": ticker,
            "cnyes_count_7d": len(cnyes_rows),
            "mops_count_7d": len(mops_rows),
            "ptt_count_7d": len(ptt_rows),
            "ptt_count_3d": ptt_3d_cnt,
            "baha_count_7d": baha_cnt,
            "catalysts": sorted(catalysts),
            "news_surge_ratio": surge_ratio,
            "news_baseline_ready": span_days >= 14,
            "news_overheat": news_overheat,
            "ptt_overheat": ptt_overheat,
            "summary_tag": "；".join(flags) if flags else "無明顯催化或過熱",
            "headlines": headlines[:6],
            "headline_items": headline_items[:6],
            "ptt_titles": ptt_titles[:5],
            "ptt_items": ptt_items[:5],
        }

    def get_hot_buzz_summary(self, days: int = 7, top_n: int = 12) -> Dict[str, Any]:
        """彙總近 N 日全市場新聞與 PTT 股板最熱個股與高推文討論（供 weekly 與 AI 使用）。"""
        since = (datetime.date.today() - datetime.timedelta(days=days)).isoformat()
        rows = self.db.conn.execute(
            """
            SELECT source, published_at, title, url, tickers_json, raw_meta_json
            FROM news_articles
            WHERE published_at >= ?
            ORDER BY published_at DESC
            """,
            (since,),
        ).fetchall()

        cnyes_counter: Counter[str] = Counter()
        ptt_counter: Counter[str] = Counter()
        top_ptt_posts: List[Dict[str, Any]] = []
        recent_cnyes_titles: List[str] = []
        recent_cnyes_items: List[Dict[str, str]] = []

        for r in rows:
            src = r["source"]
            tickers = json.loads(r["tickers_json"] or "[]")
            url = str(r["url"] or "")
            if src == "cnyes":
                for t in tickers:
                    cnyes_counter[t] += 1
                if len(recent_cnyes_titles) < 40:
                    d_str = str(r["published_at"])[:10]
                    recent_cnyes_titles.append(f"[{d_str}] {r['title']}")
                    recent_cnyes_items.append({"date": d_str, "title": str(r["title"]), "url": url})
            elif src == "ptt_stock":
                for t in tickers:
                    ptt_counter[t] += 1
                meta = json.loads(r["raw_meta_json"] or "{}")
                push = int(meta.get("push", 0))
                if push >= 15 or "[標的]" in str(r["title"]) or "[情報]" in str(r["title"]):
                    top_ptt_posts.append(
                        {
                            "date": r["published_at"],
                            "push": push,
                            "title": r["title"],
                            "url": url,
                            "tickers": tickers,
                        }
                    )

        top_ptt_posts.sort(key=lambda x: x["push"], reverse=True)

        # 查名稱對照
        all_hot_codes = set([k for k, _ in cnyes_counter.most_common(top_n)] + [k for k, _ in ptt_counter.most_common(top_n)])
        name_map: Dict[str, str] = {}
        for code in all_hot_codes:
            info = self.db.get_stock_info(code)
            name_map[code] = info["name"] if info else ""

        return {
            "top_cnyes_tickers": [
                {"ticker": k, "name": name_map.get(k, ""), "count": c}
                for k, c in cnyes_counter.most_common(top_n)
            ],
            "top_ptt_tickers": [
                {"ticker": k, "name": name_map.get(k, ""), "count": c}
                for k, c in ptt_counter.most_common(top_n)
            ],
            "top_ptt_posts": top_ptt_posts[:20],
            "recent_cnyes_titles": recent_cnyes_titles,
            "recent_cnyes_items": recent_cnyes_items,
        }
