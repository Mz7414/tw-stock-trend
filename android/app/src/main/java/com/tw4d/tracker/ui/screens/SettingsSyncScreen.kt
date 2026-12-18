package com.tw4d.tracker.ui.screens

import android.content.Intent
import android.net.Uri
import android.os.Build
import android.provider.Settings
import androidx.compose.foundation.background
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.PaddingValues
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.foundation.text.KeyboardOptions
import androidx.compose.material3.Button
import androidx.compose.material3.ButtonDefaults
import androidx.compose.material3.OutlinedButton
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.Switch
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.graphics.Brush
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.input.KeyboardType
import androidx.compose.ui.text.input.PasswordVisualTransformation
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import com.tw4d.tracker.ui.theme.GlassCard
import com.tw4d.tracker.ui.theme.TwColors
import com.tw4d.tracker.ui.theme.springBounceClickable
import com.tw4d.tracker.viewmodel.AppUiState

@Composable
fun SettingsSyncScreen(
    state: AppUiState,
    onPingDesktop: (String) -> Unit,
    onSyncDesktop: (String, String, Boolean, Boolean, Boolean) -> Unit,
    onSaveSettings: (String?, String?, String, String?) -> Unit,
    onTestGemini: () -> Unit,
    onToggleAiBackup: (Boolean) -> Unit,
    onToggleIncludeWeekends: (Boolean) -> Unit,
    onSaveScoreThresholds: (Int, Int) -> Unit,
    onClearAlertedThemes: () -> Unit,
    onResetTodayLock: () -> Unit,
    onRequestNotifPermission: () -> Unit,
    onTestNotification: () -> Unit,
    onRefreshSchedule: () -> Unit,
) {
    val context = LocalContext.current
    var syncUrl by remember(state.syncUrl) { mutableStateOf(state.syncUrl.ifBlank { "http://192.168.1." }) }
    var syncPin by remember(state.syncPin) { mutableStateOf(state.syncPin) }
    var downloadDb by remember { mutableStateOf(true) }
    var includeFinmind by remember { mutableStateOf(true) }
    var includeAdc by remember { mutableStateOf(!state.adcReady) }

    var selectedModel by remember(state.geminiModel) { mutableStateOf(state.geminiModel) }
    var projectId by remember(state.geminiProjectId) { mutableStateOf(state.geminiProjectId) }
    var manualFinmind by remember { mutableStateOf("") }
    var highScoreText by remember(state.notifyHighScore) { mutableStateOf(state.notifyHighScore.toString()) }
    var lowScoreText by remember(state.notifyLowScore) { mutableStateOf(state.notifyLowScore.toString()) }

    LazyColumn(
        modifier = Modifier.fillMaxSize(),
        contentPadding = PaddingValues(start = 16.dp, end = 16.dp, top = 8.dp, bottom = 112.dp),
        verticalArrangement = Arrangement.spacedBy(14.dp)
    ) {
        // 0. 每日一條龍 AI 自動排程與分數門檻通知卡
        item {
            GlassCard(borderColor = TwColors.GoldAccent.copy(alpha = 0.5f)) {
                Column(Modifier.padding(16.dp), verticalArrangement = Arrangement.spacedBy(10.dp)) {
                    Row(Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.SpaceBetween, verticalAlignment = Alignment.CenterVertically) {
                        Text("⏰ 每日 AI 自動排程（18:00）", color = TwColors.GoldBright, fontWeight = FontWeight.Bold, fontSize = 16.sp)
                        Text(
                            "刷新狀態",
                            color = TwColors.CyanAccent,
                            fontSize = 11.5.sp,
                            fontWeight = FontWeight.Bold,
                            modifier = Modifier.springBounceClickable(onClick = onRefreshSchedule)
                        )
                    }
                    Text(
                        "每天只跑 1 支「一條龍 AI 聯網深度查證」（先抓最新全市場資料再交給 AI）。主觸發為三星日常行程 18:00，App 備案鬧鐘 18:15 補跑；今日已跑過就直接略過、絕不重複。",
                        color = TwColors.TextSecondary,
                        fontSize = 12.sp,
                        lineHeight = 17.sp
                    )

                    // 三項權限狀態檢核列（點擊直達 S24 對應設定）
                    Row(Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.spacedBy(6.dp)) {
                        PermBadge(Modifier.weight(1f), "通知", state.hasNotifPerm) {
                            onRequestNotifPermission()
                        }
                        PermBadge(Modifier.weight(1f), "精準鬧鐘", state.canExactAlarm) {
                            if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.S) {
                                context.startActivity(
                                    Intent(Settings.ACTION_REQUEST_SCHEDULE_EXACT_ALARM).apply {
                                        data = Uri.fromParts("package", context.packageName, null)
                                    }
                                )
                            }
                        }
                        PermBadge(Modifier.weight(1f), "電池不受限", state.isBatteryUnrestricted) {
                            context.startActivity(
                                Intent(Settings.ACTION_APPLICATION_DETAILS_SETTINGS).apply {
                                    data = Uri.fromParts("package", context.packageName, null)
                                }
                            )
                        }
                    }

                    ToggleRow(
                        "每日 18:15 備案補跑（含全市場更新＋AI）\n下次備案：${state.nextBackupLabel}",
                        state.aiBackupEnabled,
                        onToggleAiBackup
                    )
                    ToggleRow(
                        "週末也執行（含週六、週日；預設僅週一～五）",
                        state.includeWeekends,
                        onToggleIncludeWeekends
                    )

                    // 主線總分遲滯通知門檻設定（可隨時修改）
                    Column(
                        modifier = Modifier
                            .fillMaxWidth()
                            .clip(RoundedCornerShape(12.dp))
                            .background(Color(0xFF0A101E))
                            .padding(12.dp),
                        verticalArrangement = Arrangement.spacedBy(8.dp)
                    ) {
                        Text("🎯 主線總分防洗版通知條件", color = TwColors.TextPrimary, fontSize = 12.5.sp, fontWeight = FontWeight.Bold)
                        Text(
                            "新突破「高門檻」發通知並加入追蹤；維持強勢或停在高低門檻之間不重複打擾；跌破「低門檻」發警告並移出追蹤。",
                            color = TwColors.TextMuted,
                            fontSize = 11.sp,
                            lineHeight = 15.sp
                        )
                        Row(Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.spacedBy(8.dp), verticalAlignment = Alignment.CenterVertically) {
                            OutlinedTextField(
                                value = highScoreText,
                                onValueChange = { highScoreText = it.filter { ch -> ch.isDigit() }.take(3) },
                                label = { Text("通知門檻 (≥)") },
                                keyboardOptions = KeyboardOptions(keyboardType = KeyboardType.Number),
                                singleLine = true,
                                modifier = Modifier.weight(1f)
                            )
                            OutlinedTextField(
                                value = lowScoreText,
                                onValueChange = { lowScoreText = it.filter { ch -> ch.isDigit() }.take(3) },
                                label = { Text("轉弱警告 (<)") },
                                keyboardOptions = KeyboardOptions(keyboardType = KeyboardType.Number),
                                singleLine = true,
                                modifier = Modifier.weight(1f)
                            )
                            Button(
                                onClick = {
                                    val h = highScoreText.toIntOrNull() ?: 85
                                    val l = lowScoreText.toIntOrNull() ?: 80
                                    onSaveScoreThresholds(h, l)
                                },
                                colors = ButtonDefaults.buttonColors(containerColor = TwColors.GoldAccent, contentColor = Color(0xFF1A1202)),
                                shape = RoundedCornerShape(10.dp)
                            ) { Text("儲存", fontWeight = FontWeight.Bold) }
                        }

                        Row(Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.SpaceBetween, verticalAlignment = Alignment.CenterVertically) {
                            val activeStr = if (state.alertedThemes.isEmpty()) "目前無（尚未有主線 ≥ ${state.notifyHighScore} 分）"
                            else state.alertedThemes.joinToString("、")
                            Text(
                                "已通知追蹤中：$activeStr",
                                color = TwColors.CyanAccent,
                                fontSize = 11.sp,
                                modifier = Modifier.weight(1f).padding(end = 8.dp)
                            )
                            if (state.alertedThemes.isNotEmpty()) {
                                Text(
                                    "清除記憶",
                                    color = TwColors.TextMuted,
                                    fontSize = 11.sp,
                                    fontWeight = FontWeight.Bold,
                                    modifier = Modifier.springBounceClickable(onClick = onClearAlertedThemes)
                                )
                            }
                        }
                    }

                    Column(
                        modifier = Modifier
                            .fillMaxWidth()
                            .clip(RoundedCornerShape(10.dp))
                            .background(Color(0xFF0A101E))
                            .padding(10.dp),
                        verticalArrangement = Arrangement.spacedBy(4.dp)
                    ) {
                        Row(Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.SpaceBetween, verticalAlignment = Alignment.CenterVertically) {
                            Text("📋 最近執行紀錄", color = TwColors.TextPrimary, fontSize = 11.5.sp, fontWeight = FontWeight.Bold)
                            Text(
                                "重置今日鎖",
                                color = TwColors.CyanAccent,
                                fontSize = 11.sp,
                                fontWeight = FontWeight.Bold,
                                modifier = Modifier.springBounceClickable(onClick = onResetTodayLock)
                            )
                        }
                        Text("AI 排程：${state.lastAiLog}", color = TwColors.TextSecondary, fontSize = 11.sp)
                        Text("Wi-Fi 同步：${state.lastLanLog}", color = TwColors.TextMuted, fontSize = 10.5.sp)
                    }

                    OutlinedButton(
                        onClick = onTestNotification,
                        modifier = Modifier.fillMaxWidth(),
                        shape = RoundedCornerShape(10.dp)
                    ) {
                        Text("🔔 發送測試通知（驗證提醒功能）", color = TwColors.GoldBright, fontWeight = FontWeight.Bold, fontSize = 12.5.sp)
                    }
                }
            }
        }

        // 1. 家中 Wi-Fi 電腦雙向同步專區
        item {
            GlassCard(borderColor = TwColors.CyanAccent.copy(alpha = 0.45f)) {
                Column(Modifier.padding(16.dp), verticalArrangement = Arrangement.spacedBy(10.dp)) {
                    Text("🔄 電腦 Wi-Fi 雙向同步（選用）", color = TwColors.CyanAccent, fontWeight = FontWeight.Bold, fontSize = 16.sp)
                    Text(
                        "平時手機已可 100% 獨立抓全市場盤後、跑趨勢獵人與呼叫 Gemini 4；僅在需要與電腦合併持股紀錄、或快速搬移 651 檔歷史備份時再使用此處同步。",
                        color = TwColors.TextSecondary,
                        fontSize = 12.sp,
                        lineHeight = 17.sp
                    )
                    OutlinedTextField(
                        value = syncUrl,
                        onValueChange = { syncUrl = it },
                        label = { Text("電腦區網位址（例：http://192.168.1.105:8000）") },
                        singleLine = true,
                        modifier = Modifier.fillMaxWidth()
                    )
                    OutlinedTextField(
                        value = syncPin,
                        onValueChange = { syncPin = it },
                        label = { Text("6 位數配對碼 PIN") },
                        keyboardOptions = KeyboardOptions(keyboardType = KeyboardType.Number),
                        singleLine = true,
                        modifier = Modifier.fillMaxWidth()
                    )

                    ToggleRow("同步 651 檔完整日 K／營收／官方還原庫", downloadDb) { downloadDb = it }
                    ToggleRow("同步 FinMind API Token（硬體加密保存）", includeFinmind) { includeFinmind = it }
                    ToggleRow("🔐 匯入電腦 Gemini 4 憑證（讓手機 4G/5G 隨時可查 AI）", includeAdc) { includeAdc = it }

                    Row(Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.spacedBy(10.dp)) {
                        OutlinedButton(
                            onClick = { onPingDesktop(syncUrl) },
                            modifier = Modifier.weight(0.9f),
                            shape = RoundedCornerShape(12.dp)
                        ) {
                            Text("測試連線", color = TwColors.CyanAccent, fontWeight = FontWeight.Bold)
                        }
                        Box(
                            modifier = Modifier
                                .weight(1.3f)
                                .clip(RoundedCornerShape(12.dp))
                                .background(Brush.horizontalGradient(listOf(Color(0xFF0284C7), Color(0xFF2563EB))))
                                .springBounceClickable {
                                    onSyncDesktop(syncUrl, syncPin, downloadDb, includeFinmind, includeAdc)
                                }
                                .padding(vertical = 12.dp),
                            contentAlignment = Alignment.Center
                        ) {
                            Text("立即雙向同步", color = Color.White, fontWeight = FontWeight.Bold, fontSize = 14.sp)
                        }
                    }

                    Text(
                        "上次同步：${state.lastSyncTime}｜本地年線庫：${state.stocks240d} 檔（最新日：${state.latestPriceDate}）",
                        color = TwColors.TextMuted,
                        fontSize = 11.5.sp
                    )
                }
            }
        }

        // 2. 手機獨立 Gemini 4 設定與加密憑證狀態
        item {
            GlassCard(borderColor = TwColors.VioletAccent.copy(alpha = 0.45f)) {
                Column(Modifier.padding(16.dp), verticalArrangement = Arrangement.spacedBy(10.dp)) {
                    Row(Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.SpaceBetween, verticalAlignment = Alignment.CenterVertically) {
                        Text("🤖 手機獨立 Gemini 4 設定", color = TwColors.VioletAccent, fontWeight = FontWeight.Bold, fontSize = 15.5.sp)
                        Text(
                            if (state.adcReady) "✅ 憑證已加密就緒" else "⚠️ 尚未匯入憑證",
                            color = if (state.adcReady) TwColors.TwGreenBright else TwColors.GoldBright,
                            fontSize = 11.5.sp,
                            fontWeight = FontWeight.Bold,
                            modifier = Modifier
                                .clip(RoundedCornerShape(8.dp))
                                .background(if (state.adcReady) TwColors.TwGreenBg else TwColors.GoldBg)
                                .padding(horizontal = 8.dp, vertical = 3.dp)
                        )
                    }
                    Text("選擇手機端預設模型（皆支援 Google Search 即時聯網查證）：", color = TwColors.TextSecondary, fontSize = 12.sp)
                    Row(Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                        listOf("gemini-4-neon" to "Gemini 4 Neon（深度）", "gemini-4-hydrogen" to "Gemini 4 Hydrogen（快速）").forEach { (m, lbl) ->
                            val sel = selectedModel == m
                            Box(
                                modifier = Modifier
                                    .weight(1f)
                                    .clip(RoundedCornerShape(10.dp))
                                    .background(if (sel) TwColors.VioletBg else TwColors.BgCanvas)
                                    .springBounceClickable {
                                        selectedModel = m
                                        onSaveSettings(null, null, m, projectId)
                                    }
                                    .padding(vertical = 10.dp, horizontal = 8.dp),
                                contentAlignment = Alignment.Center
                            ) {
                                Text(lbl, color = if (sel) TwColors.VioletAccent else TwColors.TextSecondary, fontSize = 11.5.sp, fontWeight = FontWeight.Bold)
                            }
                        }
                    }

                    OutlinedTextField(
                        value = projectId,
                        onValueChange = { projectId = it },
                        label = { Text("GCP 專案 ID（同步電腦時會自動填入）") },
                        singleLine = true,
                        modifier = Modifier.fillMaxWidth()
                    )

                    Row(Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                        OutlinedButton(
                            onClick = { onSaveSettings(null, null, selectedModel, projectId) },
                            modifier = Modifier.weight(0.8f),
                            shape = RoundedCornerShape(12.dp)
                        ) { Text("儲存 ID", color = TwColors.VioletAccent, fontWeight = FontWeight.Bold) }
                        Button(
                            onClick = {
                                onSaveSettings(null, null, selectedModel, projectId)
                                onTestGemini()
                            },
                            modifier = Modifier.weight(1.3f),
                            colors = ButtonDefaults.buttonColors(containerColor = TwColors.VioletAccent, contentColor = Color(0xFF0E0821)),
                            shape = RoundedCornerShape(12.dp)
                        ) {
                            Text("🧪 測試直連 Gemini 4", fontWeight = FontWeight.Bold)
                        }
                    }
                }
            }
        }

        // 3. 手動覆寫 FinMind Token（選填）與三星 S24 電池優化引導
        item {
            GlassCard {
                Column(Modifier.padding(16.dp), verticalArrangement = Arrangement.spacedBy(10.dp)) {
                    Text("🔐 進階金鑰與 S24 系統設定", color = TwColors.TextPrimary, fontWeight = FontWeight.Bold, fontSize = 15.sp)
                    Text(
                        "FinMind Token 狀態：${if (state.hasFinmindToken) "✅ 已硬體加密儲存" else "尚未設定（使用免費匿名額度）"}",
                        color = TwColors.TextSecondary,
                        fontSize = 12.sp
                    )
                    OutlinedTextField(
                        value = manualFinmind,
                        onValueChange = { manualFinmind = it },
                        label = { Text("手動更新 FinMind Token（選填，留空不變）") },
                        visualTransformation = PasswordVisualTransformation(),
                        singleLine = true,
                        modifier = Modifier.fillMaxWidth()
                    )
                    Row(Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                        Button(
                            onClick = {
                                onSaveSettings(manualFinmind.takeIf { it.isNotBlank() }, null, selectedModel, projectId)
                                manualFinmind = ""
                            },
                            modifier = Modifier.weight(1f),
                            colors = ButtonDefaults.buttonColors(containerColor = TwColors.CardElevated, contentColor = TwColors.TextPrimary),
                            shape = RoundedCornerShape(10.dp)
                        ) { Text("儲存設定") }
                        OutlinedButton(
                            onClick = {
                                val intent = Intent(Settings.ACTION_APPLICATION_DETAILS_SETTINGS).apply {
                                    data = Uri.fromParts("package", context.packageName, null)
                                }
                                context.startActivity(intent)
                            },
                            modifier = Modifier.weight(1f),
                            shape = RoundedCornerShape(10.dp)
                        ) { Text("S24 電池設定", color = TwColors.GoldBright) }
                    }
                    Text(
                        "核心邊界：本工具純屬分析與紀錄，絕不串接任何券商下單 API；敏感憑證全數由 Android Keystore AES-256-GCM 硬體加密保護。",
                        color = TwColors.TextMuted,
                        fontSize = 11.sp,
                        lineHeight = 16.sp
                    )
                }
            }
        }
    }
}

@Composable
private fun PermBadge(
    modifier: Modifier,
    label: String,
    granted: Boolean,
    onClick: () -> Unit,
) {
    Box(
        modifier = modifier
            .clip(RoundedCornerShape(10.dp))
            .background(if (granted) TwColors.TwGreenBg else TwColors.TwRedBg)
            .springBounceClickable(onClick = onClick)
            .padding(vertical = 8.dp, horizontal = 4.dp),
        contentAlignment = Alignment.Center
    ) {
        Text(
            text = "${if (granted) "✅" else "⚠️"} $label",
            color = if (granted) TwColors.TwGreenBright else TwColors.TwRedBright,
            fontSize = 11.sp,
            fontWeight = FontWeight.Bold,
            maxLines = 1
        )
    }
}

@Composable
private fun ToggleRow(label: String, checked: Boolean, onCheckedChange: (Boolean) -> Unit) {
    Row(
        modifier = Modifier.fillMaxWidth(),
        horizontalArrangement = Arrangement.SpaceBetween,
        verticalAlignment = Alignment.CenterVertically
    ) {
        Text(label, color = TwColors.TextPrimary, fontSize = 12.5.sp, modifier = Modifier.weight(1f).padding(end = 8.dp))
        Switch(checked = checked, onCheckedChange = onCheckedChange)
    }
}
