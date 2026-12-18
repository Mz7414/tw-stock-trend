package com.tw4d.tracker.scheduler

import android.Manifest
import android.app.Notification
import android.app.NotificationChannel
import android.app.NotificationManager
import android.app.PendingIntent
import android.content.Context
import android.content.Intent
import android.content.pm.PackageManager
import android.os.Build
import androidx.core.app.NotificationCompat
import androidx.core.app.NotificationManagerCompat
import androidx.core.content.ContextCompat
import com.tw4d.tracker.MainActivity
import com.tw4d.tracker.R

object NotificationHelper {
    const val CH_PROGRESS = "tw4d_sync_progress"
    const val CH_SUMMARY = "tw4d_daily_summary"
    const val CH_ALERT = "tw4d_h3_alert"

    const val ID_PROGRESS = 1001
    const val ID_DAILY_SUMMARY = 1002
    const val ID_AI_SUMMARY = 1003
    const val ID_H3_ALERT = 1004
    const val ID_THEME_DROP = 1005
    const val ID_TEST = 1099

    const val EXTRA_OPEN_TAB = "open_tab"

    fun ensureChannels(context: Context) {
        val nm = context.getSystemService(Context.NOTIFICATION_SERVICE) as NotificationManager
        nm.createNotificationChannel(
            NotificationChannel(CH_PROGRESS, "背景更新進度", NotificationManager.IMPORTANCE_LOW).apply {
                description = "顯示盤後全市場更新或 AI 查證執行進度（靜音、完成後自動消失）"
                setShowBadge(false)
            }
        )
        nm.createNotificationChannel(
            NotificationChannel(CH_SUMMARY, "盤後與 AI 摘要報告", NotificationManager.IMPORTANCE_DEFAULT).apply {
                description = "每日 18:00 盤後大盤燈號、甦醒雷達與每週 AI 備忘錄通知"
            }
        )
        nm.createNotificationChannel(
            NotificationChannel(CH_ALERT, "持股 H3 停損與紅燈警示", NotificationManager.IMPORTANCE_HIGH).apply {
                description = "持股觸發第 1 日警戒、連 2 日確認跌破或 -13% 災難線時高優先級震動提醒"
                enableVibration(true)
            }
        )
    }

    fun hasNotificationPermission(context: Context): Boolean {
        return if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.TIRAMISU) {
            ContextCompat.checkSelfPermission(context, Manifest.permission.POST_NOTIFICATIONS) == PackageManager.PERMISSION_GRANTED
        } else true
    }

    private fun openTabPendingIntent(context: Context, tabIndex: Int, reqCode: Int): PendingIntent {
        val intent = Intent(context, MainActivity::class.java).apply {
            flags = Intent.FLAG_ACTIVITY_NEW_TASK or Intent.FLAG_ACTIVITY_CLEAR_TOP or Intent.FLAG_ACTIVITY_SINGLE_TOP
            putExtra(EXTRA_OPEN_TAB, tabIndex)
        }
        return PendingIntent.getActivity(
            context,
            reqCode,
            intent,
            PendingIntent.FLAG_UPDATE_CURRENT or PendingIntent.FLAG_IMMUTABLE
        )
    }

    fun buildProgressNotification(context: Context, title: String, content: String): Notification {
        ensureChannels(context)
        return NotificationCompat.Builder(context, CH_PROGRESS)
            .setSmallIcon(R.mipmap.ic_launcher)
            .setContentTitle(title)
            .setContentText(content)
            .setOngoing(true)
            .setSilent(true)
            .setProgress(0, 0, true)
            .setForegroundServiceBehavior(NotificationCompat.FOREGROUND_SERVICE_IMMEDIATE)
            .build()
    }

    fun notifySummary(context: Context, id: Int, title: String, body: String, openTab: Int = 0) {
        if (!hasNotificationPermission(context)) return
        ensureChannels(context)
        val notif = NotificationCompat.Builder(context, CH_SUMMARY)
            .setSmallIcon(R.mipmap.ic_launcher)
            .setContentTitle(title)
            .setContentText(body)
            .setStyle(NotificationCompat.BigTextStyle().bigText(body))
            .setAutoCancel(true)
            .setContentIntent(openTabPendingIntent(context, openTab, id))
            .build()
        NotificationManagerCompat.from(context).notify(id, notif)
    }

    fun notifyH3Alert(
        context: Context,
        title: String,
        body: String,
        notifId: Int = ID_H3_ALERT,
        openTab: Int = 2,
    ) {
        if (!hasNotificationPermission(context)) return
        ensureChannels(context)
        val notif = NotificationCompat.Builder(context, CH_ALERT)
            .setSmallIcon(R.mipmap.ic_launcher)
            .setContentTitle(title)
            .setContentText(body)
            .setStyle(NotificationCompat.BigTextStyle().bigText(body))
            .setPriority(NotificationCompat.PRIORITY_HIGH)
            .setCategory(NotificationCompat.CATEGORY_ALARM)
            .setAutoCancel(true)
            .setContentIntent(openTabPendingIntent(context, openTab, notifId))
            .build()
        NotificationManagerCompat.from(context).notify(notifId, notif)
    }
}
