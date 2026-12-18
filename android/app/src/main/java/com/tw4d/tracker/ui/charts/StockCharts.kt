package com.tw4d.tracker.ui.charts

import androidx.compose.foundation.Canvas
import androidx.compose.foundation.background
import androidx.compose.foundation.gestures.detectDragGesturesAfterLongPress
import androidx.compose.foundation.gestures.detectHorizontalDragGestures
import androidx.compose.foundation.gestures.detectTapGestures
import androidx.compose.foundation.gestures.detectTransformGestures
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableFloatStateOf
import androidx.compose.runtime.mutableIntStateOf
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.geometry.CornerRadius
import androidx.compose.ui.geometry.Offset
import androidx.compose.ui.geometry.Size
import androidx.compose.ui.graphics.Brush
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.Path
import androidx.compose.ui.graphics.PathEffect
import androidx.compose.ui.graphics.StrokeCap
import androidx.compose.ui.graphics.StrokeJoin
import androidx.compose.ui.graphics.drawscope.Stroke
import androidx.compose.ui.hapticfeedback.HapticFeedbackType
import androidx.compose.ui.input.pointer.pointerInput
import androidx.compose.ui.platform.LocalHapticFeedback
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import com.tw4d.tracker.ui.theme.TwColors
import com.tw4d.tracker.ui.theme.formatPrice
import com.tw4d.tracker.ui.theme.formatSignedPct
import com.tw4d.tracker.ui.theme.twChangeColor
import org.json.JSONArray
import org.json.JSONObject
import kotlin.math.abs
import kotlin.math.max
import kotlin.math.min
import kotlin.math.roundToInt

data class CandlePoint(
    val date: String,
    val open: Double,
    val high: Double,
    val low: Double,
    val close: Double,
    val changePct: Double,
    val volumeLots: Double,
    val ma5: Double?,
    val ma10: Double?,
    val ma20: Double?,
    val ma60: Double?,
    val ma120: Double?,
    val ma240: Double?,
)

data class PriceRevPoint(
    val ym: String,
    val revYi: Double?,
    val yoyPct: Double?,
    val momPct: Double?,
    val close: Double?,
    val priceDate: String?,
)

fun parseCandles(arr: JSONArray?): List<CandlePoint> {
    if (arr == null) return emptyList()
    val out = ArrayList<CandlePoint>(arr.length())
    for (i in 0 until arr.length()) {
        val o = arr.optJSONObject(i) ?: continue
        fun optD(k: String): Double? = if (o.isNull(k)) null else o.optDouble(k).takeIf { !it.isNaN() }
        out.add(
            CandlePoint(
                date = o.optString("time", ""),
                open = o.optDouble("open", 0.0),
                high = o.optDouble("high", 0.0),
                low = o.optDouble("low", 0.0),
                close = o.optDouble("close", 0.0),
                changePct = o.optDouble("change_pct", 0.0),
                volumeLots = o.optDouble("volume", 0.0),
                ma5 = optD("ma5"),
                ma10 = optD("ma10"),
                ma20 = optD("ma20"),
                ma60 = optD("ma60"),
                ma120 = optD("ma120"),
                ma240 = optD("ma240"),
            )
        )
    }
    return out
}

fun parsePriceRevSeries(arr: JSONArray?): List<PriceRevPoint> {
    if (arr == null) return emptyList()
    val out = ArrayList<PriceRevPoint>(arr.length())
    for (i in 0 until arr.length()) {
        val o = arr.optJSONObject(i) ?: continue
        fun optD(k: String): Double? = if (o.isNull(k)) null else o.optDouble(k).takeIf { !it.isNaN() }
        out.add(
            PriceRevPoint(
                ym = o.optString("ym", ""),
                revYi = optD("rev_yi"),
                yoyPct = optD("yoy_pct"),
                momPct = optD("mom_pct"),
                close = optD("close"),
                priceDate = if (o.isNull("price_date")) null else o.optString("price_date"),
            )
        )
    }
    return out
}

/**
 * 原生 120Hz 互動 K 線圖（紅漲綠跌、5/20/60/240MA、成交量、雙指縮放、觸碰查價線＋震動回饋）
 */
@Composable
fun InteractiveKLineChart(
    candles: List<CandlePoint>,
    modifier: Modifier = Modifier,
) {
    if (candles.isEmpty()) {
        Box(
            modifier = modifier
                .fillMaxWidth()
                .height(260.dp)
                .clip(RoundedCornerShape(14.dp))
                .background(TwColors.BgCanvas),
            contentAlignment = Alignment.Center
        ) {
            Text("尚無足夠日 K 線資料", color = TwColors.TextMuted, fontSize = 13.sp)
        }
        return
    }

    val haptic = LocalHapticFeedback.current
    var visibleCount by remember(candles) { mutableIntStateOf(min(75, candles.size).coerceAtLeast(20)) }
    var endIndex by remember(candles) { mutableIntStateOf(candles.size) }
    var selectedOffset by remember(candles) { mutableIntStateOf(-1) } // 相對於目前可見視窗的索引

    val safeEnd = endIndex.coerceIn(min(visibleCount, candles.size), candles.size)
    val safeStart = (safeEnd - visibleCount).coerceAtLeast(0)
    val window = candles.subList(safeStart, safeEnd)
    val activeCandle = if (selectedOffset in window.indices) window[selectedOffset] else window.last()

    Column(modifier = modifier.fillMaxWidth()) {
        // 固定 2 行頂部查價列（零抖動！）
        Column(
            modifier = Modifier
                .fillMaxWidth()
                .clip(RoundedCornerShape(12.dp))
                .background(Color(0xFF0E1628))
                .padding(horizontal = 12.dp, vertical = 8.dp),
            verticalArrangement = Arrangement.spacedBy(4.dp)
        ) {
            Row(
                modifier = Modifier.fillMaxWidth(),
                horizontalArrangement = Arrangement.SpaceBetween,
                verticalAlignment = Alignment.CenterVertically
            ) {
                Text(
                    text = "${activeCandle.date}  收 ${formatPrice(activeCandle.close)} (${formatSignedPct(activeCandle.changePct)})",
                    color = twChangeColor(activeCandle.changePct),
                    fontSize = 12.5.sp,
                    fontWeight = FontWeight.Bold,
                    maxLines = 1,
                    overflow = TextOverflow.Ellipsis,
                )
                Text(
                    text = "量 ${String.format("%,.0f", activeCandle.volumeLots)}張",
                    color = TwColors.TextSecondary,
                    fontSize = 11.5.sp,
                    maxLines = 1,
                )
            }
            Row(
                modifier = Modifier.fillMaxWidth(),
                horizontalArrangement = Arrangement.spacedBy(10.dp),
                verticalAlignment = Alignment.CenterVertically
            ) {
                LegendChip("開", formatPrice(activeCandle.open), TwColors.TextSecondary)
                LegendChip("20M", formatPrice(activeCandle.ma20), Color(0xFF38BDF8))
                LegendChip("60M", formatPrice(activeCandle.ma60), Color(0xFFF59E0B))
                LegendChip("240M", formatPrice(activeCandle.ma240), Color(0xFFA78BFA))
            }
        }

        Spacer(Modifier.height(8.dp))

        Box(
            modifier = Modifier
                .fillMaxWidth()
                .height(255.dp)
                .clip(RoundedCornerShape(14.dp))
                .background(TwColors.BgCanvas)
                .pointerInput(candles) {
                    detectTransformGestures { _, pan, zoom, _ ->
                        if (abs(zoom - 1f) > 0.02f) {
                            val nextCnt = (visibleCount / zoom).roundToInt()
                                .coerceIn(20, min(180, candles.size))
                            visibleCount = nextCnt
                        }
                        if (abs(pan.x) > 3f) {
                            val stepWidth = (size.width / visibleCount.coerceAtLeast(1).toFloat()).coerceAtLeast(4f)
                            val deltaBars = (-pan.x / stepWidth).roundToInt()
                            if (deltaBars != 0) {
                                endIndex = (endIndex + deltaBars).coerceIn(min(visibleCount, candles.size), candles.size)
                                selectedOffset = -1
                            }
                        }
                    }
                }
                .pointerInput(window) {
                    detectTapGestures { offset ->
                        val idx = ((offset.x / size.width.coerceAtLeast(1)) * window.size).toInt()
                            .coerceIn(0, window.lastIndex)
                        selectedOffset = if (selectedOffset == idx) -1 else idx
                        haptic.performHapticFeedback(HapticFeedbackType.TextHandleMove)
                    }
                }
                .pointerInput(window) {
                    detectDragGesturesAfterLongPress(
                        onDragStart = { pos ->
                            val idx = ((pos.x / size.width.coerceAtLeast(1)) * window.size).toInt()
                                .coerceIn(0, window.lastIndex)
                            selectedOffset = idx
                            haptic.performHapticFeedback(HapticFeedbackType.LongPress)
                        },
                        onDrag = { change, _ ->
                            change.consume()
                            val idx = ((change.position.x / size.width.coerceAtLeast(1)) * window.size).toInt()
                                .coerceIn(0, window.lastIndex)
                            if (idx != selectedOffset) {
                                selectedOffset = idx
                                haptic.performHapticFeedback(HapticFeedbackType.TextHandleMove)
                            }
                        },
                        onDragEnd = { },
                    )
                }
        ) {
            Canvas(modifier = Modifier.fillMaxSize().padding(horizontal = 8.dp, vertical = 10.dp)) {
                val w = size.width
                val h = size.height
                val priceH = h * 0.74f
                val volTop = h * 0.80f
                val volH = h - volTop

                // 計算價位極值（納入均線）
                var minP = Double.MAX_VALUE
                var maxP = Double.MIN_VALUE
                var maxVol = 1.0
                for (c in window) {
                    minP = min(minP, c.low)
                    maxP = max(maxP, c.high)
                    c.ma20?.let { minP = min(minP, it); maxP = max(maxP, it) }
                    c.ma60?.let { minP = min(minP, it); maxP = max(maxP, it) }
                    c.ma240?.let { minP = min(minP, it); maxP = max(maxP, it) }
                    maxVol = max(maxVol, c.volumeLots)
                }
                val pad = ((maxP - minP) * 0.08).coerceAtLeast(maxP * 0.01)
                minP -= pad
                maxP += pad
                val rangeP = (maxP - minP).coerceAtLeast(0.01)

                fun yForPrice(p: Double): Float = ((maxP - p) / rangeP * priceH).toFloat()

                // 柔和格線
                val gridStroke = PathEffect.dashPathEffect(floatArrayOf(6f, 6f))
                for (g in 0..3) {
                    val gy = priceH * g / 3f
                    drawLine(Color(0x14FFFFFF), Offset(0f, gy), Offset(w, gy), strokeWidth = 1f, pathEffect = gridStroke)
                }

                val step = w / window.size.toFloat()
                val bodyW = (step * 0.64f).coerceIn(2f, 14f)

                // 繪製 K 棒與成交量
                window.forEachIndexed { i, c ->
                    val cx = step * i + step * 0.5f
                    val isUp = c.close >= c.open
                    val barColor = if (isUp) TwColors.TwRed else TwColors.TwGreen

                    // 上下影線
                    drawLine(
                        color = barColor,
                        start = Offset(cx, yForPrice(c.high)),
                        end = Offset(cx, yForPrice(c.low)),
                        strokeWidth = 1.6f
                    )
                    // 實體
                    val yOpen = yForPrice(c.open)
                    val yClose = yForPrice(c.close)
                    val topY = min(yOpen, yClose)
                    val rectH = max(2f, abs(yClose - yOpen))
                    drawRoundRect(
                        color = barColor,
                        topLeft = Offset(cx - bodyW / 2f, topY),
                        size = Size(bodyW, rectH),
                        cornerRadius = CornerRadius(2f, 2f)
                    )

                    // 成交量柱
                    val vh = ((c.volumeLots / maxVol) * volH).toFloat().coerceAtLeast(1.5f)
                    drawRoundRect(
                        color = barColor.copy(alpha = 0.45f),
                        topLeft = Offset(cx - bodyW / 2f, h - vh),
                        size = Size(bodyW, vh),
                        cornerRadius = CornerRadius(1.5f, 1.5f)
                    )
                }

                // 繪製均線（20MA 藍、60MA 金、240MA 紫）
                fun drawMaLine(extractor: (CandlePoint) -> Double?, color: Color, width: Float) {
                    val path = Path()
                    var started = false
                    window.forEachIndexed { i, c ->
                        val v = extractor(c)
                        if (v != null) {
                            val x = step * i + step * 0.5f
                            val y = yForPrice(v)
                            if (!started) {
                                path.moveTo(x, y)
                                started = true
                            } else {
                                path.lineTo(x, y)
                            }
                        }
                    }
                    if (started) {
                        drawPath(
                            path = path,
                            color = color,
                            style = Stroke(width = width, cap = StrokeCap.Round, join = StrokeJoin.Round)
                        )
                    }
                }
                drawMaLine({ it.ma240 }, Color(0xFFA78BFA), 2.2f)
                drawMaLine({ it.ma60 }, Color(0xFFF59E0B), 2.2f)
                drawMaLine({ it.ma20 }, Color(0xFF38BDF8), 2.4f)

                // 十字查價線
                if (selectedOffset in window.indices) {
                    val sc = window[selectedOffset]
                    val sx = step * selectedOffset + step * 0.5f
                    val sy = yForPrice(sc.close)
                    drawLine(
                        color = Color(0xAAFFFFFF),
                        start = Offset(sx, 0f),
                        end = Offset(sx, h),
                        strokeWidth = 1.4f,
                        pathEffect = gridStroke
                    )
                    drawLine(
                        color = Color(0x8838BDF8),
                        start = Offset(0f, sy),
                        end = Offset(w, sy),
                        strokeWidth = 1.2f,
                        pathEffect = gridStroke
                    )
                    drawCircle(color = Color.White, radius = 5f, center = Offset(sx, sy))
                    drawCircle(color = TwColors.CyanAccent, radius = 3f, center = Offset(sx, sy))
                }
            }

            // 右上/右下刻度提示
            val minLabel = formatPrice(window.minOf { it.low })
            val maxLabel = formatPrice(window.maxOf { it.high })
            Text(
                text = maxLabel,
                color = TwColors.TextMuted,
                fontSize = 10.sp,
                modifier = Modifier.align(Alignment.TopEnd).padding(top = 4.dp, end = 8.dp)
            )
            Text(
                text = minLabel,
                color = TwColors.TextMuted,
                fontSize = 10.sp,
                modifier = Modifier.align(Alignment.BottomEnd).padding(bottom = 52.dp, end = 8.dp)
            )
        }
        Spacer(Modifier.height(4.dp))
        Text(
            text = "提示：雙指縮放與拖曳時間軸｜單擊或長按拖曳顯示十字查價線",
            color = TwColors.TextMuted,
            fontSize = 10.5.sp
        )
    }
}

/**
 * 原生雙軸「股價折線 × 月營收長條圖」（完全移植桌面版高質感設計，固定 2 行標頭零抖動）
 */
@Composable
fun PriceRevenueDualChart(
    series: List<PriceRevPoint>,
    modifier: Modifier = Modifier,
) {
    if (series.isEmpty()) {
        Box(
            modifier = modifier
                .fillMaxWidth()
                .height(210.dp)
                .clip(RoundedCornerShape(14.dp))
                .background(TwColors.BgCanvas),
            contentAlignment = Alignment.Center
        ) {
            Text("尚無足夠月營收歷史資料", color = TwColors.TextMuted, fontSize = 13.sp)
        }
        return
    }

    val haptic = LocalHapticFeedback.current
    var activeIdx by remember(series) { mutableIntStateOf(series.lastIndex) }
    val cur = series[activeIdx.coerceIn(0, series.lastIndex)]

    Column(modifier = modifier.fillMaxWidth()) {
        // 固定 2 行頂部數值列（零跳動）
        Column(
            modifier = Modifier
                .fillMaxWidth()
                .clip(RoundedCornerShape(12.dp))
                .background(Color(0xFF0E1628))
                .padding(horizontal = 12.dp, vertical = 8.dp),
            verticalArrangement = Arrangement.spacedBy(4.dp)
        ) {
            Row(
                modifier = Modifier.fillMaxWidth(),
                horizontalArrangement = Arrangement.SpaceBetween
            ) {
                val revStr = cur.revYi?.let { String.format("%.2f億", it) } ?: "尚未公布"
                val yoyStr = cur.yoyPct?.let { "YoY ${formatSignedPct(it)}" } ?: "YoY N/A"
                Text(
                    text = "${cur.ym}  營收 $revStr  ($yoyStr)",
                    color = twChangeColor(cur.yoyPct),
                    fontSize = 12.sp,
                    fontWeight = FontWeight.Bold,
                    maxLines = 1,
                    overflow = TextOverflow.Ellipsis,
                )
                Text(
                    text = "月底價 ${formatPrice(cur.close)}",
                    color = TwColors.CyanAccent,
                    fontSize = 12.sp,
                    fontWeight = FontWeight.Bold,
                    maxLines = 1,
                )
            }
            Row(horizontalArrangement = Arrangement.spacedBy(12.dp), verticalAlignment = Alignment.CenterVertically) {
                SwatchItem("股價折線", TwColors.CyanAccent)
                SwatchItem("營收年增", TwColors.TwRed)
                SwatchItem("營收年減", TwColors.TwGreen)
                SwatchItem("YoY N/A", Color(0xFF64748B))
            }
        }

        Spacer(Modifier.height(8.dp))

        Box(
            modifier = Modifier
                .fillMaxWidth()
                .height(210.dp)
                .clip(RoundedCornerShape(14.dp))
                .background(TwColors.BgCanvas)
                .pointerInput(series) {
                    detectTapGestures { pos ->
                        val idx = ((pos.x / size.width.coerceAtLeast(1)) * series.size).toInt()
                            .coerceIn(0, series.lastIndex)
                        activeIdx = idx
                        haptic.performHapticFeedback(HapticFeedbackType.TextHandleMove)
                    }
                }
                .pointerInput(series) {
                    detectHorizontalDragGestures { change, _ ->
                        change.consume()
                        val idx = ((change.position.x / size.width.coerceAtLeast(1)) * series.size).toInt()
                            .coerceIn(0, series.lastIndex)
                        if (idx != activeIdx) {
                            activeIdx = idx
                            haptic.performHapticFeedback(HapticFeedbackType.TextHandleMove)
                        }
                    }
                }
        ) {
            Canvas(modifier = Modifier.fillMaxSize().padding(horizontal = 10.dp, vertical = 14.dp)) {
                val w = size.width
                val h = size.height
                val maxRev = (series.mapNotNull { it.revYi }.maxOrNull() ?: 1.0).coerceAtLeast(0.1) * 1.18
                val closes = series.mapNotNull { it.close }
                val minP = (closes.minOrNull() ?: 0.0) * 0.94
                val maxP = (closes.maxOrNull() ?: 1.0) * 1.06
                val rangeP = (maxP - minP).coerceAtLeast(0.01)

                val step = w / series.size.toFloat()
                val barW = (step * 0.56f).coerceIn(5f, 22f)

                // 水平參考線
                val dash = PathEffect.dashPathEffect(floatArrayOf(5f, 6f))
                for (g in 0..3) {
                    val y = h * g / 3f
                    drawLine(Color(0x14FFFFFF), Offset(0f, y), Offset(w, y), 1f, pathEffect = dash)
                }

                // 選中高亮背景欄
                val actX = step * activeIdx
                drawRoundRect(
                    color = Color(0x1838BDF8),
                    topLeft = Offset(actX, 0f),
                    size = Size(step, h),
                    cornerRadius = CornerRadius(6f, 6f)
                )

                // 柔和圓角月營收柱狀圖
                series.forEachIndexed { i, pt ->
                    val rev = pt.revYi ?: return@forEachIndexed
                    val bh = ((rev / maxRev) * (h * 0.78)).toFloat().coerceAtLeast(3f)
                    val cx = step * i + step * 0.5f
                    val baseColor = when {
                        pt.yoyPct == null -> Color(0xFF64748B)
                        pt.yoyPct >= 0.0 -> TwColors.TwRed
                        else -> TwColors.TwGreen
                    }
                    val alphaTop = if (i == activeIdx) 0.95f else 0.72f
                    val alphaBot = if (i == activeIdx) 0.45f else 0.22f
                    drawRoundRect(
                        brush = Brush.verticalGradient(
                            colors = listOf(baseColor.copy(alpha = alphaTop), baseColor.copy(alpha = alphaBot)),
                            startY = h - bh,
                            endY = h
                        ),
                        topLeft = Offset(cx - barW / 2f, h - bh),
                        size = Size(barW, bh),
                        cornerRadius = CornerRadius(5f, 5f)
                    )
                }

                // 發光股價折線
                val linePath = Path()
                var started = false
                val pts = mutableListOf<Pair<Int, Offset>>()
                series.forEachIndexed { i, pt ->
                    val c = pt.close ?: return@forEachIndexed
                    val cx = step * i + step * 0.5f
                    val cy = ((maxP - c) / rangeP * (h * 0.86) + h * 0.04).toFloat()
                    pts.add(i to Offset(cx, cy))
                    if (!started) {
                        linePath.moveTo(cx, cy)
                        started = true
                    } else {
                        linePath.lineTo(cx, cy)
                    }
                }
                if (started) {
                    drawPath(
                        path = linePath,
                        color = TwColors.CyanAccent.copy(alpha = 0.28f),
                        style = Stroke(width = 7f, cap = StrokeCap.Round, join = StrokeJoin.Round)
                    )
                    drawPath(
                        path = linePath,
                        color = TwColors.CyanAccent,
                        style = Stroke(width = 2.8f, cap = StrokeCap.Round, join = StrokeJoin.Round)
                    )
                    pts.forEach { (idx, off) ->
                        val isSel = idx == activeIdx
                        drawCircle(
                            color = if (isSel) Color.White else TwColors.CyanAccent,
                            radius = if (isSel) 5.5f else 3f,
                            center = off
                        )
                        if (isSel) {
                            drawCircle(color = TwColors.CyanAccent, radius = 3.2f, center = off)
                        }
                    }
                }
            }
        }
    }
}

/**
 * 大盤走勢迷你曲線圖（含 60MA / 120MA 防線）
 */
@Composable
fun TaiexMiniChart(
    series: JSONArray?,
    modifier: Modifier = Modifier,
) {
    val points = remember(series) {
        if (series == null) emptyList<Triple<Double, Double?, Double?>>()
        else (0 until series.length()).mapNotNull { i ->
            val o = series.optJSONObject(i) ?: return@mapNotNull null
            val c = o.optDouble("close").takeIf { !it.isNaN() && it > 0 } ?: return@mapNotNull null
            val m60 = if (o.isNull("ma60")) null else o.optDouble("ma60").takeIf { !it.isNaN() }
            val m120 = if (o.isNull("ma120")) null else o.optDouble("ma120").takeIf { !it.isNaN() }
            Triple(c, m60, m120)
        }
    }
    if (points.size < 5) return

    Canvas(
        modifier = modifier
            .fillMaxWidth()
            .height(92.dp)
            .clip(RoundedCornerShape(12.dp))
            .background(Color(0xFF0A101E))
            .padding(horizontal = 6.dp, vertical = 8.dp)
    ) {
        val w = size.width
        val h = size.height
        val allVals = points.flatMap { listOfNotNull(it.first, it.second, it.third) }
        val minV = (allVals.minOrNull() ?: 0.0) * 0.992
        val maxV = (allVals.maxOrNull() ?: 1.0) * 1.008
        val range = (maxV - minV).coerceAtLeast(1.0)
        val step = w / (points.size - 1).coerceAtLeast(1).toFloat()

        fun yOf(v: Double): Float = ((maxV - v) / range * h).toFloat()

        fun drawLineSeries(vals: List<Double?>, color: Color, stroke: Float, fillUnder: Boolean = false) {
            val path = Path()
            val fillPath = Path()
            var firstX = 0f
            var lastX = 0f
            var started = false
            vals.forEachIndexed { i, v ->
                if (v != null) {
                    val x = step * i
                    val y = yOf(v)
                    if (!started) {
                        path.moveTo(x, y)
                        if (fillUnder) {
                            fillPath.moveTo(x, h)
                            fillPath.lineTo(x, y)
                            firstX = x
                        }
                        started = true
                    } else {
                        path.lineTo(x, y)
                        if (fillUnder) fillPath.lineTo(x, y)
                    }
                    lastX = x
                }
            }
            if (started) {
                if (fillUnder) {
                    fillPath.lineTo(lastX, h)
                    fillPath.lineTo(firstX, h)
                    fillPath.close()
                    drawPath(
                        path = fillPath,
                        brush = Brush.verticalGradient(listOf(color.copy(alpha = 0.25f), Color.Transparent))
                    )
                }
                drawPath(path = path, color = color, style = Stroke(width = stroke, cap = StrokeCap.Round))
            }
        }

        drawLineSeries(points.map { it.third }, Color(0xFFEF4444).copy(alpha = 0.7f), 1.8f)
        drawLineSeries(points.map { it.second }, Color(0xFFF59E0B).copy(alpha = 0.85f), 2.0f)
        drawLineSeries(points.map { it.first }, TwColors.CyanAccent, 2.8f, fillUnder = true)
    }
}

@Composable
private fun LegendChip(label: String, value: String, color: Color) {
    Row(verticalAlignment = Alignment.CenterVertically) {
        Text(text = "$label:", color = color, fontSize = 10.5.sp, fontWeight = FontWeight.SemiBold)
        Spacer(Modifier.width(2.dp))
        Text(text = value, color = TwColors.TextPrimary, fontSize = 10.5.sp)
    }
}

@Composable
private fun SwatchItem(label: String, color: Color) {
    Row(verticalAlignment = Alignment.CenterVertically) {
        Box(modifier = Modifier.size(8.dp).clip(CircleShape).background(color))
        Spacer(Modifier.width(4.dp))
        Text(text = label, color = TwColors.TextSecondary, fontSize = 10.5.sp)
    }
}
