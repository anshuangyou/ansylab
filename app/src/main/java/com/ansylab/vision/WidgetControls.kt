package com.ansylab.vision

import android.content.Context
import android.graphics.Canvas
import android.graphics.Paint
import android.graphics.RectF
import android.util.AttributeSet
import android.view.MotionEvent
import android.view.View
import kotlin.math.atan2
import kotlin.math.cos
import kotlin.math.hypot
import kotlin.math.max
import kotlin.math.min
import kotlin.math.roundToLong
import kotlin.math.round
import kotlin.math.sin

/** 垂直轨道从底部指向顶部，start 可以大于 end。 */
internal fun sliderRatio(pos: Float, start: Float, end: Float, inverted: Boolean): Double? {
    if (start == end || !pos.isFinite()) return null
    val ratio = ((pos - start).toDouble() / (end - start)).coerceIn(0.0, 1.0)
    return if (inverted) 1.0 - ratio else ratio
}

/** 保留每次拖动未满一个步长的余量。只在输出时吸附到步长。 */
internal class DialDrag {
    private var raw = 0.0

    fun start(value: Double) { raw = value }

    fun move(deltaDegrees: Double, min: Double, max: Double, step: Double, wrapping: Boolean): Double {
        val span = max - min
        if (span <= 0.0 || !span.isFinite() || !deltaDegrees.isFinite()) return min
        raw += deltaDegrees / 270.0 * span
        if (!wrapping) raw = raw.coerceIn(min, max)
        if (step <= 0.0 || !step.isFinite()) {
            if (wrapping && raw !in min..max) raw = min + ((raw - min) % span + span) % span
            return raw
        }
        // 端点也可选。超过最后一格才环绕，避免最大值直接跳回最小值。
        val steps = round(span / step).coerceAtLeast(1.0)
        var index = ((raw - min) / step).roundToLong().toDouble()
        if (wrapping) {
            val count = steps + 1
            val normalized = (index % count + count) % count
            raw += (normalized - index) * step
            index = normalized
        }
        return (min + index * step).coerceIn(min, max)
    }
}

/**
 * 自绘滑块（水平 / 垂直）。替代系统 SeekBar：支持浮点范围、步进和两种方向。
 * 值变化通过 [onValueChanged] 回调（主线程）。
 */
class FastSliderView @JvmOverloads constructor(
    context: Context,
    attrs: AttributeSet? = null
) : View(context, attrs) {

    var minValue: Double = 0.0
    var maxValue: Double = 100.0
    var stepValue: Double = 1.0
    var vertical: Boolean = false
        set(value) {
            if (field == value) return
            field = value
            requestLayout()
            invalidate()
        }
    /** 反向显示：值越大越靠左（垂直时越靠上）。 */
    var inverted: Boolean = false
        set(value) {
            field = value
            invalidate()
        }

    var value: Double = 0.0
        set(v) {
            val c = v.coerceIn(minValue, maxValue.coerceAtLeast(minValue))
            if (field == c) return
            field = c
            invalidate()
        }

    var onValueChanged: ((Double) -> Unit)? = null

    private val density = resources.displayMetrics.density
    private val trackPaint = Paint(Paint.ANTI_ALIAS_FLAG).apply {
        style = Paint.Style.STROKE
        strokeCap = Paint.Cap.ROUND
        strokeWidth = 3f * density
        color = context.getColor(R.color.line)
    }
    private val activePaint = Paint(Paint.ANTI_ALIAS_FLAG).apply {
        style = Paint.Style.STROKE
        strokeCap = Paint.Cap.ROUND
        strokeWidth = 3f * density
        color = context.getColor(R.color.widget_accent)
    }
    private val thumbPaint = Paint(Paint.ANTI_ALIAS_FLAG).apply {
        style = Paint.Style.FILL
        color = context.getColor(R.color.widget_accent)
    }
    private val thumbRing = Paint(Paint.ANTI_ALIAS_FLAG).apply {
        style = Paint.Style.FILL
        color = context.getColor(R.color.paper)
    }

    private val thumbR = 8f * density
    private val pad = 4f * density

    private fun dp(v: Float) = v * density

    override fun onMeasure(widthMeasureSpec: Int, heightMeasureSpec: Int) {
        if (vertical) {
            val w = resolveSize((48 * density).toInt(), widthMeasureSpec)
            val h = when (MeasureSpec.getMode(heightMeasureSpec)) {
                MeasureSpec.EXACTLY -> MeasureSpec.getSize(heightMeasureSpec)
                MeasureSpec.AT_MOST -> {
                    val avail = MeasureSpec.getSize(heightMeasureSpec)
                    if (avail > 0) min(avail, dp(160f).toInt()) else dp(160f).toInt()
                }
                else -> dp(160f).toInt()
            }
            setMeasuredDimension(w, max(h, min(dp(120f).toInt(), if (h > 0) h else dp(120f).toInt())))
        } else {
            val specW = MeasureSpec.getSize(widthMeasureSpec)
            val w = resolveSize(if (specW > 0) specW else dp(200f).toInt(), widthMeasureSpec)
            setMeasuredDimension(w, resolveSize(dp(40f).toInt(), heightMeasureSpec))
        }
    }

    private fun ratio(): Float {
        val span = maxValue - minValue
        if (span <= 0.0) return 0f
        val r = ((value - minValue) / span).coerceIn(0.0, 1.0).toFloat()
        return if (inverted) 1f - r else r
    }

    private fun trackStart(): Float = if (vertical) height - pad - thumbR else pad + thumbR
    private fun trackEnd(): Float = if (vertical) pad + thumbR else width - pad - thumbR

    override fun onDraw(canvas: Canvas) {
        val s = trackStart()
        val e = trackEnd()
        val r = ratio()
        if (vertical) {
            val cx = width / 2f
            val y = s + (e - s) * r
            canvas.drawLine(cx, s, cx, e, trackPaint)
            canvas.drawLine(cx, s, cx, y, activePaint)
            canvas.drawCircle(cx, y, thumbR, thumbPaint)
            canvas.drawCircle(cx, y, thumbR * 0.45f, thumbRing)
        } else {
            val cy = height / 2f
            val x = s + (e - s) * r
            canvas.drawLine(s, cy, e, cy, trackPaint)
            canvas.drawLine(s, cy, x, cy, activePaint)
            canvas.drawCircle(x, cy, thumbR, thumbPaint)
            canvas.drawCircle(x, cy, thumbR * 0.45f, thumbRing)
        }
    }

    private fun setFromPos(pos: Float) {
        if (!isEnabled) return
        val s = trackStart()
        val e = trackEnd()
        if ((if (vertical) s <= e else e <= s) || maxValue <= minValue) return
        val t = sliderRatio(pos, s, e, inverted) ?: return
        var v = minValue + t * (maxValue - minValue)
        if (stepValue > 0) {
            v = minValue + ((v - minValue) / stepValue).roundToLong() * stepValue
        }
        v = v.coerceIn(minValue, maxValue)
        if (v != value) {
            value = v
            onValueChanged?.invoke(v)
        }
    }

    override fun onTouchEvent(event: MotionEvent): Boolean {
        if (!isEnabled) return false
        when (event.actionMasked) {
            MotionEvent.ACTION_DOWN -> {
                parent?.requestDisallowInterceptTouchEvent(true)
                setFromPos(if (vertical) event.y else event.x)
                return true
            }
            MotionEvent.ACTION_MOVE -> {
                setFromPos(if (vertical) event.y else event.x)
                return true
            }
            MotionEvent.ACTION_UP, MotionEvent.ACTION_CANCEL -> {
                parent?.requestDisallowInterceptTouchEvent(false)
                if (event.actionMasked == MotionEvent.ACTION_UP) performClick()
                return true
            }
        }
        return super.onTouchEvent(event)
    }

    override fun performClick(): Boolean {
        super.performClick()
        return true
    }
}

/**
 * 自绘旋钮（类似 QDial）：270° 圆弧，值范围 [minValue, maxValue]。
 *
 * 拖动采用「相对角度增量」：手指绕过底部缺口（45°~135°）或从左侧滑到右侧时
 * 值连续变化、不会从最小值跳到最大值。按下时若落在有效弧内，先按点击位置定位。
 * 旋钮圆点半径计入绘图内边距，最小值 / 最大值位置也完整显示。
 */
class DialView @JvmOverloads constructor(
    context: Context,
    attrs: AttributeSet? = null
) : View(context, attrs) {

    var minValue: Double = 0.0
    var maxValue: Double = 100.0
    var stepValue: Double = 1.0
    /** 到端点后是否环绕。 */
    var wrapping: Boolean = false
    /** 是否显示刻度点。 */
    var notches: Boolean = false
        set(value) {
            field = value
            invalidate()
        }
    var value: Double = 0.0
        set(v) {
            val c = v.coerceIn(minValue, maxValue.coerceAtLeast(minValue))
            if (field == c) return
            field = c
            invalidate()
        }
    var onValueChanged: ((Double) -> Unit)? = null

    private val density = resources.displayMetrics.density
    private val strokeW = 6f * density
    private val knobR = 10f * density
    private val arcPaint = Paint(Paint.ANTI_ALIAS_FLAG).apply {
        style = Paint.Style.STROKE
        strokeCap = Paint.Cap.ROUND
        strokeWidth = strokeW
        color = context.getColor(R.color.line)
    }
    private val activePaint = Paint(Paint.ANTI_ALIAS_FLAG).apply {
        style = Paint.Style.STROKE
        strokeCap = Paint.Cap.ROUND
        strokeWidth = strokeW
        color = context.getColor(R.color.widget_accent)
    }
    private val knobPaint = Paint(Paint.ANTI_ALIAS_FLAG).apply {
        style = Paint.Style.FILL
        color = context.getColor(R.color.widget_accent)
    }
    private val knobInner = Paint(Paint.ANTI_ALIAS_FLAG).apply {
        style = Paint.Style.FILL
        color = context.getColor(R.color.paper)
    }
    private val tickPaint = Paint(Paint.ANTI_ALIAS_FLAG).apply {
        style = Paint.Style.STROKE
        strokeCap = Paint.Cap.ROUND
        strokeWidth = 2f * density
        color = context.getColor(R.color.ink_secondary)
    }
    private val rect = RectF()

    /** 拖动中：记录上一次的原始角度（屏幕坐标系，0°=右，顺时针增大）。 */
    private var dragging = false
    private var lastAngle = 0f
    private val drag = DialDrag()

    private fun dp(v: Float) = v * density

    override fun onMeasure(widthMeasureSpec: Int, heightMeasureSpec: Int) {
        // 宽度跟随父容器（窄列里自动缩小），上限 170dp，始终是正方形
        val cap = dp(170f).toInt()
        val specW = MeasureSpec.getSize(widthMeasureSpec)
        val w = if (specW > 0) min(specW, cap) else dp(150f).toInt()
        setMeasuredDimension(w, w)
    }

    private fun ratio(): Float {
        val span = maxValue - minValue
        if (span <= 0.0) return 0f
        return ((value - minValue) / span).coerceIn(0.0, 1.0).toFloat()
    }

    private fun angleFor(r: Float): Float = 135f + 270f * r

    /** 计算正方形绘制区域：内边距包含旋钮半径，保证 0% / 100% 位置的圆点不被裁掉。 */
    private fun buildRect(): Float {
        val size = min(width, height).toFloat()
        val pad = knobR + strokeW / 2f + dp(2f)
        val left = (width - size) / 2f + pad
        val top = (height - size) / 2f + pad
        val side = (size - 2f * pad).coerceAtLeast(1f)
        rect.set(left, top, left + side, top + side)
        return side / 2f
    }

    override fun onDraw(canvas: Canvas) {
        val radius = buildRect()
        canvas.drawArc(rect, 135f, 270f, false, arcPaint)
        val r = ratio()
        if (r > 0f) canvas.drawArc(rect, 135f, 270f * r, false, activePaint)
        if (notches) {
            var n = if (stepValue > 0 && maxValue > minValue) {
                ((maxValue - minValue) / stepValue).toInt()
            } else 10
            n = n.coerceIn(2, 20)
            val cx = rect.centerX()
            val cy = rect.centerY()
            val r1 = radius - strokeW / 2f - dp(3f)
            val r0 = r1 - dp(5f)
            for (i in 0..n) {
                val a = Math.toRadians((135f + 270f * i / n).toDouble())
                val c = cos(a).toFloat()
                val s = sin(a).toFloat()
                canvas.drawLine(cx + r0 * c, cy + r0 * s, cx + r1 * c, cy + r1 * s, tickPaint)
            }
        }
        val cx = rect.centerX()
        val cy = rect.centerY()
        val a = Math.toRadians(angleFor(r).toDouble())
        val kx = cx + (radius * cos(a)).toFloat()
        val ky = cy + (radius * sin(a)).toFloat()
        canvas.drawCircle(kx, ky, knobR, knobPaint)
        canvas.drawCircle(kx, ky, knobR * 0.42f, knobInner)
    }

    private fun rawAngle(x: Float, y: Float): Float {
        val dx = x - rect.centerX()
        val dy = y - rect.centerY()
        var deg = Math.toDegrees(atan2(dy.toDouble(), dx.toDouble())).toFloat()
        if (deg < 0f) deg += 360f
        return deg
    }

    /** 找出距离当前值最近的等效角度（把当前值换算成 135°~405°）。 */
    private fun applyAngle(delta: Double) {
        val next = drag.move(delta, minValue, maxValue, stepValue, wrapping)
        if (next != value) {
            value = next
            onValueChanged?.invoke(next)
        }
    }

    private fun setFromDown(x: Float, y: Float) {
        val deg = rawAngle(x, y)
        lastAngle = deg
        dragging = true
        // 按在底部缺口（45°~135°）里：不改变当前值，只作为后续相对拖动的起点
        if (deg > 45f && deg < 135f) return
        val mapped = if (deg <= 45f) deg + 360f else deg
        val ratio = ((mapped - 135f) / 270f).coerceIn(0f, 1f)
        drag.start(minValue + ratio * (maxValue - minValue))
        applyAngle(0.0)
    }

    private fun setFromMove(x: Float, y: Float) {
        if (!dragging) return
        val deg = rawAngle(x, y)
        // 最短弧差：跨过 0°/360° 或绕过底部缺口时只产生小增量，不会跳变
        var delta = deg - lastAngle
        while (delta > 180f) delta -= 360f
        while (delta < -180f) delta += 360f
        lastAngle = deg
        applyAngle(delta.toDouble())
    }

    private fun setFromTouch(x: Float, y: Float) {
        if (!isEnabled) return
        val size = min(width, height).toFloat()
        val cx = rect.centerX()
        val cy = rect.centerY()
        val dx = x - cx
        val dy = y - cy
        if (hypot(dx.toDouble(), dy.toDouble()) < size * 0.06) return
        setFromDown(x, y)
    }

    override fun onTouchEvent(event: MotionEvent): Boolean {
        if (!isEnabled) return false
        buildRect()
        when (event.actionMasked) {
            MotionEvent.ACTION_DOWN -> {
                parent?.requestDisallowInterceptTouchEvent(true)
                drag.start(value)
                val dx = event.x - rect.centerX()
                val dy = event.y - rect.centerY()
                if (hypot(dx.toDouble(), dy.toDouble()) < min(width, height) * 0.06) {
                    // 按在圆心上：等价于按住当前值开始相对拖动
                    dragging = true
                    lastAngle = angleFor(ratio())
                } else {
                    setFromTouch(event.x, event.y)
                }
                return true
            }
            MotionEvent.ACTION_MOVE -> {
                setFromMove(event.x, event.y)
                return true
            }
            MotionEvent.ACTION_UP, MotionEvent.ACTION_CANCEL -> {
                parent?.requestDisallowInterceptTouchEvent(false)
                dragging = false
                if (event.actionMasked == MotionEvent.ACTION_UP) performClick()
                return true
            }
        }
        return super.onTouchEvent(event)
    }

    override fun performClick(): Boolean {
        super.performClick()
        return true
    }
}
