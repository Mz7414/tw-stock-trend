package com.tw4d.tracker

import android.app.Application
import com.chaquo.python.Python
import com.chaquo.python.android.AndroidPlatform
import com.tw4d.tracker.scheduler.AlarmScheduler
import com.tw4d.tracker.scheduler.NotificationHelper

class TW4DApplication : Application() {
    override fun onCreate() {
        super.onCreate()
        if (!Python.isStarted()) {
            Python.start(AndroidPlatform(this))
        }
        NotificationHelper.ensureChannels(this)
        AlarmScheduler.rescheduleAll(this)
    }
}
