package com.ansylab.vision

import android.os.Handler
import android.os.Looper
import java.util.concurrent.FutureTask

/** 只允许后台任务等主线程。主线程从不 join 脚本或等待读帧者。 */
internal fun <T> onMainThread(block: () -> T): T {
    if (Looper.myLooper() === Looper.getMainLooper()) return block()
    val task = FutureTask { block() }
    check(Handler(Looper.getMainLooper()).post(task))
    return task.get()
}
