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
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.foundation.text.KeyboardOptions
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.rounded.Add
import androidx.compose.material.icons.rounded.CheckCircle
import androidx.compose.material.icons.rounded.DeleteOutline
import androidx.compose.material3.AlertDialog
import androidx.compose.material3.Button
import androidx.compose.material3.ButtonDefaults
import androidx.compose.material3.Icon
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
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
import androidx.compose.ui.text.input.KeyboardType
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import com.tw4d.tracker.ui.theme.GlassCard
import com.tw4d.tracker.ui.theme.TwColors
import com.tw4d.tracker.ui.theme.formatPrice
import com.tw4d.tracker.ui.theme.formatSignedPct
import com.tw4d.tracker.ui.theme.springBounceClickable
import com.tw4d.tracker.ui.theme.twChangeColor
import com.tw4d.tracker.viewmodel.AppUiState
import org.json.JSONArray
import org.json.JSONObject

@Composable
fun PortfolioScreen(
    state: AppUiState,
    onOpenStock: (String) -> Unit,
    onAddHolding: (String, String, String, Double, Double, Int, String) -> Unit,
    onCloseHolding: (String, Double, String, String) -> Unit,
    onDeleteHolding: (String) -> Unit,
    onToggleWatchlist: (String, String, Double) -> Unit,
) {
    var subTab by remember { mutableIntStateOf(0) } // 0=持股H3, 1=自選, 2=歷史交易
    var showAddDialog by remember { mutableStateOf(false) }
    var closingTarget by remember { mutableStateOf<JSONObject?>(null) }

    val port = state.portfolio
    val positions = port?.optJSONArray("positions") ?: JSONArray()
    val watchlist = port?.optJSONArray("watchlist") ?: JSONArray()
    val journal = port?.optJSONArray("journal") ?: JSONArray()

    LazyColumn(
        modifier = Modifier.fillMaxSize(),
        contentPadding = PaddingValues(start = 16.dp, end = 16.dp, top = 8.dp, bottom = 112.dp),
        verticalArrangement = Arrangement.spacedBy(12.dp)
    ) {
        // 頂部子分頁 ＋ 新增持股按鈕
        item {
            Row(
                modifier = Modifier.fillMaxWidth(),
                horizontalArrangement = Arrangement.spacedBy(8.dp),
                verticalAlignment = Alignment.CenterVertically
            ) {
                Row(
                    modifier = Modifier
                        .weight(1f)
                        .clip(RoundedCornerShape(14.dp))
                        .background(Color(0xFF0E1629))
                        .padding(4.dp),
                    horizontalArrangement = Arrangement.spacedBy(4.dp)
                ) {
                    listOf("💼 持股 (${positions.length()})", "⭐ 自選 (${watchlist.length()})", "📒 紀錄").forEachIndexed { i, t ->
                        val sel = subTab == i
                        Box(
                            modifier = Modifier
                                .weight(1f)
                                .clip(RoundedCornerShape(10.dp))
                                .background(if (sel) TwColors.CyanBg else Color.Transparent)
                                .springBounceClickable { subTab = i }
                                .padding(vertical = 8.dp),
                            contentAlignment = Alignment.Center
                        ) {
                            Text(t, color = if (sel) TwColors.CyanAccent else TwColors.TextSecondary, fontSize = 11.5.sp, fontWeight = FontWeight.Bold, maxLines = 1)
                        }
                    }
                }
                Box(
                    modifier = Modifier
                        .clip(RoundedCornerShape(13.dp))
                        .background(TwColors.CyanAccent)
                        .springBounceClickable { showAddDialog = true }
                        .padding(horizontal = 12.dp, vertical = 10.dp)
                ) {
                    Icon(Icons.Rounded.Add, "新增持股", tint = Color(0xFF04101B), modifier = Modifier.size(18.dp))
                }
            }
        }

        when (subTab) {
            0 -> {
                if (positions.length() == 0) {
                    item {
                        GlassCard(onClick = { showAddDialog = true }) {
                            Column(Modifier.padding(20.dp), verticalArrangement = Arrangement.spacedBy(6.dp)) {
                                Text("目前尚無追蹤持股", color = TwColors.TextPrimary, fontWeight = FontWeight.Bold, fontSize = 15.sp)
                                Text("點此新增第一筆持股（支援 H 軌兩日確認停損 ＋ -13% 災難保護），或前往設定頁從電腦同步。", color = TwColors.TextSecondary, fontSize = 12.5.sp)
                            }
                        }
                    }
                } else {
                    items(positions.length()) { idx ->
                        val pos = positions.optJSONObject(idx) ?: return@items
                        HoldingH3Card(
                            pos = pos,
                            onClick = { onOpenStock(pos.optString("ticker")) },
                            onCloseClick = { closingTarget = pos },
                            onDeleteClick = { onDeleteHolding(pos.optString("ticker")) }
                        )
                    }
                }
            }

            1 -> {
                if (watchlist.length() == 0) {
                    item {
                        GlassCard {
                            Text("尚無自選追蹤標的。可在任一個股詳情頁點右上角「⭐」加入追蹤。", color = TwColors.TextSecondary, fontSize = 13.sp, modifier = Modifier.padding(16.dp))
                        }
                    }
                } else {
                    items(watchlist.length()) { idx ->
                        val w = watchlist.optJSONObject(idx) ?: return@items
                        val tk = w.optString("ticker")
                        val nm = w.optString("name")
                        val close = if (w.isNull("latest_close")) null else w.optDouble("latest_close")
                        val chg = if (w.isNull("latest_chg_pct")) null else w.optDouble("latest_chg_pct")
                        GlassCard(onClick = { onOpenStock(tk) }) {
                            Row(
                                modifier = Modifier.fillMaxWidth().padding(14.dp),
                                horizontalArrangement = Arrangement.SpaceBetween,
                                verticalAlignment = Alignment.CenterVertically
                            ) {
                                Column {
                                    Text("$tk $nm", color = TwColors.TextPrimary, fontWeight = FontWeight.Bold, fontSize = 15.sp)
                                    val wp = if (w.isNull("watch_price")) null else w.optDouble("watch_price")
                                    Text("觀察價：${formatPrice(wp)}｜${w.optString("latest_date", "")}", color = TwColors.TextMuted, fontSize = 11.5.sp)
                                }
                                Row(verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(10.dp)) {
                                    Column(horizontalAlignment = Alignment.End) {
                                        Text(formatPrice(close), color = TwColors.TextPrimary, fontWeight = FontWeight.Bold, fontSize = 15.sp)
                                        Text(formatSignedPct(chg), color = twChangeColor(chg), fontSize = 11.5.sp, fontWeight = FontWeight.Bold)
                                    }
                                    Icon(
                                        Icons.Rounded.DeleteOutline,
                                        "移除",
                                        tint = TwColors.TextMuted,
                                        modifier = Modifier.size(20.dp).springBounceClickable { onToggleWatchlist(tk, nm, 0.0) }
                                    )
                                }
                            }
                        }
                    }
                }
            }

            2 -> {
                if (journal.length() == 0) {
                    item {
                        GlassCard {
                            Text("尚無歷史平倉交易紀錄。", color = TwColors.TextSecondary, fontSize = 13.sp, modifier = Modifier.padding(16.dp))
                        }
                    }
                } else {
                    items(journal.length()) { idx ->
                        val j = journal.optJSONObject(idx) ?: return@items
                        val ret = j.optString("return_pct", "").toDoubleOrNull()
                        GlassCard(onClick = { onOpenStock(j.optString("ticker")) }) {
                            Column(Modifier.padding(14.dp), verticalArrangement = Arrangement.spacedBy(4.dp)) {
                                Row(Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.SpaceBetween) {
                                    Text("${j.optString("ticker")} ${j.optString("name")} (${j.optString("track")}軌)", color = TwColors.TextPrimary, fontWeight = FontWeight.Bold, fontSize = 14.5.sp)
                                    Text(formatSignedPct(ret), color = twChangeColor(ret), fontWeight = FontWeight.ExtraBold, fontSize = 15.sp)
                                }
                                Text("${j.optString("entry_date")} (${j.optString("entry_price")}) → ${j.optString("exit_date")} (${j.optString("exit_price")})", color = TwColors.TextSecondary, fontSize = 12.sp)
                                val notes = j.optString("exit_trigger", "") + " " + j.optString("notes", "")
                                if (notes.isNotBlank()) Text(notes.trim(), color = TwColors.TextMuted, fontSize = 11.5.sp)
                            }
                        }
                    }
                }
            }
        }
    }

    if (showAddDialog) {
        AddHoldingDialog(
            onDismiss = { showAddDialog = false },
            onConfirm = { tk, nm, trk, cost, low, stg, reason ->
                onAddHolding(tk, nm, trk, cost, low, stg, reason)
                showAddDialog = false
            }
        )
    }

    closingTarget?.let { target ->
        CloseHoldingDialog(
            pos = target,
            onDismiss = { closingTarget = null },
            onConfirm = { price, trig, note ->
                onCloseHolding(target.optString("ticker"), price, trig, note)
                closingTarget = null
            }
        )
    }
}

@Composable
private fun HoldingH3Card(
    pos: JSONObject,
    onClick: () -> Unit,
    onCloseClick: () -> Unit,
    onDeleteClick: () -> Unit,
) {
    val ticker = pos.optString("ticker")
    val name = pos.optString("name")
    val track = pos.optString("track", "H")
    val cost = if (pos.isNull("avg_cost")) null else pos.optDouble("avg_cost")
    val cur = if (pos.isNull("current_price")) null else pos.optDouble("current_price")
    val ret = if (pos.isNull("return_pct")) null else pos.optDouble("return_pct")
    val stop = if (pos.isNull("hard_stop_price")) null else pos.optDouble("hard_stop_price")
    val alerts = pos.optJSONArray("alerts") ?: JSONArray()
    val hSig = pos.optString("h_exit_signal", "")
    val redCnt = pos.optInt("red_light_count", 0)

    val borderColor = when {
        hSig.contains("確認跌破") || hSig.contains("災難") || redCnt >= 2 -> TwColors.TwRed.copy(alpha = 0.7f)
        hSig.contains("警戒") || alerts.length() > 0 -> TwColors.GoldAccent.copy(alpha = 0.6f)
        else -> TwColors.CardBorder
    }

    GlassCard(borderColor = borderColor, onClick = onClick) {
        Column(Modifier.padding(15.dp), verticalArrangement = Arrangement.spacedBy(8.dp)) {
            Row(Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.SpaceBetween, verticalAlignment = Alignment.CenterVertically) {
                Row(verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(6.dp)) {
                    Text("$ticker $name", color = TwColors.TextPrimary, fontWeight = FontWeight.Bold, fontSize = 16.sp)
                    Text(
                        "${track}軌",
                        color = TwColors.CyanAccent,
                        fontSize = 11.sp,
                        fontWeight = FontWeight.Bold,
                        modifier = Modifier.clip(RoundedCornerShape(6.dp)).background(TwColors.CyanBg).padding(horizontal = 6.dp, vertical = 2.dp)
                    )
                }
                Text(formatSignedPct(ret), color = twChangeColor(ret), fontWeight = FontWeight.ExtraBold, fontSize = 18.sp)
            }

            Row(Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.SpaceBetween) {
                Text("成本 ${formatPrice(cost)}", color = TwColors.TextSecondary, fontSize = 12.5.sp)
                Text("現價 ${formatPrice(cur)}", color = TwColors.TextPrimary, fontSize = 12.5.sp, fontWeight = FontWeight.SemiBold)
                Text("防守 ${formatPrice(stop)}", color = TwColors.GoldBright, fontSize = 12.5.sp, fontWeight = FontWeight.SemiBold)
            }

            if (hSig.isNotBlank()) {
                Box(
                    modifier = Modifier
                        .fillMaxWidth()
                        .clip(RoundedCornerShape(10.dp))
                        .background(if (hSig.contains("確認") || hSig.contains("災難")) TwColors.TwRedBg else TwColors.GoldBg)
                        .padding(horizontal = 10.dp, vertical = 7.dp)
                ) {
                    Text(hSig, color = if (hSig.contains("確認") || hSig.contains("災難")) TwColors.TwRedBright else TwColors.GoldBright, fontSize = 12.sp, fontWeight = FontWeight.Bold)
                }
            }

            for (i in 0 until minOf(alerts.length(), 3)) {
                Text("• ${alerts.optString(i)}", color = TwColors.TextSecondary, fontSize = 11.5.sp)
            }

            Row(Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.End, verticalAlignment = Alignment.CenterVertically) {
                Row(
                    modifier = Modifier
                        .clip(RoundedCornerShape(8.dp))
                        .background(TwColors.TwGreenBg)
                        .springBounceClickable(onClick = onCloseClick)
                        .padding(horizontal = 10.dp, vertical = 6.dp),
                    verticalAlignment = Alignment.CenterVertically
                ) {
                    Icon(Icons.Rounded.CheckCircle, null, tint = TwColors.TwGreenBright, modifier = Modifier.size(14.dp))
                    Spacer(Modifier.width(4.dp))
                    Text("平倉入帳", color = TwColors.TwGreenBright, fontSize = 11.5.sp, fontWeight = FontWeight.Bold)
                }
                Spacer(Modifier.width(8.dp))
                Icon(
                    Icons.Rounded.DeleteOutline,
                    "刪除",
                    tint = TwColors.TextMuted,
                    modifier = Modifier.size(20.dp).springBounceClickable(onClick = onDeleteClick)
                )
            }
        }
    }
}

@Composable
private fun AddHoldingDialog(
    onDismiss: () -> Unit,
    onConfirm: (String, String, String, Double, Double, Int, String) -> Unit,
) {
    var ticker by remember { mutableStateOf("") }
    var track by remember { mutableStateOf("H") }
    var cost by remember { mutableStateOf("") }
    var low by remember { mutableStateOf("") }
    var reason by remember { mutableStateOf("") }

    AlertDialog(
        onDismissRequest = onDismiss,
        containerColor = TwColors.CardElevated,
        title = { Text("新增持股（啟用 H3 監控）", color = TwColors.TextPrimary, fontWeight = FontWeight.Bold) },
        text = {
            Column(verticalArrangement = Arrangement.spacedBy(8.dp)) {
                OutlinedTextField(value = ticker, onValueChange = { ticker = it }, label = { Text("股票代號（例：3029）") }, singleLine = true)
                Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                    listOf("H" to "H 趨勢獵人", "A" to "A 波段", "B" to "B 短波").forEach { (code, lbl) ->
                        Box(
                            modifier = Modifier
                                .weight(1f)
                                .clip(RoundedCornerShape(8.dp))
                                .background(if (track == code) TwColors.CyanBg else TwColors.BgCanvas)
                                .springBounceClickable { track = code }
                                .padding(vertical = 8.dp),
                            contentAlignment = Alignment.Center
                        ) {
                            Text(lbl, color = if (track == code) TwColors.CyanAccent else TwColors.TextSecondary, fontSize = 11.5.sp, fontWeight = FontWeight.Bold)
                        }
                    }
                }
                OutlinedTextField(
                    value = cost,
                    onValueChange = { cost = it },
                    label = { Text("進場成本價") },
                    keyboardOptions = KeyboardOptions(keyboardType = KeyboardType.Decimal),
                    singleLine = true
                )
                OutlinedTextField(
                    value = low,
                    onValueChange = { low = it },
                    label = { Text("突破日低點（選填，預設 -6%）") },
                    keyboardOptions = KeyboardOptions(keyboardType = KeyboardType.Decimal),
                    singleLine = true
                )
                OutlinedTextField(value = reason, onValueChange = { reason = it }, label = { Text("進場理由筆記（選填）") }, singleLine = true)
            }
        },
        confirmButton = {
            Button(
                onClick = {
                    val c = cost.toDoubleOrNull() ?: return@Button
                    val l = low.toDoubleOrNull() ?: (c * 0.94)
                    if (ticker.isNotBlank() && c > 0) {
                        onConfirm(ticker.trim(), "", track, c, l, 1, reason.trim())
                    }
                },
                colors = ButtonDefaults.buttonColors(containerColor = TwColors.CyanAccent, contentColor = Color(0xFF04101B))
            ) { Text("儲存持股", fontWeight = FontWeight.Bold) }
        },
        dismissButton = { TextButton(onClick = onDismiss) { Text("取消", color = TwColors.TextSecondary) } }
    )
}

@Composable
private fun CloseHoldingDialog(
    pos: JSONObject,
    onDismiss: () -> Unit,
    onConfirm: (Double, String, String) -> Unit,
) {
    var exitPrice by remember { mutableStateOf(pos.optDouble("current_price", 0.0).takeIf { it > 0 }?.toString() ?: "") }
    var trigger by remember { mutableStateOf("H3 兩日確認出場") }
    var notes by remember { mutableStateOf("") }

    AlertDialog(
        onDismissRequest = onDismiss,
        containerColor = TwColors.CardElevated,
        title = { Text("平倉結算：${pos.optString("ticker")} ${pos.optString("name")}", color = TwColors.TextPrimary, fontWeight = FontWeight.Bold) },
        text = {
            Column(verticalArrangement = Arrangement.spacedBy(8.dp)) {
                OutlinedTextField(
                    value = exitPrice,
                    onValueChange = { exitPrice = it },
                    label = { Text("實際出場成交價") },
                    keyboardOptions = KeyboardOptions(keyboardType = KeyboardType.Decimal),
                    singleLine = true
                )
                OutlinedTextField(value = trigger, onValueChange = { trigger = it }, label = { Text("出場原因／觸發規則") }, singleLine = true)
                OutlinedTextField(value = notes, onValueChange = { notes = it }, label = { Text("復盤心得（選填）") }, singleLine = true)
            }
        },
        confirmButton = {
            Button(
                onClick = {
                    val p = exitPrice.toDoubleOrNull() ?: return@Button
                    if (p > 0) onConfirm(p, trigger, notes)
                },
                colors = ButtonDefaults.buttonColors(containerColor = TwColors.TwGreen, contentColor = Color.White)
            ) { Text("確認平倉", fontWeight = FontWeight.Bold) }
        },
        dismissButton = { TextButton(onClick = onDismiss) { Text("取消", color = TwColors.TextSecondary) } }
    )
}
