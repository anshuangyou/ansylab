package com.ansylab.vision

import java.util.concurrent.Executor
import java.util.concurrent.Executors

/**
 * 进程只有一个 Python 解释器和一套设备。取消只发停止信号，退出和释放均由原任务完成。
 * 本队列只持有短期的令牌状态。执行脚本、设备操作、等待 UI 都在锁外进行。
 */
internal class ScriptQueue(
    private val begin: () -> Int,
    private val signalStop: () -> Unit,
    private val worker: Executor = Executors.newSingleThreadExecutor { task ->
        Thread(task, "ansylab-python")
    }
) {
    private var sequence = 0
    private var requested: Int? = null
    private var active: Int? = null

    @Synchronized
    fun start(run: (token: Int, generation: Int) -> Unit): Int {
        requested?.let { stop(it) }
        val token = ++sequence
        requested = token
        worker.execute {
            val generation = synchronized(this) {
                if (requested != token) return@execute
                active = token
                begin()
            }
            try {
                run(token, generation)
            } finally {
                synchronized(this) { active = null }
            }
        }
        return token
    }

    @Synchronized
    fun stop(token: Int) {
        if (requested != token) return
        requested = null
        if (active == token) signalStop()
    }

    @Synchronized
    fun isCurrent(token: Int): Boolean = requested == token

    @Synchronized
    fun waiting(token: Int): Boolean = requested == token && active != null && active != token

    /** 目录更新也要等退出完成，避免与脚本最后一次写设置交错。 */
    fun afterScripts(task: () -> Unit) = worker.execute(task)
}
