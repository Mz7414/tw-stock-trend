# 📈 趨勢嗅探（TW Trend Sniffer）

> 一套結合 **「官方還原股價 × 趨勢嗅探五關檢定 × Gemini 4 聯網深度查證 × 兩日確認防洗盤出場」** 的台股選股、分析與持股追蹤系統。  
> 同時提供 **Windows 桌面 Web 戰情室（FastAPI）** 與 **Android 原生 App（Kotlin Jetpack Compose ＋ Chaquopy 17.2）**，支援手機獨立運作與 Wi-Fi 區網雙向同步。

![Python](https://img.shields.io/badge/Python-3.12-3776AB?logo=python&logoColor=white)
![FastAPI](https://img.shields.io/badge/FastAPI-Web%20UI-009688?logo=fastapi&logoColor=white)
![Android](https://img.shields.io/badge/Android-API%2036%20%7C%2016KB%20Aligned-3DDC84?logo=android&logoColor=white)
![Jetpack Compose](https://img.shields.io/badge/Jetpack%20Compose-120Hz%20UI-4285F4?logo=jetpackcompose&logoColor=white)
![Chaquopy](https://img.shields.io/badge/Chaquopy-17.2%20Shared%20Core-F59E0B)

---

## 🎯 核心策略說明

![核心量化策略流程](docs/images/strategy_architecture.svg)

### 1. 趨勢嗅探（五關檢定 ＋ 甦醒雷達）

- **定位與週期**：專注捕捉年度主流題材大波段（3–12 個月），摒棄短線過度交易。
- **五關真偽檢定（滿分 100）**：
  - 驅動源頭格局（25 分，支援 Gemini 4 ＋ Google Search 聯網查證，內建假催化一票否決與驅動 1/2/3 級強制降等）
  - 美股領先對標（20 分）
  - 台股族群共振（20 分）
  - 營收二階導數（15 分）
  - 籌碼與 PTT／新聞生命週期溫度（20 分）
- **雙層甦醒雷達與趨勢嗅探**：採雙層防雜訊分級（黃金共振／拐點早鳥），並標記**趨勢嗅探**區間（距年線 ≤ 25% 且近 20 日漲幅 ≤ 25%）防止追高。
- **內建 12 大題材族群**（定義於 `themes.yaml`，可於網頁「設定」頁自行增刪，每族群約 7–8 檔代表股）：AI 伺服器與組裝、散熱模組、矽光子／CPO、記憶體、重電與綠能電網、半導體設備／CoWoS、BBU 與不斷電系統、PCB 與 CCL 銅箔基板、資安與軟體雲端、貨櫃與散裝航運、機器人與自動化、軍工與航太。

### 2. 大盤燈號與紅燈抗跌領頭羊備戰池
- **大盤位階（TAIEX）**：`綠燈`（≥ 60MA）、`黃燈`（< 60MA 且 ≥ 120MA）、`紅燈`（< 120MA）。
- **紅燈抗跌備戰池**：大盤修正時自動篩選「站穩 240MA 年線＋60MA 季線、RS60 ≥ +15%、20 日均額 ≥ 1 億、近 20 日外資＋投信淨買超、距年線 0–35%」（剔除 6 大防禦產業），作為大盤翻綠時的優先觀察名單。

### 3. 兩日確認防洗盤出場紀律
- **第 1 日跌破防守線**：標記「第 1 日警戒」，避免被假跌破或單日震盪洗出大波段。
- **連 2 日收盤確認跌破**：發出「連 2 日收盤確認跌破」出場訊號。
- **單日災難保護**：若單日重挫達 **-13%**，立即發出強制出場警示防範黑天鵝。
- **第三層高檔紅燈**：營收失速、大戶連退／投信連賣、類股過熱／新聞暴增 3 倍、上游報價轉折、大盤破線，任中 ≥ 2 項警示減碼。

---

## 📊 回測實測：趨勢嗅探 vs 7 大經典量化策略（2020–2026）

> **公平基準條件**：完全相同之 **549 檔**高流動性官方還原價台股池｜進場區間 `2020-01-02` ～ `2026-10-30`（平倉結算至 `2026-12-16`）｜無未來視角（月營收次月 11 日生效）｜T+1 開盤成交｜同股不重複持倉｜內扣 **0.78%** 雙邊手續費、證交稅與滑價。  
> *(同期加權指數 TAIEX 買進持有報酬為 **+204.2%**，`12,100.48 → 36,814.39`。)*

![本專案策略 vs 7 大經典量化策略](docs/images/backtest_549_overview.svg)

<table>
  <thead>
    <tr>
      <th align="left">量化策略</th>
      <th align="center">7 年筆數（每年）</th>
      <th align="center">勝率</th>
      <th align="center">單筆均報酬</th>
      <th align="center">均賺 / 均賠</th>
      <th align="center">盈虧比 PF</th>
      <th align="center">翻倍股（命中率）</th>
    </tr>
  </thead>
  <tbody>
    <tr>
      <td>RSI 超賣反彈（<code>RSI14 &lt; 30</code> 抄底）</td>
      <td align="center">6,175（904/年）</td>
      <td align="center">50.2%</td>
      <td align="center">+0.49%</td>
      <td align="center">+10.1% / -9.2%</td>
      <td align="center">1.11</td>
      <td align="center">0（0.0%）</td>
    </tr>
    <tr>
      <td>MACD 黃金交叉（<code>12, 26, 9</code>）</td>
      <td align="center">33,745（4,941/年）</td>
      <td align="center">34.3%</td>
      <td align="center">+1.33%</td>
      <td align="center">+13.1% / -4.8%</td>
      <td align="center">1.42</td>
      <td align="center">89（0.3%）</td>
    </tr>
    <tr>
      <td>布林通道突破（<code>20MA + 2σ</code> / 中軌出）</td>
      <td align="center">16,932（2,479/年）</td>
      <td align="center">33.6%</td>
      <td align="center">+1.89%</td>
      <td align="center">+16.8% / -5.7%</td>
      <td align="center">1.50</td>
      <td align="center">122（0.7%）</td>
    </tr>
    <tr>
      <td>海龜突破系統（<code>20 日高 / 10 日低</code>）</td>
      <td align="center">18,807（2,754/年）</td>
      <td align="center">35.8%</td>
      <td align="center">+2.27%</td>
      <td align="center">+16.9% / -5.9%</td>
      <td align="center">1.60</td>
      <td align="center">139（0.7%）</td>
    </tr>
    <tr>
      <td>海龜長波段（<code>55 日高 / 20 日低</code>）</td>
      <td align="center">8,201（1,201/年）</td>
      <td align="center">36.2%</td>
      <td align="center">+6.03%</td>
      <td align="center">+31.2% / -8.3%</td>
      <td align="center">2.14</td>
      <td align="center">180（2.2%）</td>
    </tr>
    <tr>
      <td>年線動能突破（<code>240MA + 60 日高 / 60MA 出</code>）</td>
      <td align="center">6,401（937/年）</td>
      <td align="center">33.4%</td>
      <td align="center">+7.27%</td>
      <td align="center">+39.1% / -8.7%</td>
      <td align="center">2.25</td>
      <td align="center">197（3.1%）</td>
    </tr>
    <tr>
      <td>均線黃金交叉（<code>20MA / 60MA</code>）</td>
      <td align="center">8,368（1,225/年）</td>
      <td align="center">35.9%</td>
      <td align="center">+8.44%</td>
      <td align="center">+40.0% / -9.2%</td>
      <td align="center">2.43</td>
      <td align="center">277（3.3%）</td>
    </tr>
    <tr>
      <th align="left"><mark>本專案：全市場趨勢嗅探（兩日確認）</mark></th>
      <th align="center">918（134/年）</th>
      <th align="center">38.1%</th>
      <th align="center"><mark>+19.30%</mark></th>
      <th align="center">+69.1% / -11.4%</th>
      <th align="center"><mark>3.74</mark></th>
      <th align="center">44（4.8%）</th>
    </tr>
    <tr>
      <th align="left"><mark>本專案：12 大題材族群趨勢嗅探（兩日確認）</mark></th>
      <th align="center">219（32/年）</th>
      <th align="center">45.2%</th>
      <th align="center"><mark>+30.18%</mark></th>
      <th align="center">+80.4% / -11.2%</th>
      <th align="center"><mark>5.90</mark></th>
      <th align="center"><mark>18（8.2%）</mark></th>
    </tr>
  </tbody>
</table>

### 逐年績效對照（vs 兩大經典趨勢策略）

![2020–2026 逐年單筆均報酬：本專案 vs 兩大經典趨勢策略](docs/images/backtest_yearly_returns.svg)

**關鍵對比發現**：
- **大幅過濾過度交易**：純技術指標一年動輒觸發 **900～4,900 次**訊號，多數為震盪雜訊；本專案 12 大題材族群趨勢嗅探一年僅精選 **約 32 筆**（比黃金交叉少 **97%**），卻能把**單筆均報酬拉高至 3.6 倍（+30.18% vs +8.44%）**、**盈虧比拉高至 2.4 倍（5.90 vs 2.43）**。
- **反轉策略 vs 趨勢策略**：RSI 超賣抄底雖然勝率最高（50.2%），但均賺與均賠幾乎打平（+10.1% / -9.2%）、7 年 **0 檔翻倍股**；本專案透過雙層基本面／族群共振與兩日確認防洗盤出場，翻倍股命中率達 **8.2%**（18 / 219 筆）。
- **逆風年韌性**：7 年中有 **6 年**單筆均報酬顯著領先經典最強的 20/60MA 黃金交叉（僅 2020 年全面齊漲行情為 +12.3% vs +17.8%）；在 2022 熊市與 2024 震盪年依然維持正報酬，達成 **七年零虧損年**。

---

## 🖥️ 介面預覽

![大盤趨勢預覽](docs/images/web_ui_preview.png)

---

## 🚀 快速開始（桌面版）

```bash
# 安裝相依套件（Python 3.12+）
pip install -r requirements.txt

# 複製範例設定與紀錄檔（不會被 Git 追蹤）
copy config.example.yaml config.yaml
copy portfolio.example.json portfolio.json
copy watchlist.example.json watchlist.json
copy trade_journal.example.csv trade_journal.csv
```

編輯 `config.yaml` 填入個人 `finmind_api_token`（選填）與 Gemini 設定後啟動：

```bash
# 啟動 Web 戰情室（預設監聽 0.0.0.0:8000，支援 Wi-Fi 區網手機同步）
python run_ui.py
# 或直接雙擊 start_ui.bat
```

常用 CLI 模式：
```bash
python main.py --mode hunter    # 執行趨勢嗅探掃描與報告產出
python main.py --mode monitor   # 執行持股防呆與紅燈警戒檢查
python main.py --mode sync      # 同步全市場最新行情、法人與月營收
python main.py --mode log       # 記錄進出場交易日誌
```

---

## 📂 專案結構

```text
├── main.py                      # CLI 入口（hunter / monitor / sync / log）
├── run_ui.py                    # 桌面 FastAPI 戰情室啟動腳本
├── run_scheduled.py             # Windows 本機排程執行入口
├── themes.yaml                  # 12 大題材族群與成分股定義（可自訂）
├── config.example.yaml          # 設定檔範本（請複製為 config.yaml）
├── src/
│   ├── ai/                      # 多後端 AI 客戶端（Gemini ADC / Ollama / llama.cpp）
│   ├── data_sources/            # TWSE / TPEx / FinMind / Yahoo / Fed 利率 / 預熱
│   ├── strategy/                # 趨勢嗅探、類股資金流、大盤燈號與持股防守監控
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

## 📱 Android 原生 App

- **雙向維護**：與電腦共用純 Python 核心，改版重編即同步。
- **120Hz 暗黑介面與互動圖表**：專為 Galaxy S24 / One UI 8.5 打造（通過 Android 16 16 KB 分頁對齊），支援原生 Canvas 還原日 K 線（雙指縮放、長按查價）與股價 × 月營收雙軸圖。
- **手機獨立運作與加密憑證**：支援全市場盤後一鍵更新（價量、法人、月營收、PTT／新聞、Fed 利率）；敏感金鑰與 Gemini ADC 憑證由 Android Keystore AES-256-GCM 硬體加密保存，4G/5G 隨時可呼叫 Gemini 4 聯網查證。
- **18:00 雙重自動排程與防洗版通知**：以三星日常行程 18:00 為主觸發、App 精準鬧鐘 18:15 備案補跑（含斷網／開機補跑與每日防重複鎖）；主線總分新突破 ≥ 85 分通知、跌破 < 80 分警告（門檻可於 App 內修改），切回 App 自動刷新最新畫面。

**編譯與部署（需 JDK 21、Android SDK 36.1、Python 3.12）**：
```bat
cd android
echo sdk.dir=C:\\Users\\YOUR_NAME\\AppData\\Local\\Android\\Sdk > local.properties
deploy_to_s24.bat
```

首次開啟可於「同步」頁輸入電腦區網位址與 6 位數 PIN，3 秒同步 651 檔快取、持股與加密憑證；之後即可脫離電腦獨立運作。

---

## 📄 免責聲明

本專案僅供個人量化研究、技術交流與交易紀律紀錄使用，**不串接任何券商下單 API，亦不構成任何形式之投資建議或買賣邀約**。歷史回測績效不代表未來獲利保證，股市投資具價格波動與本金虧損風險，請審慎評估並自負盈虧。
