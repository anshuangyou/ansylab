package com.ansylab.vision

import java.lang.ref.WeakReference

/** 页面拥有相机，桥接层仅借用。主线程更新宿主，串行脚本队列更新当前会话。 */
internal class ScriptBindings<H : Any, C : Any> {
    private class Session<H : Any, C : Any>(owner: H, camera: C) {
        val ownerRef = WeakReference(owner)
        val cameraRef = WeakReference(camera)
    }

    @Volatile private var host: WeakReference<H>? = null
    @Volatile private var session: Session<H, C>? = null

    // 先选引用再解引用。即使旧宿主已回收，旧任务也不能误操作新页面。
    val activityRef get() = session?.ownerRef ?: host
    val cameraRef get() = session?.cameraRef

    fun attach(activity: H) {
        host = WeakReference(activity)
    }

    fun detach(activity: H) {
        if (host?.get() === activity) host = null
    }

    fun enter(activity: H, camera: C) {
        session = Session(activity, camera)
    }

    fun leave() {
        session = null
    }
}
