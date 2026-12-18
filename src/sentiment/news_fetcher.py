"""方案 A 輿情資料抓取器：鉅亨網官方 API + PTT 股板（+ 選配巴哈場外串）。

設計原則：
- 鉅亨網 API 直接取得結構化 `market` 股票代碼與 `keyword`，並沿用營收速報過濾邏輯。
- PTT 股板走網頁版（帶 over18=1 Cookie），解析文章分類、推文數與提及股票／題材。
- 巴哈場外串預設關閉，開啟後優先讀取環境變數 BAHA_COOKIE 或設定檔 Cookie，不硬寫憑證。
- 所有抓取結果寫入本地 SQLite `news_articles` 以累積 30 日新聞量基準。
"""

from __future__ import annotations

import datetime
import logging
import re
import time
from typing import Any, Dict, List, Optional, Tuple

from bs4 import BeautifulSoup

from src.data_sources.http_client import ResilientHttpClient
from src.storage.db import CacheDB
from src.utils.cleaner import is_common_stock, normalize_ticker

CNYES_API_URL = "https://api.cnyes.com/media/api/v1/newslist/category/{category}"
CNYES_ARTICLE_URL = "https://news.cnyes.com/news/id/{news_id}"
YOY_RE = re.compile(r"年增(?:率)?\s*(?:高達|大增|成長|逾)?\s*[-+]?\s*(\d+(?:\.\d+)?)\s*[%％]")

PTT_STOCK_INDEX = "https://www.ptt.cc/bbs/Stock/index.html"
PTT_BASE = "https://www.ptt.cc"
PTT_CAT_RE = re.compile(r"^\[([^\]]+)\]")
TICKER_4D_RE = re.compile(r"(?<!\d)([1-9]\d{3})(?!\d)")
# 明確標記的股票代號格式（即使為 2027、1210 這類年份/日期數字也 100% 採計）
EXPLICIT_TICKER_RE = re.compile(
    r"(?:[\(（]\s*([1-9]\d{3})(?:\s*[-.]\s*TW[O]?)?\s*[\)）]|(?<!\d)([1-9]\d{3})\s*[-.]\s*TW[O]?\b|(?:TWS|OTC):([1-9]\d{3}))",
    re.IGNORECASE,
)
# 4 碼數字前後若出現這些單位／語境詞，視為年份、金額、點數或數量，非股票代號
NUMERIC_CONTEXT_AFTER_RE = re.compile(
    r"^\s*(?:年|財年|年底|年初|年中|上半年|下半年|Q[1-4]|第[一二三四1-4]季|億|萬|千|元|美元|美金|台幣|新台幣|點|張|股|人|名|家|台|座|條|倍|%|％|字|個|MW|GW|nm|小時|天|日|月)"
)
NUMERIC_CONTEXT_BEFORE_RE = re.compile(
    r"(?:西元|公元|截至|預估|上看|目標價|跌破|站上|超過|逾|破|達|約|近|砸|虧|賺|賣超|買超|NT\$|US\$|\$|/|\\|\.)\s*$"
)
DATE_TITLE_CONTEXT_RE = re.compile(
    r"(?:上市|上櫃|盤中|盤後|閒聊|三大法人|外資|投信|自營商|買賣超|融資|融券|收盤|大盤|台股|波形|籌碼|期貨|夜盤)"
)

# 易與日常中文詞彙撞字的 2 字股票簡稱（不做純文字比對，仍可用 4 碼代號匹配）
AMBIGUOUS_STOCK_NAMES = {
    "大量",
    "世紀",
    "統一",
    "大同",
    "開發",
    "巨大",
    "安心",
    "幸福",
    "平和",
    "太極",
    "正道",
    "天良",
    "全國",
    "全家",
    "中華",
    "國際",
    "第一",
    "世界",
    "先進",
    "系統",
    "冠軍",
    "材料",
    "創意",
    "全新",
    "力山",
    "聯上",
    "佳能",
    "大中",
    "大成",
    "大洋",
    "大東",
    "大展",
    "大統",
    "大華",
    "大宇",
    "聯發",
    "正新",
    "東森",
    "中保",
    "台肥",
    "立積",
    "原相",
    "精英",
    "寶成",
    "正隆",
    "全科",
    "全友",
    "全域",
    "光環",
    "信義",
    "建國",
    "國產",
    "國建",
    "高興",
    "新興",
    "順天",
    "得力",
    "強盛",
    "如興",
    "欣欣",
    "明安",
    "和成",
    "美亞",
    "千興",
    "奇偶",
    "特力",
    "三商",
    "新產",
    "新保",
    "中工",
    "資通",
    "百達",
    "成霖",
    "志聯",
    "中美",
    "聯合",
    "恆大",
}


def _strip_html(text: str) -> str:
    clean = re.sub(r"<[^>]+>", "", text or "")
    return re.sub(r"\s+", " ", clean).strip()


def _keep_cnyes_revenue(title: str, mode: str, min_growth: float) -> bool:
    if "營收" not in title:
        return True
    if mode == "all":
        return True
    if mode == "drop":
        return False
    m = YOY_RE.search(title)
    yoy = float(m.group(1)) if m else None
    return yoy is not None and yoy >= min_growth


def _is_year_like(code: str) -> bool:
    try:
        n = int(code)
        return 1990 <= n <= 2039
    except ValueError:
        return False


def _is_mmdd_like(code: str) -> bool:
    try:
        mm, dd = int(code[:2]), int(code[2:])
        return 1 <= mm <= 12 and 1 <= dd <= 31
    except ValueError:
        return False


def _extract_tickers_from_text(
    text: str,
    valid_tickers: set[str],
    name_to_ticker: Dict[str, str],
    ticker_to_name: Optional[Dict[str, str]] = None,
    allow_bare_code: bool = True,
) -> List[str]:
    """精準從文字擷取台股代號：
    1. 明確代號格式：(2027)、2027-TW、2027.TW 無條件採計。
    2. 股名長詞優先遮罩比對（先配對「聯發科」再遮罩，避免誤中「聯發」）。
    3. 孤立 4 碼數字排除西元年份（1990-2039）、金額／點數／數量語境與 MMDD 日期標題。
    """
    if not text:
        return []

    found: set[str] = set()
    t2n = ticker_to_name or {v: k for k, v in name_to_ticker.items()}

    # 1. 明確標記格式：(2027)、2027-TW、2027.TW
    for m in EXPLICIT_TICKER_RE.finditer(text):
        code = m.group(1) or m.group(2) or m.group(3)
        if code and code in valid_tickers:
            found.add(code)

    # 2. 長詞優先比對公司簡稱並遮罩已匹配區段，徹底消除子字串誤匹配（如 聯發科 vs 聯發）
    working_text = text
    sorted_names = sorted(name_to_ticker.keys(), key=len, reverse=True)
    for name in sorted_names:
        if name in working_text:
            found.add(name_to_ticker[name])
            working_text = working_text.replace(name, " " * len(name))

    # 3. 孤立 4 碼數字（嚴格排除年份、日期與數值單位語境）
    if allow_bare_code:
        for m in TICKER_4D_RE.finditer(text):
            code = m.group(1)
            if code not in valid_tickers or code in found:
                continue

            before = text[max(0, m.start() - 8) : m.start()]
            after = text[m.end() : min(len(text), m.end() + 8)]
            own_name = t2n.get(code, "")
            has_own_name = bool(own_name and own_name in text)

            # 年份區間（1990-2039）：除非明確格式或文中同時出現該股名稱，否則絕不當股號
            if _is_year_like(code) and not has_own_name:
                continue

            # 數值／金額／點數／年份語境排除
            if NUMERIC_CONTEXT_AFTER_RE.match(after) or NUMERIC_CONTEXT_BEFORE_RE.search(before):
                continue

            # MMDD 日期格式（如 1210）：若文章含盤勢／日期關鍵字且未提到該股名，排除
            if _is_mmdd_like(code) and not has_own_name:
                if DATE_TITLE_CONTEXT_RE.search(text) or m.start() <= 6 or m.end() >= len(text) - 2:
                    continue

            found.add(code)

    return sorted(found)


def _parse_ptt_push(push_text: str) -> int:
    s = (push_text or "").strip()
    if not s:
        return 0
    if s == "爆":
        return 100
    if s.startswith("X"):
        if s == "XX":
            return -100
        try:
            return -int(s[1:]) * 10
        except ValueError:
            return -10
    try:
        return int(s)
    except ValueError:
        return 0


def _parse_ptt_mmdd(mmdd: str, today: datetime.date) -> str:
    s = (mmdd or "").strip()
    m = re.match(r"^(\d{1,2})/(\d{1,2})$", s)
    if not m:
        return today.isoformat()
    mo, day = int(m.group(1)), int(m.group(2))
    year = today.year
    try:
        d = datetime.date(year, mo, day)
        # 跨年修正（例如 1 月初看到 12 月底文章）
        if (d - today).days > 15:
            d = datetime.date(year - 1, mo, day)
        return d.isoformat()
    except ValueError:
        return today.isoformat()


class SentimentFetcher:
    """抓取鉅亨網新聞、PTT 股板與選配巴哈場外串並存入 SQLite。"""

    def __init__(
        self,
        cfg: Dict[str, Any],
        db: CacheDB,
        http: ResilientHttpClient,
        logger: Optional[logging.Logger] = None,
    ) -> None:
        self.cfg = cfg
        self.db = db
        self.http = http
        self.logger = logger or logging.getLogger("tw4d.sentiment")

    def _build_stock_lookup(self) -> Tuple[set[str], Dict[str, str], Dict[str, str]]:
        cur = self.db.conn.execute("SELECT ticker, name FROM stocks")
        valid_tickers: set[str] = set()
        name_to_ticker: Dict[str, str] = {}
        ticker_to_name: Dict[str, str] = {}
        for row in cur.fetchall():
            code = normalize_ticker(row["ticker"])
            name = str(row["name"] or "").strip()
            if not is_common_stock(code):
                continue
            valid_tickers.add(code)
            if name:
                ticker_to_name[code] = name
            if len(name) >= 2 and name not in AMBIGUOUS_STOCK_NAMES:
                name_to_ticker[name] = code
                if name.endswith("-KY") and len(name[:-3]) >= 2 and name[:-3] not in AMBIGUOUS_STOCK_NAMES:
                    name_to_ticker[name[:-3]] = code
        return valid_tickers, name_to_ticker, ticker_to_name

    def fetch_cnyes(self) -> int:
        cnyes_cfg = (self.cfg.get("news_sentiment") or {}).get("cnyes") or {}
        if not cnyes_cfg.get("enabled", True):
            return 0

        categories = cnyes_cfg.get("categories") or ["tw_stock", "headline"]
        pages = max(1, int(cnyes_cfg.get("pages", 5)))
        limit = max(1, min(50, int(cnyes_cfg.get("limit", 30))))
        rev_mode = str(cnyes_cfg.get("revenue_mode", "keep-growth"))
        min_growth = float(cnyes_cfg.get("revenue_growth_min_pct", 30.0))

        valid_tickers, name_to_ticker, ticker_to_name = self._build_stock_lookup()
        rows: List[Dict[str, Any]] = []

        for cat in categories:
            for page in range(1, pages + 1):
                url = CNYES_API_URL.format(category=cat)
                try:
                    payload = self.http.get_json(url, params={"page": page, "limit": limit})
                except Exception as exc:
                    self.logger.warning("鉅亨 API (%s p.%d) 失敗：%s", cat, page, exc)
                    break

                items = ((payload or {}).get("items") or {}).get("data") or []
                if not items:
                    break

                for it in items:
                    title = str(it.get("title") or "").strip()
                    news_id = it.get("newsId")
                    if not title or not news_id:
                        continue
                    if not _keep_cnyes_revenue(title, rev_mode, min_growth):
                        continue

                    ts = it.get("publishAt")
                    try:
                        pub_str = datetime.datetime.fromtimestamp(int(ts)).strftime("%Y-%m-%d %H:%M")
                    except (ValueError, TypeError, OSError):
                        pub_str = datetime.date.today().isoformat()

                    summary = _strip_html(str(it.get("summary") or ""))[:240]
                    keywords = [str(k).strip() for k in (it.get("keyword") or []) if str(k).strip()][:12]

                    tickers_set: set[str] = set()
                    market_tickers: List[str] = []
                    for m in it.get("market") or []:
                        raw_code = str(m.get("code") or "").strip()
                        # 鉅亨常見代碼格式如 "2330" 或 "TWS:2330:STOCK"
                        code_m = TICKER_4D_RE.search(raw_code)
                        if code_m and code_m.group(1) in valid_tickers:
                            market_tickers.append(code_m.group(1))
                            tickers_set.add(code_m.group(1))
                    if not tickers_set:
                        # 鉅亨無官方 market 標籤時（多為國際總經文），不掃描孤立 4 位數字，只認明確代號與安全股名
                        tickers_set.update(
                            _extract_tickers_from_text(
                                f"{title} {summary}",
                                valid_tickers,
                                name_to_ticker,
                                ticker_to_name=ticker_to_name,
                                allow_bare_code=False,
                            )
                        )

                    rows.append(
                        {
                            "source": "cnyes",
                            "external_id": str(news_id),
                            "published_at": pub_str,
                            "title": title,
                            "url": CNYES_ARTICLE_URL.format(news_id=news_id),
                            "summary": summary,
                            "keywords": keywords,
                            "tickers": sorted(tickers_set),
                            "category": str(cat),
                            "raw_meta": {"category": cat, "from_market_tag": bool(market_tickers)},
                        }
                    )

        written = self.db.upsert_news_articles(rows)
        self.db.log_sync("news_cnyes", "cnyes", "ok", written)
        self.logger.info("[OK] 鉅亨網新聞同步完成：寫入 %d 筆", written)
        return written

    def fetch_ptt_stock(self) -> int:
        ptt_cfg = (self.cfg.get("news_sentiment") or {}).get("ptt_stock") or {}
        if not ptt_cfg.get("enabled", True):
            return 0

        pages = max(1, int(ptt_cfg.get("pages", 10)))
        valid_tickers, name_to_ticker, ticker_to_name = self._build_stock_lookup()
        today = datetime.date.today()

        rows: List[Dict[str, Any]] = []
        current_url = PTT_STOCK_INDEX
        headers = {"Cookie": "over18=1"}

        for p_idx in range(pages):
            try:
                html = self.http.get_text(current_url, headers=headers, encoding="utf-8")
            except Exception as exc:
                self.logger.warning("PTT 股板第 %d 頁抓取失敗：%s", p_idx + 1, exc)
                break

            soup = BeautifulSoup(html, "html.parser")
            entries = soup.select("div.r-ent")
            for ent in entries:
                a_tag = ent.select_one("div.title a")
                if not a_tag:
                    continue
                title = a_tag.get_text(strip=True)
                href = str(a_tag.get("href") or "").strip()
                if not title or not href:
                    continue
                # 略過公告與盤中閒聊置頂（保留有價值的討論）
                if title.startswith("[公告]"):
                    continue

                push_node = ent.select_one("div.nrec span")
                push_cnt = _parse_ptt_push(push_node.get_text(strip=True) if push_node else "")
                date_node = ent.select_one("div.meta div.date")
                author_node = ent.select_one("div.meta div.author")
                pub_date = _parse_ptt_mmdd(date_node.get_text(strip=True) if date_node else "", today)
                author = author_node.get_text(strip=True) if author_node else ""

                cat_m = PTT_CAT_RE.match(title)
                category = cat_m.group(1).strip() if cat_m else "一般"
                ext_id = href.rstrip("/").split("/")[-1].replace(".html", "")
                tickers = _extract_tickers_from_text(
                    title, valid_tickers, name_to_ticker, ticker_to_name=ticker_to_name, allow_bare_code=True
                )

                rows.append(
                    {
                        "source": "ptt_stock",
                        "external_id": ext_id,
                        "published_at": pub_date,
                        "title": title,
                        "url": f"{PTT_BASE}{href}",
                        "summary": "",
                        "keywords": [category],
                        "tickers": tickers,
                        "category": category,
                        "raw_meta": {"push": push_cnt, "author": author},
                    }
                )

            # 找「‹ 上頁」連結
            prev_link = None
            for btn in soup.select("div.btn-group-paging a.btn"):
                if "上頁" in btn.get_text():
                    href = btn.get("href")
                    if href:
                        prev_link = f"{PTT_BASE}{href}"
                    break
            if not prev_link:
                break
            current_url = prev_link

        written = self.db.upsert_news_articles(rows)
        self.db.log_sync("forum_ptt_stock", "ptt_stock", "ok", written)
        self.logger.info("[OK] PTT 股板同步完成：寫入 %d 筆（%d 頁）", written, pages)
        return written

    def fetch_bahamut(self) -> int:
        """選配：抓取巴哈姆特場外股票討論串最新 N 頁（須啟用且提供 Cookie）。"""
        baha_cfg = (self.cfg.get("news_sentiment") or {}).get("bahamut") or {}
        if not baha_cfg.get("enabled", False):
            return 0

        cookie = str(baha_cfg.get("cookie") or "").strip()
        base_url = str(baha_cfg.get("url") or "").strip()
        if not cookie or not base_url:
            self.logger.info("巴哈場外串已開啟但未設定 Cookie 或網址，略過抓取。")
            return 0

        pages = max(1, int(baha_cfg.get("pages", 5)))
        min_chars = int(baha_cfg.get("min_chars", 20))
        valid_tickers, name_to_ticker, ticker_to_name = self._build_stock_lookup()
        today_str = datetime.date.today().isoformat()
        headers = {"Cookie": cookie}

        try:
            first_html = self.http.get_text(f"{base_url}&page=1", headers=headers, encoding="utf-8")
        except Exception as exc:
            self.logger.warning("巴哈場外串連線失敗：%s", exc)
            return 0

        if "兒少保護警示" in first_html:
            self.logger.warning("巴哈 Cookie 已過期或無效，略過巴哈抓取。")
            return 0

        soup1 = BeautifulSoup(first_html, "html.parser")
        page_nums = [
            int(a.get_text(strip=True))
            for a in soup1.select("p.BH-pagebtnA a")
            if a.get_text(strip=True).isdigit()
        ]
        total_pages = max(page_nums) if page_nums else 1
        start_page = max(1, total_pages - pages + 1)

        rows: List[Dict[str, Any]] = []
        for p in range(start_page, total_pages + 1):
            try:
                html = first_html if p == 1 else self.http.get_text(
                    f"{base_url}&page={p}", headers=headers, encoding="utf-8"
                )
            except Exception as exc:
                self.logger.warning("巴哈第 %d 頁失敗：%s", p, exc)
                continue

            soup = BeautifulSoup(html, "html.parser")
            for post in soup.select("section.c-section"):
                floor_el = post.select_one("a.floor")
                content_el = post.select_one("div.c-article__content")
                if not content_el:
                    continue
                text = re.sub(r"\s+", " ", content_el.get_text(" ", strip=True)).strip()
                if len(text) < min_chars:
                    continue
                floor_str = floor_el.get_text(strip=True) if floor_el else f"p{p}_{len(rows)}"
                tickers = _extract_tickers_from_text(
                    text, valid_tickers, name_to_ticker, ticker_to_name=ticker_to_name, allow_bare_code=True
                )
                if not tickers:
                    continue
                rows.append(
                    {
                        "source": "bahamut",
                        "external_id": f"baha_{floor_str}",
                        "published_at": today_str,
                        "title": text[:100],
                        "url": f"{base_url}&page={p}",
                        "summary": text[:240],
                        "keywords": ["巴哈場外"],
                        "tickers": tickers,
                        "category": "巴哈場外",
                        "raw_meta": {"floor": floor_str},
                    }
                )
            time.sleep(0.2)

        written = self.db.upsert_news_articles(rows)
        self.db.log_sync("forum_bahamut", "bahamut", "ok", written)
        self.logger.info("[OK] 巴哈場外串同步完成：寫入 %d 筆含個股討論樓層", written)
        return written

    def reclean_cached_tickers(self) -> int:
        """以最新精準規則重算本地 news_articles 的個股歸戶，清除舊版年份／日期／撞詞誤配。"""
        import json as _json

        valid_tickers, name_to_ticker, ticker_to_name = self._build_stock_lookup()
        cur = self.db.conn.execute(
            "SELECT source, external_id, title, summary, tickers_json, raw_meta_json FROM news_articles"
        )
        updates: List[Tuple[str, str, str]] = []
        for row in cur.fetchall():
            src = str(row["source"])
            ext_id = str(row["external_id"])
            title = str(row["title"] or "")
            summary = str(row["summary"] or "")
            old_tks = _json.loads(row["tickers_json"] or "[]")
            meta = _json.loads(row["raw_meta_json"] or "{}")

            if src == "cnyes" and meta.get("from_market_tag"):
                # 已確認來自鉅亨官方 market 標籤者保留
                continue

            if src == "cnyes":
                # 舊資料無法區分是否為 market 標籤：先用嚴格規則重算；若舊標籤裡有明確非年份/非撞詞且真的來自 market 標籤（例如 2317/2412/4938）
                # 為了徹底杜絕 2027/2025/2029/1259 誤配，一律只保留標題＋摘要精準命中的個股
                new_tks = _extract_tickers_from_text(
                    f"{title} {summary}",
                    valid_tickers,
                    name_to_ticker,
                    ticker_to_name=ticker_to_name,
                    allow_bare_code=False,
                )
            else:
                new_tks = _extract_tickers_from_text(
                    title if src == "ptt_stock" else f"{title} {summary}",
                    valid_tickers,
                    name_to_ticker,
                    ticker_to_name=ticker_to_name,
                    allow_bare_code=True,
                )

            if new_tks != old_tks:
                updates.append((_json.dumps(new_tks, ensure_ascii=False), src, ext_id))

        if updates:
            self.db.conn.executemany(
                "UPDATE news_articles SET tickers_json = ? WHERE source = ? AND external_id = ?",
                updates,
            )
            self.db.conn.commit()
        return len(updates)

    def sync_all(self) -> Dict[str, int]:
        """依設定檔同步方案 A 所有啟用的新聞與論壇來源。"""
        counts: Dict[str, int] = {}
        try:
            counts["cnyes"] = self.fetch_cnyes()
        except Exception as exc:
            self.logger.error("鉅亨網同步例外：%s", exc)
            counts["cnyes"] = 0
        try:
            counts["ptt_stock"] = self.fetch_ptt_stock()
        except Exception as exc:
            self.logger.error("PTT 股板同步例外：%s", exc)
            counts["ptt_stock"] = 0
        try:
            counts["bahamut"] = self.fetch_bahamut()
        except Exception as exc:
            self.logger.error("巴哈場外串同步例外：%s", exc)
            counts["bahamut"] = 0
        return counts
