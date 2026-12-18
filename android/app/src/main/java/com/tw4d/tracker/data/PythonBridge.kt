package com.tw4d.tracker.data

import android.content.Context
import com.chaquo.python.PyObject
import com.chaquo.python.Python
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.sync.Mutex
import kotlinx.coroutines.sync.withLock
import kotlinx.coroutines.withContext
import org.json.JSONObject
import java.io.File

/**
 * 執行緒安全的 Chaquopy Python 橋接器：
 * 所有 Python 呼叫皆於 Dispatchers.IO 序列化執行，永不阻塞主執行緒 120Hz UI。
 */
class PythonBridge(
    private val context: Context,
    private val vault: SecureVault,
) {
    private val mutex = Mutex()
    @Volatile
    private var initialized = false

    val homeDir: File
        get() = File(context.filesDir, "tw4d_home").apply { mkdirs() }

    private fun module(): PyObject = Python.getInstance().getModule("src.mobile_bridge")

    private fun readDefaultThemesAsset(): String {
        return try {
            context.assets.open("default_themes.yaml").bufferedReader(Charsets.UTF_8).use { it.readText() }
        } catch (_: Exception) {
            ""
        }
    }

    suspend fun ensureInitialized(force: Boolean = false): JSONObject = withContext(Dispatchers.IO) {
        mutex.withLock {
            if (initialized && !force) {
                return@withLock JSONObject().put("ok", true)
            }
            val raw = module().callAttr(
                "init_mobile_env",
                homeDir.absolutePath,
                vault.finmindToken,
                vault.adcJson,
                vault.geminiModel,
                readDefaultThemesAsset(),
                vault.geminiProjectId
            ).toString()
            val obj = JSONObject(raw)
            if (obj.optBoolean("ok", false)) {
                initialized = true
            }
            obj
        }
    }

    private suspend fun callJson(fnName: String, vararg args: Any?): JSONObject = withContext(Dispatchers.IO) {
        if (!initialized) {
            ensureInitialized(false)
        }
        mutex.withLock {
            try {
                val raw = module().callAttr(fnName, *args).toString()
                JSONObject(raw)
            } catch (e: Exception) {
                JSONObject()
                    .put("ok", false)
                    .put("error", "呼叫 Python 核心失敗：$fnName")
                    .put("detail", e.message ?: e.javaClass.simpleName)
            }
        }
    }

    suspend fun getDashboard(): JSONObject = callJson("get_dashboard")
    suspend fun getTrendHunter(): JSONObject = callJson("get_trend_hunter")
    suspend fun refreshTrendHunter(
        forceUs: Boolean = true,
        runAi: Boolean = false,
        model: String = "",
        syncMarketFirst: Boolean = false,
    ): JSONObject = callJson("refresh_trend_hunter", forceUs, runAi, model, syncMarketFirst)

    suspend fun runStandaloneDailySync(
        includeRevenue: Boolean = true,
        includeNews: Boolean = true,
        rebuildHunter: Boolean = true,
    ): JSONObject = callJson("run_standalone_daily_sync", includeRevenue, includeNews, rebuildHunter)

    suspend fun getPortfolio(): JSONObject = callJson("get_portfolio")
    suspend fun addOrUpdateHolding(payloadJson: String): JSONObject =
        callJson("add_or_update_holding", payloadJson)
    suspend fun closeHolding(ticker: String, exitPrice: Double, trigger: String, notes: String): JSONObject =
        callJson("close_holding", ticker, exitPrice, trigger, notes)
    suspend fun deleteHolding(ticker: String): JSONObject = callJson("delete_holding", ticker)
    suspend fun toggleWatchlist(ticker: String, name: String = "", price: Double = 0.0): JSONObject =
        callJson("toggle_watchlist", ticker, name, price)

    suspend fun getStockCheckup(ticker: String, fetchIfMissing: Boolean = false): JSONObject =
        callJson("get_stock_checkup", ticker, fetchIfMissing)

    suspend fun getScreener(): JSONObject = callJson("get_screener")
    suspend fun runSingleBacktest(
        ticker: String,
        startDate: String = "2023-01-01",
        endDate: String = "",
        forceRefresh: Boolean = false
    ): JSONObject = callJson("run_single_backtest", ticker, startDate, endDate, forceRefresh)

    suspend fun searchStocks(query: String): JSONObject = callJson("search_stocks", query, 25)
    suspend fun quickRefreshLiveQuotes(): JSONObject = callJson("quick_refresh_live_quotes")
    suspend fun testGeminiConnection(adcJson: String, model: String): JSONObject =
        callJson("test_gemini_connection", adcJson, model)
}
