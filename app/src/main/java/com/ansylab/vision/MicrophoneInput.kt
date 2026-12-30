package com.ansylab.vision

import android.Manifest
import android.content.Context
import android.content.pm.PackageManager
import android.media.AudioFormat
import android.media.AudioRecord
import android.media.MediaRecorder
import android.os.SystemClock
import androidx.core.content.ContextCompat
import java.util.Locale

/**
 * 一个脚本使用一个麦克风通道，采集 16 位 PCM。
 *
 * AudioRecord 的读写放在专属线程：Python 的 read 只从内存环形缓冲取数据，
 * 可以带超时，也能在切页/停止脚本时被立即唤醒；设备只由采集线程释放。
 */
class MicrophoneInput private constructor(
    private val generation: Int,
    private val sampleRate: Int,
    private val channels: Int,
    private val source: String,
) {
    companion object {
        private const val MIN_RATE = 8000
        private const val MAX_RATE = 48000
        private const val BUFFER_SECONDS = 2

        private var current: MicrophoneInput? = null

        @JvmStatic
        fun available(ctx: Context): Boolean =
            ctx.packageManager.hasSystemFeature(PackageManager.FEATURE_MICROPHONE)

        @JvmStatic @Synchronized
        fun open(generation: Int, sampleRate: Int, channels: Int, source: String): MicrophoneInput {
            check(!PyBridge.shouldStop() && PyBridge.sessionGen() == generation)
            require(sampleRate in MIN_RATE..MAX_RATE) { "采样率须在 $MIN_RATE 至 $MAX_RATE Hz 之间" }
            require(channels == 1 || channels == 2) { "声道数只支持 1 或 2" }
            val canonical = source.trim().lowercase(Locale.US)
            audioSource(canonical)
            current?.close()
            return MicrophoneInput(generation, sampleRate, channels, canonical).also { current = it }
        }

        /** 会话结束：切页时只通知不等待，脚本队列退出时再等待采集线程收尾。 */
        @JvmStatic @Synchronized
        fun endSession(generation: Int, wait: Boolean) {
            val item = current ?: return
            if (item.generation != generation) return
            item.shutdown(wait)
            if (wait) current = null
        }

        private fun audioSource(name: String): Int = when (name) {
            "mic" -> MediaRecorder.AudioSource.MIC
            "default" -> MediaRecorder.AudioSource.DEFAULT
            "voice_recognition" -> MediaRecorder.AudioSource.VOICE_RECOGNITION
            "voice_communication" -> MediaRecorder.AudioSource.VOICE_COMMUNICATION
            "unprocessed" -> MediaRecorder.AudioSource.UNPROCESSED
            else -> throw IllegalArgumentException("未知的音频源: $name")
        }

        private fun errorName(code: Int): String = when (code) {
            AudioRecord.ERROR -> "AudioRecord 未指定错误 ($code)"
            AudioRecord.ERROR_BAD_VALUE -> "AudioRecord 参数无效 ($code)"
            AudioRecord.ERROR_INVALID_OPERATION -> "AudioRecord 状态无效 ($code)"
            AudioRecord.ERROR_DEAD_OBJECT -> "音频设备已断开 ($code)"
            else -> "AudioRecord 错误 ($code)"
        }
    }

    private val bytesPerFrame = channels * 2
    @Suppress("PLATFORM_CLASS_MAPPED_TO_KOTLIN")
    private val lock = Object()
    private val ring = ByteArray(sampleRate * BUFFER_SECONDS * bytesPerFrame)

    // 以下字段均由 lock 保护。
    private var ringHead = 0
    private var ringTail = 0
    private var ringSize = 0
    private var droppedFrames = 0L
    private var runId = 0
    private var activeRun = 0
    private var closed = false
    private var captureThread: Thread? = null
    private var errorText = ""

    /** 开始采集；返回空字符串表示成功，否则为错误说明。 */
    fun start(): String = synchronized(lock) {
        if (closed) return "麦克风已关闭"
        if (activeRun != 0) return ""
        errorText = ""
        droppedFrames = 0
        resetRingLocked()
        // Python 在创建前会申请权限；权限可能在会话中被系统撤销，这里再校验一次。
        val context = PyBridge.appContext()
        if (context == null) {
            val msg = "当前页面不可用，无法打开麦克风"
            errorText = msg
            return msg
        }
        if (ContextCompat.checkSelfPermission(context, Manifest.permission.RECORD_AUDIO) !=
            PackageManager.PERMISSION_GRANTED
        ) {
            val msg = "没有录音权限（RECORD_AUDIO）"
            errorText = msg
            return msg
        }

        val channelMask = if (channels == 1) AudioFormat.CHANNEL_IN_MONO else AudioFormat.CHANNEL_IN_STEREO
        val minBuffer = AudioRecord.getMinBufferSize(sampleRate, channelMask, AudioFormat.ENCODING_PCM_16BIT)
        if (minBuffer <= 0) {
            val msg = "麦克风不支持当前采样参数（$sampleRate Hz / $channels 声道，${errorName(minBuffer)}）"
            errorText = msg
            return msg
        }
        // 每次读 20 ms，停止时采集线程最多等一个块就能退出。
        val chunkFrames = maxOf(1, sampleRate / 50)
        val chunkBytes = chunkFrames * bytesPerFrame
        val recordBuffer = maxOf(minBuffer * 2, chunkBytes * 4)

        val record = try {
            AudioRecord(
                audioSource(source), sampleRate, channelMask,
                AudioFormat.ENCODING_PCM_16BIT, recordBuffer
            )
        } catch (e: Throwable) {
            val msg = "创建麦克风失败: ${e.message ?: e.javaClass.simpleName}"
            errorText = msg
            return msg
        }
        if (record.state != AudioRecord.STATE_INITIALIZED) {
            runCatching { record.release() }
            val msg = "麦克风初始化失败（可能被其他应用占用）"
            errorText = msg
            return msg
        }
        try {
            record.startRecording()
        } catch (e: Throwable) {
            runCatching { record.release() }
            val msg = "启动录音失败: ${e.message ?: e.javaClass.simpleName}"
            errorText = msg
            return msg
        }
        if (record.recordingState != AudioRecord.RECORDSTATE_RECORDING) {
            runCatching { record.release() }
            val msg = "麦克风未能进入录音状态（可能没有权限或被占用）"
            errorText = msg
            return msg
        }

        val id = ++runId
        activeRun = id
        val worker = Thread({ captureLoop(record, chunkBytes, id) }, "ansylab-microphone")
        captureThread = worker
        worker.start()
        return ""
    }

    /** 暂停采集并丢弃尚未读取的缓冲，保留对象以便再次 start。 */
    fun stop() {
        val thread: Thread?
        synchronized(lock) {
            if (closed || activeRun == 0) return
            activeRun = 0
            resetRingLocked()
            thread = captureThread
            lock.notifyAll()
        }
        if (thread != null && thread !== Thread.currentThread()) {
            runCatching { thread.join(STOP_JOIN_MS) }
        }
    }

    /**
     * 读取最多 frames 帧 PCM（小端 int16），最多等待 timeoutMs 毫秒。
     * 返回完整帧组成的字节数组；超时返回已到的部分，没有数据时为空数组。
     */
    fun read(frames: Int, timeoutMs: Int): ByteArray {
        require(frames in 1..sampleRate * 10) { "frames 超出范围" }
        require(timeoutMs >= 0) { "timeoutMs 不能为负" }
        val need = frames * bytesPerFrame
        val out = ByteArray(need)
        var got = 0
        val deadline = SystemClock.uptimeMillis() + timeoutMs
        synchronized(lock) {
            while (true) {
                if (ringSize > 0) {
                    val count = minOf(ringSize, need - got)
                    got += copyFromRingLocked(out, got, count)
                }
                if (got >= need) break
                if (closed || activeRun == 0) break
                val remaining = deadline - SystemClock.uptimeMillis()
                if (remaining <= 0) break
                try {
                    lock.wait(minOf(remaining, 50L))
                } catch (_: InterruptedException) {
                    Thread.currentThread().interrupt()
                    break
                }
            }
        }
        return if (got == need) out else out.copyOf(got)
    }

    fun isRecording(): Boolean = synchronized(lock) { activeRun != 0 && !closed }

    fun error(): String = synchronized(lock) { errorText }

    fun droppedFrames(): Long = synchronized(lock) { droppedFrames }

    /** 同步停止并等待采集线程释放 AudioRecord；可重复调用。 */
    fun close() {
        shutdown(true)
    }

    private fun shutdown(wait: Boolean) {
        val thread: Thread?
        synchronized(lock) {
            if (!closed) {
                closed = true
                activeRun = 0
                resetRingLocked()
                lock.notifyAll()
            }
            thread = captureThread
        }
        if (wait && thread != null && thread !== Thread.currentThread()) {
            runCatching { thread.join(STOP_JOIN_MS) }
        }
    }

    private fun captureLoop(record: AudioRecord, chunkBytes: Int, run: Int) {
        val chunk = ByteArray(chunkBytes)
        try {
            while (true) {
                val active = synchronized(lock) { !closed && activeRun == run }
                if (!active) break
                val count = record.read(chunk, 0, chunkBytes, AudioRecord.READ_BLOCKING)
                if (count > 0) {
                    synchronized(lock) {
                        if (!closed && activeRun == run) appendLocked(chunk, count)
                    }
                } else if (count < 0) {
                    synchronized(lock) {
                        if (!closed && activeRun == run) errorText = errorName(count)
                    }
                    break
                }
                // count == 0 时继续下一轮，仍会检查停止标志。
            }
        } catch (e: Throwable) {
            synchronized(lock) {
                if (!closed && activeRun == run) {
                    errorText = "录音线程异常: ${e.message ?: e.javaClass.simpleName}"
                }
            }
        } finally {
            runCatching { record.stop() }
            runCatching { record.release() }
            synchronized(lock) {
                if (activeRun == run) activeRun = 0
                if (captureThread === Thread.currentThread()) captureThread = null
                lock.notifyAll()
            }
        }
    }

    private fun resetRingLocked() {
        ringHead = 0
        ringTail = 0
        ringSize = 0
    }

    private fun appendLocked(src: ByteArray, lengthIn: Int) {
        var length = lengthIn - (lengthIn % bytesPerFrame)
        if (length <= 0) return
        var offset = 0
        val capacity = ring.size
        if (length > capacity) {
            // 单次采集块不可能超过容量，这里只做防御，保留最后完整帧。
            val drop = length - capacity
            offset += drop
            length = capacity
            droppedFrames += drop / bytesPerFrame
        }
        if (ringSize + length > capacity) {
            val overflow = ringSize + length - capacity
            val framesToDrop = (overflow + bytesPerFrame - 1) / bytesPerFrame
            val bytesToDrop = minOf(framesToDrop * bytesPerFrame, ringSize)
            ringHead = (ringHead + bytesToDrop) % capacity
            ringSize -= bytesToDrop
            droppedFrames += bytesToDrop / bytesPerFrame
        }
        var tail = ringTail
        var remaining = length
        var srcOffset = offset
        while (remaining > 0) {
            val first = minOf(remaining, capacity - tail)
            System.arraycopy(src, srcOffset, ring, tail, first)
            tail = (tail + first) % capacity
            srcOffset += first
            remaining -= first
        }
        ringTail = tail
        ringSize += length
    }

    private fun copyFromRingLocked(out: ByteArray, offset: Int, count: Int): Int {
        var head = ringHead
        var remaining = count
        var dstOffset = offset
        val capacity = ring.size
        while (remaining > 0) {
            val first = minOf(remaining, capacity - head)
            System.arraycopy(ring, head, out, dstOffset, first)
            head = (head + first) % capacity
            dstOffset += first
            remaining -= first
        }
        ringHead = head
        ringSize -= count
        return count
    }
}

private const val STOP_JOIN_MS = 1000L
