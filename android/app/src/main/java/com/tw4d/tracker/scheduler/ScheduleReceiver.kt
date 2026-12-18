package com.tw4d.tracker.scheduler

import android.app.Activity
import android.content.BroadcastReceiver
import android.content.Context
import android.content.Intent
import android.os.Bundle

/**
 * 接收方案一備案精準鬧鐘與開機／更新事件：
 * - 每日 18:15 備案：若 18:00 三星日常行程（或手動）已完成今日 AI 查證則直接略過，否則補跑！
 * - 開機／更新 App：重掛下一次鬧鐘，並透過 WorkManager 檢查是否需要補跑
 */
class ScheduleReceiver : BroadcastReceiver() {
    override fun onReceive(context: Context, intent: Intent?) {
        val action = intent?.action ?: return
        val prefs = SchedulePrefs(context)

        when (action) {
            AlarmScheduler.ACTION_ALARM_AI_DAILY -> {
                AlarmScheduler.rescheduleAll(context)
                if (prefs.aiBackupEnabled && prefs.isTodayAllowedBySchedule()) {
                    SyncOrchestrator.dispatch(context, TaskKinds.AI_DAILY, "備案鬧鐘(18:15)")
                }
            }

            Intent.ACTION_BOOT_COMPLETED,
            Intent.ACTION_MY_PACKAGE_REPLACED,
            "android.app.action.SCHEDULE_EXACT_ALARM_PERMISSION_STATE_CHANGED" -> {
                AlarmScheduler.rescheduleAll(context)
                if (prefs.shouldCatchUpTodayNow()) {
                    SyncOrchestrator.dispatch(context, TaskKinds.AI_DAILY, "開機補跑", forceWorkerOnly = true)
                }
            }
        }
    }
}

/**
 * 透明無介面觸發器：供三星「模式與日常行程」捷徑無感喚起背景服務後立即關閉，不打斷前景操作。
 */
class TriggerActivity : Activity() {
    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        val kind = when (intent?.action) {
            "com.tw4d.tracker.ACTION_RUN_LAN_SYNC" -> TaskKinds.LAN_SYNC
            else -> TaskKinds.AI_DAILY // 包含 ACTION_RUN_AI 與舊捷徑 ACTION_RUN_DAILY 皆統一跑一條龍 AI 查證
        }
        SyncOrchestrator.dispatch(applicationContext, kind, "三星日常行程")
        finish()
        @Suppress("DEPRECATION")
        overridePendingTransition(0, 0)
    }
}
