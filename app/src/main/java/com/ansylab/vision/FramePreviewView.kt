package com.ansylab.vision

import android.content.Context
import android.graphics.Bitmap
import android.graphics.Canvas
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

    fun showFrame(frame: Bitmap) {
        pending = true
        setImageBitmap(frame)
        // 软件模式和硬件双缓冲都可能复用同一个 Bitmap。
        invalidate()
    }

    fun clearFrame() {
        pending = false
        setImageDrawable(null)
    }

    override fun onDraw(canvas: Canvas) {
        super.onDraw(canvas)
        if (pending && drawable != null && isShown && windowVisibility == View.VISIBLE && alpha > 0f) {
            pending = false
            draws.incrementAndGet()
        }
    }
}
