package com.ansylab.vision

import android.media.AudioAttributes
import android.media.MediaDataSource
import android.media.MediaPlayer
import android.os.Handler
import android.os.HandlerThread
import java.io.FileInputStream
import java.nio.ByteBuffer
import java.nio.ByteOrder
import kotlin.math.PI
import kotlin.math.roundToInt
import kotlin.math.sin

/** 一次播放的结果独立保存，旧播放器迟到的回调不能结束新任务。 */
class SpeakerPlayback {
    @Volatile private var result: String? = null

    fun pending() = result == null
    fun completed() = result == "done"
    fun error(): String = result?.takeIf { it.startsWith("error:") }?.removePrefix("error:") ?: ""

    @Synchronized internal fun finish(reason: String) {
        if (result == null) result = reason
    }
}

/** 短提示音在内存生成单声道 PCM WAV，沿用文件播放的路由、音量与生命周期。 */
internal object SpeakerTone {
    private const val RATE = 44100

    fun wav(hz: Double, durationMs: Int): ByteArray {
        require(hz in 20.0..20000.0 && durationMs in 1..10000)
        val count = (RATE * durationMs + 500) / 1000
        val data = ByteBuffer.allocate(44 + count * 2).order(ByteOrder.LITTLE_ENDIAN)
        data.put("RIFF".toByteArray()).putInt(36 + count * 2).put("WAVEfmt ".toByteArray())
        data.putInt(16).putShort(1).putShort(1).putInt(RATE).putInt(2 * RATE)
        data.putShort(2).putShort(16).put("data".toByteArray()).putInt(count * 2)
        val ramp = minOf(count / 2, RATE / 200) // 两端各 5 ms 淡入淡出，减少爆音。
        val step = 2.0 * PI * hz / RATE
        for (i in 0 until count) {
            val gain = minOf(i, count - 1 - i, ramp).toDouble() / ramp
            data.putShort((16000 * gain * sin(step * i)).roundToInt().toShort())
        }
        return data.array()
    }
}

private class ToneSource(private val data: ByteArray) : MediaDataSource() {
    override fun getSize() = data.size.toLong()

    override fun readAt(position: Long, buffer: ByteArray, offset: Int, size: Int): Int {
        if (size == 0) return 0
        if (position < 0 || position >= data.size) return -1
        val start = position.toInt()
        val count = minOf(size, data.size - start)
        data.copyInto(buffer, offset, start, start + count)
        return count
    }

    override fun close() = Unit
}

/**
 * 一个脚本使用一个媒体通道。所有 MediaPlayer 调用和回调都在专属 Looper 上，
 * 不从 UI 线程等待解码。关闭旧实例只会释放它自己的播放器。
 */
class SpeakerOutput private constructor(private val generation: Int, volume: Double) {
    companion object {
        private var current: SpeakerOutput? = null

        @JvmStatic @Synchronized fun open(generation: Int, volume: Double): SpeakerOutput {
            check(!PyBridge.shouldStop() && PyBridge.sessionGen() == generation)
            require(volume in 0.0..1.0)
            current?.close()
            return SpeakerOutput(generation, volume).also { current = it }
        }

        @Synchronized fun endSession(generation: Int) {
            if (current?.generation != generation) return
            current?.close()
            current = null
        }
    }

    private val thread = HandlerThread("ansylab-speaker").apply { start() }
    private val worker = Handler(thread.looper)
    private var closed = false
    @Volatile private var level = volume.toFloat()
    @Volatile private var active: SpeakerPlayback? = null

    // 仅从 worker 访问。
    private var player: MediaPlayer? = null
    private var prepared = false

    fun play(path: String, loop: Boolean) = submit(loop) { media ->
        // 只接受本地文件，不把路径交给媒体服务按 URI 或网络地址解析。
        FileInputStream(path).use { media.setDataSource(it.fd) }
    }

    fun beep(hz: Double, durationMs: Int) = submit(false) { media ->
        media.setDataSource(ToneSource(SpeakerTone.wav(hz, durationMs)))
    }

    @Synchronized private fun submit(loop: Boolean, source: (MediaPlayer) -> Unit): SpeakerPlayback {
        check(!closed)
        cancel()
        val request = SpeakerPlayback()
        active = request
        worker.post {
            releasePlayer()
            if (active !== request) return@post
            try {
                val media = MediaPlayer()
                player = media
                media.setAudioAttributes(AudioAttributes.Builder()
                    .setUsage(AudioAttributes.USAGE_MEDIA)
                    .setContentType(AudioAttributes.CONTENT_TYPE_MUSIC)
                    .build())
                media.setOnErrorListener { _, what, extra ->
                    finish(request, "error:Android MediaPlayer ($what, $extra)")
                    true
                }
                media.setOnCompletionListener { finish(request, "done") }
                media.setOnPreparedListener {
                    if (active === request) {
                        try {
                            prepared = true
                            media.isLooping = loop
                            val gain = level
                            media.setVolume(gain, gain)
                            media.start()
                        } catch (e: Exception) {
                            finish(request, "error:$e")
                        }
                    }
                }
                source(media)
                if (active === request) media.prepareAsync()
            } catch (e: Exception) {
                finish(request, "error:$e")
            }
        }
        return request
    }

    @Synchronized fun setVolume(volume: Double) {
        check(!closed)
        require(volume in 0.0..1.0)
        level = volume.toFloat()
        val request = active ?: return
        worker.post {
            if (active === request && prepared) {
                try {
                    val gain = level
                    player?.setVolume(gain, gain)
                } catch (e: Exception) {
                    finish(request, "error:$e")
                }
            }
        }
    }

    private fun finish(request: SpeakerPlayback, reason: String) {
        if (active !== request) return
        request.finish(reason)
        releasePlayer()
    }

    private fun releasePlayer() {
        prepared = false
        val media = player ?: return
        player = null
        runCatching { media.release() }
    }

    private fun cancel() {
        active?.finish("cancelled")
        active = null
        worker.removeCallbacksAndMessages(null)
    }

    @Synchronized fun stop() {
        if (closed) return
        cancel()
        worker.post { releasePlayer() }
    }

    @Synchronized fun close() {
        if (closed) return
        closed = true
        cancel()
        worker.post {
            releasePlayer()
            thread.quitSafely()
        }
    }
}
