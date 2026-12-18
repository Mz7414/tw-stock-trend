package com.tw4d.tracker.data

import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.withContext
import okhttp3.MediaType.Companion.toMediaType
import okhttp3.OkHttpClient
import okhttp3.Request
import okhttp3.RequestBody.Companion.toRequestBody
import org.json.JSONArray
import org.json.JSONObject
import java.io.BufferedOutputStream
import java.io.File
import java.io.FileOutputStream
import java.net.InetAddress
import java.net.URI
import java.text.SimpleDateFormat
import java.util.Date
import java.util.Locale
import java.util.concurrent.TimeUnit
import java.util.zip.GZIPInputStream

data class SyncResult(
    val ok: Boolean,
    val message: String,
    val stocks240d: Int = 0,
    val positionsCount: Int = 0,
    val adcImported: Boolean = false,
)

/**
 * 家中 Wi-Fi 區網雙向同步客戶端（OkHttp）：
 * - 嚴格校驗明文 HTTP 僅限私有區網 IP（RFC1918），外部連線強制 HTTPS
 * - 以原子暫存檔解壓 651 檔 SQLite 資料庫，避免斷線損毀
 * - 支援一次性將電腦 Gemini ADC 憑證匯入 Android Keystore 硬體加密區
 */
class DesktopSyncClient(
    private val bridge: PythonBridge,
    private val vault: SecureVault,
) {
    private val client = OkHttpClient.Builder()
        .connectTimeout(8, TimeUnit.SECONDS)
        .readTimeout(60, TimeUnit.SECONDS)
        .writeTimeout(30, TimeUnit.SECONDS)
        .build()

    private fun validateBaseUrl(rawUrl: String): String {
        val clean = rawUrl.trim().trimEnd('/')
        if (clean.isEmpty()) throw IllegalArgumentException("請輸入電腦區網位址（例如 http://192.168.1.105:8000）")
        val uri = URI(clean)
        val scheme = uri.scheme?.lowercase() ?: ""
        val host = uri.host ?: throw IllegalArgumentException("網址格式無效：$clean")
        if (scheme == "http") {
            val addr = InetAddress.getByName(host)
            val isLan = addr.isLoopbackAddress || addr.isSiteLocalAddress || addr.isLinkLocalAddress
            if (!isLan) {
                throw SecurityException("安全防護：明文 HTTP 僅限家中私有區網位址（192.168.x.x / 10.x.x.x），外部網路請使用 HTTPS")
            }
        } else if (scheme != "https") {
            throw IllegalArgumentException("僅支援 http://（區網）或 https://")
        }
        return clean
    }

    suspend fun pingDesktop(rawUrl: String): JSONObject = withContext(Dispatchers.IO) {
        try {
            val base = validateBaseUrl(rawUrl)
            val req = Request.Builder().url("$base/api/mobile/sync/info").get().build()
            client.newCall(req).execute().use { resp ->
                val body = resp.body?.string().orEmpty()
                if (!resp.isSuccessful) {
                    return@withContext JSONObject().put("ok", false).put("error", "連線失敗（HTTP ${resp.code}）")
                }
                JSONObject(body)
            }
        } catch (e: Exception) {
            JSONObject().put("ok", false).put("error", e.message ?: "無法連線至電腦伺服器")
        }
    }

    suspend fun syncWithDesktop(
        rawUrl: String,
        pin: String,
        downloadDb: Boolean = true,
        includeFinmind: Boolean = true,
        includeAdc: Boolean = false,
        onProgress: (String) -> Unit = {},
    ): SyncResult = withContext(Dispatchers.IO) {
        try {
            val base = validateBaseUrl(rawUrl)
            val cleanPin = pin.trim()
            if (cleanPin.length < 4) {
                return@withContext SyncResult(false, "請輸入電腦端顯示的 6 位數配對碼 PIN")
            }

            val home = bridge.homeDir
            File(home, "data").mkdirs()

            // 1. 讀取手機端現有持股與自選
            onProgress("正在雙向比對持股、自選與 AI 備忘錄...")
            val localPositions = readPositionsArray(File(home, "portfolio.json"))
            val localWatchlist = readWatchlistArray(File(home, "watchlist.json"))

            val payload = JSONObject()
                .put("positions", localPositions)
                .put("watchlist", localWatchlist)
                .put("journal", JSONArray())
                .put("include_finmind_token", includeFinmind)
                .put("include_adc", includeAdc)

            val stateReq = Request.Builder()
                .url("$base/api/mobile/sync/state")
                .header("X-Sync-Pin", cleanPin)
                .post(payload.toString().toRequestBody("application/json; charset=utf-8".toMediaType()))
                .build()

            val stateJson: JSONObject = client.newCall(stateReq).execute().use { resp ->
                val body = resp.body?.string().orEmpty()
                if (resp.code == 401) {
                    return@withContext SyncResult(false, "配對碼 PIN 錯誤，請確認電腦端顯示的 6 位數字")
                }
                if (!resp.isSuccessful) {
                    return@withContext SyncResult(false, "狀態同步失敗（HTTP ${resp.code}）")
                }
                JSONObject(body)
            }

            // 2. 寫回合併後的檔案至手機私有目錄（與桌面版一致採用標準 JSON 陣列 []）
            val mergedPos = stateJson.optJSONArray("positions") ?: JSONArray()
            File(home, "portfolio.json").writeText(
                mergedPos.toString(2),
                Charsets.UTF_8
            )

            val mergedWl = stateJson.optJSONArray("watchlist") ?: JSONArray()
            File(home, "watchlist.json").writeText(
                mergedWl.toString(2),
                Charsets.UTF_8
            )

            val snapObj = stateJson.optJSONObject("hunter_snapshot")
            if (snapObj != null && snapObj.length() > 0) {
                File(home, "data/trend_hunter_snapshot.json").writeText(snapObj.toString(), Charsets.UTF_8)
            }

            val themesYaml = stateJson.optString("themes_yaml", "")
            if (themesYaml.isNotBlank()) {
                File(home, "themes.yaml").writeText(themesYaml, Charsets.UTF_8)
            }

            val model = stateJson.optString("gemini_model", "")
            if (model.isNotBlank()) {
                vault.geminiModel = model
            }

            val projectId = stateJson.optString("gemini_project_id", "")
            if (projectId.isNotBlank()) {
                vault.geminiProjectId = projectId
            }

            if (includeFinmind) {
                val tk = stateJson.optString("finmind_token", "")
                if (tk.isNotBlank()) vault.finmindToken = tk
            }

            var adcImported = false
            if (includeAdc) {
                val adc = stateJson.optString("adc_json", "")
                if (adc.isNotBlank() && adc.contains("refresh_token")) {
                    vault.adcJson = adc
                    adcImported = true
                }
            }

            // 3. 下載並原子替換 651 檔 SQLite 快取
            if (downloadDb) {
                onProgress("正在下載 651 檔完整日 K、營收與官方還原快取...")
                val dbReq = Request.Builder()
                    .url("$base/api/mobile/sync/db.gz")
                    .header("X-Sync-Pin", cleanPin)
                    .get()
                    .build()

                val targetDb = File(home, "data/tw4d_cache.db")
                val tmpDb = File(home, "data/tw4d_cache.db.tmp")
                client.newCall(dbReq).execute().use { resp ->
                    if (!resp.isSuccessful) {
                        return@withContext SyncResult(false, "資料庫下載失敗（HTTP ${resp.code}）")
                    }
                    val input = resp.body?.byteStream()
                        ?: return@withContext SyncResult(false, "電腦端回傳空白資料庫")
                    GZIPInputStream(input).use { gz ->
                        BufferedOutputStream(FileOutputStream(tmpDb), 65536).use { out ->
                            gz.copyTo(out, 65536)
                        }
                    }
                }
                if (tmpDb.exists() && tmpDb.length() > 4096) {
                    // 連同 SQLite WAL / SHM 暫存檔一併清理，避免舊 WAL 覆蓋新庫
                    File(home, "data/tw4d_cache.db-wal").delete()
                    File(home, "data/tw4d_cache.db-shm").delete()
                    File(home, "data/tw4d_cache.db-journal").delete()
                    if (targetDb.exists()) targetDb.delete()
                    tmpDb.renameTo(targetDb)
                }
            }

            // 4. 保存設定並重新載入 Python 核心
            onProgress("正在重新載入本地量化核心...")
            vault.syncHostUrl = base
            vault.syncPin = cleanPin
            vault.lastSyncTime = SimpleDateFormat("yyyy-MM-dd HH:mm", Locale.TAIWAN).format(Date())

            val initRes = bridge.ensureInitialized(force = true)
            val stocks240 = initRes.optJSONObject("data")?.optInt("stocks_240d", 0) ?: 0

            val extra = buildString {
                append("同步完成！本地完整年線股：${stocks240} 檔｜持股 ${mergedPos.length()} 檔")
                if (adcImported) append("｜Gemini 4 憑證已硬體加密匯入")
            }
            SyncResult(
                ok = true,
                message = extra,
                stocks240d = stocks240,
                positionsCount = mergedPos.length(),
                adcImported = adcImported,
            )
        } catch (e: Exception) {
            SyncResult(false, "同步失敗：${e.message ?: e.javaClass.simpleName}")
        }
    }

    private fun readPositionsArray(file: File): JSONArray {
        if (!file.exists()) return JSONArray()
        return try {
            val txt = file.readText(Charsets.UTF_8).trim()
            if (txt.startsWith("[")) JSONArray(txt)
            else JSONObject(txt).optJSONArray("positions") ?: JSONArray()
        } catch (_: Exception) {
            JSONArray()
        }
    }

    private fun readWatchlistArray(file: File): JSONArray {
        if (!file.exists()) return JSONArray()
        return try {
            val txt = file.readText(Charsets.UTF_8).trim()
            if (txt.startsWith("[")) JSONArray(txt)
            else JSONObject(txt).optJSONArray("items") ?: JSONArray()
        } catch (_: Exception) {
            JSONArray()
        }
    }
}
