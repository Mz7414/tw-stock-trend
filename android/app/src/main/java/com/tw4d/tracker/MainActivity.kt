package com.tw4d.tracker

import android.Manifest
import android.content.Intent
import android.os.Build
import android.os.Bundle
import androidx.activity.ComponentActivity
import androidx.activity.SystemBarStyle
import androidx.activity.compose.rememberLauncherForActivityResult
import androidx.activity.compose.setContent
import androidx.activity.enableEdgeToEdge
import androidx.activity.result.contract.ActivityResultContracts
import androidx.compose.animation.AnimatedContent
import androidx.compose.animation.AnimatedVisibility
import androidx.compose.animation.core.Spring
import androidx.compose.animation.core.spring
import androidx.compose.animation.core.tween
import androidx.compose.animation.fadeIn
import androidx.compose.animation.fadeOut
import androidx.compose.animation.slideInVertically
import androidx.compose.animation.slideOutVertically
import androidx.compose.animation.togetherWith
import androidx.compose.foundation.BorderStroke
import androidx.compose.foundation.background
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.navigationBarsPadding
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.statusBarsPadding
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.rounded.Close
import androidx.compose.material.icons.rounded.Dashboard
import androidx.compose.material.icons.rounded.Radar
import androidx.compose.material.icons.rounded.Search
import androidx.compose.material.icons.rounded.Settings
import androidx.compose.material.icons.automirrored.rounded.ShowChart
import androidx.compose.material.icons.rounded.Workspaces
import androidx.compose.material3.CircularProgressIndicator
import androidx.compose.material3.Icon
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.Surface
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.DisposableEffect
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableIntStateOf
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.vector.ImageVector
import androidx.compose.ui.hapticfeedback.HapticFeedbackType
import androidx.compose.ui.platform.LocalHapticFeedback
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import androidx.lifecycle.Lifecycle
import androidx.lifecycle.LifecycleEventObserver
import androidx.lifecycle.compose.LocalLifecycleOwner
import androidx.lifecycle.compose.collectAsStateWithLifecycle
import androidx.lifecycle.viewmodel.compose.viewModel
import com.tw4d.tracker.scheduler.NotificationHelper
import com.tw4d.tracker.ui.screens.DashboardScreen
import com.tw4d.tracker.ui.screens.PortfolioScreen
import com.tw4d.tracker.ui.screens.ScreenerBacktestScreen
import com.tw4d.tracker.ui.screens.SettingsSyncScreen
import com.tw4d.tracker.ui.screens.StockDetailOverlay
import com.tw4d.tracker.ui.screens.TrendHunterScreen
import com.tw4d.tracker.ui.theme.GlassCard
import com.tw4d.tracker.ui.theme.TW4DTheme
import com.tw4d.tracker.ui.theme.TwColors
import com.tw4d.tracker.ui.theme.formatPrice
import com.tw4d.tracker.ui.theme.formatSignedPct
import com.tw4d.tracker.ui.theme.springBounceClickable
import com.tw4d.tracker.ui.theme.twChangeColor
import com.tw4d.tracker.viewmodel.AppViewModel
import kotlinx.coroutines.delay

class MainActivity : ComponentActivity() {
    private val pendingTab = mutableIntStateOf(-1)

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        handleIntentTab(intent)
        enableEdgeToEdge(
            statusBarStyle = SystemBarStyle.dark(android.graphics.Color.TRANSPARENT),
            navigationBarStyle = SystemBarStyle.dark(android.graphics.Color.TRANSPARENT)
        )
        setContent {
            TW4DTheme {
                TW4DRootApp(
                    requestedTab = pendingTab.intValue,
                    onConsumeRequestedTab = { pendingTab.intValue = -1 }
                )
            }
        }
    }

    override fun onNewIntent(intent: Intent) {
        super.onNewIntent(intent)
        handleIntentTab(intent)
    }

    private fun handleIntentTab(intent: Intent?) {
        val t = intent?.getIntExtra(NotificationHelper.EXTRA_OPEN_TAB, -1) ?: -1
        if (t in 0..4) {
            pendingTab.intValue = t
        }
    }
}

private data class NavTabItem(val label: String, val icon: ImageVector)

@Composable
private fun TW4DRootApp(
    requestedTab: Int = -1,
    onConsumeRequestedTab: () -> Unit = {},
    vm: AppViewModel = viewModel(),
) {
    val state by vm.state.collectAsStateWithLifecycle()
    val haptic = LocalHapticFeedback.current
    val notifLauncher = rememberLauncherForActivityResult(
        contract = ActivityResultContracts.RequestPermission()
    ) {
        vm.refreshScheduleStatus()
    }

    val lifecycleOwner = LocalLifecycleOwner.current
    DisposableEffect(lifecycleOwner) {
        val obs = LifecycleEventObserver { _, event ->
            if (event == Lifecycle.Event.ON_RESUME) {
                vm.refreshIfBackgroundUpdated()
            }
        }
        lifecycleOwner.lifecycle.addObserver(obs)
        onDispose { lifecycleOwner.lifecycle.removeObserver(obs) }
    }

    LaunchedEffect(requestedTab) {
        if (requestedTab in 0..4) {
            vm.selectTab(requestedTab)
            onConsumeRequestedTab()
        }
    }

    val navTabs = listOf(
        NavTabItem("戰情", Icons.Rounded.Dashboard),
        NavTabItem("獵人", Icons.Rounded.Radar),
        NavTabItem("持股", Icons.Rounded.Workspaces),
        NavTabItem("選股", Icons.AutoMirrored.Rounded.ShowChart),
        NavTabItem("同步", Icons.Rounded.Settings),
    )

    // 通知條 4.5 秒自動收合
    LaunchedEffect(state.bannerMessage) {
        if (state.bannerMessage != null) {
            delay(4500)
            vm.clearBanner()
        }
    }

    Box(
        modifier = Modifier
            .fillMaxSize()
            .background(TwColors.BgDeep)
    ) {
        Column(
            modifier = Modifier
                .fillMaxSize()
                .statusBarsPadding()
        ) {
            // 頂部精簡標題列（單手友善 ＋ 全市場搜尋入口）
            Row(
                modifier = Modifier
                    .fillMaxWidth()
                    .padding(horizontal = 16.dp, vertical = 10.dp),
                horizontalArrangement = Arrangement.SpaceBetween,
                verticalAlignment = Alignment.CenterVertically
            ) {
                Column {
                    Text(
                        text = "台股四維分析",
                        color = TwColors.TextPrimary,
                        fontWeight = FontWeight.ExtraBold,
                        fontSize = 19.sp
                    )
                    Text(
                        text = "趨勢股挑選工具｜${state.latestPriceDate}",
                        color = TwColors.TextMuted,
                        fontSize = 11.sp
                    )
                }

                Box(
                    modifier = Modifier
                        .clip(RoundedCornerShape(50))
                        .background(TwColors.CardSurface)
                        .springBounceClickable { vm.setSearchOpen(true) }
                        .padding(horizontal = 12.dp, vertical = 8.dp)
                ) {
                    Row(verticalAlignment = Alignment.CenterVertically) {
                        Icon(Icons.Rounded.Search, "搜尋", tint = TwColors.CyanAccent, modifier = Modifier.size(16.dp))
                        Spacer(Modifier.width(5.dp))
                        Text("查股號 / 名稱", color = TwColors.TextSecondary, fontSize = 12.sp)
                    }
                }
            }

            // 執行中進度條
            AnimatedVisibility(visible = state.busyMessage != null) {
                Row(
                    modifier = Modifier
                        .fillMaxWidth()
                        .padding(horizontal = 16.dp, vertical = 4.dp)
                        .clip(RoundedCornerShape(12.dp))
                        .background(TwColors.CyanBg)
                        .padding(horizontal = 12.dp, vertical = 9.dp),
                    verticalAlignment = Alignment.CenterVertically
                ) {
                    CircularProgressIndicator(
                        modifier = Modifier.size(16.dp),
                        strokeWidth = 2.dp,
                        color = TwColors.CyanAccent
                    )
                    Spacer(Modifier.width(10.dp))
                    Text(
                        text = state.busyMessage ?: "",
                        color = TwColors.CyanAccent,
                        fontSize = 12.sp,
                        fontWeight = FontWeight.SemiBold,
                        maxLines = 2,
                        overflow = TextOverflow.Ellipsis
                    )
                }
            }

            // 操作回饋通知條
            AnimatedVisibility(visible = state.bannerMessage != null) {
                val isErr = state.bannerIsError
                Row(
                    modifier = Modifier
                        .fillMaxWidth()
                        .padding(horizontal = 16.dp, vertical = 4.dp)
                        .clip(RoundedCornerShape(12.dp))
                        .background(if (isErr) TwColors.TwRedBg else TwColors.TwGreenBg)
                        .springBounceClickable { vm.clearBanner() }
                        .padding(horizontal = 12.dp, vertical = 9.dp),
                    verticalAlignment = Alignment.CenterVertically,
                    horizontalArrangement = Arrangement.SpaceBetween
                ) {
                    Text(
                        text = state.bannerMessage ?: "",
                        color = if (isErr) TwColors.TwRedBright else TwColors.TwGreenBright,
                        fontSize = 12.sp,
                        fontWeight = FontWeight.SemiBold,
                        modifier = Modifier.weight(1f)
                    )
                    Icon(Icons.Rounded.Close, "關閉", tint = TwColors.TextSecondary, modifier = Modifier.size(15.dp))
                }
            }

            // 五大分頁平滑切換內容區
            Box(modifier = Modifier.weight(1f)) {
                AnimatedContent(
                    targetState = state.activeTab,
                    transitionSpec = {
                        fadeIn(tween(180)) togetherWith fadeOut(tween(140))
                    },
                    label = "mainTabAnim"
                ) { tab ->
                    when (tab) {
                        0 -> DashboardScreen(
                            state = state,
                            onOpenStock = { vm.openStock(it) },
                            onQuickRefresh = { vm.quickRefreshQuotes() },
                            onGoSync = { vm.selectTab(4) },
                            onGoHunter = { vm.selectTab(1) },
                            onOpenSearch = { vm.setSearchOpen(true) },
                        )
                        1 -> TrendHunterScreen(
                            state = state,
                            onOpenStock = { vm.openStock(it) },
                            onRefreshRadar = { vm.refreshTrendHunter(forceUs = true, runAi = false) },
                            onRunAiResearch = { vm.refreshTrendHunter(forceUs = true, runAi = true) },
                        )
                        2 -> PortfolioScreen(
                            state = state,
                            onOpenStock = { vm.openStock(it) },
                            onAddHolding = { tk, nm, trk, cost, low, stg, r ->
                                vm.addOrUpdateHolding(tk, nm, trk, cost, low, stg, r)
                            },
                            onCloseHolding = { tk, px, tr, nt -> vm.closeHolding(tk, px, tr, nt) },
                            onDeleteHolding = { vm.deleteHolding(it) },
                            onToggleWatchlist = { tk, nm, px -> vm.toggleWatchlist(tk, nm, px) },
                        )
                        3 -> ScreenerBacktestScreen(
                            state = state,
                            onOpenStock = { vm.openStock(it) },
                            onRefreshScreener = { vm.loadScreener(force = true) },
                            onRunBacktest = { tk, dt -> vm.runBacktest(tk, dt) },
                        )
                        4 -> SettingsSyncScreen(
                            state = state,
                            onPingDesktop = { vm.pingDesktop(it) },
                            onSyncDesktop = { url, pin, db, fm, adc ->
                                vm.syncWithDesktop(url, pin, db, fm, adc)
                            },
                            onSaveSettings = { fm, adc, m, pid -> vm.saveSettings(fm, adc, m, pid) },
                            onTestGemini = { vm.testGemini() },
                            onToggleAiBackup = { vm.setAiBackupEnabled(it) },
                            onToggleIncludeWeekends = { vm.setIncludeWeekends(it) },
                            onSaveScoreThresholds = { h, l -> vm.saveScoreThresholds(h, l) },
                            onClearAlertedThemes = { vm.clearAlertedThemes() },
                            onResetTodayLock = { vm.resetTodayAiLock() },
                            onRequestNotifPermission = {
                                if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.TIRAMISU) {
                                    notifLauncher.launch(Manifest.permission.POST_NOTIFICATIONS)
                                }
                            },
                            onTestNotification = { vm.sendTestNotification() },
                            onRefreshSchedule = { vm.refreshScheduleStatus() },
                        )
                    }
                }
            }
        }

        // 懸浮膠囊底部導覽列（Floating Pill Bottom Bar + 120Hz 物理回彈 + 觸覺回饋）
        Surface(
            modifier = Modifier
                .align(Alignment.BottomCenter)
                .navigationBarsPadding()
                .padding(horizontal = 16.dp, vertical = 12.dp)
                .fillMaxWidth(),
            shape = RoundedCornerShape(28.dp),
            color = Color(0xEC111A2E),
            border = BorderStroke(1.dp, Color(0x33FFFFFF)),
            shadowElevation = 12.dp
        ) {
            Row(
                modifier = Modifier.fillMaxWidth().padding(horizontal = 8.dp, vertical = 7.dp),
                horizontalArrangement = Arrangement.SpaceEvenly,
                verticalAlignment = Alignment.CenterVertically
            ) {
                navTabs.forEachIndexed { idx, item ->
                    val selected = state.activeTab == idx
                    Box(
                        modifier = Modifier
                            .weight(1f)
                            .clip(RoundedCornerShape(20.dp))
                            .background(if (selected) TwColors.CyanBg else Color.Transparent)
                            .springBounceClickable {
                                if (!selected) {
                                    haptic.performHapticFeedback(HapticFeedbackType.TextHandleMove)
                                    vm.selectTab(idx)
                                }
                            }
                            .padding(vertical = 8.dp),
                        contentAlignment = Alignment.Center
                    ) {
                        Column(horizontalAlignment = Alignment.CenterHorizontally, verticalArrangement = Arrangement.spacedBy(2.dp)) {
                            Icon(
                                item.icon,
                                contentDescription = item.label,
                                tint = if (selected) TwColors.CyanAccent else TwColors.TextMuted,
                                modifier = Modifier.size(20.dp)
                            )
                            Text(
                                item.label,
                                color = if (selected) TwColors.CyanAccent else TwColors.TextMuted,
                                fontSize = 10.5.sp,
                                fontWeight = if (selected) FontWeight.Bold else FontWeight.Medium
                            )
                        }
                    }
                }
            }
        }

        // 全市場即時搜股浮層
        AnimatedVisibility(
            visible = state.isSearchOpen,
            enter = fadeIn(tween(150)),
            exit = fadeOut(tween(120))
        ) {
            Box(
                modifier = Modifier
                    .fillMaxSize()
                    .background(Color(0xF5070B14))
                    .statusBarsPadding()
                    .navigationBarsPadding()
                    .padding(16.dp)
            ) {
                Column(verticalArrangement = Arrangement.spacedBy(12.dp)) {
                    Row(
                        modifier = Modifier.fillMaxWidth(),
                        horizontalArrangement = Arrangement.SpaceBetween,
                        verticalAlignment = Alignment.CenterVertically
                    ) {
                        Text("🔍 全市場搜股（支援代號／中文）", color = TwColors.TextPrimary, fontWeight = FontWeight.Bold, fontSize = 16.sp)
                        Box(
                            modifier = Modifier
                                .size(34.dp)
                                .clip(CircleShape)
                                .background(TwColors.CardSurface)
                                .springBounceClickable { vm.setSearchOpen(false) },
                            contentAlignment = Alignment.Center
                        ) {
                            Icon(Icons.Rounded.Close, "關閉", tint = TwColors.TextPrimary, modifier = Modifier.size(18.dp))
                        }
                    }

                    OutlinedTextField(
                        value = state.searchQuery,
                        onValueChange = { vm.onSearchQueryChange(it) },
                        label = { Text("輸入股號或名稱（例：3029、零壹、2330）") },
                        singleLine = true,
                        modifier = Modifier.fillMaxWidth()
                    )

                    if (state.searchQuery.trim().length in 4..6 && state.searchQuery.trim().all { it.isDigit() }) {
                        GlassCard(
                            borderColor = TwColors.CyanAccent.copy(alpha = 0.5f),
                            onClick = { vm.openStock(state.searchQuery.trim(), fetchIfMissing = true) }
                        ) {
                            Text(
                                "直接開啟 ${state.searchQuery.trim()} 個股詳情（若無歷史則自動補抓） →",
                                color = TwColors.CyanAccent,
                                fontWeight = FontWeight.Bold,
                                fontSize = 13.sp,
                                modifier = Modifier.padding(14.dp)
                            )
                        }
                    }

                    LazyColumn(verticalArrangement = Arrangement.spacedBy(8.dp)) {
                        items(state.searchResults.length()) { idx ->
                            val r = state.searchResults.optJSONObject(idx) ?: return@items
                            val tk = r.optString("ticker")
                            val close = if (r.isNull("close")) null else r.optDouble("close")
                            val chg = if (r.isNull("chg")) null else r.optDouble("chg")
                            GlassCard(onClick = { vm.openStock(tk) }) {
                                Row(
                                    modifier = Modifier.fillMaxWidth().padding(13.dp),
                                    horizontalArrangement = Arrangement.SpaceBetween,
                                    verticalAlignment = Alignment.CenterVertically
                                ) {
                                    Column {
                                        Text("$tk ${r.optString("name")}", color = TwColors.TextPrimary, fontWeight = FontWeight.Bold, fontSize = 14.5.sp)
                                        Text("${r.optString("market")} ｜ ${r.optString("industry")}", color = TwColors.TextMuted, fontSize = 11.5.sp)
                                    }
                                    Column(horizontalAlignment = Alignment.End) {
                                        Text(formatPrice(close), color = TwColors.TextPrimary, fontWeight = FontWeight.Bold, fontSize = 14.5.sp)
                                        Text(formatSignedPct(chg), color = twChangeColor(chg), fontSize = 11.5.sp, fontWeight = FontWeight.Bold)
                                    }
                                }
                            }
                        }
                    }
                }
            }
        }

        // 全螢幕個股詳情彈窗（流暢滑入＋預測返回手勢）
        AnimatedVisibility(
            visible = state.selectedTicker != null,
            enter = slideInVertically(
                animationSpec = spring(stiffness = Spring.StiffnessMediumLow, dampingRatio = Spring.DampingRatioNoBouncy),
                initialOffsetY = { it / 3 }
            ) + fadeIn(tween(180)),
            exit = slideOutVertically(
                animationSpec = tween(180),
                targetOffsetY = { it / 3 }
            ) + fadeOut(tween(150))
        ) {
            StockDetailOverlay(
                ticker = state.selectedTicker ?: "",
                checkup = state.stockCheckup,
                isLoading = state.isLoadingCheckup,
                onClose = { vm.closeStockDetail() },
                onFetchHistory = { state.selectedTicker?.let { vm.openStock(it, fetchIfMissing = true) } },
                onToggleWatchlist = { tk, nm, px -> vm.toggleWatchlist(tk, nm, px) },
                onAddHoldingQuick = { tk, nm, px ->
                    if (px > 0) {
                        vm.addOrUpdateHolding(tk, nm, "H", px, px * 0.94, 1, "從詳情頁快捷加入")
                    }
                }
            )
        }
    }
}
