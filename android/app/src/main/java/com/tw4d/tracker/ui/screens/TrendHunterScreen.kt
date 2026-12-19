package com.tw4d.tracker.ui.screens

import androidx.compose.animation.AnimatedVisibility
import androidx.compose.foundation.background
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.ExperimentalLayoutApi
import androidx.compose.foundation.layout.FlowRow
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
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.rounded.AutoAwesome
import androidx.compose.material.icons.rounded.ExpandLess
import androidx.compose.material.icons.rounded.ExpandMore
import androidx.compose.material.icons.rounded.Refresh
import androidx.compose.material3.Icon
import androidx.compose.material3.LinearProgressIndicator
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableIntStateOf
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.graphics.Brush
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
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

@OptIn(ExperimentalLayoutApi::class)
@Composable
fun TrendHunterScreen(
    state: AppUiState,
    onOpenStock: (String) -> Unit,
    onRefreshRadar: () -> Unit,
    onRunAiResearch: () -> Unit,
) {
    var subTab by remember { mutableIntStateOf(0) } // 0=12大題材族群, 1=甦醒雷達, 2=紅燈抗跌
    var goldenOnly by remember { mutableStateOf(false) }
    var expandMemo by remember { mutableStateOf(false) }

    val hunter = state.hunter
    val themes = hunter?.optJSONArray("theme_cards") ?: JSONArray()
    val awake = hunter?.optJSONArray("awakening_stocks") ?: JSONArray()
    val redLeaders = hunter?.optJSONArray("red_light_leaders") ?: JSONArray()
    val aiResearch = hunter?.optJSONObject("ai_research")

    LazyColumn(
        modifier = Modifier.fillMaxSize(),
        contentPadding = PaddingValues(start = 16.dp, end = 16.dp, top = 8.dp, bottom = 112.dp),
        verticalArrangement = Arrangement.spacedBy(12.dp)
    ) {
        // 操作按鈕列：重抓雷達 ＋ 漸層發光 AI 聯網查證
        item {
            Row(
                modifier = Modifier.fillMaxWidth(),
                horizontalArrangement = Arrangement.spacedBy(10.dp)
            ) {
                GlassCard(
                    modifier = Modifier.weight(1f),
                    shape = RoundedCornerShape(14.dp),
                    borderColor = TwColors.CyanAccent.copy(alpha = 0.45f),
                    onClick = onRefreshRadar
                ) {
                    Row(
                        modifier = Modifier.fillMaxWidth().padding(vertical = 12.dp, horizontal = 10.dp),
                        horizontalArrangement = Arrangement.Center,
                        verticalAlignment = Alignment.CenterVertically
                    ) {
                        Icon(Icons.Rounded.Refresh, null, tint = TwColors.CyanAccent, modifier = Modifier.size(16.dp))
                        Spacer(Modifier.width(6.dp))
                        Text("獨立全市場＋雷達", color = TwColors.TextPrimary, fontSize = 12.sp, fontWeight = FontWeight.Bold, maxLines = 1)
                    }
                }

                Box(
                    modifier = Modifier
                        .weight(1.15f)
                        .clip(RoundedCornerShape(14.dp))
                        .background(
                            Brush.horizontalGradient(
                                listOf(Color(0xFF2563EB), Color(0xFF7C3AED))
                            )
                        )
                        .springBounceClickable(onClick = onRunAiResearch)
                        .padding(vertical = 12.dp, horizontal = 10.dp),
                    contentAlignment = Alignment.Center
                ) {
                    Row(verticalAlignment = Alignment.CenterVertically) {
                        Icon(Icons.Rounded.AutoAwesome, null, tint = Color.White, modifier = Modifier.size(16.dp))
                        Spacer(Modifier.width(6.dp))
                        Text("AI 聯網深度查證", color = Color.White, fontSize = 12.5.sp, fontWeight = FontWeight.Bold)
                    }
                }
            }
        }

        // 三段式膠囊切換
        item {
            Row(
                modifier = Modifier
                    .fillMaxWidth()
                    .clip(RoundedCornerShape(14.dp))
                    .background(Color(0xFF0E1629))
                    .padding(4.dp),
                horizontalArrangement = Arrangement.spacedBy(4.dp)
            ) {
                val tabs = listOf(
                    "🏆 主線 (${themes.length()})",
                    "⚡ 甦醒 (${awake.length()})",
                    "🛡️ 抗跌 (${redLeaders.length()})"
                )
                tabs.forEachIndexed { idx, title ->
                    val sel = subTab == idx
                    Box(
                        modifier = Modifier
                            .weight(1f)
                            .clip(RoundedCornerShape(10.dp))
                            .background(if (sel) TwColors.CyanAccent.copy(alpha = 0.22f) else Color.Transparent)
                            .springBounceClickable { subTab = idx }
                            .padding(vertical = 9.dp),
                        contentAlignment = Alignment.Center
                    ) {
                        Text(
                            text = title,
                            color = if (sel) TwColors.CyanAccent else TwColors.TextSecondary,
                            fontSize = 12.sp,
                            fontWeight = if (sel) FontWeight.Bold else FontWeight.Medium,
                            maxLines = 1
                        )
                    }
                }
            }
        }

        if (hunter == null) {
            item { ShimmerBlock(height = 160.dp) }
            item { ShimmerBlock(height = 160.dp) }
        } else {
            when (subTab) {
                0 -> {
                    // AI 聯網研究備忘錄卡片（可收合展開）
                    val memoText = aiResearch?.optString("raw_memo", "")
                        ?.ifBlank { aiResearch.optString("memo", "") }
                        ?.ifBlank { aiResearch.optString("summary", "") } ?: ""
                    if (memoText.isNotBlank()) {
                        item {
                            GlassCard(
                                borderColor = TwColors.VioletAccent.copy(alpha = 0.5f),
                                containerColor = Color(0xFF131329),
                                onClick = { expandMemo = !expandMemo }
                            ) {
                                Column(Modifier.padding(15.dp), verticalArrangement = Arrangement.spacedBy(8.dp)) {
                                    Row(
                                        modifier = Modifier.fillMaxWidth(),
                                        horizontalArrangement = Arrangement.SpaceBetween,
                                        verticalAlignment = Alignment.CenterVertically
                                    ) {
                                        Column(Modifier.weight(1f)) {
                                            Text("🤖 AI 聯網深度研究備忘錄", color = TwColors.VioletAccent, fontWeight = FontWeight.Bold, fontSize = 14.5.sp)
                                            Text(
                                                aiResearch?.optString("status", "") ?: "",
                                                color = TwColors.TextMuted,
                                                fontSize = 11.sp,
                                                maxLines = 1,
                                                overflow = TextOverflow.Ellipsis
                                            )
                                        }
                                        Icon(
                                            if (expandMemo) Icons.Rounded.ExpandLess else Icons.Rounded.ExpandMore,
                                            contentDescription = null,
                                            tint = TwColors.VioletAccent
                                        )
                                    }
                                    Text(
                                        text = memoText,
                                        color = TwColors.TextPrimary,
                                        fontSize = 12.5.sp,
                                        lineHeight = 19.sp,
                                        maxLines = if (expandMemo) 200 else 4,
                                        overflow = TextOverflow.Ellipsis
                                    )
                                }
                            }
                        }
                    }

                    // 12 大題材族群五關檢定卡
                    items(themes.length()) { idx ->
                        val card = themes.optJSONObject(idx) ?: return@items
                        ThemeScoreCard(card = card, onOpenStock = onOpenStock)
                    }
                }

                1 -> {
                    // 甦醒雷達：一鍵過濾「🎯 僅看趨勢嗅探」
                    item {
                        Row(
                            modifier = Modifier.fillMaxWidth(),
                            horizontalArrangement = Arrangement.spacedBy(8.dp)
                        ) {
                            FilterPill("全部 (${awake.length()})", !goldenOnly) { goldenOnly = false }
                            FilterPill("🎯 僅看趨勢嗅探（防追高）", goldenOnly) { goldenOnly = true }
                        }
                    }
                    val filtered = (0 until awake.length()).mapNotNull { awake.optJSONObject(it) }
                        .filter { !goldenOnly || it.optBoolean("is_golden_zone", false) }
                    if (filtered.isEmpty()) {
                        item {
                            GlassCard {
                                Text(
                                    "目前篩選條件下無甦醒標的（大盤紅燈期間屬正常防守現象，可切換至「🛡️ 抗跌」查看備戰池）。",
                                    color = TwColors.TextSecondary,
                                    fontSize = 13.sp,
                                    modifier = Modifier.padding(16.dp)
                                )
                            }
                        }
                    } else {
                        items(filtered.size) { idx ->
                            RadarStockCard(item = filtered[idx], onClick = { onOpenStock(filtered[idx].optString("ticker")) })
                        }
                    }
                }

                2 -> {
                    item {
                        GlassCard(
                            borderColor = TwColors.GoldAccent.copy(alpha = 0.4f),
                            containerColor = Color(0xFF17140D)
                        ) {
                            Text(
                                "🛡️ 篩選條件：站穩 240MA 年線＋60MA 季線｜RS60 ≥ +15%｜均成交值 ≥ 1 億｜近 20 日法人淨買超｜距年線 0–35%（剔除防禦股）。大盤翻綠優先狙擊！",
                                color = TwColors.GoldBright,
                                fontSize = 12.sp,
                                lineHeight = 17.sp,
                                modifier = Modifier.padding(13.dp)
                            )
                        }
                    }
                    items(redLeaders.length()) { idx ->
                        val item = redLeaders.optJSONObject(idx) ?: return@items
                        RadarStockCard(item = item, rank = idx + 1, onClick = { onOpenStock(item.optString("ticker")) })
                    }
                }
            }
        }
    }
}

@OptIn(ExperimentalLayoutApi::class)
@Composable
private fun ThemeScoreCard(card: JSONObject, onOpenStock: (String) -> Unit) {
    var expanded by remember { mutableStateOf(false) }
    val score = card.optInt("total_score", 0)
    val rawScore = card.optInt("raw_total_score", score)
    val tierCode = card.optString("tier_code", "")
    val isVeto = card.optBoolean("ai_false_catalyst_veto", false) || tierCode == "VETO"
    val isDowngraded = card.optBoolean("ai_downgraded", false)
    val gateNote = card.optString("ai_gate_note", "")
    val scores = card.optJSONObject("scores")
    val leaders = card.optJSONArray("leaders") ?: JSONArray()
    val scoreColor = when {
        isVeto -> TwColors.TwRedBright
        score >= 75 -> TwColors.TwRedBright
        score >= 55 -> TwColors.GoldBright
        else -> TwColors.TextSecondary
    }

    GlassCard(
        borderColor = when {
            isVeto -> TwColors.TwRedBright.copy(alpha = 0.65f)
            score >= 75 -> TwColors.TwRed.copy(alpha = 0.45f)
            isDowngraded -> TwColors.GoldBright.copy(alpha = 0.40f)
            else -> TwColors.CardBorder
        },
        onClick = { expanded = !expanded }
    ) {
        Column(Modifier.padding(15.dp), verticalArrangement = Arrangement.spacedBy(8.dp)) {
            Row(
                modifier = Modifier.fillMaxWidth(),
                horizontalArrangement = Arrangement.SpaceBetween,
                verticalAlignment = Alignment.CenterVertically
            ) {
                Column(Modifier.weight(1f)) {
                    Text(card.optString("theme_name"), color = TwColors.TextPrimary, fontWeight = FontWeight.Bold, fontSize = 16.sp)
                    Text(
                        "${card.optString("tier_label")}｜${card.optString("driver_source")}",
                        color = if (isVeto) TwColors.TwRedBright else TwColors.TextMuted,
                        fontSize = 11.sp,
                        maxLines = 1,
                        overflow = TextOverflow.Ellipsis
                    )
                }
                Column(
                    modifier = Modifier
                        .clip(RoundedCornerShape(12.dp))
                        .background(scoreColor.copy(alpha = 0.16f))
                        .padding(horizontal = 11.dp, vertical = 6.dp),
                    horizontalAlignment = Alignment.CenterHorizontally
                ) {
                    Text(
                        if (isVeto) "🚫$score" else "$score",
                        color = scoreColor,
                        fontWeight = FontWeight.ExtraBold,
                        fontSize = 18.sp
                    )
                    if (isDowngraded && rawScore > score) {
                        Text(
                            "原$rawScore→降",
                            color = if (isVeto) TwColors.TwRedBright else TwColors.GoldBright,
                            fontSize = 9.5.sp,
                            fontWeight = FontWeight.SemiBold
                        )
                    }
                }
            }

            if (gateNote.isNotBlank() && (isVeto || isDowngraded)) {
                Text(
                    if (isVeto) "🚫 $gateNote" else "⬇️ $gateNote",
                    color = if (isVeto) TwColors.TwRedBright else TwColors.GoldBright,
                    fontSize = 11.5.sp,
                    fontWeight = FontWeight.SemiBold,
                    lineHeight = 16.sp,
                    modifier = Modifier
                        .fillMaxWidth()
                        .clip(RoundedCornerShape(8.dp))
                        .background(
                            if (isVeto) TwColors.TwRed.copy(alpha = 0.14f)
                            else TwColors.GoldBright.copy(alpha = 0.12f)
                        )
                        .padding(horizontal = 9.dp, vertical = 6.dp)
                )
            }

            // 五關精簡進度條
            if (scores != null) {
                Row(modifier = Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.spacedBy(6.dp)) {
                    GateBar(Modifier.weight(1f), "驅動", scores.optInt("driver_25"), 25, TwColors.VioletAccent)
                    GateBar(Modifier.weight(1f), "美股", scores.optInt("external_20"), 20, TwColors.CyanAccent)
                    GateBar(Modifier.weight(1f), "共振", scores.optInt("resonance_20"), 20, TwColors.TwRedBright)
                    GateBar(Modifier.weight(1f), "營收", scores.optInt("rev2nd_15"), 15, TwColors.GoldBright)
                    GateBar(Modifier.weight(1f), "籌碼", scores.optInt("chips_forum_20"), 20, TwColors.TwGreenBright)
                }
            }

            val note = card.optString("driver_note", "")
            if (note.isNotBlank()) {
                Text(note, color = TwColors.TextSecondary, fontSize = 12.sp, lineHeight = 17.sp, maxLines = if (expanded) 10 else 2, overflow = TextOverflow.Ellipsis)
            }

            // 可點擊領頭羊膠囊（直接開個股 K 線×營收詳情）
            if (leaders.length() > 0) {
                FlowRow(
                    horizontalArrangement = Arrangement.spacedBy(6.dp),
                    verticalArrangement = Arrangement.spacedBy(6.dp)
                ) {
                    for (i in 0 until leaders.length()) {
                        val l = leaders.optJSONObject(i) ?: continue
                        val tk = l.optString("ticker")
                        val nm = l.optString("name")
                        val rs = if (l.isNull("rs60_pct")) null else l.optDouble("rs60_pct")
                        val awake = l.optBoolean("is_awakening", false)
                        Row(
                            modifier = Modifier
                                .clip(RoundedCornerShape(10.dp))
                                .background(if (awake) TwColors.TwRedBg else Color(0xFF0E172A))
                                .springBounceClickable { onOpenStock(tk) }
                                .padding(horizontal = 9.dp, vertical = 5.dp),
                            verticalAlignment = Alignment.CenterVertically
                        ) {
                            Text("$tk $nm", color = TwColors.TextPrimary, fontSize = 11.5.sp, fontWeight = FontWeight.SemiBold)
                            if (rs != null) {
                                Spacer(Modifier.width(4.dp))
                                Text(formatSignedPct(rs), color = twChangeColor(rs), fontSize = 11.sp, fontWeight = FontWeight.Bold)
                            }
                        }
                    }
                }
            }

            AnimatedVisibility(visible = expanded) {
                Column(
                    modifier = Modifier
                        .fillMaxWidth()
                        .clip(RoundedCornerShape(12.dp))
                        .background(Color(0xFF0A101E))
                        .padding(11.dp),
                    verticalArrangement = Arrangement.spacedBy(6.dp)
                ) {
                    val qCheck = card.optString("ai_quote_check", "")
                    val purity = card.optString("ai_purity_note", "")
                    val risk = card.optString("ai_risk_note", "")
                    if (qCheck.isNotBlank()) Text("📊 報價／資本支出：$qCheck", color = TwColors.TextPrimary, fontSize = 12.sp)
                    if (purity.isNotBlank()) Text("🎯 龍頭純度：$purity", color = TwColors.CyanAccent, fontSize = 12.sp)
                    if (risk.isNotBlank()) Text("⚠️ 風險提示：$risk", color = TwColors.GoldBright, fontSize = 12.sp)
                    if (qCheck.isBlank() && purity.isBlank() && risk.isBlank()) {
                        Text("點上方「AI 聯網深度查證」可即時取得最新報價、法說會與龍頭純度檢定。", color = TwColors.TextMuted, fontSize = 12.sp)
                    }
                }
            }
        }
    }
}

@Composable
private fun GateBar(modifier: Modifier, label: String, value: Int, max: Int, color: Color) {
    Column(modifier = modifier, verticalArrangement = Arrangement.spacedBy(3.dp)) {
        Row(modifier = Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.SpaceBetween) {
            Text(label, color = TwColors.TextMuted, fontSize = 9.5.sp)
            Text("$value", color = color, fontSize = 10.sp, fontWeight = FontWeight.Bold)
        }
        LinearProgressIndicator(
            progress = { (value.toFloat() / max.coerceAtLeast(1)).coerceIn(0f, 1f) },
            modifier = Modifier.fillMaxWidth().height(4.dp).clip(RoundedCornerShape(4.dp)),
            color = color,
            trackColor = Color(0xFF1E293B),
        )
    }
}

@Composable
private fun RadarStockCard(item: JSONObject, rank: Int? = null, onClick: () -> Unit) {
    val ticker = item.optString("ticker")
    val name = item.optString("name")
    val sector = item.optString("sector", "")
    val close = if (item.isNull("close")) null else item.optDouble("close")
    val chg = if (item.isNull("change_pct")) null else item.optDouble("change_pct")
    val rs60 = if (item.isNull("rs60_pct")) null else item.optDouble("rs60_pct")
    val dist = if (item.isNull("dist_anchor_pct")) null else item.optDouble("dist_anchor_pct")
    val ft20 = item.optDouble("ft_20d_lots", 0.0)
    val isGolden = item.optBoolean("is_golden_zone", false)
    val revTag = item.optString("rev_tag", "")

    GlassCard(
        borderColor = if (isGolden) TwColors.GoldAccent.copy(alpha = 0.5f) else TwColors.CardBorder,
        onClick = onClick
    ) {
        Column(Modifier.padding(14.dp), verticalArrangement = Arrangement.spacedBy(6.dp)) {
            Row(
                modifier = Modifier.fillMaxWidth(),
                horizontalArrangement = Arrangement.SpaceBetween,
                verticalAlignment = Alignment.CenterVertically
            ) {
                Row(verticalAlignment = Alignment.CenterVertically) {
                    if (rank != null) {
                        Text(
                            "#$rank ",
                            color = TwColors.GoldBright,
                            fontWeight = FontWeight.ExtraBold,
                            fontSize = 13.sp
                        )
                    }
                    Text("$ticker $name", color = TwColors.TextPrimary, fontWeight = FontWeight.Bold, fontSize = 15.sp)
                    Spacer(Modifier.width(6.dp))
                    Text(
                        if (isGolden) "🎯 趨勢嗅探" else "⚠️ 乖離偏大",
                        color = if (isGolden) TwColors.GoldBright else TwColors.TextMuted,
                        fontSize = 10.5.sp,
                        fontWeight = FontWeight.Bold,
                        modifier = Modifier
                            .clip(RoundedCornerShape(6.dp))
                            .background(if (isGolden) TwColors.GoldBg else Color(0xFF1E293B))
                            .padding(horizontal = 6.dp, vertical = 2.dp)
                    )
                }
                Column(horizontalAlignment = Alignment.End) {
                    Text(formatPrice(close), color = TwColors.TextPrimary, fontWeight = FontWeight.ExtraBold, fontSize = 15.5.sp)
                    Text(formatSignedPct(chg), color = twChangeColor(chg), fontSize = 11.5.sp, fontWeight = FontWeight.Bold)
                }
            }

            Row(modifier = Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.spacedBy(12.dp)) {
                Text("RS60 ${formatSignedPct(rs60)}", color = twChangeColor(rs60), fontSize = 12.sp, fontWeight = FontWeight.SemiBold)
                Text("距年線 ${formatSignedPct(dist)}", color = TwColors.TextSecondary, fontSize = 12.sp)
                Text("法人 ${if (ft20 > 0) "+" else ""}${String.format("%,.0f", ft20)}張", color = if (ft20 > 0) TwColors.TwRedBright else TwColors.TwGreenBright, fontSize = 12.sp)
            }
            if (sector.isNotBlank() || revTag.isNotBlank()) {
                Text(
                    listOf(sector, revTag).filter { it.isNotBlank() }.joinToString(" ｜ "),
                    color = TwColors.TextMuted,
                    fontSize = 11.5.sp,
                    maxLines = 1,
                    overflow = TextOverflow.Ellipsis
                )
            }
        }
    }
}

@Composable
private fun FilterPill(label: String, selected: Boolean, onClick: () -> Unit) {
    Box(
        modifier = Modifier
            .clip(RoundedCornerShape(50))
            .background(if (selected) TwColors.GoldBg else Color(0xFF0E1629))
            .springBounceClickable(onClick = onClick)
            .padding(horizontal = 12.dp, vertical = 7.dp)
    ) {
        Text(
            label,
            color = if (selected) TwColors.GoldBright else TwColors.TextSecondary,
            fontSize = 12.sp,
            fontWeight = if (selected) FontWeight.Bold else FontWeight.Medium
        )
    }
}
