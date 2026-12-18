package com.tw4d.tracker.ui.screens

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
import androidx.compose.material3.Button
import androidx.compose.material3.ButtonDefaults
import androidx.compose.material3.OutlinedTextField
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
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.text.font.FontWeight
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

@Composable
fun ScreenerBacktestScreen(
    state: AppUiState,
    onOpenStock: (String) -> Unit,
    onRefreshScreener: () -> Unit,
    onRunBacktest: (String, String) -> Unit,
) {
    var subTab by remember { mutableIntStateOf(0) } // 0=Top5月換股, 1=雙軌波段, 2=單股回測
    var btTicker by remember { mutableStateOf("2603") }
    var btStart by remember { mutableStateOf("2023-01-01") }

    val sc = state.screener
    val monthlyTop = sc?.optJSONArray("monthly_top") ?: JSONArray()
    val monthlyMeta = sc?.optJSONObject("monthly_meta")
    val trackA = sc?.optJSONArray("track_a") ?: JSONArray()
    val earlyWatch = sc?.optJSONArray("early_watch") ?: JSONArray()

    LazyColumn(
        modifier = Modifier.fillMaxSize(),
        contentPadding = PaddingValues(start = 16.dp, end = 16.dp, top = 8.dp, bottom = 112.dp),
        verticalArrangement = Arrangement.spacedBy(12.dp)
    ) {
        item {
            Row(
                modifier = Modifier
                    .fillMaxWidth()
                    .clip(RoundedCornerShape(14.dp))
                    .background(Color(0xFF0E1629))
                    .padding(4.dp),
                horizontalArrangement = Arrangement.spacedBy(4.dp)
            ) {
                listOf("🏆 Top 5 換股", "⚡ 波段候選", "📊 單股回測").forEachIndexed { idx, lbl ->
                    val sel = subTab == idx
                    Box(
                        modifier = Modifier
                            .weight(1f)
                            .clip(RoundedCornerShape(10.dp))
                            .background(if (sel) TwColors.CyanBg else Color.Transparent)
                            .springBounceClickable { subTab = idx }
                            .padding(vertical = 9.dp),
                        contentAlignment = Alignment.Center
                    ) {
                        Text(lbl, color = if (sel) TwColors.CyanAccent else TwColors.TextSecondary, fontSize = 12.sp, fontWeight = FontWeight.Bold)
                    }
                }
            }
        }

        when (subTab) {
            0 -> {
                if (monthlyMeta != null) {
                    val cashDef = monthlyMeta.optBoolean("cash_defense", false)
                    item {
                        GlassCard(
                            borderColor = if (cashDef) TwColors.TwRed.copy(alpha = 0.55f) else TwColors.TwGreen.copy(alpha = 0.45f),
                            containerColor = if (cashDef) Color(0xFF1D1015) else Color(0xFF0D1D18),
                            onClick = onRefreshScreener
                        ) {
                            Column(Modifier.padding(14.dp), verticalArrangement = Arrangement.spacedBy(4.dp)) {
                                Text(
                                    monthlyMeta.optString("status_label", "Top 5 月換股主引擎"),
                                    color = if (cashDef) TwColors.TwRedBright else TwColors.TwGreenBright,
                                    fontWeight = FontWeight.Bold,
                                    fontSize = 13.5.sp
                                )
                                Text(
                                    "營收基準：${monthlyMeta.optString("latest_ym", "N/A")}｜點此重算",
                                    color = TwColors.TextSecondary,
                                    fontSize = 11.5.sp
                                )
                            }
                        }
                    }
                }

                if (sc == null) {
                    item { ShimmerBlock(height = 120.dp) }
                } else {
                    items(monthlyTop.length()) { idx ->
                        val item = monthlyTop.optJSONObject(idx) ?: return@items
                        val rank = item.optInt("rank", idx + 1)
                        val isTop5 = rank <= 5
                        GlassCard(
                            borderColor = if (isTop5) TwColors.GoldAccent.copy(alpha = 0.5f) else TwColors.CardBorder,
                            onClick = { onOpenStock(item.optString("ticker")) }
                        ) {
                            Column(Modifier.padding(14.dp), verticalArrangement = Arrangement.spacedBy(6.dp)) {
                                Row(Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.SpaceBetween, verticalAlignment = Alignment.CenterVertically) {
                                    Row(verticalAlignment = Alignment.CenterVertically) {
                                        Text("#$rank ", color = if (isTop5) TwColors.GoldBright else TwColors.TextSecondary, fontWeight = FontWeight.ExtraBold, fontSize = 15.sp)
                                        Text("${item.optString("ticker")} ${item.optString("name")}", color = TwColors.TextPrimary, fontWeight = FontWeight.Bold, fontSize = 15.sp)
                                    }
                                    Text(
                                        "${String.format("%.1f", item.optDouble("gold_score", 0.0))} 分",
                                        color = TwColors.GoldBright,
                                        fontWeight = FontWeight.ExtraBold,
                                        fontSize = 15.5.sp
                                    )
                                }
                                Row(Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.SpaceBetween) {
                                    Text("收 ${formatPrice(item.optDouble("close"))}", color = TwColors.TextPrimary, fontSize = 12.5.sp)
                                    Text("YoY ${formatSignedPct(item.optDouble("yoy_pct"))}", color = TwColors.TwRedBright, fontSize = 12.5.sp, fontWeight = FontWeight.SemiBold)
                                    Text("RS60 ${formatSignedPct(item.optDouble("rs60_pct"))}", color = TwColors.CyanAccent, fontSize = 12.5.sp, fontWeight = FontWeight.SemiBold)
                                }
                                Text(item.optString("zone_label", ""), color = TwColors.TextMuted, fontSize = 11.5.sp)
                            }
                        }
                    }
                }
            }

            1 -> {
                item {
                    Text("甲軌主流波段候選 (${trackA.length()})", color = TwColors.TextPrimary, fontWeight = FontWeight.Bold, fontSize = 15.sp)
                }
                if (trackA.length() == 0) {
                    item {
                        GlassCard {
                            Text("今日大盤環境下無新增甲軌候選，請參考「趨勢獵人」之抗跌領頭羊備戰池。", color = TwColors.TextSecondary, fontSize = 13.sp, modifier = Modifier.padding(16.dp))
                        }
                    }
                } else {
                    items(trackA.length()) { idx ->
                        val item = trackA.optJSONObject(idx) ?: return@items
                        ScreenerSimpleRow(item) { onOpenStock(item.optString("ticker")) }
                    }
                }

                if (earlyWatch.length() > 0) {
                    item {
                        Spacer(Modifier.height(4.dp))
                        Text("早鳥觀察名單 (${earlyWatch.length()})", color = TwColors.GoldBright, fontWeight = FontWeight.Bold, fontSize = 15.sp)
                    }
                    items(earlyWatch.length()) { idx ->
                        val item = earlyWatch.optJSONObject(idx) ?: return@items
                        ScreenerSimpleRow(item) { onOpenStock(item.optString("ticker")) }
                    }
                }
            }

            2 -> {
                item {
                    GlassCard {
                        Column(Modifier.padding(15.dp), verticalArrangement = Arrangement.spacedBy(10.dp)) {
                            Text("單股歷史策略回測", color = TwColors.TextPrimary, fontWeight = FontWeight.Bold, fontSize = 15.5.sp)
                            Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                                OutlinedTextField(
                                    value = btTicker,
                                    onValueChange = { btTicker = it },
                                    label = { Text("股號") },
                                    singleLine = true,
                                    modifier = Modifier.weight(1f)
                                )
                                OutlinedTextField(
                                    value = btStart,
                                    onValueChange = { btStart = it },
                                    label = { Text("起始日期") },
                                    singleLine = true,
                                    modifier = Modifier.weight(1.3f)
                                )
                            }
                            Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                                listOf("2020-01-01", "2023-01-01", "2024-01-01").forEach { preset ->
                                    Box(
                                        modifier = Modifier
                                            .clip(RoundedCornerShape(8.dp))
                                            .background(if (btStart == preset) TwColors.CyanBg else TwColors.BgCanvas)
                                            .springBounceClickable { btStart = preset }
                                            .padding(horizontal = 10.dp, vertical = 6.dp)
                                    ) {
                                        Text(preset.take(4) + "年起", color = if (btStart == preset) TwColors.CyanAccent else TwColors.TextSecondary, fontSize = 11.5.sp)
                                    }
                                }
                            }
                            Button(
                                onClick = { if (btTicker.isNotBlank()) onRunBacktest(btTicker.trim(), btStart.trim()) },
                                enabled = !state.isRunningBacktest,
                                modifier = Modifier.fillMaxWidth(),
                                colors = ButtonDefaults.buttonColors(containerColor = TwColors.CyanAccent, contentColor = Color(0xFF04101B)),
                                shape = RoundedCornerShape(12.dp)
                            ) {
                                Text(if (state.isRunningBacktest) "回測運算中..." else "▶ 開始歷史回測", fontWeight = FontWeight.Bold)
                            }
                        }
                    }
                }

                if (state.isRunningBacktest) {
                    item { ShimmerBlock(height = 140.dp) }
                }

                val bt = state.backtestResult
                if (bt != null) {
                    val sim = bt.optJSONObject("simulation") ?: bt.optJSONObject("summary")
                    val trades = sim?.optJSONArray("trades") ?: bt.optJSONArray("trades") ?: JSONArray()
                    item {
                        GlassCard(borderColor = TwColors.CyanAccent.copy(alpha = 0.45f)) {
                            Column(Modifier.padding(15.dp), verticalArrangement = Arrangement.spacedBy(8.dp)) {
                                Text(
                                    "${bt.optString("ticker")} ${bt.optString("name")} 回測摘要",
                                    color = TwColors.TextPrimary,
                                    fontWeight = FontWeight.Bold,
                                    fontSize = 15.5.sp
                                )
                                val wr = sim?.optDouble("win_rate_pct")?.takeIf { !it.isNaN() }
                                val tot = sim?.optDouble("total_return_pct")?.takeIf { !it.isNaN() }
                                val avg = sim?.optDouble("avg_return_pct")?.takeIf { !it.isNaN() }
                                val cnt = sim?.optInt("total_trades", trades.length()) ?: trades.length()
                                Row(Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.SpaceBetween) {
                                    Text("交易 $cnt 筆", color = TwColors.TextSecondary, fontSize = 13.sp)
                                    Text("勝率 ${wr?.let { String.format("%.1f%%", it) } ?: "N/A"}", color = TwColors.GoldBright, fontWeight = FontWeight.Bold, fontSize = 13.sp)
                                    Text("累計 ${formatSignedPct(tot)}", color = twChangeColor(tot), fontWeight = FontWeight.ExtraBold, fontSize = 13.5.sp)
                                }
                                if (avg != null) {
                                    Text("單筆平均淨報酬：${formatSignedPct(avg)}", color = twChangeColor(avg), fontSize = 12.5.sp)
                                }
                            }
                        }
                    }
                    items(trades.length()) { idx ->
                        val tr = trades.optJSONObject(idx) ?: return@items
                        val r = if (tr.isNull("return_pct")) null else tr.optDouble("return_pct")
                        GlassCard {
                            Row(Modifier.fillMaxWidth().padding(12.dp), horizontalArrangement = Arrangement.SpaceBetween, verticalAlignment = Alignment.CenterVertically) {
                                Column {
                                    Text("${tr.optString("entry_date")} → ${tr.optString("exit_date")}", color = TwColors.TextPrimary, fontSize = 13.sp, fontWeight = FontWeight.SemiBold)
                                    Text(tr.optString("exit_reason", tr.optString("signal", "")), color = TwColors.TextMuted, fontSize = 11.5.sp)
                                }
                                Text(formatSignedPct(r), color = twChangeColor(r), fontWeight = FontWeight.Bold, fontSize = 15.sp)
                            }
                        }
                    }
                }
            }
        }
    }
}

@Composable
private fun ScreenerSimpleRow(item: JSONObject, onClick: () -> Unit) {
    val close = if (item.isNull("close")) null else item.optDouble("close")
    val chg = if (item.isNull("change_pct")) null else item.optDouble("change_pct")
    GlassCard(onClick = onClick) {
        Row(
            modifier = Modifier.fillMaxWidth().padding(14.dp),
            horizontalArrangement = Arrangement.SpaceBetween,
            verticalAlignment = Alignment.CenterVertically
        ) {
            Column(Modifier.weight(1f)) {
                Text("${item.optString("ticker")} ${item.optString("name")}", color = TwColors.TextPrimary, fontWeight = FontWeight.Bold, fontSize = 15.sp)
                Text(item.optString("sector", item.optString("reason", "")), color = TwColors.TextMuted, fontSize = 11.5.sp)
            }
            Column(horizontalAlignment = Alignment.End) {
                Text(formatPrice(close), color = TwColors.TextPrimary, fontWeight = FontWeight.Bold, fontSize = 15.sp)
                Text(formatSignedPct(chg), color = twChangeColor(chg), fontSize = 11.5.sp, fontWeight = FontWeight.Bold)
            }
        }
    }
}
