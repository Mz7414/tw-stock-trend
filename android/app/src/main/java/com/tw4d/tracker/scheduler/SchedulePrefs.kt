package com.tw4d.tracker.scheduler

import android.content.Context
import org.json.JSONArray
import java.text.SimpleDateFormat
import java.time.DayOfWeek
import java.time.LocalDate
import java.time.LocalDateTime
import java.time.ZoneId
import java.util.Date
import java.util.Locale
import java.util.concurrent.atomic.AtomicBoolean

object TaskKinds {
    const val AI_DAILY = "AI_DAILY"
    const val LAN_SYNC = "LAN_SYNC"
}

data class ThemeScoreEvalResult(
    val newlyTriggered: List<Pair<String, Int>>, // 新突破 >= highThreshold
    val droppedBelow: List<Pair<String, Int>>,   // 原在名單內，跌破 < lowThreshold
    val activeThemes: Set<String>,               // 更新後仍在追蹤中的高分主線
)

/**
 * 每日一條龍 AI 排程設定、防重複鎖（以今日日期為鍵）與主線分數遲滯區間（85 進 / 80 出）通知狀態機：
 * - 預設主觸發：三星日常行程 18:00（選「✨ 執行一條龍 AI 深度查證」）
 * - 預設備案補跑：App 精準鬧鐘 18:15（預設週一～五，可切換含週末）
 * - 主線總分 >= highScore（預設 85）且不在名單內 → 發送突破通知並加入名單
 * - 已在名單內且總分 >= lowScore（預設 80）→ 不重複通知（緩衝防洗版）
 * - 已在名單內且總分 < lowScore（預設 80）→ 發送轉弱警告並移出名單
 */
class SchedulePrefs(context: Context) {
    private val prefs = context.applicationContext.getSharedPreferences(PREFS_NAME, Context.MODE_PRIVATE)

    var aiBackupEnabled: Boolean
        get() = prefs.getBoolean(K_AI_DAILY_ENABLED, true)
        set(v) = prefs.edit().putBoolean(K_AI_DAILY_ENABLED, v).apply()

    var includeWeekends: Boolean
        get() = prefs.getBoolean(K_INCLUDE_WEEKENDS, false)
        set(v) = prefs.edit().putBoolean(K_INCLUDE_WEEKENDS, v).apply()

    var backupHour: Int
        get() = prefs.getInt(K_BACKUP_HOUR, 18)
        set(v) = prefs.edit().putInt(K_BACKUP_HOUR, v.coerceIn(0, 23)).apply()

    var backupMinute: Int
        get() = prefs.getInt(K_BACKUP_MINUTE, 15)
        set(v) = prefs.edit().putInt(K_BACKUP_MINUTE, v.coerceIn(0, 59)).apply()

    var notifyHighScore: Int
        get() = prefs.getInt(K_NOTIFY_HIGH, 85)
        set(v) = prefs.edit().putInt(K_NOTIFY_HIGH, v.coerceIn(1, 100)).apply()

    var notifyLowScore: Int
        get() = prefs.getInt(K_NOTIFY_LOW, 80)
        set(v) = prefs.edit().putInt(K_NOTIFY_LOW, v.coerceIn(0, 99)).apply()

    val lastAiSuccessDate: String
        get() = prefs.getString(K_LAST_AI_DATE, "") ?: ""

    val lastAiLog: String
        get() = prefs.getString(K_LAST_AI_LOG, "尚未自動執行") ?: "尚未自動執行"

    val lastLanSyncMs: Long
        get() = prefs.getLong(K_LAST_LAN_MS, 0L)

    val lastLanLog: String
        get() = prefs.getString(K_LAST_LAN_LOG, "尚未自動執行") ?: "尚未自動執行"

    fun getAlertedThemes(): Set<String> {
        return (prefs.getStringSet(K_ALERTED_THEMES, emptySet()) ?: emptySet()).toSet()
    }

    fun setAlertedThemes(names: Set<String>) {
        prefs.edit().putStringSet(K_ALERTED_THEMES, names.toSet()).apply()
    }

    fun clearAlertedThemes() {
        prefs.edit().remove(K_ALERTED_THEMES).apply()
    }

    fun resetTodayAiLock() {
        prefs.edit()
            .remove(K_LAST_AI_DATE)
            .putString(K_LAST_AI_LOG, "${nowStamp()}｜已重置今日鎖（待 18:00 執行）")
            .apply()
    }

    fun todayKey(): String = LocalDate.now(TAIPEI).toString()

    fun isTodayAllowedBySchedule(): Boolean {
        if (includeWeekends) return true
        val dow = LocalDate.now(TAIPEI).dayOfWeek
        return dow != DayOfWeek.SATURDAY && dow != DayOfWeek.SUNDAY
    }

    fun isAiDoneToday(): Boolean = lastAiSuccessDate == todayKey()

    fun isLanSyncInCooldown(): Boolean {
        val elapsed = System.currentTimeMillis() - lastLanSyncMs
        return elapsed in 0 until (6L * 60L * 60L * 1000L)
    }

    fun shouldCatchUpTodayNow(): Boolean {
        if (!aiBackupEnabled || !isTodayAllowedBySchedule() || isAiDoneToday()) return false
        val now = LocalDateTime.now(TAIPEI)
        val target = now.withHour(backupHour).withMinute(backupMinute).withSecond(0)
        return !now.isBefore(target)
    }

    /**
     * 依目前設定的 (notifyHighScore, notifyLowScore) 評估本輪 12 大題材族群總分，並更新追蹤名單。
     */
    fun evaluateThemeAlerts(themeCards: JSONArray?): ThemeScoreEvalResult {
        val high = notifyHighScore
        val low = notifyLowScore
        val currentActive = getAlertedThemes().toMutableSet()
        val newlyTriggered = mutableListOf<Pair<String, Int>>()
        val droppedBelow = mutableListOf<Pair<String, Int>>()

        if (themeCards != null) {
            for (i in 0 until themeCards.length()) {
                val card = themeCards.optJSONObject(i) ?: continue
                val name = card.optString("theme_name", "").trim()
                if (name.isEmpty()) continue
                val score = card.optInt("total_score", 0)

                val wasAlerted = name in currentActive
                if (!wasAlerted) {
                    if (score >= high) {
                        currentActive.add(name)
                        newlyTriggered.add(name to score)
                    }
                } else {
                    if (score < low) {
                        currentActive.remove(name)
                        droppedBelow.add(name to score)
                    }
                    // 若 low <= score < high（緩衝區）或 score >= high，皆留在名單且不重複通知
                }
            }
        }

        setAlertedThemes(currentActive)
        return ThemeScoreEvalResult(
            newlyTriggered = newlyTriggered.sortedByDescending { it.second },
            droppedBelow = droppedBelow.sortedBy { it.second },
            activeThemes = currentActive.toSet(),
        )
    }

    private fun nowStamp(): String = SimpleDateFormat("MM/dd HH:mm", Locale.TAIWAN).format(Date())

    fun markAiSuccess(source: String, detail: String = "") {
        val msg = buildString {
            append("${nowStamp()}｜$source ✅")
            if (detail.isNotBlank()) append("（$detail）")
        }
        prefs.edit()
            .putString(K_LAST_AI_DATE, todayKey())
            .putString(K_LAST_AI_LOG, msg)
            .apply()
    }

    fun markAiSkipped(source: String, reason: String) {
        prefs.edit().putString(K_LAST_AI_LOG, "${nowStamp()}｜$source 略過（$reason）").apply()
    }

    fun markAiFailed(source: String, reason: String) {
        prefs.edit().putString(K_LAST_AI_LOG, "${nowStamp()}｜$source 失敗（${reason.take(60)}）").apply()
    }

    fun markLanSyncResult(source: String, ok: Boolean, detail: String) {
        val ed = prefs.edit()
        if (ok) ed.putLong(K_LAST_LAN_MS, System.currentTimeMillis())
        ed.putString(K_LAST_LAN_LOG, "${nowStamp()}｜$source ${if (ok) "✅" else "❌"}（${detail.take(50)}）")
        ed.apply()
    }

    companion object {
        private const val PREFS_NAME = "tw4d_schedule_prefs"
        private const val K_AI_DAILY_ENABLED = "ai_daily_backup_enabled"
        private const val K_INCLUDE_WEEKENDS = "ai_include_weekends"
        private const val K_BACKUP_HOUR = "ai_backup_hour_v2"
        private const val K_BACKUP_MINUTE = "ai_backup_minute_v2"
        private const val K_NOTIFY_HIGH = "theme_notify_high_score"
        private const val K_NOTIFY_LOW = "theme_notify_low_score"
        private const val K_ALERTED_THEMES = "alerted_high_score_themes"
        private const val K_LAST_AI_DATE = "last_ai_success_date_v2"
        private const val K_LAST_AI_LOG = "last_ai_log_v2"
        private const val K_LAST_LAN_MS = "last_lan_sync_ms"
        private const val K_LAST_LAN_LOG = "last_lan_log"

        val TAIPEI: ZoneId = ZoneId.of("Asia/Taipei")

        // 程序內互斥鎖：防止日常行程與備案鬧鐘或手動更新撞車
        val isTaskRunning = AtomicBoolean(false)
    }
}
