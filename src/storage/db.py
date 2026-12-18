"""SQLite 本地快取資料庫（WAL 模式，支援冪等寫入與查詢）。"""

from __future__ import annotations

import datetime
import json
import sqlite3
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Sequence, Tuple

from src.utils.config_loader import resolve_path


SCHEMA_SQL = """
PRAGMA journal_mode = WAL;
PRAGMA synchronous = NORMAL;

CREATE TABLE IF NOT EXISTS stocks (
    ticker TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    market TEXT NOT NULL,            -- 'TWSE' 或 'TPEX'
    industry TEXT DEFAULT '',
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS daily_prices (
    ticker TEXT NOT NULL,
    trade_date TEXT NOT NULL,        -- YYYY-MM-DD
    open REAL,
    high REAL,
    low REAL,
    close REAL,
    volume_shares INTEGER,           -- 統一以「股」為單位（1張=1000股）
    turnover_twd REAL,               -- 成交金額（新台幣元）
    change REAL,
    change_pct REAL,
    transactions INTEGER,
    source TEXT NOT NULL,
    PRIMARY KEY (ticker, trade_date)
);
CREATE INDEX IF NOT EXISTS idx_daily_prices_date ON daily_prices (trade_date);

CREATE TABLE IF NOT EXISTS market_index (
    index_id TEXT NOT NULL,          -- 'TAIEX', 'TPEX'
    trade_date TEXT NOT NULL,
    open REAL,
    high REAL,
    low REAL,
    close REAL,
    volume_shares INTEGER,
    turnover_twd REAL,
    change REAL,
    change_pct REAL,
    source TEXT NOT NULL,
    PRIMARY KEY (index_id, trade_date)
);

CREATE TABLE IF NOT EXISTS institutional_trades (
    ticker TEXT NOT NULL,
    trade_date TEXT NOT NULL,
    foreign_net_shares INTEGER,      -- 外資買賣超（股）
    trust_net_shares INTEGER,        -- 投信買賣超（股）
    dealer_net_shares INTEGER,       -- 自營商買賣超（股）
    total_net_shares INTEGER,        -- 三大法人合計（股）
    source TEXT NOT NULL,
    PRIMARY KEY (ticker, trade_date)
);
CREATE INDEX IF NOT EXISTS idx_inst_date ON institutional_trades (trade_date);

CREATE TABLE IF NOT EXISTS margin_trading (
    ticker TEXT NOT NULL,
    trade_date TEXT NOT NULL,
    margin_balance_lots INTEGER,     -- 融資餘額（張）
    margin_limit_lots INTEGER,       -- 融資限額（張）
    margin_usage_pct REAL,           -- 融資使用率（%）
    short_balance_lots INTEGER,      -- 融券餘額（張）
    short_limit_lots INTEGER,        -- 融券限額（張）
    source TEXT NOT NULL,
    PRIMARY KEY (ticker, trade_date)
);
CREATE INDEX IF NOT EXISTS idx_margin_date ON margin_trading (trade_date);

CREATE TABLE IF NOT EXISTS sector_flows (
    market TEXT NOT NULL,            -- 'TWSE' 或 'TPEX'
    sector_name TEXT NOT NULL,
    trade_date TEXT NOT NULL,
    volume_shares INTEGER,
    turnover_twd REAL,
    turnover_ratio_pct REAL,         -- 類股成交比重（%）
    change_pct REAL,
    source TEXT NOT NULL,
    PRIMARY KEY (market, sector_name, trade_date)
);
CREATE INDEX IF NOT EXISTS idx_sector_date ON sector_flows (trade_date, market);

CREATE TABLE IF NOT EXISTS announcements (
    market TEXT NOT NULL,
    ticker TEXT NOT NULL,
    name TEXT DEFAULT '',
    kind TEXT NOT NULL,              -- 'notice'（注意股）或 'disposal'（處置股）
    announce_date TEXT NOT NULL,
    start_date TEXT DEFAULT '',
    end_date TEXT DEFAULT '',
    match_minutes INTEGER,           -- 處置分盤撮合分鐘數（若公告可解析）
    reason TEXT DEFAULT '',
    disposal_level INTEGER DEFAULT 0,
    raw_detail TEXT DEFAULT '',
    PRIMARY KEY (market, ticker, kind, announce_date)
);
CREATE INDEX IF NOT EXISTS idx_ann_ticker ON announcements (ticker, kind);

CREATE TABLE IF NOT EXISTS tdcc_holdings (
    ticker TEXT NOT NULL,
    data_date TEXT NOT NULL,         -- 集保基準日 YYYY-MM-DD
    total_holders INTEGER,
    total_shares INTEGER,
    big400_shares INTEGER,           -- 400 張（400,001 股）以上股數
    big400_pct REAL,                 -- 400 張以上持股比例（%）
    retail10_shares INTEGER,         -- 10 張（10,000 股）以下股數
    retail10_pct REAL,               -- 10 張以下持股比例（%）
    retail20_shares INTEGER,         -- 20 張（20,000 股）以下股數
    retail20_pct REAL,               -- 20 張以下持股比例（%）
    source TEXT NOT NULL,
    PRIMARY KEY (ticker, data_date)
);
CREATE INDEX IF NOT EXISTS idx_tdcc_date ON tdcc_holdings (data_date);

CREATE TABLE IF NOT EXISTS monthly_revenue (
    ticker TEXT NOT NULL,
    year_month TEXT NOT NULL,        -- YYYY-MM
    revenue_thousand REAL,           -- 當月營收（千元）
    mom_pct REAL,                    -- 月增率（%）
    yoy_pct REAL,                    -- 年增率（%）
    cum_revenue_thousand REAL,       -- 累計營收（千元）
    cum_yoy_pct REAL,                -- 累計年增率（%）
    announce_date TEXT DEFAULT '',
    source TEXT NOT NULL,
    PRIMARY KEY (ticker, year_month)
);
CREATE INDEX IF NOT EXISTS idx_rev_ym ON monthly_revenue (year_month);

CREATE TABLE IF NOT EXISTS material_news (
    content_hash TEXT PRIMARY KEY,
    market TEXT NOT NULL,
    ticker TEXT NOT NULL,
    company_name TEXT DEFAULT '',
    announce_date TEXT NOT NULL,
    announce_time TEXT DEFAULT '',
    subject TEXT NOT NULL,
    clause TEXT DEFAULT '',
    fact_date TEXT DEFAULT ''
);
CREATE INDEX IF NOT EXISTS idx_mat_news_ticker_date ON material_news (ticker, announce_date);

CREATE TABLE IF NOT EXISTS news_articles (
    source TEXT NOT NULL,            -- 'cnyes', 'ptt_stock', 'bahamut'
    external_id TEXT NOT NULL,
    published_at TEXT NOT NULL,      -- YYYY-MM-DD HH:MM 或 YYYY-MM-DD
    title TEXT NOT NULL,
    url TEXT DEFAULT '',
    summary TEXT DEFAULT '',
    keywords_json TEXT DEFAULT '[]',
    tickers_json TEXT DEFAULT '[]',
    category TEXT DEFAULT '',
    raw_meta_json TEXT DEFAULT '{}',
    fetched_at TEXT NOT NULL,
    PRIMARY KEY (source, external_id)
);
CREATE INDEX IF NOT EXISTS idx_news_pub ON news_articles (published_at);

CREATE TABLE IF NOT EXISTS sync_logs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    task_name TEXT NOT NULL,
    source TEXT NOT NULL,
    target_date TEXT DEFAULT '',
    status TEXT NOT NULL,            -- 'ok' | 'partial' | 'error'
    rows_affected INTEGER DEFAULT 0,
    message TEXT DEFAULT '',
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS corporate_actions (
    ticker TEXT NOT NULL,
    action_date TEXT NOT NULL,       -- YYYY-MM-DD（除權息／拆股／減資恢復買賣日）
    action_type TEXT NOT NULL,       -- 'split' | 'dividend' | 'capital_reduction'
    before_price REAL,
    after_price REAL,
    factor REAL NOT NULL,            -- after_price / before_price
    note TEXT DEFAULT '',
    source TEXT DEFAULT 'finmind',
    PRIMARY KEY (ticker, action_date, action_type)
);
CREATE INDEX IF NOT EXISTS idx_corp_actions_ticker ON corporate_actions (ticker, action_date);
"""


class CacheDB:
    """台股四維系統本地 SQLite 快取存取介面。"""

    def __init__(self, db_path: str | Path = "data/tw4d_cache.db") -> None:
        self.db_path = resolve_path(str(db_path))
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self.conn = sqlite3.connect(str(self.db_path))
        self.conn.row_factory = sqlite3.Row
        self.init_schema()

    def init_schema(self) -> None:
        self.conn.executescript(SCHEMA_SQL)
        self.conn.commit()

    def close(self) -> None:
        self.conn.close()

    def __enter__(self) -> "CacheDB":
        return self

    def __exit__(self, exc_type, exc, tb) -> None:
        self.close()

    @staticmethod
    def _now_str() -> str:
        return datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")

    # ==================== 批次寫入（冪等 Upsert） ====================

    def upsert_stocks(self, rows: Sequence[Dict[str, Any]]) -> int:
        if not rows:
            return 0
        now = self._now_str()
        params = [
            (
                r["ticker"],
                r.get("name") or "",
                r["market"],
                r.get("industry") or "",
                r.get("updated_at") or now,
            )
            for r in rows
            if r.get("ticker")
        ]
        self.conn.executemany(
            """
            INSERT INTO stocks (ticker, name, market, industry, updated_at)
            VALUES (?, ?, ?, ?, ?)
            ON CONFLICT(ticker) DO UPDATE SET
                name = CASE WHEN excluded.name != '' THEN excluded.name ELSE stocks.name END,
                market = excluded.market,
                industry = CASE WHEN excluded.industry != '' THEN excluded.industry ELSE stocks.industry END,
                updated_at = excluded.updated_at
            """,
            params,
        )
        self.conn.commit()
        return len(params)

    def upsert_daily_prices(self, rows: Sequence[Dict[str, Any]]) -> int:
        if not rows:
            return 0
        params = [
            (
                r["ticker"],
                r["trade_date"],
                r.get("open"),
                r.get("high"),
                r.get("low"),
                r.get("close"),
                r.get("volume_shares"),
                r.get("turnover_twd"),
                r.get("change"),
                r.get("change_pct"),
                r.get("transactions"),
                r.get("source") or "unknown",
            )
            for r in rows
            if r.get("ticker") and r.get("trade_date")
        ]
        self.conn.executemany(
            """
            INSERT INTO daily_prices (
                ticker, trade_date, open, high, low, close,
                volume_shares, turnover_twd, change, change_pct, transactions, source
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(ticker, trade_date) DO UPDATE SET
                open = COALESCE(excluded.open, daily_prices.open),
                high = COALESCE(excluded.high, daily_prices.high),
                low = COALESCE(excluded.low, daily_prices.low),
                close = COALESCE(excluded.close, daily_prices.close),
                volume_shares = COALESCE(excluded.volume_shares, daily_prices.volume_shares),
                turnover_twd = COALESCE(excluded.turnover_twd, daily_prices.turnover_twd),
                change = COALESCE(excluded.change, daily_prices.change),
                change_pct = COALESCE(excluded.change_pct, daily_prices.change_pct),
                transactions = COALESCE(excluded.transactions, daily_prices.transactions),
                source = excluded.source
            """,
            params,
        )
        self.conn.commit()
        return len(params)

    def upsert_market_index(self, rows: Sequence[Dict[str, Any]]) -> int:
        if not rows:
            return 0
        params = [
            (
                r["index_id"],
                r["trade_date"],
                r.get("open"),
                r.get("high"),
                r.get("low"),
                r.get("close"),
                r.get("volume_shares"),
                r.get("turnover_twd"),
                r.get("change"),
                r.get("change_pct"),
                r.get("source") or "unknown",
            )
            for r in rows
            if r.get("index_id") and r.get("trade_date")
        ]
        self.conn.executemany(
            """
            INSERT INTO market_index (
                index_id, trade_date, open, high, low, close,
                volume_shares, turnover_twd, change, change_pct, source
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(index_id, trade_date) DO UPDATE SET
                open = COALESCE(excluded.open, market_index.open),
                high = COALESCE(excluded.high, market_index.high),
                low = COALESCE(excluded.low, market_index.low),
                close = COALESCE(excluded.close, market_index.close),
                volume_shares = COALESCE(excluded.volume_shares, market_index.volume_shares),
                turnover_twd = COALESCE(excluded.turnover_twd, market_index.turnover_twd),
                change = COALESCE(excluded.change, market_index.change),
                change_pct = COALESCE(excluded.change_pct, market_index.change_pct),
                source = excluded.source
            """,
            params,
        )
        self.conn.commit()
        return len(params)

    def upsert_institutional_trades(self, rows: Sequence[Dict[str, Any]]) -> int:
        if not rows:
            return 0
        params = [
            (
                r["ticker"],
                r["trade_date"],
                r.get("foreign_net_shares"),
                r.get("trust_net_shares"),
                r.get("dealer_net_shares"),
                r.get("total_net_shares"),
                r.get("source") or "unknown",
            )
            for r in rows
            if r.get("ticker") and r.get("trade_date")
        ]
        self.conn.executemany(
            """
            INSERT INTO institutional_trades (
                ticker, trade_date, foreign_net_shares, trust_net_shares,
                dealer_net_shares, total_net_shares, source
            )
            VALUES (?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(ticker, trade_date) DO UPDATE SET
                foreign_net_shares = COALESCE(excluded.foreign_net_shares, institutional_trades.foreign_net_shares),
                trust_net_shares = COALESCE(excluded.trust_net_shares, institutional_trades.trust_net_shares),
                dealer_net_shares = COALESCE(excluded.dealer_net_shares, institutional_trades.dealer_net_shares),
                total_net_shares = COALESCE(excluded.total_net_shares, institutional_trades.total_net_shares),
                source = excluded.source
            """,
            params,
        )
        self.conn.commit()
        return len(params)

    def upsert_margin_trading(self, rows: Sequence[Dict[str, Any]]) -> int:
        if not rows:
            return 0
        params = [
            (
                r["ticker"],
                r["trade_date"],
                r.get("margin_balance_lots"),
                r.get("margin_limit_lots"),
                r.get("margin_usage_pct"),
                r.get("short_balance_lots"),
                r.get("short_limit_lots"),
                r.get("source") or "unknown",
            )
            for r in rows
            if r.get("ticker") and r.get("trade_date")
        ]
        self.conn.executemany(
            """
            INSERT INTO margin_trading (
                ticker, trade_date, margin_balance_lots, margin_limit_lots,
                margin_usage_pct, short_balance_lots, short_limit_lots, source
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(ticker, trade_date) DO UPDATE SET
                margin_balance_lots = COALESCE(excluded.margin_balance_lots, margin_trading.margin_balance_lots),
                margin_limit_lots = COALESCE(excluded.margin_limit_lots, margin_trading.margin_limit_lots),
                margin_usage_pct = COALESCE(excluded.margin_usage_pct, margin_trading.margin_usage_pct),
                short_balance_lots = COALESCE(excluded.short_balance_lots, margin_trading.short_balance_lots),
                short_limit_lots = COALESCE(excluded.short_limit_lots, margin_trading.short_limit_lots),
                source = excluded.source
            """,
            params,
        )
        self.conn.commit()
        return len(params)

    def upsert_sector_flows(self, rows: Sequence[Dict[str, Any]]) -> int:
        if not rows:
            return 0
        params = [
            (
                r["market"],
                r["sector_name"],
                r["trade_date"],
                r.get("volume_shares"),
                r.get("turnover_twd"),
                r.get("turnover_ratio_pct"),
                r.get("change_pct"),
                r.get("source") or "unknown",
            )
            for r in rows
            if r.get("market") and r.get("sector_name") and r.get("trade_date")
        ]
        self.conn.executemany(
            """
            INSERT INTO sector_flows (
                market, sector_name, trade_date, volume_shares,
                turnover_twd, turnover_ratio_pct, change_pct, source
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(market, sector_name, trade_date) DO UPDATE SET
                volume_shares = COALESCE(excluded.volume_shares, sector_flows.volume_shares),
                turnover_twd = COALESCE(excluded.turnover_twd, sector_flows.turnover_twd),
                turnover_ratio_pct = COALESCE(excluded.turnover_ratio_pct, sector_flows.turnover_ratio_pct),
                change_pct = COALESCE(excluded.change_pct, sector_flows.change_pct),
                source = excluded.source
            """,
            params,
        )
        self.conn.commit()
        return len(params)

    def upsert_announcements(self, rows: Sequence[Dict[str, Any]]) -> int:
        if not rows:
            return 0
        params = [
            (
                r["market"],
                r["ticker"],
                r.get("name") or "",
                r["kind"],
                r["announce_date"],
                r.get("start_date") or "",
                r.get("end_date") or "",
                r.get("match_minutes"),
                r.get("reason") or "",
                r.get("disposal_level", 0),
                r.get("raw_detail") or "",
            )
            for r in rows
            if r.get("ticker") and r.get("kind") and r.get("announce_date")
        ]
        self.conn.executemany(
            """
            INSERT INTO announcements (
                market, ticker, name, kind, announce_date,
                start_date, end_date, match_minutes, reason, disposal_level, raw_detail
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(market, ticker, kind, announce_date) DO UPDATE SET
                name = CASE WHEN excluded.name != '' THEN excluded.name ELSE announcements.name END,
                start_date = CASE WHEN excluded.start_date != '' THEN excluded.start_date ELSE announcements.start_date END,
                end_date = CASE WHEN excluded.end_date != '' THEN excluded.end_date ELSE announcements.end_date END,
                match_minutes = COALESCE(excluded.match_minutes, announcements.match_minutes),
                reason = CASE WHEN excluded.reason != '' THEN excluded.reason ELSE announcements.reason END,
                disposal_level = MAX(excluded.disposal_level, announcements.disposal_level),
                raw_detail = excluded.raw_detail
            """,
            params,
        )
        self.conn.commit()
        return len(params)

    def upsert_tdcc_holdings(self, rows: Sequence[Dict[str, Any]]) -> int:
        if not rows:
            return 0
        params = [
            (
                r["ticker"],
                r["data_date"],
                r.get("total_holders"),
                r.get("total_shares"),
                r.get("big400_shares"),
                r.get("big400_pct"),
                r.get("retail10_shares"),
                r.get("retail10_pct"),
                r.get("retail20_shares"),
                r.get("retail20_pct"),
                r.get("source") or "unknown",
            )
            for r in rows
            if r.get("ticker") and r.get("data_date")
        ]
        self.conn.executemany(
            """
            INSERT INTO tdcc_holdings (
                ticker, data_date, total_holders, total_shares,
                big400_shares, big400_pct, retail10_shares, retail10_pct,
                retail20_shares, retail20_pct, source
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(ticker, data_date) DO UPDATE SET
                total_holders = COALESCE(excluded.total_holders, tdcc_holdings.total_holders),
                total_shares = COALESCE(excluded.total_shares, tdcc_holdings.total_shares),
                big400_shares = COALESCE(excluded.big400_shares, tdcc_holdings.big400_shares),
                big400_pct = COALESCE(excluded.big400_pct, tdcc_holdings.big400_pct),
                retail10_shares = COALESCE(excluded.retail10_shares, tdcc_holdings.retail10_shares),
                retail10_pct = COALESCE(excluded.retail10_pct, tdcc_holdings.retail10_pct),
                retail20_shares = COALESCE(excluded.retail20_shares, tdcc_holdings.retail20_shares),
                retail20_pct = COALESCE(excluded.retail20_pct, tdcc_holdings.retail20_pct),
                source = excluded.source
            """,
            params,
        )
        self.conn.commit()
        return len(params)

    def upsert_monthly_revenue(self, rows: Sequence[Dict[str, Any]]) -> int:
        if not rows:
            return 0
        params = [
            (
                r["ticker"],
                r["year_month"],
                r.get("revenue_thousand"),
                r.get("mom_pct"),
                r.get("yoy_pct"),
                r.get("cum_revenue_thousand"),
                r.get("cum_yoy_pct"),
                r.get("announce_date") or "",
                r.get("source") or "unknown",
            )
            for r in rows
            if r.get("ticker") and r.get("year_month")
        ]
        self.conn.executemany(
            """
            INSERT INTO monthly_revenue (
                ticker, year_month, revenue_thousand, mom_pct, yoy_pct,
                cum_revenue_thousand, cum_yoy_pct, announce_date, source
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(ticker, year_month) DO UPDATE SET
                revenue_thousand = COALESCE(excluded.revenue_thousand, monthly_revenue.revenue_thousand),
                mom_pct = COALESCE(excluded.mom_pct, monthly_revenue.mom_pct),
                yoy_pct = COALESCE(excluded.yoy_pct, monthly_revenue.yoy_pct),
                cum_revenue_thousand = COALESCE(excluded.cum_revenue_thousand, monthly_revenue.cum_revenue_thousand),
                cum_yoy_pct = COALESCE(excluded.cum_yoy_pct, monthly_revenue.cum_yoy_pct),
                announce_date = CASE WHEN excluded.announce_date != '' THEN excluded.announce_date ELSE monthly_revenue.announce_date END,
                source = excluded.source
            """,
            params,
        )
        self.conn.commit()
        return len(params)

    def upsert_material_news(self, rows: Sequence[Dict[str, Any]]) -> int:
        if not rows:
            return 0
        params = [
            (
                r["content_hash"],
                r["market"],
                r["ticker"],
                r.get("company_name") or "",
                r["announce_date"],
                r.get("announce_time") or "",
                r["subject"],
                r.get("clause") or "",
                r.get("fact_date") or "",
            )
            for r in rows
            if r.get("content_hash") and r.get("ticker") and r.get("subject")
        ]
        self.conn.executemany(
            """
            INSERT OR IGNORE INTO material_news (
                content_hash, market, ticker, company_name,
                announce_date, announce_time, subject, clause, fact_date
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            params,
        )
        self.conn.commit()
        return len(params)

    def upsert_news_articles(self, rows: Sequence[Dict[str, Any]]) -> int:
        if not rows:
            return 0
        now = self._now_str()
        params = [
            (
                r["source"],
                str(r["external_id"]),
                r["published_at"],
                r["title"],
                r.get("url") or "",
                r.get("summary") or "",
                json.dumps(r.get("keywords") or [], ensure_ascii=False),
                json.dumps(r.get("tickers") or [], ensure_ascii=False),
                r.get("category") or "",
                json.dumps(r.get("raw_meta") or {}, ensure_ascii=False),
                r.get("fetched_at") or now,
            )
            for r in rows
            if r.get("source") and r.get("external_id") and r.get("title")
        ]
        self.conn.executemany(
            """
            INSERT INTO news_articles (
                source, external_id, published_at, title, url, summary,
                keywords_json, tickers_json, category, raw_meta_json, fetched_at
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(source, external_id) DO UPDATE SET
                title = excluded.title,
                summary = CASE WHEN excluded.summary != '' THEN excluded.summary ELSE news_articles.summary END,
                keywords_json = CASE WHEN excluded.keywords_json != '[]' THEN excluded.keywords_json ELSE news_articles.keywords_json END,
                tickers_json = excluded.tickers_json,
                raw_meta_json = CASE WHEN excluded.raw_meta_json != '{}' THEN excluded.raw_meta_json ELSE news_articles.raw_meta_json END,
                fetched_at = excluded.fetched_at
            """,
            params,
        )
        self.conn.commit()
        return len(params)

    def log_sync(
        self,
        task_name: str,
        source: str,
        status: str,
        rows_affected: int = 0,
        target_date: str = "",
        message: str = "",
    ) -> None:
        self.conn.execute(
            """
            INSERT INTO sync_logs (task_name, source, target_date, status, rows_affected, message, created_at)
            VALUES (?, ?, ?, ?, ?, ?, ?)
            """,
            (task_name, source, target_date, status, rows_affected, message, self._now_str()),
        )
        self.conn.commit()

    def get_last_ok_sync(
        self, task_name: str, source: Optional[str] = None
    ) -> Optional[datetime.datetime]:
        """查詢指定同步任務最近一次成功（status='ok'）的時間。"""
        if source:
            row = self.conn.execute(
                """
                SELECT created_at FROM sync_logs
                WHERE task_name = ? AND source = ? AND status = 'ok'
                ORDER BY id DESC LIMIT 1
                """,
                (task_name, source),
            ).fetchone()
        else:
            row = self.conn.execute(
                """
                SELECT created_at FROM sync_logs
                WHERE task_name = ? AND status = 'ok'
                ORDER BY id DESC LIMIT 1
                """,
                (task_name,),
            ).fetchone()
        if not row or not row[0]:
            return None
        try:
            return datetime.datetime.strptime(str(row[0]), "%Y-%m-%d %H:%M:%S")
        except ValueError:
            return None

    # ==================== 常用查詢介面 ====================

    def get_table_counts(self) -> Dict[str, int]:
        tables = [
            "stocks",
            "daily_prices",
            "market_index",
            "institutional_trades",
            "margin_trading",
            "sector_flows",
            "announcements",
            "tdcc_holdings",
            "monthly_revenue",
            "material_news",
            "news_articles",
            "sync_logs",
        ]
        result: Dict[str, int] = {}
        for tbl in tables:
            cur = self.conn.execute(f"SELECT COUNT(*) FROM {tbl}")
            result[tbl] = int(cur.fetchone()[0])
        return result

    def get_stock_info(self, ticker: str) -> Optional[Dict[str, Any]]:
        cur = self.conn.execute("SELECT * FROM stocks WHERE ticker = ?", (ticker,))
        row = cur.fetchone()
        return dict(row) if row else None

    def get_daily_prices(
        self, ticker: str, limit: int = 300, ascending: bool = True
    ) -> List[Dict[str, Any]]:
        cur = self.conn.execute(
            """
            SELECT * FROM daily_prices
            WHERE ticker = ?
            ORDER BY trade_date DESC
            LIMIT ?
            """,
            (ticker, limit),
        )
        rows = [dict(r) for r in cur.fetchall()]
        if ascending:
            rows.reverse()
        return rows

    def get_market_index(
        self, index_id: str = "TAIEX", limit: int = 200, ascending: bool = True
    ) -> List[Dict[str, Any]]:
        cur = self.conn.execute(
            """
            SELECT * FROM market_index
            WHERE index_id = ?
            ORDER BY trade_date DESC
            LIMIT ?
            """,
            (index_id, limit),
        )
        rows = [dict(r) for r in cur.fetchall()]
        if ascending:
            rows.reverse()
        return rows

    def get_latest_date(self, table: str, date_col: str = "trade_date") -> Optional[str]:
        allowed = {
            ("daily_prices", "trade_date"),
            ("market_index", "trade_date"),
            ("institutional_trades", "trade_date"),
            ("margin_trading", "trade_date"),
            ("sector_flows", "trade_date"),
            ("tdcc_holdings", "data_date"),
            ("monthly_revenue", "year_month"),
            ("material_news", "announce_date"),
        }
        if (table, date_col) not in allowed:
            raise ValueError(f"不允許查詢的資料表或欄位：{table}.{date_col}")
        cur = self.conn.execute(f"SELECT MAX({date_col}) FROM {table}")
        val = cur.fetchone()[0]
        return str(val) if val else None

    def get_monthly_revenues(
        self, ticker: str, limit: int = 18, ascending: bool = True
    ) -> List[Dict[str, Any]]:
        cur = self.conn.execute(
            """
            SELECT * FROM monthly_revenue
            WHERE ticker = ?
            ORDER BY year_month DESC
            LIMIT ?
            """,
            (ticker, limit),
        )
        rows = [dict(r) for r in cur.fetchall()]
        if ascending:
            rows.reverse()
        return rows

    def get_tdcc_history(
        self, ticker: str, limit: int = 8, ascending: bool = True
    ) -> List[Dict[str, Any]]:
        cur = self.conn.execute(
            """
            SELECT * FROM tdcc_holdings
            WHERE ticker = ?
            ORDER BY data_date DESC
            LIMIT ?
            """,
            (ticker, limit),
        )
        rows = [dict(r) for r in cur.fetchall()]
        if ascending:
            rows.reverse()
        return rows

    def get_institutional_history(
        self, ticker: str, limit: int = 20, ascending: bool = True
    ) -> List[Dict[str, Any]]:
        cur = self.conn.execute(
            """
            SELECT * FROM institutional_trades
            WHERE ticker = ?
            ORDER BY trade_date DESC
            LIMIT ?
            """,
            (ticker, limit),
        )
        rows = [dict(r) for r in cur.fetchall()]
        if ascending:
            rows.reverse()
        return rows

    def get_margin_history(
        self, ticker: str, limit: int = 20, ascending: bool = True
    ) -> List[Dict[str, Any]]:
        cur = self.conn.execute(
            """
            SELECT * FROM margin_trading
            WHERE ticker = ?
            ORDER BY trade_date DESC
            LIMIT ?
            """,
            (ticker, limit),
        )
        rows = [dict(r) for r in cur.fetchall()]
        if ascending:
            rows.reverse()
        return rows

    # -------------------- 官方公司行動（拆股／除權息／減資）還原 --------------------
    def upsert_corporate_actions(self, rows: Sequence[Dict[str, Any]]) -> int:
        if not rows:
            return 0
        params = []
        for r in rows:
            tk = str(r.get("ticker") or "").strip()
            ad = str(r.get("action_date") or "").strip()
            at = str(r.get("action_type") or "event").strip()
            bp = r.get("before_price")
            ap = r.get("after_price")
            fac = r.get("factor")
            if fac is None and bp and ap and float(bp) > 0 and float(ap) > 0:
                fac = float(ap) / float(bp)
            if not tk or not ad or fac is None or float(fac) <= 0:
                continue
            params.append(
                (
                    tk,
                    ad,
                    at,
                    float(bp) if bp is not None else None,
                    float(ap) if ap is not None else None,
                    round(float(fac), 8),
                    str(r.get("note") or ""),
                    str(r.get("source") or "finmind"),
                )
            )
        if not params:
            return 0
        self.conn.executemany(
            """
            INSERT OR REPLACE INTO corporate_actions (
                ticker, action_date, action_type, before_price, after_price, factor, note, source
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            """,
            params,
        )
        self.conn.commit()
        return len(params)

    def get_corporate_actions(self, ticker: str) -> List[Dict[str, Any]]:
        cur = self.conn.execute(
            """
            SELECT * FROM corporate_actions
            WHERE ticker = ?
            ORDER BY action_date ASC
            """,
            (ticker,),
        )
        return [dict(r) for r in cur.fetchall()]

    def get_daily_prices_adjusted(
        self, ticker: str, limit: int = 260, ascending: bool = True
    ) -> Tuple[List[Dict[str, Any]], List[Dict[str, Any]]]:
        """取得已套用官方公司行動向後還原的日 K 列表與套用事件明細。"""
        from src.utils.price_adjuster import apply_backward_adjustment

        raw_asc = self.get_daily_prices(ticker, limit=limit, ascending=True)
        if not raw_asc:
            return [], []
        actions = self.get_corporate_actions(ticker)
        adj_asc, applied = apply_backward_adjustment(raw_asc, actions)
        if not ascending:
            adj_asc = list(reversed(adj_asc))
        return adj_asc, applied
