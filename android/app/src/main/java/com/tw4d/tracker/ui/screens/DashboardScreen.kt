package com.tw4d.tracker.ui.screens

import androidx.compose.animation.core.FastOutSlowInEasing
import androidx.compose.animation.core.RepeatMode
import androidx.compose.animation.core.animateFloat
import androidx.compose.animation.core.animateFloatAsState
import androidx.compose.animation.core.infiniteRepeatable
import androidx.compose.animation.core.rememberInfiniteTransition
import androidx.compose.animation.core.tween
import androidx.compose.foundation.background
import androidx.compose.foundation.horizontalScroll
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
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.LazyRow
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.rounded.Bolt
import androidx.compose.material.icons.rounded.CloudSync
import androidx.compose.material.icons.rounded.Search
import androidx.compose.material.icons.rounded.Shield
import androidx.compose.material3.Icon
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.graphics.Brush
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import com.tw4d.tracker.ui.charts.TaiexMiniChart
import com.tw4d.tracker.ui.theme.GlassCard
import com.tw4d.tracker.ui.theme.ShimmerBlock
import com.tw4d.tracker.ui.theme.TwColors
import com.tw4d.tracker.ui.theme.formatPrice
import com.tw4d.tracker.ui.theme.formatSignedPct
import com.tw4d.tracker.ui.theme.springBounceClickable
import com.tw4d.tracker.ui.theme.twChangeColor
import com.tw4d.tracker.viewmodel.AppUiState
import org.json.JSONArray
import org.json.JSONObject

@Composable
fun DashboardScreen(
    state: AppUiState,
    onOpenStock: (String) -> Unit,
    onQuickRefresh: () -> Unit,
    onGoSync: () -> Unit,
    onGoHunter: () -> Unit,
    onOpenSearch: () -> Unit,
) {
    val dash = state.dashboard

    LazyColumn(
        modifier = Modifier.fillMaxSize(),
        contentPadding = PaddingValues(start = 16.dp, end = 16.dp, top = 8.dp, bottom = 112.dp),
        verticalArrangement = Arrangement.spacedBy(14.dp)
    ) {
        // 若尚未同步資料庫，顯示溫馨引導卡
        if (!state.isBooting && state.stocks240d < 50) {
            item {
                GlassCard(
                    borderColor = TwColors.GoldAccent.copy(alpha = 0.6f),
                    containerColor = Color(0xFF1A160B),
                    onClick = onGoSync
                ) {
                    Column(Modifier.padding(16.dp)) {
                        Text(
                            "🚀 尚未同步電腦 651 檔快取資料庫",
                            color = TwColors.GoldBright,
                            fontWeight = FontWeight.Bold,
                            fontSize = 15.sp
                        )
                        Spacer(Modifier.height(4.dp))
                        Text(
                            "點此前往「設定與同步」輸入家中電腦區網位址與 6 位數 PIN，3 秒即可把完整 651 檔日 K、營收、官方還原表與 Gemini 4 憑證同步進手機。",
                            color = TwColors.TextSecondary,
                            fontSize = 12.5.sp
                        )
                    }
                }
            }
        }

        // 1. 大盤紅黃綠燈動態呼吸 Hero 卡
        item {
            if (state.isBooting && dash == null) {
                ShimmerBlock(height = 230.dp, cornerRadius = 22.dp)
            } else {
                MarketRegimeHeroCard(
                    regime = dash?.optJSONObject("market_regime"),
                    taiexSeries = dash?.optJSONArray("taiex_series"),
                    dbStatus = dash?.optJSONObject("db_status"),
                )
            }
        }

        // 2. 快捷操作列（即時抓報價 / 同步電腦 / 搜股）
        item {
            Row(
                modifier = Modifier.fillMaxWidth(),
                horizontalArrangement = Arrangement.spacedBy(10.dp)
            ) {
                QuickActionPill(
                    modifier = Modifier.weight(1f),
                    icon = Icons.Rounded.Bolt,
                    label = "獨立盤後更新",
                    accent = TwColors.CyanAccent,
                    onClick = onQuickRefresh
                )
                QuickActionPill(
                    modifier = Modifier.weight(1f),
                    icon = Icons.Rounded.CloudSync,
                    label = "同步電腦",
                    accent = TwColors.GoldAccent,
                    onClick = onGoSync
                )
                QuickActionPill(
                    modifier = Modifier.weight(1f),
                    icon = Icons.Rounded.Search,
                    label = "全市場查股",
                    accent = TwColors.VioletAccent,
                    onClick = onOpenSearch
                )
            }
        }

        // 3. 紅燈抗跌領頭羊備戰池（黃/紅燈或有資料時呈現橫向滑動卡片）
        val redLeaders = dash?.optJSONArray("red_light_leaders")
        if (redLeaders != null && redLeaders.length() > 0) {
            item {
                Column(verticalArrangement = Arrangement.spacedBy(10.dp)) {
                    Row(
                        modifier = Modifier.fillMaxWidth(),
                        horizontalArrangement = Arrangement.SpaceBetween,
                        verticalAlignment = Alignment.CenterVertically
                    ) {
                        Row(verticalAlignment = Alignment.CenterVertically) {
                            Icon(
                                Icons.Rounded.Shield,
                                contentDescription = null,
                                tint = TwColors.GoldBright,
                                modifier = Modifier.size(18.dp)
                            )
                            Spacer(Modifier.width(6.dp))
                            Text(
                                "紅燈抗跌領頭羊備戰池",
                                color = TwColors.TextPrimary,
                                fontWeight = FontWeight.Bold,
                                fontSize = 16.sp
                            )
                        }
                        Text(
                            "看全部 ${redLeaders.length()}+ →",
                            color = TwColors.CyanAccent,
                            fontSize = 12.5.sp,
                            fontWeight = FontWeight.SemiBold,
                            modifier = Modifier.springBounceClickable(onClick = onGoHunter)
                        )
                    }
                    LazyRow(horizontalArrangement = Arrangement.spacedBy(10.dp)) {
                        items(redLeaders.length()) { idx ->
                            val item = redLeaders.optJSONObject(idx) ?: return@items
                            RedLeaderMiniCard(item = item, onClick = {
                                onOpenStock(item.optString("ticker"))
                            })
                        }
                    }
                }
            }
        }

        // 4. 持股即時狀態摘要
        val positions = dash?.optJSONArray("portfolio_positions")
        val portSum = dash?.optJSONObject("portfolio_summary")
        item {
            GlassCard {
                Column(Modifier.padding(16.dp), verticalArrangement = Arrangement.spacedBy(10.dp)) {
                    Row(
                        modifier = Modifier.fillMaxWidth(),
                        horizontalArrangement = Arrangement.SpaceBetween,
                        verticalAlignment = Alignment.CenterVertically
                    ) {
                        Text("持股防守總覽", fontWeight = FontWeight.Bold, fontSize = 15.5.sp, color = TwColors.TextPrimary)
                        val total = portSum?.optInt("total_positions", 0) ?: 0
                        val alerts = portSum?.optInt("alert_count", 0) ?: 0
                        Text(
                            text = if (alerts > 0) "$total 檔｜$alerts 則預警" else "$total 檔監控中",
                            color = if (alerts > 0) TwColors.GoldBright else TwColors.TextSecondary,
                            fontSize = 12.sp,
                            fontWeight = FontWeight.SemiBold
                        )
                    }
                    if (positions == null || positions.length() == 0) {
                        Text(
                            "目前尚無追蹤中的持股，可點擊下方「持股監控」新增或從電腦同步。",
                            color = TwColors.TextMuted,
                            fontSize = 12.5.sp
                        )
                    } else {
                        for (i in 0 until positions.length()) {
                            val p = positions.optJSONObject(i) ?: continue
                            val ret = if (p.isNull("return_pct")) null else p.optDouble("return_pct")
                            Row(
                                modifier = Modifier
                                    .fillMaxWidth()
                                    .clip(RoundedCornerShape(12.dp))
                                    .background(Color(0xFF0E1629))
                                    .springBounceClickable { onOpenStock(p.optString("ticker")) }
                                    .padding(horizontal = 12.dp, vertical = 10.dp),
                                horizontalArrangement = Arrangement.SpaceBetween,
                                verticalAlignment = Alignment.CenterVertically
                            ) {
                                Column {
                                    Text(
                                        "${p.optString("ticker")} ${p.optString("name")} (${p.optString("track", "H")}軌)",
                                        color = TwColors.TextPrimary,
                                        fontWeight = FontWeight.SemiBold,
                                        fontSize = 13.5.sp
                                    )
                                    val sig = p.optString("h_exit_signal", "")
                                    if (sig.isNotBlank()) {
                                        Text(sig, color = TwColors.GoldBright, fontSize = 11.5.sp)
                                    }
                                }
                                Text(
                                    formatSignedPct(ret),
                                    color = twChangeColor(ret),
                                    fontWeight = FontWeight.Bold,
                                    fontSize = 15.sp
                                )
                            }
                        }
                    }
                }
            }
        }

        // 5. Fed 利率監控卡（目前區間、上次升降息幾碼、下次 FOMC 會議機率條）
        val fed = dash?.optJSONObject("fed_rate")
        if (fed != null && fed.optBoolean("ok", false)) {
            item {
                FedRateCard(fed = fed)
            }
        }

        // 6. 趨勢嗅探前 5 主線速覽
        val topThemes = dash?.optJSONArray("top_themes")
        if (topThemes != null && topThemes.length() > 0) {
            item {
                GlassCard {
                    Column(Modifier.padding(16.dp), verticalArrangement = Arrangement.spacedBy(10.dp)) {
                        Row(
                            modifier = Modifier.fillMaxWidth(),
                            horizontalArrangement = Arrangement.SpaceBetween,
                            verticalAlignment = Alignment.CenterVertically
                        ) {
                            Text("🔥 主線檢定排行 Top 5", fontWeight = FontWeight.Bold, fontSize = 15.5.sp, color = TwColors.TextPrimary)
                            Text(
                                "進趨勢嗅探 →",
                                color = TwColors.CyanAccent,
                                fontSize = 12.sp,
                                fontWeight = FontWeight.SemiBold,
                                modifier = Modifier.springBounceClickable(onClick = onGoHunter)
                            )
                        }
                        for (i in 0 until topThemes.length()) {
                            val t = topThemes.optJSONObject(i) ?: continue
                            val score = t.optInt("total_score", 0)
                            val rawScore = t.optInt("raw_total_score", score)
                            val isVeto = t.optBoolean("ai_false_catalyst_veto", false) || t.optString("tier_code") == "VETO"
                            val isDowngraded = t.optBoolean("ai_downgraded", false)
                            val scoreColor = when {
                                isVeto -> TwColors.TwRedBright
                                score >= 75 -> TwColors.TwRedBright
                                score >= 55 -> TwColors.GoldBright
                                else -> TwColors.TextSecondary
                            }
                            Row(
                                modifier = Modifier
                                    .fillMaxWidth()
                                    .clip(RoundedCornerShape(10.dp))
                                    .background(Color(0xFF0E1629))
                                    .springBounceClickable(onClick = onGoHunter)
                                    .padding(horizontal = 12.dp, vertical = 9.dp),
                                horizontalArrangement = Arrangement.SpaceBetween,
                                verticalAlignment = Alignment.CenterVertically
                            ) {
                                Column(Modifier.weight(1f)) {
                                    Text(
                                        t.optString("theme_name"),
                                        color = TwColors.TextPrimary,
                                        fontWeight = FontWeight.SemiBold,
                                        fontSize = 13.5.sp
                                    )
                                    Text(
                                        "${t.optString("tier_label")}｜甦醒 ${t.optInt("awake_count", 0)} 檔",
                                        color = if (isVeto) TwColors.TwRedBright else TwColors.TextMuted,
                                        fontSize = 11.sp
                                    )
                                }
                                Column(horizontalAlignment = Alignment.End) {
                                    Text(
                                        if (isVeto) "🚫 $score 分" else "$score 分",
                                        color = scoreColor,
                                        fontWeight = FontWeight.ExtraBold,
                                        fontSize = 16.sp
                                    )
                                    if (isDowngraded && rawScore > score) {
                                        Text(
                                            "原$rawScore→降",
                                            color = TwColors.GoldBright,
                                            fontSize = 9.5.sp
                                        )
                                    }
                                }
                            }
                        }
                    }
                }
            }
        }
    }
}

@Composable
private fun MarketRegimeHeroCard(
    regime: JSONObject?,
    taiexSeries: JSONArray?,
    dbStatus: JSONObject?,
) {
    val lightCode = regime?.optString("light_code", "UNKNOWN") ?: "UNKNOWN"
    val (accent, badgeBg) = when (lightCode) {
        "GREEN" -> TwColors.TwGreenBright to TwColors.TwGreenBg
        "YELLOW" -> TwColors.GoldBright to TwColors.GoldBg
        "RED" -> TwColors.TwRedBright to TwColors.TwRedBg
        else -> TwColors.CyanAccent to TwColors.CyanBg
    }

    val pulse = rememberInfiniteTransition(label = "regimePulse")
    val glowAlpha by pulse.animateFloat(
        initialValue = 0.22f,
        targetValue = 0.58f,
        animationSpec = infiniteRepeatable(
            animation = tween(1800, easing = FastOutSlowInEasing),
            repeatMode = RepeatMode.Reverse
        ),
        label = "glowAlpha"
    )

    val rawClose = regime?.optDouble("close")?.takeIf { !it.isNaN() } ?: 0.0
    val animClose by animateFloatAsState(
        targetValue = rawClose.toFloat(),
        animationSpec = tween(durationMillis = 700, easing = FastOutSlowInEasing),
        label = "taiexCountUp"
    )
    val chgPct = if (regime == null || regime.isNull("change_pct")) null else regime.optDouble("change_pct")

    GlassCard(
        shape = RoundedCornerShape(22.dp),
        borderColor = accent.copy(alpha = glowAlpha),
        containerColor = Color(0xFF0F182B)
    ) {
        Box(
            modifier = Modifier
                .fillMaxWidth()
                .background(
                    Brush.radialGradient(
                        colors = listOf(accent.copy(alpha = glowAlpha * 0.25f), Color.Transparent),
                        radius = 460f
                    )
                )
                .padding(18.dp)
        ) {
            Column(verticalArrangement = Arrangement.spacedBy(10.dp)) {
                Row(
                    modifier = Modifier.fillMaxWidth(),
                    horizontalArrangement = Arrangement.SpaceBetween,
                    verticalAlignment = Alignment.CenterVertically
                ) {
                    Row(
                        modifier = Modifier
                            .clip(RoundedCornerShape(50))
                            .background(badgeBg)
                            .padding(horizontal = 10.dp, vertical = 5.dp),
                        verticalAlignment = Alignment.CenterVertically
                    ) {
                        Box(modifier = Modifier.size(8.dp).clip(CircleShape).background(accent))
                        Spacer(Modifier.width(6.dp))
                        Text(
                            text = regime?.optString("light_label", "大盤燈號 N/A") ?: "N/A",
                            color = accent,
                            fontSize = 12.sp,
                            fontWeight = FontWeight.Bold
                        )
                    }
                    Text(
                        text = regime?.optString("trade_date", "N/A") ?: "N/A",
                        color = TwColors.TextMuted,
                        fontSize = 11.5.sp
                    )
                }

                Row(
                    modifier = Modifier.fillMaxWidth(),
                    horizontalArrangement = Arrangement.SpaceBetween,
                    verticalAlignment = Alignment.Bottom
                ) {
                    Column {
                        Text("加權指數 TAIEX", color = TwColors.TextSecondary, fontSize = 11.5.sp)
                        Text(
                            text = if (rawClose > 0) String.format("%,.2f", animClose) else "N/A",
                            color = TwColors.TextPrimary,
                            fontSize = 28.sp,
                            fontWeight = FontWeight.ExtraBold
                        )
                    }
                    Text(
                        text = formatSignedPct(chgPct),
                        color = twChangeColor(chgPct),
                        fontSize = 18.sp,
                        fontWeight = FontWeight.Bold
                    )
                }

                TaiexMiniChart(series = taiexSeries)

                Row(
                    modifier = Modifier.fillMaxWidth().horizontalScroll(rememberScrollState()),
                    horizontalArrangement = Arrangement.spacedBy(8.dp)
                ) {
                    val ma60 = regime?.optDouble("ma60")?.takeIf { !it.isNaN() }
                    val ma120 = regime?.optDouble("ma120")?.takeIf { !it.isNaN() }
                    val s240 = dbStatus?.optInt("stocks_240d", 0) ?: 0
                    MetricMiniChip("60MA 季線", ma60?.let { String.format("%,.0f", it) } ?: "N/A", TwColors.GoldBright)
                    MetricMiniChip("120MA 半年線", ma120?.let { String.format("%,.0f", it) } ?: "N/A", TwColors.TwRedBright)
                    MetricMiniChip("本地年線庫", "${s240} 檔", TwColors.CyanAccent)
                }

                val advice = regime?.optString("action_advice", "") ?: ""
                if (advice.isNotBlank()) {
                    Text(advice, color = TwColors.TextSecondary, fontSize = 12.sp, lineHeight = 17.sp)
                }
            }
        }
    }
}

@Composable
private fun MetricMiniChip(label: String, value: String, color: Color) {
    Row(
        modifier = Modifier
            .clip(RoundedCornerShape(8.dp))
            .background(Color(0xFF0A101E))
            .padding(horizontal = 9.dp, vertical = 5.dp),
        verticalAlignment = Alignment.CenterVertically
    ) {
        Text("$label ", color = TwColors.TextMuted, fontSize = 11.sp)
        Text(value, color = color, fontSize = 11.5.sp, fontWeight = FontWeight.Bold)
    }
}

@Composable
private fun QuickActionPill(
    modifier: Modifier = Modifier,
    icon: androidx.compose.ui.graphics.vector.ImageVector,
    label: String,
    accent: Color,
    onClick: () -> Unit,
) {
    GlassCard(
        modifier = modifier,
        shape = RoundedCornerShape(14.dp),
        borderColor = accent.copy(alpha = 0.35f),
        onClick = onClick
    ) {
        Row(
            modifier = Modifier.fillMaxWidth().padding(vertical = 11.dp, horizontal = 8.dp),
            horizontalArrangement = Arrangement.Center,
            verticalAlignment = Alignment.CenterVertically
        ) {
            Icon(icon, contentDescription = label, tint = accent, modifier = Modifier.size(16.dp))
            Spacer(Modifier.width(5.dp))
            Text(label, color = TwColors.TextPrimary, fontSize = 12.sp, fontWeight = FontWeight.SemiBold, maxLines = 1)
        }
    }
}

@Composable
private fun RedLeaderMiniCard(item: JSONObject, onClick: () -> Unit) {
    val ticker = item.optString("ticker")
    val name = item.optString("name")
    val close = if (item.isNull("close")) null else item.optDouble("close")
    val rs60 = if (item.isNull("rs60_pct")) null else item.optDouble("rs60_pct")
    val ft20 = item.optDouble("ft_20d_lots", 0.0)
    val isGolden = item.optBoolean("is_golden_zone", false)

    GlassCard(
        modifier = Modifier.width(156.dp),
        shape = RoundedCornerShape(16.dp),
        borderColor = if (isGolden) TwColors.GoldAccent.copy(alpha = 0.55f) else TwColors.CardBorder,
        onClick = onClick
    ) {
        Column(Modifier.padding(12.dp), verticalArrangement = Arrangement.spacedBy(5.dp)) {
            Row(
                modifier = Modifier.fillMaxWidth(),
                horizontalArrangement = Arrangement.SpaceBetween,
                verticalAlignment = Alignment.CenterVertically
            ) {
                Text(ticker, color = TwColors.CyanAccent, fontSize = 11.5.sp, fontWeight = FontWeight.Bold)
                if (isGolden) {
                    Text(
                        "🎯 趨勢嗅探",
                        color = TwColors.GoldBright,
                        fontSize = 10.sp,
                        fontWeight = FontWeight.Bold,
                        modifier = Modifier
                            .clip(RoundedCornerShape(6.dp))
                            .background(TwColors.GoldBg)
                            .padding(horizontal = 5.dp, vertical = 2.dp)
                    )
                }
            }
            Text(name, color = TwColors.TextPrimary, fontWeight = FontWeight.Bold, fontSize = 14.5.sp, maxLines = 1, overflow = TextOverflow.Ellipsis)
            Text(formatPrice(close), color = TwColors.TextPrimary, fontWeight = FontWeight.ExtraBold, fontSize = 16.sp)
            Row(modifier = Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.SpaceBetween) {
                Text("RS ${formatSignedPct(rs60)}", color = TwColors.TwRedBright, fontSize = 11.sp, fontWeight = FontWeight.SemiBold)
                Text("法人 +${String.format("%,.0f", ft20)}", color = TwColors.TextSecondary, fontSize = 10.5.sp)
            }
        }
    }
}

@Composable
private fun FedRateCard(fed: JSONObject) {
    val cur = fed.optJSONObject("current")
    val lastDec = fed.optJSONObject("last_decision")
    val upcoming = fed.optJSONArray("upcoming_meetings")
    val nextMeeting = if (upcoming != null && upcoming.length() > 0) upcoming.optJSONObject(0) else null

    val rangeLabel = cur?.optString("range_label", "N/A") ?: "N/A"
    val effr = if (cur == null || cur.isNull("effr")) null else cur.optDouble("effr")
    val lastAction = lastDec?.optString("action_label", "") ?: ""
    val lastDate = lastDec?.optString("meeting_date", "") ?: ""
    val lastDelta = lastDec?.optInt("delta_bps", 0) ?: 0
    val deltaColor = when {
        lastDelta > 0 -> TwColors.TwRedBright
        lastDelta < 0 -> TwColors.TwGreenBright
        else -> TwColors.CyanAccent
    }

    GlassCard(borderColor = TwColors.CyanAccent.copy(alpha = 0.28f)) {
        Column(Modifier.padding(16.dp), verticalArrangement = Arrangement.spacedBy(8.dp)) {
            Row(
                modifier = Modifier.fillMaxWidth(),
                horizontalArrangement = Arrangement.SpaceBetween,
                verticalAlignment = Alignment.CenterVertically
            ) {
                Text("🏦 Fed 利率監控", fontWeight = FontWeight.Bold, fontSize = 15.5.sp, color = TwColors.TextPrimary)
                Text(
                    text = fed.optString("fetched_at", ""),
                    color = TwColors.TextMuted,
                    fontSize = 11.sp
                )
            }

            Row(
                modifier = Modifier.fillMaxWidth(),
                horizontalArrangement = Arrangement.SpaceBetween,
                verticalAlignment = Alignment.Bottom
            ) {
                Column {
                    Text("目前目標區間", color = TwColors.TextMuted, fontSize = 11.sp)
                    Text(rangeLabel, color = TwColors.TextPrimary, fontWeight = FontWeight.ExtraBold, fontSize = 20.sp)
                    if (effr != null) {
                        Text("EFFR ${String.format("%.2f%%", effr)}", color = TwColors.TextSecondary, fontSize = 11.sp)
                    }
                }
                if (lastAction.isNotBlank()) {
                    Column(horizontalAlignment = Alignment.End) {
                        Text("上次決議 ($lastDate)", color = TwColors.TextMuted, fontSize = 10.5.sp)
                        Spacer(Modifier.height(2.dp))
                        Text(
                            text = lastAction,
                            color = deltaColor,
                            fontSize = 12.sp,
                            fontWeight = FontWeight.Bold,
                            modifier = Modifier
                                .clip(RoundedCornerShape(8.dp))
                                .background(deltaColor.copy(alpha = 0.15f))
                                .padding(horizontal = 8.dp, vertical = 3.dp)
                        )
                    }
                }
            }

            if (nextMeeting != null) {
                val mDate = nextMeeting.optString("decision_date", "")
                val daysUntil = nextMeeting.optInt("days_until", -1)
                val probs = nextMeeting.optJSONArray("probabilities")
                Column(
                    modifier = Modifier
                        .fillMaxWidth()
                        .clip(RoundedCornerShape(12.dp))
                        .background(Color(0xFF0A101E))
                        .padding(11.dp),
                    verticalArrangement = Arrangement.spacedBy(7.dp)
                ) {
                    Row(Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.SpaceBetween) {
                        Text("下次 FOMC：$mDate", color = TwColors.TextPrimary, fontSize = 12.sp, fontWeight = FontWeight.Bold)
                        if (daysUntil >= 0) {
                            Text("倒數 $daysUntil 天", color = TwColors.GoldBright, fontSize = 11.5.sp, fontWeight = FontWeight.SemiBold)
                        }
                    }
                    if (probs != null) {
                        for (i in 0 until minOf(probs.length(), 3)) {
                            val pr = probs.optJSONObject(i) ?: continue
                            val pct = pr.optDouble("probability_pct", 0.0).toFloat()
                            val dBps = pr.optInt("delta_bps", 0)
                            val barColor = when {
                                dBps > 0 -> TwColors.TwRedBright
                                dBps < 0 -> TwColors.TwGreenBright
                                else -> TwColors.CyanAccent
                            }
                            Column(verticalArrangement = Arrangement.spacedBy(3.dp)) {
                                Row(Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.SpaceBetween) {
                                    Text(
                                        "${pr.optString("action_label")} (${pr.optString("range_label")})",
                                        color = TwColors.TextSecondary,
                                        fontSize = 11.5.sp
                                    )
                                    Text(
                                        String.format("%.1f%%", pct),
                                        color = barColor,
                                        fontSize = 12.sp,
                                        fontWeight = FontWeight.Bold
                                    )
                                }
                                Box(
                                    modifier = Modifier
                                        .fillMaxWidth()
                                        .height(6.dp)
                                        .clip(RoundedCornerShape(4.dp))
                                        .background(Color(0xFF1E293B))
                                ) {
                                    Box(
                                        modifier = Modifier
                                            .fillMaxWidth((pct / 100f).coerceIn(0.02f, 1f))
                                            .height(6.dp)
                                            .clip(RoundedCornerShape(4.dp))
                                            .background(barColor)
                                    )
                                }
                            }
                        }
                    }
                }
            }
        }
    }
}
