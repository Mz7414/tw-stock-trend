package com.tw4d.tracker.ui.theme

import androidx.compose.animation.core.FastOutSlowInEasing
import androidx.compose.animation.core.RepeatMode
import androidx.compose.animation.core.Spring
import androidx.compose.animation.core.animateFloat
import androidx.compose.animation.core.animateFloatAsState
import androidx.compose.animation.core.infiniteRepeatable
import androidx.compose.animation.core.rememberInfiniteTransition
import androidx.compose.animation.core.spring
import androidx.compose.animation.core.tween
import androidx.compose.foundation.BorderStroke
import androidx.compose.foundation.background
import androidx.compose.foundation.clickable
import androidx.compose.foundation.interaction.MutableInteractionSource
import androidx.compose.foundation.interaction.collectIsPressedAsState
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.BoxScope
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Surface
import androidx.compose.material3.Typography
import androidx.compose.material3.darkColorScheme
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.remember
import androidx.compose.ui.Modifier
import androidx.compose.ui.composed
import androidx.compose.ui.draw.clip
import androidx.compose.ui.geometry.Offset
import androidx.compose.ui.graphics.Brush
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.Shape
import androidx.compose.ui.graphics.graphicsLayer
import androidx.compose.ui.text.TextStyle
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.unit.Dp
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp

// ==================== Dark Obsidian Fintech 色票（台股紅漲綠跌） ====================
object TwColors {
    val BgDeep = Color(0xFF070B14)
    val BgCanvas = Color(0xFF0B1120)
    val CardSurface = Color(0xFF111A2E)
    val CardElevated = Color(0xFF16223A)
    val CardBorder = Color(0x26FFFFFF)
    val CardBorderAccent = Color(0x4D38BDF8)

    // 台股慣用色：紅漲綠跌
    val TwRed = Color(0xFFEF4444)
    val TwRedBright = Color(0xFFF87171)
    val TwRedBg = Color(0x26EF4444)

    val TwGreen = Color(0xFF10B981)
    val TwGreenBright = Color(0xFF34D399)
    val TwGreenBg = Color(0x2410B981)

    // 強調色
    val CyanAccent = Color(0xFF38BDF8)
    val CyanBg = Color(0x2238BDF8)
    val GoldAccent = Color(0xFFF59E0B)
    val GoldBright = Color(0xFFFBBF24)
    val GoldBg = Color(0x26F59E0B)
    val VioletAccent = Color(0xFFA78BFA)
    val VioletBg = Color(0x24A78BFA)

    // 文字層級
    val TextPrimary = Color(0xFFF1F5F9)
    val TextSecondary = Color(0xFF94A3B8)
    val TextMuted = Color(0xFF64748B)
    val Divider = Color(0x18FFFFFF)
}

fun twChangeColor(pct: Double?): Color = when {
    pct == null -> TwColors.TextSecondary
    pct > 0.0 -> TwColors.TwRedBright
    pct < 0.0 -> TwColors.TwGreenBright
    else -> TwColors.TextSecondary
}

fun formatSignedPct(pct: Double?, suffix: String = "%"): String {
    if (pct == null || pct.isNaN()) return "N/A"
    val sign = if (pct > 0) "+" else ""
    return String.format("%s%.1f%s", sign, pct, suffix)
}

fun formatPrice(price: Double?): String {
    if (price == null || price.isNaN()) return "N/A"
    return if (price >= 1000.0) String.format("%,.1f", price)
    else String.format("%.2f", price)
}

private val ObsidianColorScheme = darkColorScheme(
    primary = TwColors.CyanAccent,
    onPrimary = Color(0xFF04101B),
    secondary = TwColors.GoldAccent,
    onSecondary = Color(0xFF1A1202),
    tertiary = TwColors.VioletAccent,
    background = TwColors.BgDeep,
    onBackground = TwColors.TextPrimary,
    surface = TwColors.CardSurface,
    onSurface = TwColors.TextPrimary,
    surfaceVariant = TwColors.CardElevated,
    onSurfaceVariant = TwColors.TextSecondary,
    error = TwColors.TwRed,
    onError = Color.White,
)

private val ObsidianTypography = Typography(
    headlineMedium = TextStyle(
        fontSize = 24.sp,
        fontWeight = FontWeight.Bold,
        letterSpacing = (-0.4).sp,
        color = TwColors.TextPrimary,
        fontFeatureSettings = "tnum",
    ),
    titleLarge = TextStyle(
        fontSize = 18.sp,
        fontWeight = FontWeight.Bold,
        letterSpacing = (-0.2).sp,
        color = TwColors.TextPrimary,
        fontFeatureSettings = "tnum",
    ),
    titleMedium = TextStyle(
        fontSize = 15.sp,
        fontWeight = FontWeight.SemiBold,
        color = TwColors.TextPrimary,
        fontFeatureSettings = "tnum",
    ),
    bodyMedium = TextStyle(
        fontSize = 13.5.sp,
        lineHeight = 19.sp,
        color = TwColors.TextPrimary,
        fontFeatureSettings = "tnum",
    ),
    bodySmall = TextStyle(
        fontSize = 12.sp,
        lineHeight = 16.sp,
        color = TwColors.TextSecondary,
        fontFeatureSettings = "tnum",
    ),
    labelMedium = TextStyle(
        fontSize = 11.5.sp,
        fontWeight = FontWeight.SemiBold,
        color = TwColors.TextSecondary,
        fontFeatureSettings = "tnum",
    ),
    labelSmall = TextStyle(
        fontSize = 10.5.sp,
        fontWeight = FontWeight.Medium,
        color = TwColors.TextMuted,
        fontFeatureSettings = "tnum",
    ),
)

@Composable
fun TW4DTheme(content: @Composable () -> Unit) {
    MaterialTheme(
        colorScheme = ObsidianColorScheme,
        typography = ObsidianTypography,
        content = content
    )
}

/**
 * 120Hz 物理彈簧按壓微縮回饋（卡片按下 0.97f，放開彈性回彈）
 */
fun Modifier.springBounceClickable(
    enabled: Boolean = true,
    onClick: () -> Unit
): Modifier = composed {
    val interaction = remember { MutableInteractionSource() }
    val pressed by interaction.collectIsPressedAsState()
    val scale by animateFloatAsState(
        targetValue = if (pressed) 0.97f else 1f,
        animationSpec = spring(
            dampingRatio = Spring.DampingRatioMediumBouncy,
            stiffness = Spring.StiffnessMediumLow
        ),
        label = "springPressScale"
    )
    this
        .graphicsLayer {
            scaleX = scale
            scaleY = scale
        }
        .clickable(
            interactionSource = interaction,
            indication = null,
            enabled = enabled,
            onClick = onClick
        )
}

/**
 * 暗黑玻璃擬態卡片（含微光細邊框與可選按壓回彈）
 */
@Composable
fun GlassCard(
    modifier: Modifier = Modifier,
    shape: Shape = RoundedCornerShape(18.dp),
    borderColor: Color = TwColors.CardBorder,
    containerColor: Color = TwColors.CardSurface,
    onClick: (() -> Unit)? = null,
    content: @Composable BoxScope.() -> Unit,
) {
    val cardModifier = if (onClick != null) {
        modifier.springBounceClickable(onClick = onClick)
    } else {
        modifier
    }
    Surface(
        modifier = cardModifier,
        shape = shape,
        color = containerColor,
        border = BorderStroke(1.dp, borderColor),
        tonalElevation = 0.dp,
        shadowElevation = 0.dp,
    ) {
        Box(content = content)
    }
}

/**
 * 暗黑流光骨架屏（取代死板轉圈圈）
 */
@Composable
fun ShimmerBlock(
    modifier: Modifier = Modifier,
    height: Dp = 84.dp,
    cornerRadius: Dp = 16.dp,
) {
    val transition = rememberInfiniteTransition(label = "shimmer")
    val translate by transition.animateFloat(
        initialValue = -300f,
        targetValue = 900f,
        animationSpec = infiniteRepeatable(
            animation = tween(durationMillis = 1250, easing = FastOutSlowInEasing),
            repeatMode = RepeatMode.Restart
        ),
        label = "shimmerOffset"
    )
    val brush = Brush.linearGradient(
        colors = listOf(
            Color(0xFF111A2E),
            Color(0xFF1E2D4D),
            Color(0xFF111A2E),
        ),
        start = Offset(translate, 0f),
        end = Offset(translate + 320f, 180f)
    )
    Box(
        modifier = modifier
            .fillMaxWidth()
            .height(height)
            .clip(RoundedCornerShape(cornerRadius))
            .background(brush)
    )
}
