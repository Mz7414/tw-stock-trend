package com.tw4d.tracker.scheduler

import android.app.ForegroundServiceStartNotAllowedException
import android.app.Service
import android.content.Context
import android.content.Intent
import android.content.pm.ServiceInfo
import android.net.ConnectivityManager
import android.net.NetworkCapabilities
import android.os.Build
import android.os.IBinder
import androidx.core.content.ContextCompat
import androidx.work.Constraints
import androidx.work.CoroutineWorker
import androidx.work.ExistingWorkPolicy
import androidx.work.NetworkType
import androidx.work.OneTimeWorkRequestBuilder
import androidx.work.WorkManager
import androidx.work.WorkerParameters
import androidx.work.workDataOf
import com.chaquo.python.Python
import com.chaquo.python.android.AndroidPlatform
import com.tw4d.tracker.data.DesktopSyncClient
import com.tw4d.tracker.data.PythonBridge
import com.tw4d.tracker.data.SecureVault
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.SupervisorJob
import kotlinx.coroutines.cancel
import kotlinx.coroutines.launch
import org.json.JSONArray

/**
 * 統一任務調度器（每日只跑 1 支：一條龍 AI 聯網深度查證，含全市場最新資料更新＋AI 查證）：
 * - 每日防重複鎖（今天已成功完成就直接略過）＋ 執行中互斥鎖
 * - 主線總分遲滯通知：新突破 >= highScore（預設 85）發突破通知；跌破 < lowScore（預設 80）發警告通知；其餘靜音不打擾
 * - 同步檢查持股 H3 防守預警（高優先級震動通知）
 */
object SyncOrchestrator {
    const val EXTRA_KIND = "task_kind"
    const val EXTRA_SOURCE = "task_source"

    fun isOnline(context: Context): Boolean {
        val cm = context.getSystemService(Context.CONNECTIVITY_SERVICE) as ConnectivityManager
        val net = cm.activeNetwork ?: return false
        val caps = cm.getNetworkCapabilities(net) ?: return false
        return caps.hasCapability(NetworkCapabilities.NET_CAPABILITY_INTERNET) &&
            caps.hasCapability(NetworkCapabilities.NET_CAPABILITY_VALIDATED)
    }

    fun dispatch(context: Context, kind: String, source: String, forceWorkerOnly: Boolean = false) {
        val appCtx = context.applicationContext
        val prefs = SchedulePrefs(appCtx)

        when (kind) {
            TaskKinds.AI_DAILY -> if (prefs.isAiDoneToday()) {
                prefs.markAiSkipped(source, "今日已完成")
                return
            }
            TaskKinds.LAN_SYNC -> if (prefs.isLanSyncInCooldown()) {
                return
            }
        }

        if (SchedulePrefs.isTaskRunning.get()) {
            return
        }

        if (!isOnline(appCtx) || forceWorkerOnly) {
            enqueueCatchUpWorker(appCtx, kind, source)
            return
        }

        val intent = Intent(appCtx, SyncForegroundService::class.java).apply {
            putExtra(EXTRA_KIND, kind)
            putExtra(EXTRA_SOURCE, source)
        }
        try {
            ContextCompat.startForegroundService(appCtx, intent)
        } catch (e: Exception) {
            if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.S && e is ForegroundServiceStartNotAllowedException) {
                enqueueCatchUpWorker(appCtx, kind, "$source(補跑)")
            } else {
                enqueueCatchUpWorker(appCtx, kind, source)
            }
        }
    }

    fun enqueueCatchUpWorker(context: Context, kind: String, source: String) {
        val constraints = Constraints.Builder()
            .setRequiredNetworkType(NetworkType.CONNECTED)
            .build()
        val req = OneTimeWorkRequestBuilder<SyncCatchUpWorker>()
            .setConstraints(constraints)
            .setInputData(workDataOf(EXTRA_KIND to kind, EXTRA_SOURCE to source))
            .build()
        WorkManager.getInstance(context.applicationContext)
            .enqueueUniqueWork("tw4d_catchup_$kind", ExistingWorkPolicy.KEEP, req)
    }

    /**
     * 依最新 theme_cards 執行遲滯門檻比對並視情況發送通知（背景與手動跑皆共用此邏輯）。
     */
    fun processThemeScoreNotifications(context: Context, themeCards: JSONArray?, source: String): ThemeScoreEvalResult {
        val prefs = SchedulePrefs(context)
        val high = prefs.notifyHighScore
        val low = prefs.notifyLowScore
        val eval = prefs.evaluateThemeAlerts(themeCards)

        if (eval.newlyTriggered.isNotEmpty()) {
            val lines = eval.newlyTriggered.joinToString("\n") { (name, score) ->
                "• $name：$score 分（突破 $high 分門檻）"
            }
            NotificationHelper.notifySummary(
                context,
                NotificationHelper.ID_AI_SUMMARY,
                "🔥 強勢主線突破 $high 分！（${eval.newlyTriggered.size} 組）",
                "$lines\n來源：$source｜點擊查看 AI 深度研究備忘錄。",
                openTab = 1
            )
        }

        if (eval.droppedBelow.isNotEmpty()) {
            val lines = eval.droppedBelow.joinToString("\n") { (name, score) ->
                "• $name：$score 分（跌破 $low 分警戒線）"
            }
            NotificationHelper.notifyH3Alert(
                context,
                "⚠️ 主線轉弱警告：跌破 $low 分（${eval.droppedBelow.size} 組）",
                "$lines\n來源：$source｜已移出高分追蹤名單，請檢視持倉強弱。",
                notifId = NotificationHelper.ID_THEME_DROP,
                openTab = 1
            )
        }

        return eval
    }

    suspend fun executeTask(context: Context, kind: String, source: String) {
        val appCtx = context.applicationContext
        val prefs = SchedulePrefs(appCtx)

        when (kind) {
            TaskKinds.AI_DAILY -> if (prefs.isAiDoneToday()) {
                prefs.markAiSkipped(source, "今日已完成")
                return
            }
            TaskKinds.LAN_SYNC -> if (prefs.isLanSyncInCooldown()) {
                return
            }
        }

        if (!SchedulePrefs.isTaskRunning.compareAndSet(false, true)) {
            return
        }

        try {
            if (!Python.isStarted()) {
                Python.start(AndroidPlatform(appCtx))
            }
            val vault = SecureVault(appCtx)
            val bridge = PythonBridge(appCtx, vault)
            bridge.ensureInitialized(false)

            when (kind) {
                TaskKinds.AI_DAILY -> {
                    val res = bridge.refreshTrendHunter(
                        forceUs = true,
                        runAi = true,
                        model = vault.geminiModel,
                        syncMarketFirst = true,
                    )
                    if (res.optBoolean("ok")) {
                        val snap = res.optJSONObject("data")
                        val aiErr = snap?.optString("ai_last_error", "") ?: ""
                        if (aiErr.isNotBlank()) {
                            prefs.markAiFailed(source, aiErr)
                            // AI 失敗不標記今日完成，讓 18:15 備案鬧鐘有機會再補跑一次
                        } else {
                            val cards = snap?.optJSONArray("theme_cards")
                            val eval = processThemeScoreNotifications(appCtx, cards, source)
                            val top = cards?.optJSONObject(0)
                            val topStr = if (top != null) "${top.optString("theme_name")}${top.optInt("total_score")}分" else ""
                            val note = buildString {
                                append(topStr)
                                if (eval.newlyTriggered.isNotEmpty()) append("｜突破${eval.newlyTriggered.size}")
                                if (eval.droppedBelow.isNotEmpty()) append("｜警告${eval.droppedBelow.size}")
                                if (eval.newlyTriggered.isEmpty() && eval.droppedBelow.isEmpty()) append("｜無異動靜音")
                            }
                            prefs.markAiSuccess(source, note.trimStart('｜'))
                            checkAndNotifyH3Alerts(appCtx, bridge)
                        }
                    } else {
                        prefs.markAiFailed(source, res.optString("error", "執行失敗"))
                    }
                }

                TaskKinds.LAN_SYNC -> {
                    val url = vault.syncHostUrl
                    val pin = vault.syncPin
                    if (url.isBlank() || pin.isBlank()) {
                        prefs.markLanSyncResult(source, false, "尚未設定電腦位址或 PIN")
                        return
                    }
                    val syncClient = DesktopSyncClient(bridge, vault)
                    val sr = syncClient.syncWithDesktop(
                        rawUrl = url,
                        pin = pin,
                        downloadDb = false,
                        includeFinmind = false,
                        includeAdc = false,
                    )
                    prefs.markLanSyncResult(source, sr.ok, sr.message)
                }
            }
        } catch (e: Exception) {
            val msg = e.message ?: e.javaClass.simpleName
            when (kind) {
                TaskKinds.AI_DAILY -> prefs.markAiFailed(source, msg)
                TaskKinds.LAN_SYNC -> prefs.markLanSyncResult(source, false, msg)
            }
        } finally {
            SchedulePrefs.isTaskRunning.set(false)
        }
    }

    private suspend fun checkAndNotifyH3Alerts(context: Context, bridge: PythonBridge) {
        val port = bridge.getPortfolio().optJSONObject("data") ?: return
        val positions = port.optJSONArray("positions") ?: return
        val urgent = mutableListOf<String>()
        for (i in 0 until positions.length()) {
            val p = positions.optJSONObject(i) ?: continue
            val sig = p.optString("h_exit_signal", "")
            val redCnt = p.optInt("red_light_count", 0)
            if (sig.contains("確認跌破") || sig.contains("災難") || sig.contains("警戒") || redCnt >= 2) {
                urgent.add("• ${p.optString("ticker")} ${p.optString("name")}：${sig.ifBlank { "高檔紅燈 $redCnt 項" }}")
            }
        }
        if (urgent.isNotEmpty()) {
            NotificationHelper.notifyH3Alert(
                context,
                "🚨 持股 H3 防守預警（${urgent.size} 檔）",
                urgent.joinToString("\n"),
                notifId = NotificationHelper.ID_H3_ALERT,
                openTab = 2
            )
        }
    }
}

class SyncForegroundService : Service() {
    private val scope = CoroutineScope(SupervisorJob() + Dispatchers.IO)

    override fun onBind(intent: Intent?): IBinder? = null

    override fun onStartCommand(intent: Intent?, flags: Int, startId: Int): Int {
        val kind = intent?.getStringExtra(SyncOrchestrator.EXTRA_KIND) ?: TaskKinds.AI_DAILY
        val source = intent?.getStringExtra(SyncOrchestrator.EXTRA_SOURCE) ?: "自動排程"

        val label = if (kind == TaskKinds.LAN_SYNC) {
            "正在與家中電腦雙向同步持股..."
        } else {
            "正在更新全市場最新盤後並呼叫 Gemini 4 聯網查證..."
        }
        val notif = NotificationHelper.buildProgressNotification(this, "趨勢股挑選｜每日 AI 查證", label)
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.Q) {
            startForeground(NotificationHelper.ID_PROGRESS, notif, ServiceInfo.FOREGROUND_SERVICE_TYPE_DATA_SYNC)
        } else {
            startForeground(NotificationHelper.ID_PROGRESS, notif)
        }

        scope.launch {
            try {
                SyncOrchestrator.executeTask(applicationContext, kind, source)
            } finally {
                stopForeground(STOP_FOREGROUND_REMOVE)
                stopSelf(startId)
            }
        }
        return START_NOT_STICKY
    }

    override fun onTimeout(startId: Int, fgsType: Int) {
        stopForeground(STOP_FOREGROUND_REMOVE)
        stopSelf(startId)
    }

    override fun onDestroy() {
        scope.cancel()
        super.onDestroy()
    }
}

class SyncCatchUpWorker(
    appContext: Context,
    params: WorkerParameters,
) : CoroutineWorker(appContext, params) {
    override suspend fun doWork(): Result {
        val kind = inputData.getString(SyncOrchestrator.EXTRA_KIND) ?: TaskKinds.AI_DAILY
        val source = inputData.getString(SyncOrchestrator.EXTRA_SOURCE) ?: "連網補跑"
        SyncOrchestrator.executeTask(applicationContext, kind, source)
        return Result.success()
    }
}
