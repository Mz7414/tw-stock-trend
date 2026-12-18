package com.tw4d.tracker.scheduler

import android.app.AlarmManager
import android.app.PendingIntent
import android.content.Context
import android.content.Intent
import android.os.Build
import java.time.DayOfWeek
import java.time.LocalDateTime
import java.time.format.DateTimeFormatter

/**
 * 方案一備案守門員：每日 18:15 精準鬧鐘（晚三星日常行程 18:00 十五分鐘）
 * 若今日已完成一條龍 AI 查證（含最新全市場更新），則 0.001 秒靜默略過。
 */
object AlarmScheduler {
    const val ACTION_ALARM_AI_DAILY = "com.tw4d.tracker.ALARM_AI_BACKUP"
    private const val LEGACY_ACTION_DAILY = "com.tw4d.tracker.ALARM_DAILY_BACKUP"

    private const val REQ_AI_DAILY = 2002
    private const val REQ_LEGACY_DAILY = 2001

    fun canScheduleExact(context: Context): Boolean {
        val am = context.getSystemService(Context.ALARM_SERVICE) as AlarmManager
        return if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.S) {
            am.canScheduleExactAlarms()
        } else true
    }

    fun rescheduleAll(context: Context) {
        // 清理舊版純盤後鬧鐘避免重複觸發
        cancelAlarm(context, LEGACY_ACTION_DAILY, REQ_LEGACY_DAILY)

        val prefs = SchedulePrefs(context)
        if (prefs.aiBackupEnabled) {
            val next = computeNext(prefs.backupHour, prefs.backupMinute, prefs.includeWeekends)
            val triggerAt = next.atZone(SchedulePrefs.TAIPEI).toInstant().toEpochMilli()
            setAlarm(context, ACTION_ALARM_AI_DAILY, REQ_AI_DAILY, triggerAt)
        } else {
            cancelAlarm(context, ACTION_ALARM_AI_DAILY, REQ_AI_DAILY)
        }
    }

    fun computeNext(hour: Int, minute: Int, includeWeekends: Boolean): LocalDateTime {
        val now = LocalDateTime.now(SchedulePrefs.TAIPEI)
        var next = now.withHour(hour).withMinute(minute).withSecond(0).withNano(0)
        if (!next.isAfter(now)) {
            next = next.plusDays(1)
        }
        if (!includeWeekends) {
            while (next.dayOfWeek == DayOfWeek.SATURDAY || next.dayOfWeek == DayOfWeek.SUNDAY) {
                next = next.plusDays(1)
            }
        }
        return next
    }

    fun nextBackupLabel(context: Context): String {
        val p = SchedulePrefs(context)
        if (!p.aiBackupEnabled) return "已關閉"
        val dt = computeNext(p.backupHour, p.backupMinute, p.includeWeekends)
        return dt.format(DateTimeFormatter.ofPattern("MM/dd (E) HH:mm"))
    }

    private fun setAlarm(context: Context, action: String, reqCode: Int, triggerAtMillis: Long) {
        val am = context.getSystemService(Context.ALARM_SERVICE) as AlarmManager
        val intent = Intent(context, ScheduleReceiver::class.java).setAction(action)
        val pi = PendingIntent.getBroadcast(
            context,
            reqCode,
            intent,
            PendingIntent.FLAG_UPDATE_CURRENT or PendingIntent.FLAG_IMMUTABLE
        )
        try {
            if (canScheduleExact(context)) {
                am.setExactAndAllowWhileIdle(AlarmManager.RTC_WAKEUP, triggerAtMillis, pi)
            } else {
                am.setAndAllowWhileIdle(AlarmManager.RTC_WAKEUP, triggerAtMillis, pi)
            }
        } catch (_: SecurityException) {
            am.setAndAllowWhileIdle(AlarmManager.RTC_WAKEUP, triggerAtMillis, pi)
        }
    }

    private fun cancelAlarm(context: Context, action: String, reqCode: Int) {
        val am = context.getSystemService(Context.ALARM_SERVICE) as AlarmManager
        val intent = Intent(context, ScheduleReceiver::class.java).setAction(action)
        val pi = PendingIntent.getBroadcast(
            context,
            reqCode,
            intent,
            PendingIntent.FLAG_NO_CREATE or PendingIntent.FLAG_IMMUTABLE
        )
        if (pi != null) {
            am.cancel(pi)
            pi.cancel()
        }
    }
}
