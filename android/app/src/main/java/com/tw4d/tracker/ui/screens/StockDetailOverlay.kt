package com.tw4d.tracker.ui.screens

import androidx.activity.compose.BackHandler
import androidx.compose.foundation.background
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.PaddingValues
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.WindowInsets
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
import androidx.compose.material.icons.automirrored.rounded.ArrowBack
import androidx.compose.material.icons.rounded.Add
import androidx.compose.material.icons.rounded.Refresh
import androidx.compose.material.icons.rounded.Star
import androidx.compose.material.icons.rounded.StarBorder
import androidx.compose.material3.Icon
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableIntStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import com.tw4d.tracker.ui.charts.InteractiveKLineChart
import com.tw4d.tracker.ui.charts.PriceRevenueDualChart
import com.tw4d.tracker.ui.charts.parseCandles
import com.tw4d.tracker.ui.charts.parsePriceRevSeries
import com.tw4d.tracker.ui.theme.GlassCard
import com.tw4d.tracker.ui.theme.ShimmerBlock
import com.tw4d.tracker.ui.theme.TwColors
import com.tw4d.tracker.ui.theme.formatPrice
import com.tw4d.tracker.ui.theme.formatSignedPct
import com.tw4d.tracker.ui.theme.springBounceClickable
import com.tw4d.tracker.ui.theme.twChangeColor
import org.json.JSONArray
import org.json.JSONObject

@Composable
fun StockDetailOverlay(
    ticker: String,
    checkup: JSONObject?,
    isLoading: Boolean,
    onClose: () -> Unit,
    onFetchHistory: () -> Unit,
    onToggleWatchlist: (String, String, Double) -> Unit,
    onAddHoldingQuick: (String, String, Double) -> Unit,
) {
    // 完整支援 One UI 8.5 / Android 16 預測返回手勢
    BackHandler(onBack = onClose)

    var chartMode by remember(ticker) { mutableIntStateOf(0) } // 0=K線, 1=股價×營收

    Box(
        modifier = Modifier
            .fillMaxSize()
            .background(TwColors.BgDeep)
            .statusBarsPadding()
            .navigationBarsPadding()
    ) {
        Column(modifier = Modifier.fillMaxSize()) {
            // 頂部標題與快捷動作
            Row(
                modifier = Modifier
                    .fillMaxWidth()
                    .padding(horizontal = 14.dp, vertical = 10.dp),
                verticalAlignment = Alignment.CenterVertically,
                horizontalArrangement = Arrangement.SpaceBetween
            ) {
                Row(verticalAlignment = Alignment.CenterVertically, modifier = Modifier.weight(1f)) {
                    Box(
                        modifier = Modifier
                            .size(38.dp)
                            .clip(CircleShape)
                            .background(TwColors.CardSurface)
                            .springBounceClickable(onClick = onClose),
                        contentAlignment = Alignment.Center
                    ) {
                        Icon(Icons.AutoMirrored.Rounded.ArrowBack, "返回", tint = TwColors.TextPrimary, modifier = Modifier.size(20.dp))
                    }
                    Spacer(Modifier.width(10.dp))
                    Column {
                        val name = checkup?.optString("name", "") ?: ""
                        Text(
                            text = if (name.isNotBlank()) "$ticker $name" else ticker,
                            color = TwColors.TextPrimary,
                            fontWeight = FontWeight.Bold,
                            fontSize = 17.sp,
                            maxLines = 1,
                            overflow = TextOverflow.Ellipsis
                        )
                        val mkt = checkup?.optString("market", "") ?: ""
                        val ind = checkup?.optString("industry", "") ?: ""
                        Text(
                            text = listOf(mkt, ind).filter { it.isNotBlank() }.joinToString(" ｜ "),
                            color = TwColors.TextMuted,
                            fontSize = 11.5.sp
                        )
                    }
                }

                Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                    val inWl = checkup?.optBoolean("in_watchlist", false) ?: false
                    val closeVal = checkup?.optDouble("latest_close")?.takeIf { !it.isNaN() } ?: 0.0
                    val nameVal = checkup?.optString("name", ticker) ?: ticker

                    Box(
                        modifier = Modifier
                            .size(38.dp)
                            .clip(CircleShape)
                            .background(if (inWl) TwColors.GoldBg else TwColors.CardSurface)
                            .springBounceClickable { onToggleWatchlist(ticker, nameVal, closeVal) },
                        contentAlignment = Alignment.Center
                    ) {
                        Icon(
                            if (inWl) Icons.Rounded.Star else Icons.Rounded.StarBorder,
                            "自選",
                            tint = if (inWl) TwColors.GoldBright else TwColors.TextSecondary,
                            modifier = Modifier.size(20.dp)
                        )
                    }
                    Box(
                        modifier = Modifier
                            .size(38.dp)
                            .clip(CircleShape)
                            .background(TwColors.CyanBg)
                            .springBounceClickable { onAddHoldingQuick(ticker, nameVal, closeVal) },
                        contentAlignment = Alignment.Center
                    ) {
                        Icon(Icons.Rounded.Add, "加入持股", tint = TwColors.CyanAccent, modifier = Modifier.size(20.dp))
                    }
                    Box(
                        modifier = Modifier
                            .size(38.dp)
                            .clip(CircleShape)
                            .background(TwColors.CardSurface)
                            .springBounceClickable(onClick = onFetchHistory),
                        contentAlignment = Alignment.Center
                    ) {
                        Icon(Icons.Rounded.Refresh, "補抓歷史", tint = TwColors.TextSecondary, modifier = Modifier.size(18.dp))
                    }
                }
            }

            if (isLoading && checkup == null) {
                Column(
                    modifier = Modifier.fillMaxSize().padding(16.dp),
                    verticalArrangement = Arrangement.spacedBy(12.dp)
                ) {
                    ShimmerBlock(height = 90.dp)
                    ShimmerBlock(height = 290.dp)
                    ShimmerBlock(height = 120.dp)
                }
            } else if (checkup != null) {
                val candles = remember(checkup) { parseCandles(checkup.optJSONArray("candles")) }
                val revSeries = remember(checkup) { parsePriceRevSeries(checkup.optJSONArray("price_rev_series")) }

                LazyColumn(
                    modifier = Modifier.fillMaxSize(),
                    contentPadding = PaddingValues(start = 16.dp, end = 16.dp, top = 4.dp, bottom = 36.dp),
                    verticalArrangement = Arrangement.spacedBy(12.dp)
                ) {
                    // 1. 價位與黃金起漲區標頭
                    item {
                        val close = if (checkup.isNull("latest_close")) null else checkup.optDouble("latest_close")
                        val chg = if (checkup.isNull("latest_change_pct")) null else checkup.optDouble("latest_change_pct")
                        val isGolden = checkup.optBoolean("is_golden_zone", false)
                        val caCount = checkup.optJSONArray("applied_corporate_actions")?.length() ?: 0

                        GlassCard(borderColor = if (isGolden) TwColors.GoldAccent.copy(alpha = 0.5f) else TwColors.CardBorder) {
                            Row(
                                modifier = Modifier.fillMaxWidth().padding(15.dp),
                                horizontalArrangement = Arrangement.SpaceBetween,
                                verticalAlignment = Alignment.CenterVertically
                            ) {
                                Column {
                                    Text(
                                        formatPrice(close),
                                        color = TwColors.TextPrimary,
                                        fontWeight = FontWeight.ExtraBold,
                                        fontSize = 28.sp
                                    )
                                    Text(
                                        "${checkup.optString("latest_date")}｜官方還原事件 $caCount 筆",
                                        color = TwColors.TextMuted,
                                        fontSize = 11.sp
                                    )
                                }
                                Column(horizontalAlignment = Alignment.End, verticalArrangement = Arrangement.spacedBy(6.dp)) {
                                    Text(
                                        formatSignedPct(chg),
                                        color = twChangeColor(chg),
                                        fontWeight = FontWeight.Bold,
                                        fontSize = 19.sp
                                    )
                                    Text(
                                        checkup.optString("chase_zone_label", ""),
                                        color = if (isGolden) TwColors.GoldBright else TwColors.TextSecondary,
                                        fontSize = 11.5.sp,
                                        fontWeight = FontWeight.Bold,
                                        modifier = Modifier
                                            .clip(RoundedCornerShape(8.dp))
                                            .background(if (isGolden) TwColors.GoldBg else Color(0xFF1E293B))
                                            .padding(horizontal = 8.dp, vertical = 3.dp)
                                    )
                                }
                            }
                        }
                    }

                    // 2. 圖表切換（互動 K 線 / 股價×營收雙軸圖）
                    item {
                        GlassCard {
                            Column(Modifier.padding(12.dp), verticalArrangement = Arrangement.spacedBy(10.dp)) {
                                Row(
                                    modifier = Modifier
                                        .fillMaxWidth()
                                        .clip(RoundedCornerShape(10.dp))
                                        .background(Color(0xFF0A101E))
                                        .padding(3.dp),
                                    horizontalArrangement = Arrangement.spacedBy(4.dp)
                                ) {
                                    listOf("📈 還原日 K 線", "📊 股價 × 月營收圖").forEachIndexed { idx, lbl ->
                                        val sel = chartMode == idx
                                        Box(
                                            modifier = Modifier
                                                .weight(1f)
                                                .clip(RoundedCornerShape(8.dp))
                                                .background(if (sel) TwColors.CyanBg else Color.Transparent)
                                                .springBounceClickable { chartMode = idx }
                                                .padding(vertical = 8.dp),
                                            contentAlignment = Alignment.Center
                                        ) {
                                            Text(
                                                lbl,
                                                color = if (sel) TwColors.CyanAccent else TwColors.TextSecondary,
                                                fontSize = 12.5.sp,
                                                fontWeight = FontWeight.Bold
                                            )
                                        }
                                    }
                                }

                                if (chartMode == 0) {
                                    InteractiveKLineChart(candles = candles)
                                } else {
                                    PriceRevenueDualChart(series = revSeries)
                                }
                            }
                        }
                    }

                    // 3. 六格關鍵量化指標
                    item {
                        val rs60 = if (checkup.isNull("rs60_pct")) null else checkup.optDouble("rs60_pct")
                        val vr = if (checkup.isNull("vol_ratio_5_60")) null else checkup.optDouble("vol_ratio_5_60")
                        val dist = if (checkup.isNull("dist_anchor_pct")) null else checkup.optDouble("dist_anchor_pct")
                        val ft20 = checkup.optDouble("ft_20d_lots", 0.0)
                        val val20 = if (checkup.isNull("avg_val20_yi")) null else checkup.optDouble("avg_val20_yi")
                        val margin = if (checkup.isNull("margin_usage_pct")) null else checkup.optDouble("margin_usage_pct")

                        Column(verticalArrangement = Arrangement.spacedBy(8.dp)) {
                            Row(Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                                KpiTile(Modifier.weight(1f), "RS60 強弱", formatSignedPct(rs60), twChangeColor(rs60))
                                KpiTile(Modifier.weight(1f), "5/60日量比", vr?.let { "${it}x" } ?: "N/A", TwColors.CyanAccent)
                                KpiTile(Modifier.weight(1f), "距年線乖離", formatSignedPct(dist), TwColors.GoldBright)
                            }
                            Row(Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                                KpiTile(Modifier.weight(1f), "20日法人", "${if (ft20 > 0) "+" else ""}${String.format("%,.0f", ft20)}張", if (ft20 > 0) TwColors.TwRedBright else TwColors.TwGreenBright)
                                KpiTile(Modifier.weight(1f), "20日均額", val20?.let { "${it}億" } ?: "N/A", TwColors.TextPrimary)
                                KpiTile(Modifier.weight(1f), "融資使用率", margin?.let { "${it}%" } ?: "N/A", TwColors.TextPrimary)
                            }
                        }
                    }

                    // 4. 防呆價位參考（非下單，純人工參考）
                    val guard = checkup.optJSONObject("guard_prices")
                    if (guard != null) {
                        item {
                            GlassCard {
                                Column(Modifier.padding(14.dp), verticalArrangement = Arrangement.spacedBy(8.dp)) {
                                    Text("🛡️ 人工執行防呆價位參考", color = TwColors.TextPrimary, fontWeight = FontWeight.Bold, fontSize = 14.5.sp)
                                    Row(Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.SpaceBetween) {
                                        Text("次日不追高上限 (+4%)", color = TwColors.TextSecondary, fontSize = 12.5.sp)
                                        Text(formatPrice(if (guard.isNull("chase_limit_4pct")) null else guard.optDouble("chase_limit_4pct")), color = TwColors.GoldBright, fontWeight = FontWeight.Bold, fontSize = 13.sp)
                                    }
                                    Row(Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.SpaceBetween) {
                                        Text("初始參考停損 (-10%)", color = TwColors.TextSecondary, fontSize = 12.5.sp)
                                        Text(formatPrice(if (guard.isNull("stop_10pct")) null else guard.optDouble("stop_10pct")), color = TwColors.TwGreenBright, fontWeight = FontWeight.Bold, fontSize = 13.sp)
                                    }
                                    Row(Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.SpaceBetween) {
                                        Text("H3 單日災難線 (-13%)", color = TwColors.TextSecondary, fontSize = 12.5.sp)
                                        Text(formatPrice(if (guard.isNull("catastrophe_13pct")) null else guard.optDouble("catastrophe_13pct")), color = TwColors.TwRedBright, fontWeight = FontWeight.Bold, fontSize = 13.sp)
                                    }
                                }
                            }
                        }
                    }

                    // 5. 新聞與 PTT 討論（已將 100 轉「爆」）
                    val news = checkup.optJSONArray("news") ?: JSONArray()
                    if (news.length() > 0) {
                        item {
                            GlassCard {
                                Column(Modifier.padding(14.dp), verticalArrangement = Arrangement.spacedBy(8.dp)) {
                                    Text("📰 近期新聞與 PTT 討論", color = TwColors.TextPrimary, fontWeight = FontWeight.Bold, fontSize = 14.5.sp)
                                    for (i in 0 until news.length()) {
                                        val n = news.optJSONObject(i) ?: continue
                                        val push = n.optString("push", "")
                                        Column(
                                            modifier = Modifier
                                                .fillMaxWidth()
                                                .clip(RoundedCornerShape(10.dp))
                                                .background(Color(0xFF0A101E))
                                                .padding(10.dp)
                                        ) {
                                            Row(horizontalArrangement = Arrangement.spacedBy(6.dp)) {
                                                Text("[${n.optString("source")}]", color = TwColors.CyanAccent, fontSize = 11.sp, fontWeight = FontWeight.Bold)
                                                if (push.isNotBlank()) {
                                                    Text("推 $push", color = TwColors.TwRedBright, fontSize = 11.sp, fontWeight = FontWeight.Bold)
                                                }
                                                Text(n.optString("date"), color = TwColors.TextMuted, fontSize = 11.sp)
                                            }
                                            Spacer(Modifier.height(2.dp))
                                            Text(n.optString("title"), color = TwColors.TextPrimary, fontSize = 12.5.sp, maxLines = 2, overflow = TextOverflow.Ellipsis)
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
}

@Composable
private fun KpiTile(modifier: Modifier, label: String, value: String, color: Color) {
    GlassCard(modifier = modifier, shape = RoundedCornerShape(13.dp)) {
        Column(Modifier.padding(10.dp), verticalArrangement = Arrangement.spacedBy(3.dp)) {
            Text(label, color = TwColors.TextMuted, fontSize = 10.5.sp)
            Text(value, color = color, fontWeight = FontWeight.Bold, fontSize = 14.sp, maxLines = 1)
        }
    }
}
