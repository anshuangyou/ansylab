package com.ansylab.vision

import android.content.Context
import android.graphics.Canvas
import android.graphics.Paint
import android.graphics.Path
import android.graphics.RectF
import android.graphics.Typeface
import android.view.View
import java.util.Locale
import kotlin.math.cos
import kotlin.math.min
import kotlin.math.sin

internal fun meterFraction(value: Double, low: Double, high: Double): Float {
    val span = high - low
    if (!value.isFinite() || !span.isFinite() || span <= 0.0) return 0f
    return ((value - low) / span).coerceIn(0.0, 1.0).toFloat()
}

/** 只读仪表。更新数据不触发布局重建，绘制时不跨 Python 桥。 */
internal class MeterView(ctx: Context) : View(ctx) {
    private var gauge = false
    private val density = resources.displayMetrics.density
    private val accent = ctx.getColor(R.color.widget_accent)
    private val line = ctx.getColor(R.color.line)
    private val secondary = ctx.getColor(R.color.ink_secondary)
    private val paint = Paint(Paint.ANTI_ALIAS_FLAG).apply { strokeCap = Paint.Cap.ROUND }
    private val type = Typeface.create("sans-serif-medium", Typeface.NORMAL)
    private val arc = RectF()
    private val curve = Path()
    private var values = DoubleArray(0)
    private var reading = ""
    private var lower = ""
    private var upper = ""
    private var fraction = 0f
    private var zero = 0f

    fun refresh(model: WidgetStore.Model) {
        gauge = model.type == WidgetStore.TYPE_GAUGE
        val lo = model.min
        val hi = model.max
        val value = model.number
        val decimals = model.decimals.coerceIn(0, 6)
        fun text(v: Double) = String.format(Locale.getDefault(), "%." + decimals + "f", v)
        reading = text(value) + if (model.suffix.isEmpty()) "" else " " + model.suffix
        contentDescription = (model.label + " " + reading).trim()
        fraction = meterFraction(value, lo, hi)
        if (gauge) {
            lower = text(lo)
            upper = text(hi)
        } else {
            zero = meterFraction(0.0, lo, hi)
            values = WidgetStore.sparklinePoints(model.id)
            for (i in values.indices) values[i] = meterFraction(values[i], lo, hi).toDouble()
        }
        invalidate()
    }

    override fun onMeasure(widthMeasureSpec: Int, heightMeasureSpec: Int) {
        val w = resolveSize((240 * density).toInt(), widthMeasureSpec)
        val h = if (gauge) min(148 * density, w / 2f + 28 * density) else 105 * density
        setMeasuredDimension(w, resolveSize(h.toInt(), heightMeasureSpec))
    }

    private fun write(canvas: Canvas, text: String, x: Float, y: Float, maxWidth: Float, large: Boolean) {
        paint.style = Paint.Style.FILL
        paint.textAlign = Paint.Align.CENTER
        paint.typeface = if (large) type else Typeface.DEFAULT
        paint.color = if (large) context.getColor(R.color.ink) else secondary
        paint.textSize = (if (large) 23f else 11f) * density
        val size = paint.measureText(text)
        if (size > maxWidth && maxWidth > 0f) paint.textSize *= maxWidth / size
        canvas.drawText(text, x, y, paint)
    }

    override fun onDraw(canvas: Canvas) {
        if (width < 24 * density || height < 36 * density) return
        if (gauge) drawGauge(canvas) else drawTrend(canvas)
    }

    private fun drawGauge(canvas: Canvas) {
        val cx = width / 2f
        val radius = min(cx - 10 * density, height - 32 * density)
        val cy = radius + 8 * density
        arc.set(cx - radius, cy - radius, cx + radius, cy + radius)
        paint.style = Paint.Style.STROKE
        paint.strokeWidth = min(8 * density, radius / 6)
        paint.color = line
        canvas.drawArc(arc, 180f, 180f, false, paint)
        paint.color = accent
        if (fraction > 0) canvas.drawArc(arc, 180f, 180f * fraction, false, paint)
        paint.strokeWidth = 1.5f * density
        for (i in 0..10) {
            val angle = Math.PI * (1 + i / 10.0)
            val dx = cos(angle).toFloat()
            val dy = sin(angle).toFloat()
            val outer = radius * .84f
            val inner = radius * (if (i % 5 == 0) .74f else .79f)
            paint.color = if (i <= fraction * 10) accent else secondary
            canvas.drawLine(cx + dx * outer, cy + dy * outer, cx + dx * inner, cy + dy * inner, paint)
        }
        paint.style = Paint.Style.FILL
        paint.color = accent
        val end = Math.PI * (1 + fraction.toDouble())
        canvas.drawCircle(cx + cos(end).toFloat() * radius, cy + sin(end).toFloat() * radius,
            min(5.5f * density, radius / 7), paint)
        write(canvas, reading, cx, cy - radius * .08f, 1.28f * radius, true)
        write(canvas, lower, cx - .8f * radius, cy + 18 * density, radius * .72f, false)
        write(canvas, upper, cx + .8f * radius, cy + 18 * density, radius * .72f, false)
    }

    private fun drawTrend(canvas: Canvas) {
        write(canvas, reading, width / 2f, 23 * density, width - 8 * density, true)
        val pad = 5 * density
        val bottom = height - pad
        val span = bottom - 33 * density
        if (span <= 0f) return
        paint.strokeWidth = density
        paint.color = line
        canvas.drawLine(pad, bottom - zero * span, width - pad, bottom - zero * span, paint)
        if (values.isEmpty()) return
        curve.rewind()
        var x = pad
        var y = bottom
        for (i in values.indices) {
            x = pad + (width - 2 * pad) * i / values.lastIndex.coerceAtLeast(1)
            y = bottom - span * values[i].toFloat()
            if (i == 0) curve.moveTo(x, y) else curve.lineTo(x, y)
        }
        paint.style = Paint.Style.STROKE
        paint.color = accent
        paint.strokeWidth = 2 * density
        paint.strokeJoin = Paint.Join.ROUND
        canvas.drawPath(curve, paint)
        curve.lineTo(x, bottom)
        curve.lineTo(pad, bottom)
        curve.close()
        paint.style = Paint.Style.FILL
        paint.color = context.getColor(R.color.widget_selected)
        paint.alpha = 155
        canvas.drawPath(curve, paint)
        paint.color = accent
        canvas.drawCircle(x, y, 3.5f * density, paint)
    }
}
