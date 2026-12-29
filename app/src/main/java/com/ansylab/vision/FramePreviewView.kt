package com.ansylab.vision

import android.content.Context
import android.graphics.Bitmap
import android.graphics.Canvas
import android.graphics.drawable.BitmapDrawable
import android.util.AttributeSet
import android.view.View
import androidx.appcompat.widget.AppCompatImageView
import java.util.concurrent.atomic.AtomicLong

/** 只统计本机预览真正画出的新内容。多次提交合并为一次绘制，布局重绘不重复计数。 */
class FramePreviewView(context: Context, attrs: AttributeSet?) : AppCompatImageView(context, attrs) {
    companion object {
        private val draws = AtomicLong()
        fun drawnFrames(): Long = draws.get()
    }

    private var pending = false
    private var frameW = 0
    private var frameH = 0

    fun showFrame(frame: Bitmap) {
        pending = true
        val w = frame.width
        val h = frame.height
        if (w > 0 && h > 0 && (w != frameW || h != frameH)) {
            frameW = w
            frameH = h
            requestLayout()
        }
        setImageBitmap(frame)
        // 软件模式和硬件双缓冲都可能复用同一个 Bitmap。
        invalidate()
    }

    /** 同一 display 在树重建后接续原帧，已计过的帧不会重复计数。 */
    internal fun restoreFrame(previous: FramePreviewView) {
        val frame = (previous.drawable as? BitmapDrawable)?.bitmap ?: return
        if (frame.isRecycled) return
        showFrame(frame)
        pending = previous.pending
    }

    fun clearFrame() {
        pending = false
        setImageDrawable(null)
    }

    override fun onMeasure(widthMeasureSpec: Int, heightMeasureSpec: Int) {
        // 高度由布局（EXACTLY）或画面宽高比决定，绝不用帧的像素分辨率：
        // 同一路摄像头 1280x720 与 1920x1080 宽高比相同，量出的区域完全一致；
        // 缩放交给 scaleType（默认 FIT_CENTER 完整显示，不裁剪）。
        if (MeasureSpec.getMode(heightMeasureSpec) == MeasureSpec.EXACTLY) {
            super.onMeasure(widthMeasureSpec, heightMeasureSpec)
            return
        }
        val wSize = MeasureSpec.getSize(widthMeasureSpec)
        val width = if (wSize > 0) wSize else resources.displayMetrics.widthPixels
        val desired = if (frameW > 0 && frameH > 0) {
            (width.toLong() * frameH / frameW).toInt().coerceAtMost(Int.MAX_VALUE)
        } else {
            width * 9 / 16
        }.coerceAtLeast(minimumHeight)
        val hMax = MeasureSpec.getSize(heightMeasureSpec)
        val h = if (MeasureSpec.getMode(heightMeasureSpec) == MeasureSpec.AT_MOST && hMax in 1 until desired) hMax else desired
        setMeasuredDimension(resolveSize(width, widthMeasureSpec), h)
    }

    override fun onDraw(canvas: Canvas) {
        super.onDraw(canvas)
        if (pending && drawable != null && isShown && windowVisibility == View.VISIBLE && alpha > 0f) {
            pending = false
            draws.incrementAndGet()
        }
    }
}
