package com.tw4d.tracker.viewmodel

import android.app.Application
import android.content.Context
import android.os.PowerManager
import androidx.lifecycle.AndroidViewModel
import androidx.lifecycle.viewModelScope
import com.tw4d.tracker.data.DesktopSyncClient
import com.tw4d.tracker.data.PythonBridge
import com.tw4d.tracker.data.SecureVault
import com.tw4d.tracker.scheduler.AlarmScheduler
import com.tw4d.tracker.scheduler.NotificationHelper
import com.tw4d.tracker.scheduler.SchedulePrefs
import com.tw4d.tracker.scheduler.SyncOrchestrator
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.flow.update
import kotlinx.coroutines.launch
import org.json.JSONArray
import org.json.JSONObject

data class AppUiState(
    val activeTab: Int = 0,
    val isBooting: Boolean = true,
    val busyMessage: String? = null,
    val bannerMessage: String? = null,
    val bannerIsError: Boolean = false,

    val dashboard: JSONObject? = null,
    val hunter: JSONObject? = null,
    val portfolio: JSONObject? = null,
    val screener: JSONObject? = null,
    val backtestResult: JSONObject? = null,
    val isRunningBacktest: Boolean = false,

    // 個股全螢幕詳情彈窗
    val selectedTicker: String? = null,
    val stockCheckup: JSONObject? = null,
    val isLoadingCheckup: Boolean = false,

    // 全市場即時搜尋
    val isSearchOpen: Boolean = false,
    val searchQuery: String = "",
    val searchResults: JSONArray = JSONArray(),

    // 設定與同步狀態
    val syncUrl: String = "",
    val syncPin: String = "",
    val lastSyncTime: String = "尚未同步",
    val geminiModel: String = "gemini-4-neon",
    val geminiProjectId: String = "",
    val hasFinmindToken: Boolean = false,
    val adcReady: Boolean = false,
    val stocks240d: Int = 0,
    val latestPriceDate: String = "N/A",

    // 每日一條龍 AI 自動排程狀態（主：三星日常行程 18:00｜備案：App 精準鬧鐘 18:15）
    val aiBackupEnabled: Boolean = true,
    val includeWeekends: Boolean = false,
    val nextBackupLabel: String = "",
    val lastAiLog: String = "尚未自動執行",
    val lastLanLog: String = "尚未自動執行",
    val notifyHighScore: Int = 85,
    val notifyLowScore: Int = 80,
    val alertedThemes: List<String> = emptyList(),
    val hasNotifPerm: Boolean = false,
    val canExactAlarm: Boolean = false,
    val isBatteryUnrestricted: Boolean = false,
)

class AppViewModel(application: Application) : AndroidViewModel(application) {
    val vault = SecureVault(application)
    val bridge = PythonBridge(application, vault)
    val syncClient = DesktopSyncClient(bridge, vault)
    val schedulePrefs = SchedulePrefs(application)

    private val _state = MutableStateFlow(
        AppUiState(
            syncUrl = vault.syncHostUrl,
            syncPin = vault.syncPin,
            lastSyncTime = vault.lastSyncTime,
            geminiModel = vault.geminiModel,
            geminiProjectId = vault.geminiProjectId,
            hasFinmindToken = vault.finmindToken.isNotBlank(),
            adcReady = vault.adcJson.isNotBlank(),
        )
    )
    val state: StateFlow<AppUiState> = _state.asStateFlow()

    init {
        bootApp()
        refreshScheduleStatus()
    }

    private var lastObservedStamp: String = ""

    private fun computeDataStamp(): String {
        val home = bridge.homeDir
        val snapM = java.io.File(home, "data/trend_hunter_snapshot.json").lastModified()
        val dbM = java.io.File(home, "data/tw4d_cache.db").lastModified()
        return "$snapM|$dbM|${schedulePrefs.lastAiLog}"
    }

    /**
     * 切回前景（ON_RESUME）時呼叫：若背景排程曾更新過資料庫或快照，自動無縫刷新所有頁面。
     */
    fun refreshIfBackgroundUpdated() {
        refreshScheduleStatus()
        val cur = computeDataStamp()
        if (lastObservedStamp.isNotEmpty() && cur != lastObservedStamp && _state.value.busyMessage == null) {
            loadDashboard()
            loadHunter()
            loadPortfolio()
            if (_state.value.screener != null) loadScreener()
        }
        lastObservedStamp = cur
    }

    fun resetTodayAiLock() {
        schedulePrefs.resetTodayAiLock()
        refreshScheduleStatus()
        showBanner("✅ 已重置今日防重複鎖，今晚 18:00 將可再次正式執行")
    }

    fun refreshScheduleStatus() {
        val ctx = getApplication<Application>()
        val pm = ctx.getSystemService(Context.POWER_SERVICE) as PowerManager
        val ignoring = pm.isIgnoringBatteryOptimizations(ctx.packageName)
        _state.update {
            it.copy(
                aiBackupEnabled = schedulePrefs.aiBackupEnabled,
                includeWeekends = schedulePrefs.includeWeekends,
                nextBackupLabel = AlarmScheduler.nextBackupLabel(ctx),
                lastAiLog = schedulePrefs.lastAiLog,
                lastLanLog = schedulePrefs.lastLanLog,
                notifyHighScore = schedulePrefs.notifyHighScore,
                notifyLowScore = schedulePrefs.notifyLowScore,
                alertedThemes = schedulePrefs.getAlertedThemes().sorted(),
                hasNotifPerm = NotificationHelper.hasNotificationPermission(ctx),
                canExactAlarm = AlarmScheduler.canScheduleExact(ctx),
                isBatteryUnrestricted = ignoring,
            )
        }
    }

    fun setAiBackupEnabled(enabled: Boolean) {
        val ctx = getApplication<Application>()
        schedulePrefs.aiBackupEnabled = enabled
        AlarmScheduler.rescheduleAll(ctx)
        refreshScheduleStatus()
        showBanner(if (enabled) "✅ 已啟用每日 18:15 AI 一條龍備案補跑鬧鐘" else "已關閉每日備案補跑鬧鐘")
    }

    fun setIncludeWeekends(enabled: Boolean) {
        val ctx = getApplication<Application>()
        schedulePrefs.includeWeekends = enabled
        AlarmScheduler.rescheduleAll(ctx)
        refreshScheduleStatus()
        showBanner(if (enabled) "已改為每天（含週六、日）18:15 備案補跑" else "已改為僅交易日（週一～五）18:15 備案補跑")
    }

    fun saveScoreThresholds(high: Int, low: Int) {
        if (high !in 1..100 || low !in 0..99) {
            showBanner("分數門檻須介於 0 ～ 100 之間", isError = true)
            return
        }
        if (low >= high) {
            showBanner("轉弱警告門檻（$low）必須小於高分通知門檻（$high）", isError = true)
            return
        }
        schedulePrefs.notifyHighScore = high
        schedulePrefs.notifyLowScore = low
        refreshScheduleStatus()
        showBanner("✅ 已更新通知門檻：≥ $high 分通知突破｜< $low 分發出轉弱警告")
    }

    fun clearAlertedThemes() {
        schedulePrefs.clearAlertedThemes()
        refreshScheduleStatus()
        showBanner("已清除高分主線通知記憶，下次跑完若 ≥ ${schedulePrefs.notifyHighScore} 分會重新通知")
    }

    fun sendTestNotification() {
        val ctx = getApplication<Application>()
        val h = schedulePrefs.notifyHighScore
        val l = schedulePrefs.notifyLowScore
        NotificationHelper.notifySummary(
            ctx,
            NotificationHelper.ID_TEST,
            "🔥 測試通知｜門檻 ≥ ${h} 分通知／< ${l} 分警告",
            "每日 18:00 一條龍 AI 查證完成後，僅在新主線突破 ${h} 分或原本強勢主線跌破 ${l} 分時提醒您，其餘靜音不打擾。",
            openTab = 1
        )
        showBanner("已發送測試通知，請確認手機狀態列！")
    }

    fun selectTab(index: Int) {
        _state.update { it.copy(activeTab = index) }
        when (index) {
            0 -> if (_state.value.dashboard == null) loadDashboard()
            1 -> if (_state.value.hunter == null) loadHunter()
            2 -> loadPortfolio()
            3 -> if (_state.value.screener == null) loadScreener()
            4 -> refreshScheduleStatus()
        }
    }

    fun clearBanner() {
        _state.update { it.copy(bannerMessage = null) }
    }

    private fun showBanner(msg: String, isError: Boolean = false) {
        _state.update { it.copy(bannerMessage = msg, bannerIsError = isError) }
    }

    private fun bootApp() {
        viewModelScope.launch {
            _state.update { it.copy(isBooting = true) }
            val init = bridge.ensureInitialized(false)
            val initData = init.optJSONObject("data")
            _state.update {
                it.copy(
                    stocks240d = initData?.optInt("stocks_240d", 0) ?: 0,
                    latestPriceDate = initData?.optString("latest_price_date", "N/A") ?: "N/A",
                    adcReady = initData?.optBoolean("adc_ready", vault.adcJson.isNotBlank()) ?: false,
                    hasFinmindToken = initData?.optBoolean("has_finmind_token", vault.finmindToken.isNotBlank()) ?: false,
                )
            }
            val dash = bridge.getDashboard()
            val hunter = bridge.getTrendHunter()
            val port = bridge.getPortfolio()
            _state.update {
                it.copy(
                    isBooting = false,
                    dashboard = dash.optJSONObject("data"),
                    hunter = hunter.optJSONObject("data"),
                    portfolio = port.optJSONObject("data"),
                )
            }
        }
    }

    fun loadDashboard() {
        viewModelScope.launch {
            val res = bridge.getDashboard()
            if (res.optBoolean("ok")) {
                val d = res.optJSONObject("data")
                val db = d?.optJSONObject("db_status")
                _state.update {
                    it.copy(
                        dashboard = d,
                        stocks240d = db?.optInt("stocks_240d", it.stocks240d) ?: it.stocks240d,
                        latestPriceDate = db?.optString("latest_price_date", it.latestPriceDate) ?: it.latestPriceDate,
                        adcReady = d?.optBoolean("adc_ready", it.adcReady) ?: it.adcReady,
                    )
                }
                lastObservedStamp = computeDataStamp()
            } else {
                val err = res.optString("detail", res.optString("error", "載入戰情失敗"))
                showBanner("戰情載入異常：$err", isError = true)
            }
        }
    }

    fun loadHunter() {
        viewModelScope.launch {
            val res = bridge.getTrendHunter()
            if (res.optBoolean("ok")) {
                _state.update { it.copy(hunter = res.optJSONObject("data")) }
            }
        }
    }

    fun loadPortfolio() {
        viewModelScope.launch {
            val res = bridge.getPortfolio()
            if (res.optBoolean("ok")) {
                _state.update { it.copy(portfolio = res.optJSONObject("data")) }
            }
        }
    }

    fun loadScreener(force: Boolean = false) {
        viewModelScope.launch {
            if (force) _state.update { it.copy(busyMessage = "正在掃描 Top 5 月換股與雙軌候選...") }
            val res = bridge.getScreener()
            if (res.optBoolean("ok")) {
                _state.update { it.copy(screener = res.optJSONObject("data"), busyMessage = null) }
            } else {
                _state.update { it.copy(busyMessage = null) }
                showBanner(res.optString("error", "載入選股失敗"), isError = true)
            }
        }
    }

    fun quickRefreshQuotes() {
        viewModelScope.launch {
            _state.update { it.copy(busyMessage = "📱 手機獨立全市場更新中（收盤價＋法人＋月營收＋PTT／新聞＋趨勢獵人，約 15–25 秒）...") }
            val res = bridge.runStandaloneDailySync(
                includeRevenue = true,
                includeNews = true,
                rebuildHunter = true,
            )
            if (res.optBoolean("ok")) {
                val d = res.optJSONObject("data")
                val dt = d?.optString("latest_price_date", "") ?: ""
                val awake = d?.optInt("awake_count", 0) ?: 0
                val redCnt = d?.optInt("red_leaders_count", 0) ?: 0
                loadDashboard()
                loadHunter()
                loadPortfolio()
                loadScreener()
                _state.update { it.copy(busyMessage = null) }
                showBanner("✅ 手機獨立更新完成（$dt｜甦醒 $awake 檔｜抗跌池 $redCnt 檔）")
            } else {
                _state.update { it.copy(busyMessage = null) }
                showBanner(res.optString("error", "手機獨立全市場更新失敗"), isError = true)
            }
        }
    }

    fun refreshTrendHunter(forceUs: Boolean = true, runAi: Boolean = false) {
        viewModelScope.launch {
            val msg = if (runAi) {
                "📱 一條龍更新中：先抓全市場最新盤後、新聞與美股雷達 → 再交給 ${vault.geminiModel} 聯網深度查證（約 60–110 秒）..."
            } else {
                "📱 正在獨立抓取全市場最新盤後、美股對標與甦醒雷達（約 15–25 秒）..."
            }
            _state.update { it.copy(busyMessage = msg) }
            val res = bridge.refreshTrendHunter(
                forceUs = true,
                runAi = runAi,
                model = vault.geminiModel,
                syncMarketFirst = true
            )
            if (res.optBoolean("ok")) {
                val snap = res.optJSONObject("data")
                val aiErr = snap?.optString("ai_last_error", "") ?: ""
                _state.update { it.copy(hunter = snap, busyMessage = null) }
                loadDashboard()
                loadPortfolio()
                loadScreener()
                if (runAi && aiErr.isNotBlank()) {
                    showBanner("最新全市場與雷達已更新，但 AI 查證失敗（已保留舊備忘錄）：$aiErr", isError = true)
                } else if (runAi) {
                    val cards = snap?.optJSONArray("theme_cards")
                    val eval = SyncOrchestrator.processThemeScoreNotifications(getApplication(), cards, "手動執行")
                    val note = buildString {
                        append(vault.geminiModel)
                        if (eval.newlyTriggered.isNotEmpty()) append("｜突破${eval.newlyTriggered.size}")
                        if (eval.droppedBelow.isNotEmpty()) append("｜警告${eval.droppedBelow.size}")
                    }
                    schedulePrefs.markAiSuccess("手動執行", note)
                    refreshScheduleStatus()
                    showBanner("✅ 最新全市場＋雷達＋AI 聯網深度查證全部完成！")
                } else {
                    showBanner("✅ 全市場盤後、美股對標與趨勢獵人已獨立更新完成")
                }
            } else {
                _state.update { it.copy(busyMessage = null) }
                val err = res.optString("error", "更新趨勢獵人失敗")
                val det = res.optString("detail", "")
                showBanner(if (det.isNotBlank()) "$err：$det" else err, isError = true)
            }
        }
    }

    fun openStock(ticker: String, fetchIfMissing: Boolean = false) {
        val code = ticker.trim()
        if (code.isEmpty()) return
        _state.update {
            it.copy(
                selectedTicker = code,
                isLoadingCheckup = true,
                isSearchOpen = false,
            )
        }
        viewModelScope.launch {
            val res = bridge.getStockCheckup(code, fetchIfMissing = fetchIfMissing)
            if (res.optBoolean("ok")) {
                _state.update {
                    it.copy(
                        stockCheckup = res.optJSONObject("data"),
                        isLoadingCheckup = false,
                    )
                }
            } else {
                _state.update { it.copy(isLoadingCheckup = false) }
                showBanner(res.optString("error", "查詢個股失敗"), isError = true)
            }
        }
    }

    fun closeStockDetail() {
        _state.update { it.copy(selectedTicker = null, stockCheckup = null, isLoadingCheckup = false) }
    }

    fun toggleWatchlist(ticker: String, name: String = "", price: Double = 0.0) {
        viewModelScope.launch {
            val res = bridge.toggleWatchlist(ticker, name, price)
            if (res.optBoolean("ok")) {
                val added = res.optJSONObject("data")?.optBoolean("in_watchlist", false) ?: false
                showBanner(if (added) "已加入自選追蹤：$ticker $name" else "已移除自選：$ticker")
                loadPortfolio()
                if (_state.value.selectedTicker == ticker) {
                    openStock(ticker, fetchIfMissing = false)
                }
            }
        }
    }

    fun addOrUpdateHolding(
        ticker: String,
        name: String,
        track: String,
        avgCost: Double,
        breakoutLow: Double,
        stage: Int,
        reason: String,
    ) {
        viewModelScope.launch {
            val payload = JSONObject()
                .put("ticker", ticker)
                .put("name", name)
                .put("track", track)
                .put("avg_cost", avgCost)
                .put("breakout_low", breakoutLow)
                .put("stage", stage)
                .put("entry_reason", reason)
                .toString()
            val res = bridge.addOrUpdateHolding(payload)
            if (res.optBoolean("ok")) {
                showBanner("已儲存持股：$ticker（H3 防守監控已啟用）")
                loadPortfolio()
                loadDashboard()
            } else {
                showBanner(res.optString("error", "儲存持股失敗"), isError = true)
            }
        }
    }

    fun closeHolding(ticker: String, exitPrice: Double, trigger: String, notes: String) {
        viewModelScope.launch {
            val res = bridge.closeHolding(ticker, exitPrice, trigger, notes)
            if (res.optBoolean("ok")) {
                showBanner("已平倉結算 $ticker 並歸檔至歷史交易紀錄")
                loadPortfolio()
                loadDashboard()
            } else {
                showBanner(res.optString("error", "平倉失敗"), isError = true)
            }
        }
    }

    fun deleteHolding(ticker: String) {
        viewModelScope.launch {
            val res = bridge.deleteHolding(ticker)
            if (res.optBoolean("ok")) {
                showBanner("已從持股清單移除 $ticker")
                loadPortfolio()
                loadDashboard()
            }
        }
    }

    fun runBacktest(ticker: String, startDate: String) {
        viewModelScope.launch {
            _state.update { it.copy(isRunningBacktest = true, backtestResult = null) }
            val res = bridge.runSingleBacktest(ticker, startDate, "", false)
            if (res.optBoolean("ok")) {
                _state.update { it.copy(isRunningBacktest = false, backtestResult = res.optJSONObject("data")) }
            } else {
                _state.update { it.copy(isRunningBacktest = false) }
                showBanner(res.optString("error", "回測失敗"), isError = true)
            }
        }
    }

    fun setSearchOpen(open: Boolean) {
        _state.update { it.copy(isSearchOpen = open, searchQuery = if (!open) "" else it.searchQuery) }
    }

    fun onSearchQueryChange(q: String) {
        _state.update { it.copy(searchQuery = q) }
        if (q.trim().isEmpty()) {
            _state.update { it.copy(searchResults = JSONArray()) }
            return
        }
        viewModelScope.launch {
            val res = bridge.searchStocks(q.trim())
            if (res.optBoolean("ok")) {
                _state.update { it.copy(searchResults = res.optJSONArray("data") ?: JSONArray()) }
            }
        }
    }

    fun pingDesktop(url: String) {
        viewModelScope.launch {
            _state.update { it.copy(busyMessage = "正在連線家中電腦伺服器...") }
            val res = syncClient.pingDesktop(url)
            _state.update { it.copy(busyMessage = null) }
            if (res.optBoolean("ok")) {
                val n = res.optInt("stocks_240d", 0)
                val mb = res.optDouble("db_size_mb", 0.0)
                val adc = if (res.optBoolean("adc_available")) "含 Gemini 憑證" else "無 ADC 憑證"
                showBanner("連線成功！電腦快取 $n 檔（${String.format("%.1f", mb)} MB｜$adc）")
            } else {
                showBanner(res.optString("error", "無法連線至電腦"), isError = true)
            }
        }
    }

    fun syncWithDesktop(
        url: String,
        pin: String,
        downloadDb: Boolean,
        includeFinmind: Boolean,
        includeAdc: Boolean,
    ) {
        viewModelScope.launch {
            _state.update { it.copy(busyMessage = "準備與電腦雙向同步...") }
            val res = syncClient.syncWithDesktop(
                rawUrl = url,
                pin = pin,
                downloadDb = downloadDb,
                includeFinmind = includeFinmind,
                includeAdc = includeAdc,
                onProgress = { step -> _state.update { it.copy(busyMessage = step) } }
            )
            _state.update {
                it.copy(
                    busyMessage = null,
                    syncUrl = vault.syncHostUrl,
                    syncPin = vault.syncPin,
                    lastSyncTime = vault.lastSyncTime,
                    geminiModel = vault.geminiModel,
                    geminiProjectId = vault.geminiProjectId,
                    hasFinmindToken = vault.finmindToken.isNotBlank(),
                    adcReady = vault.adcJson.isNotBlank(),
                )
            }
            if (res.ok) {
                loadDashboard()
                loadHunter()
                loadPortfolio()
                loadScreener()
                showBanner(res.message)
            } else {
                showBanner(res.message, isError = true)
            }
        }
    }

    fun saveSettings(finmindToken: String?, adcJson: String?, geminiModel: String, geminiProjectId: String? = null) {
        viewModelScope.launch {
            if (finmindToken != null && finmindToken.isNotBlank()) {
                vault.finmindToken = finmindToken
            }
            if (adcJson != null && adcJson.isNotBlank()) {
                vault.adcJson = adcJson
            }
            if (geminiProjectId != null) {
                vault.geminiProjectId = geminiProjectId.trim()
            }
            vault.geminiModel = geminiModel
            val init = bridge.ensureInitialized(force = true)
            val initData = init.optJSONObject("data")
            _state.update {
                it.copy(
                    geminiModel = vault.geminiModel,
                    geminiProjectId = vault.geminiProjectId,
                    hasFinmindToken = vault.finmindToken.isNotBlank(),
                    adcReady = initData?.optBoolean("adc_ready", vault.adcJson.isNotBlank()) ?: false,
                )
            }
            showBanner("設定已硬體加密儲存（模型：${vault.geminiModel}）")
        }
    }

    fun testGemini() {
        viewModelScope.launch {
            _state.update { it.copy(busyMessage = "正在測試手機直連 Gemini 4（${vault.geminiModel}）...") }
            val res = bridge.testGeminiConnection(vault.adcJson, vault.geminiModel)
            _state.update { it.copy(busyMessage = null) }
            if (res.optBoolean("ok")) {
                val d = res.optJSONObject("data")
                val ok = d?.optBoolean("connected", false) ?: false
                val msg = d?.optString("message", "") ?: ""
                showBanner(if (ok) "✅ Gemini 4 連線成功：$msg" else "❌ 連線失敗：$msg", isError = !ok)
            } else {
                showBanner(res.optString("error", "測試 Gemini 失敗"), isError = true)
            }
        }
    }
}
