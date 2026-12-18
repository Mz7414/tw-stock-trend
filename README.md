# 📈 趨勢股挑選工具（TW-4D-Momentum-Tracker）

> 一套結合 **「官方還原股價底座 × 趨勢股獵人五關檢定 × Gemini 4 聯網深度查證 × H3 兩日確認防洗盤」** 的台股選股、分析與持股追蹤系統。  
> 同時提供 **Windows 桌面 Web 戰情室（FastAPI）** 與 **Android 原生 App（Kotlin Jetpack Compose ＋ Chaquopy 17.2，適配 Galaxy S24 / One UI 8.5）**，兩端共用同一份純 Python 核心，支援手機獨立運作與 Wi-Fi 區網雙向同步。

![Python](https://img.shields.io/badge/Python-3.12-3776AB?logo=python&logoColor=white)
![FastAPI](https://img.shields.io/badge/FastAPI-Web%20UI-009688?logo=fastapi&logoColor=white)
![Android](https://img.shields.io/badge/Android-API%2036%20%7C%2016KB%20Aligned-3DDC84?logo=android&logoColor=white)
![Jetpack Compose](https://img.shields.io/badge/Jetpack%20Compose-120Hz%20UI-4285F4?logo=jetpackcompose&logoColor=white)
![Chaquopy](https://img.shields.io/badge/Chaquopy-17.2%20Shared%20Core-F59E0B)

---

## 🎯 核心策略說明

![核心量化策略與雙重自動排程全景](docs/images/strategy_architecture.svg)

### 1. 三大選股與追蹤引擎

| 引擎 | 定位與週期 | 核心邏輯 |
| --- | --- | --- |
| **🔥 趨勢股獵人（主力）** | 捕捉年度倍數主線（3–12 個月） | **五關真偽檢定（滿分 100）**：驅動源頭格局（25 分，支援 Gemini 4 ＋ Google Search 聯網查證）＋ 美股領先對標（20 分）＋ 台股族群共振（20 分）＋ 營收二階導數（15 分）＋ 籌碼與 PTT／新聞生命週期溫度（20 分）。<br/>甦醒雷達採雙層防雜訊分級（`🔥 黃金共振`／`🌱 拐點早鳥`），並自動標記 **`🎯 黃金起漲區`**（距年線 ≤ 25% 且近 20 日漲幅 ≤ 25%）與 `⚠️ 乖離偏大` 防追高。 |
| **🏆 Top 5 月換股** | 紀律基本面輪動（每月 10 日後） | 結合月營收年增率、創 12 月新高與 RS60 相對強弱（封頂 60%）排序；前 5 名買進、跌出前 8 緩衝帶換股；**大盤跌破 60MA 季線自動切換現金防守**。 |
| **⚡ 甲／乙軌四維波段** | 趨勢波段與強勢題材短波 | 資金流與流動性 × 新聞催化 × 月營收基本面 × 法人籌碼／技術面；內建絕對禁區（跌停、連兩日一字打開、爆量長黑、20 日急漲 > 60%）自動排除。 |

### 2. 大盤燈號與 `🛡️ 紅燈抗跌領頭羊備戰池`
- **大盤位階（TAIEX）**：`🟢 綠燈`（≥ 60MA）、`🟡 黃燈`（< 60MA 且 ≥ 120MA）、`🔴 紅燈`（< 120MA）。
- **紅燈抗跌備戰池**：大盤修正時自動篩選「站穩 240MA 年線＋60MA 季線、RS60 ≥ +15%、20 日均額 ≥ 1 億、近 20 日外資＋投信淨買超、距年線 0–35%」（剔除 6 大牛皮防禦產業），作為大盤翻綠時的優先觀察名單。

### 3. H3 兩日確認防洗盤出場紀律
- **第 1 日跌破防守線**：顯示 `⚠️ 第 1 日警戒`，避免被假跌破或單日震盪洗出大波段。
- **連 2 日收盤確認跌破**：發出 `🚨 連 2 日收盤確認跌破` 出場訊號。
- **單日災難保護**：若單日重挫達 **-13%**，立即發出強制出場警示防範黑天鵝。
- **第三層高檔紅燈**：營收失速、大戶連退／投信連賣、類股過熱／新聞暴增 3 倍、上游報價轉折、大盤破線，任中 ≥ 2 項警示減碼。

### 4. 官方還原股價底座
- 整合免費官方三表（**分割／拆股、除權息還原、減資換發基準價**）永久快取於 SQLite `corporate_actions` 資料表，自動執行向後還原。
- 實測 `2327 國巨*`（1 拆 4）、`5536 聖暉*`（1 拆 2）、`2603 長榮`（減資＋除息）還原後 7 年最大單日變動皆精準歸回 **10.00%**、殘留異常跳空 **0 次**。
- 預熱全市場日均成交值 ≥ 3,000 萬的活躍普通股（**651 檔完整年線庫**），日常則由 TWSE／TPEx 官方整批 API 免費更新（1,800+ 檔／次）。

---

## 📊 回測實測：本專案 vs 7 大經典量化策略（2020–2026）

> **公平基準條件**：完全相同之 **549 檔**高流動性官方還原價台股池｜進場區間 `2020-01-02` ～ `2026-10-30`（平倉結算至 `2026-12-16`）｜無未來視角（月營收次月 11 日生效）｜T+1 開盤成交｜同股不重複持倉｜內扣 **0.78%** 雙邊手續費、證交稅與滑價。  
> *(同期加權指數 TAIEX 買進持有報酬為 **+204.2%**，`12,100.48 → 36,814.39`。)*

![本專案策略 vs 7 大經典量化策略](docs/images/backtest_549_overview.svg)

| 量化策略 | 7 年筆數（每年） | 勝率 | 單筆均報酬 | 均賺 / 均賠 | 盈虧比 PF | 翻倍股（命中率） |
| :--- | :---: | :---: | :---: | :---: | :---: | :---: |
| RSI 超賣反彈（`RSI14 < 30` 抄底） | 6,175（904/年） | **50.2%** | +0.49% | +10.1% / -9.2% | 1.11 | 0（0.0%） |
| MACD 黃金交叉（`12, 26, 9`） | 33,745（4,941/年） | 34.3% | +1.33% | +13.1% / -4.8% | 1.42 | 89（0.3%） |
| 布林通道突破（`20MA + 2σ` / 中軌出） | 16,932（2,479/年） | 33.6% | +1.89% | +16.8% / -5.7% | 1.50 | 122（0.7%） |
| 海龜突破系統（`20 日高 / 10 日低`） | 18,807（2,754/年） | 35.8% | +2.27% | +16.9% / -5.9% | 1.60 | 139（0.7%） |
| 海龜長波段（`55 日高 / 20 日低`） | 8,201（1,201/年） | 36.2% | +6.03% | +31.2% / -8.3% | 2.14 | 180（2.2%） |
| 年線動能突破（`240MA + 60 日高 / 60MA 出`） | 6,401（937/年） | 33.4% | +7.27% | +39.1% / -8.7% | 2.25 | 197（3.1%） |
| 均線黃金交叉（`20MA / 60MA`） | 8,368（1,225/年） | 35.9% | +8.44% | +40.0% / -9.2% | 2.43 | 277（3.3%） |
| **本專案：全市場雙層＋黃金起漲區（H3）** | 918（134/年） | 38.1% | **+19.30%** | +69.1% / -11.4% | **3.74** | 44（4.8%） |
| **👑 本專案：12 主線＋🎯黃金起漲區（H3）** | **219（32/年）** | 45.2% | **+30.18%** | **+80.4% / -11.2%** | **5.90** | **18（8.2%）** |

### 逐年績效對照（vs 兩大經典趨勢策略）

![2020–2026 逐年單筆均報酬：本專案 vs 兩大經典趨勢策略](docs/images/backtest_yearly_returns.svg)

**關鍵對比發現**：
- **大幅過濾過度交易**：純技術指標（MACD、海龜、均線交叉）一年動輒觸發 **900～4,900 次**訊號，多數為震盪雜訊；本專案 12 主線 H3 黃金區一年僅精選 **約 32 筆**（比黃金交叉少 **97%**），卻能把**單筆均報酬拉高至 3.6 倍（+30.18% vs +8.44%）**、**盈虧比拉高至 2.4 倍（5.90 vs 2.43）**。
- **反轉策略 vs 趨勢策略**：RSI 超賣抄底雖然勝率最高（50.2%），但均賺與均賠幾乎打平（+10.1% / -9.2%）、7 年 **0 檔翻倍股**；本專案透過雙層基本面／族群共振與 H3 兩日確認，翻倍股命中率達 **8.2%**（18 / 219 筆）。
- **逆風年韌性**：7 年中有 **6 年**單筆均報酬顯著領先經典最強的 20/60MA 黃金交叉（僅 2020 年全面齊漲行情為 +12.3% vs +17.8%）；在 2022 熊市與 2024 震盪年依然維持正報酬，達成 **七年零虧損年**。

---

## 🖥️ 介面預覽

![Web 戰情室預覽](docs/images/web_ui_preview.png)

---

## 🏗️ 雙端架構（單一 Python 核心雙向維護）

```mermaid
flowchart LR
    Core["共用純 Python 核心 (src/)<br/>官方還原 / 趨勢獵人 / H3 監控 / 爬蟲 / AI"]
    Web["桌面 Web 戰情室<br/>FastAPI + Lightweight Charts"]
    App["Android 原生 App (S24)<br/>Jetpack Compose + Chaquopy 17.2"]
    Sync["Wi-Fi 區網雙向同步<br/>私有 IP + 6 位數 PIN"]
    Keystore["Android Keystore<br/>AES-256-GCM 硬體加密"]

    Core --> Web
    Core -. "Gradle 自動同步打包" .-> App
    Web <--> |"3 秒同步 651 檔 DB / 持股 / 備忘錄"| Sync
    Sync <--> App
    App <--> Keystore
```

- **零 `pandas`／`numpy` 重型相依**：核心引擎採 100% 純 Python（`requests`、`PyYAML`、`beautifulsoup4`、內建 `sqlite3`），讓 Android 端順利通過 **Android 15/16（One UI 8.5）16 KB 記憶體分頁對齊檢核**（`zipalign -c -P 16`）。
- **單一真相來源**：修改電腦版任一策略規則、H3 停損條件或官方還原邏輯後，重新編譯 APK 即自動同步至手機。

---

## 📱 Android 原生 App 特色

- **120Hz AMOLED 暗黑金融介面**：深曜石黑底、微光玻璃卡片、等寬數字（`tnum`）、物理彈簧按壓回彈與觸覺回饋，完整適配 Edge-to-Edge 無邊框與預測返回手勢。
- **原生 Canvas 互動圖表**：支援 **還原日 K 線**（20/60/240MA、成交量、雙指縮放、長按十字查價）與 **股價 × 月營收雙軸圖**（固定 2 行標頭零抖動）。
- **100% 手機獨立運作**：內建全市場盤後一鍵更新（TWSE／TPEx 整批價量、法人、月營收、官方分割、PTT／鉅亨／MOPS 新聞、Fed 利率），並支援將 Gemini ADC 憑證硬體加密匯入後，於 4G/5G 隨時呼叫 Gemini 4 聯網查證。
- **18:00 雙重自動排程 ＋ 防洗版遲滯通知**：
  - **18:00 主觸發**：透過三星「模式與日常行程」呼叫透明無介面捷徑（`✨ 執行一條龍 AI 深度查證`），不打斷前景操作。
  - **18:15 備案補跑**：App 內建精準鬧鐘（`AlarmManager`）＋ `WorkManager` 斷網／開機補跑；內建每日防重複鎖，已跑過即靜默略過。
  - **防洗版通知（App 內可隨時修改）**：主線總分新突破 **≥ 85 分** 發送通知並加入追蹤；持續強勢或處於 80–84 緩衝區不重複打擾；跌破 **< 80 分** 發出高優先級警告並移出追蹤。
  - **切回自動刷新**：App 恢復前景（`ON_RESUME`）時自動偵測背景更新並刷新全部頁面（含大盤與 Fed 利率）。

---

## 🚀 快速開始

### 1. 桌面版（Windows / Python 3.12+）

```bash
# 安裝相依套件
pip install -r requirements.txt

# 複製範例設定與紀錄檔（不會被 Git 追蹤）
copy config.example.yaml config.yaml
copy portfolio.example.json portfolio.json
copy watchlist.example.json watchlist.json
copy trade_journal.example.csv trade_journal.csv
```

編輯 `config.yaml` 填入個人 `finmind_api_token`（選填）與 Gemini 設定後啟動：

```bash
# 啟動 Web 戰情室（預設監聽 0.0.0.0:8000，同時支援 Wi-Fi 區網手機同步）
python run_ui.py
# 或直接雙擊 start_ui.bat
```

常用 CLI 模式：
```bash
python main.py --mode daily     # 每日盤後選股與持股監控
python main.py --mode weekly    # 每週大盤與籌碼體檢
python main.py --mode monthly   # 每月 10 日營收換股清單
```

### 2. Android App 編譯與部署（Galaxy S24）

前置需求：JDK 21（Android Studio 內建 JBR 即可）、Android SDK 36.1、Python 3.12。

```bat
cd android
:: 建立 local.properties（指定您的本機 Android SDK 路徑）
echo sdk.dir=C:\\Users\\YOUR_NAME\\AppData\\Local\\Android\\Sdk > local.properties

:: 編譯並透過 USB 安裝至手機（需開啟 USB 偵錯）
deploy_to_s24.bat
```

首次開啟 App 後，可於「**同步**」頁輸入電腦啟動視窗顯示的區網位址與 6 位數 PIN，3 秒內完成 651 檔快取、持股與加密 Gemini 4 憑證匯入；之後即可 100% 脫離電腦獨立運作。

---

## 📂 專案結構

```text
├── main.py                      # CLI 入口（daily / weekly / monthly / log）
├── run_ui.py                    # 桌面 FastAPI 戰情室啟動腳本
├── run_scheduled.py             # Windows 本機排程執行入口
├── themes.yaml                  # 12 大核心趨勢主線成分股定義
├── config.example.yaml          # 設定檔範本（請複製為 config.yaml）
├── src/
│   ├── ai/                      # 多後端 AI 客戶端（Gemini ADC / Ollama / llama.cpp）
│   ├── data_sources/            # TWSE / TPEx / FinMind / Yahoo / Fed 利率 / 預熱
│   ├── strategy/                # 趨勢獵人、雙軌選股、H3 持股監控、單股回測
│   ├── sentiment/               # PTT Stock / 鉅亨網 / 巴哈姆特爬蟲與關鍵字分析
│   ├── storage/                 # SQLite WAL 快取與官方還原事件表
│   ├── utils/                   # 官方向後還原引擎、設定載入、資料清理
│   ├── web/                     # FastAPI 後端、區網雙向同步 API 與靜態前端
│   └── mobile_bridge.py         # Android Chaquopy JSON 橋接層
├── android/                     # Kotlin Jetpack Compose + Chaquopy 17.2 原生專案
├── docs/images/                 # README 預覽圖與回測 SVG 圖表
└── tests/                       # 核心策略與 Web API 自動化測試
```

---

## 📄 免責聲明

本專案僅供個人量化研究、技術交流與交易紀律紀錄使用，**不串接任何券商下單 API，亦不構成任何形式之投資建議或買賣邀約**。歷史回測績效不代表未來獲利保證，股市投資具價格波動與本金虧損風險，請審慎評估並自負盈虧。
