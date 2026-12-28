package com.ansylab.vision

import android.graphics.SurfaceTexture
import android.opengl.EGL14 as EGL
import android.opengl.EGLConfig
import android.opengl.GLES11Ext.GL_TEXTURE_EXTERNAL_OES
import android.opengl.GLES20 as GL
import android.os.Handler
import android.view.Surface
import java.nio.ByteBuffer
import java.nio.ByteOrder
import kotlin.math.abs

/**
 * 高速会话只接一个 SurfaceTexture。创建、回调、关闭共用独占的 GL 线程。
 * 输出为首行在上、行距 outputWidth * 4 的 RGBA，传感器方向由调用方处理。
 */
internal class FastTextureReader(
    width: Int,
    height: Int,
    private val outputWidth: Int,
    private val outputHeight: Int,
    private val handler: Handler,
    private val acquire: () -> ByteBuffer?,
    private val submit: (ByteBuffer) -> Unit,
    private val failure: (Throwable) -> Unit
) : AutoCloseable {
    private var display = EGL.EGL_NO_DISPLAY
    private var context = EGL.EGL_NO_CONTEXT
    private var pbuffer = EGL.EGL_NO_SURFACE
    private val texture = IntArray(1)
    private var program = 0
    private var matrixLocation = -1
    private val matrix = FloatArray(16)
    private val vertices = ByteBuffer.allocateDirect(8 * Float.SIZE_BYTES)
        .order(ByteOrder.nativeOrder()).asFloatBuffer().apply {
            put(floatArrayOf(-1f, -1f, 1f, -1f, -1f, 1f, 1f, 1f))
            position(0)
        }
    private var input: SurfaceTexture? = null
    private var target: Surface? = null
    val surface: Surface get() = checkNotNull(target)

    private var closed = false
    private var lastTimestamp = Long.MIN_VALUE
    private val frameBytes: Int

    init {
        check(handler.looper.isCurrentThread)
        try {
            require(width > 0 && height > 0 && outputWidth > 0 && outputHeight > 0)
            frameBytes = Math.multiplyExact(Math.multiplyExact(outputWidth, outputHeight), 4)
            initEgl()
            initGl()
            val source = SurfaceTexture(texture[0])
            input = source
            source.setDefaultBufferSize(width, height)
            source.setOnFrameAvailableListener(::onFrame, handler)
            target = Surface(source)
        } catch (t: Throwable) {
            close()
            failure(t)
            throw t
        }
    }

    private fun onFrame(source: SurfaceTexture) {
        if (closed) return
        try {
            // 即使帧池已满也要消费队列。积压的通知可能读到同一张最新帧。
            source.updateTexImage()
            val timestamp = source.timestamp
            if (timestamp == lastTimestamp) return
            lastTimestamp = timestamp
            val buffer = acquire() ?: return
            if (closed) return
            require(buffer.isDirect && !buffer.isReadOnly && buffer.capacity() >= frameBytes) {
                "高速取帧需要至少 ${frameBytes} 字节的可写 direct buffer"
            }
            buffer.clear()
            buffer.limit(frameBytes)
            source.getTransformMatrix(matrix)
            normalizeCameraTransform(matrix)
            GL.glUniformMatrix4fv(matrixLocation, 1, false, matrix, 0)
            GL.glDrawArrays(GL.GL_TRIANGLE_STRIP, 0, 4)
            GL.glReadPixels(0, 0, outputWidth, outputHeight, GL.GL_RGBA, GL.GL_UNSIGNED_BYTE, buffer)
            checkGl("glReadPixels")
            buffer.rewind()
            submit(buffer)
        } catch (t: Throwable) {
            close()
            failure(t)
        }
    }

    private fun initEgl() {
        val d = EGL.eglGetDisplay(EGL.EGL_DEFAULT_DISPLAY)
        checkEgl(d != EGL.EGL_NO_DISPLAY, "eglGetDisplay")
        checkEgl(EGL.eglInitialize(d, null, 0, null, 0), "eglInitialize")
        display = d
        val configs = arrayOfNulls<EGLConfig>(1)
        val count = IntArray(1)
        val attributes = intArrayOf(
            EGL.EGL_SURFACE_TYPE, EGL.EGL_PBUFFER_BIT,
            EGL.EGL_RENDERABLE_TYPE, EGL.EGL_OPENGL_ES2_BIT,
            EGL.EGL_RED_SIZE, 8, EGL.EGL_GREEN_SIZE, 8,
            EGL.EGL_BLUE_SIZE, 8, EGL.EGL_ALPHA_SIZE, 8,
            EGL.EGL_NONE
        )
        checkEgl(EGL.eglChooseConfig(d, attributes, 0, configs, 0, 1, count, 0), "eglChooseConfig")
        val config = checkNotNull(configs[0]) { "缺少支持 RGBA8888 的 EGL Pbuffer 配置" }
        context = EGL.eglCreateContext(
            d, config, EGL.EGL_NO_CONTEXT, intArrayOf(EGL.EGL_CONTEXT_CLIENT_VERSION, 2, EGL.EGL_NONE), 0
        )
        checkEgl(context != EGL.EGL_NO_CONTEXT, "eglCreateContext")
        val size = intArrayOf(EGL.EGL_WIDTH, outputWidth, EGL.EGL_HEIGHT, outputHeight, EGL.EGL_NONE)
        pbuffer = EGL.eglCreatePbufferSurface(d, config, size, 0)
        checkEgl(pbuffer != EGL.EGL_NO_SURFACE, "eglCreatePbufferSurface")
        checkEgl(EGL.eglMakeCurrent(d, pbuffer, pbuffer, context), "eglMakeCurrent")
    }

    private fun initGl() {
        GL.glGenTextures(1, texture, 0)
        GL.glActiveTexture(GL.GL_TEXTURE0)
        GL.glBindTexture(GL_TEXTURE_EXTERNAL_OES, texture[0])
        GL.glTexParameteri(GL_TEXTURE_EXTERNAL_OES, GL.GL_TEXTURE_MIN_FILTER, GL.GL_LINEAR)
        GL.glTexParameteri(GL_TEXTURE_EXTERNAL_OES, GL.GL_TEXTURE_MAG_FILTER, GL.GL_LINEAR)
        GL.glTexParameteri(GL_TEXTURE_EXTERNAL_OES, GL.GL_TEXTURE_WRAP_S, GL.GL_CLAMP_TO_EDGE)
        GL.glTexParameteri(GL_TEXTURE_EXTERNAL_OES, GL.GL_TEXTURE_WRAP_T, GL.GL_CLAMP_TO_EDGE)

        program = GL.glCreateProgram()
        // glReadPixels 从底行开始读。先把底行映射到图像顶端，再应用每帧的采样矩阵。
        attachShader(GL.GL_VERTEX_SHADER, """
            attribute vec2 position;
            uniform mat4 transform;
            varying highp vec2 uv;
            void main() {
                gl_Position = vec4(position, 0.0, 1.0);
                vec2 st = vec2(0.5 + 0.5 * position.x, 0.5 - 0.5 * position.y);
                uv = (transform * vec4(st, 0.0, 1.0)).xy;
            }
        """.trimIndent())
        attachShader(GL.GL_FRAGMENT_SHADER, """
            #extension GL_OES_EGL_image_external : require
            precision mediump float;
            varying highp vec2 uv;
            uniform samplerExternalOES camera;
            void main() {
                gl_FragColor = texture2D(camera, uv);
            }
        """.trimIndent())
        GL.glBindAttribLocation(program, 0, "position")
        GL.glLinkProgram(program)
        val linked = IntArray(1)
        GL.glGetProgramiv(program, GL.GL_LINK_STATUS, linked, 0)
        check(linked[0] != 0) { "glLinkProgram: ${GL.glGetProgramInfoLog(program)}" }
        GL.glUseProgram(program)
        matrixLocation = GL.glGetUniformLocation(program, "transform")
        GL.glUniform1i(GL.glGetUniformLocation(program, "camera"), 0)
        GL.glEnableVertexAttribArray(0)
        GL.glVertexAttribPointer(0, 2, GL.GL_FLOAT, false, 0, vertices)
        GL.glViewport(0, 0, outputWidth, outputHeight)
        GL.glDisable(GL.GL_DITHER)
        checkGl("initGl")
    }

    private fun attachShader(type: Int, source: String) {
        val shader = GL.glCreateShader(type)
        try {
            GL.glShaderSource(shader, source)
            GL.glCompileShader(shader)
            val compiled = IntArray(1)
            GL.glGetShaderiv(shader, GL.GL_COMPILE_STATUS, compiled, 0)
            check(compiled[0] != 0) { "glCompileShader: ${GL.glGetShaderInfoLog(shader)}" }
            GL.glAttachShader(program, shader)
        } finally {
            GL.glDeleteShader(shader)
        }
    }

    private fun checkEgl(ok: Boolean, operation: String) {
        check(ok) { "$operation EGL 0x${EGL.eglGetError().toString(16)}" }
    }

    private fun checkGl(operation: String) {
        val error = GL.glGetError()
        check(error == GL.GL_NO_ERROR) { "$operation GL 0x${error.toString(16)}" }
    }

    override fun close() {
        check(handler.looper.isCurrentThread)
        if (closed) return
        closed = true
        input?.setOnFrameAvailableListener(null)
        target?.release()
        target = null
        input?.release()
        input = null
        if (display == EGL.EGL_NO_DISPLAY) return
        if (context != EGL.EGL_NO_CONTEXT && EGL.eglGetCurrentContext() == context) {
            GL.glDeleteTextures(1, texture, 0)
            GL.glDeleteProgram(program)
            EGL.eglMakeCurrent(display, EGL.EGL_NO_SURFACE, EGL.EGL_NO_SURFACE, EGL.EGL_NO_CONTEXT)
        }
        if (pbuffer != EGL.EGL_NO_SURFACE) EGL.eglDestroySurface(display, pbuffer)
        if (context != EGL.EGL_NO_CONTEXT) EGL.eglDestroyContext(display, context)
        EGL.eglTerminate(display)
        EGL.eglReleaseThread()
    }
}

/**
 * 相机可能在 SurfaceTexture 上添加整 90° 的预览旋转和前摄镜像。
 * 从两条采样轴还原原始裁剪矩形，保留 GL 的纵向翻转；由 Frame 统一按传感器方向转正。
 * 非直角矩阵保留生产者的变换，避免丢失任意角度的裁剪信息。
 */
internal fun normalizeCameraTransform(m: FloatArray) {
    val x = if (m[0] != 0f && m[1] == 0f && m[4] == 0f) m[0]
        else if (m[0] == 0f && m[5] == 0f) m[4] else return
    val y = if (m[0] == 0f) m[1] else m[5]
    if (x == 0f || y == 0f) return
    m[12] += minOf(x, 0f)
    m[13] += maxOf(y, 0f)
    m[0] = abs(x)
    m[1] = 0f
    m[4] = 0f
    m[5] = -abs(y)
}
