package com.ansylab.vision

import androidx.lifecycle.Lifecycle
import androidx.lifecycle.LifecycleOwner
import androidx.lifecycle.LifecycleRegistry
import org.junit.Assert.assertEquals
import org.junit.Assert.assertNull
import org.junit.Assert.assertSame
import org.junit.Test

class ScriptBindingsTest {
    @Test fun oldSessionKeepsItsOwnCameraUntilCleanup() {
        val bindings = ScriptBindings<Any, Any>()
        val oldHost = Any()
        val newHost = Any()
        val oldCamera = Any()
        val newCamera = Any()
        bindings.attach(oldHost)
        bindings.enter(oldHost, oldCamera)
        bindings.attach(newHost)
        bindings.detach(oldHost)
        assertSame(oldHost, bindings.activityRef?.get())
        assertSame(oldCamera, bindings.cameraRef?.get())
        bindings.leave()
        assertSame(newHost, bindings.activityRef?.get())
        assertNull(bindings.cameraRef)
        bindings.enter(newHost, newCamera)
        assertSame(newCamera, bindings.cameraRef?.get())
        bindings.detach(newHost)
        bindings.leave()
        assertNull(bindings.activityRef)
        assertNull(bindings.cameraRef)
    }

    @Test fun clearedOwnerDoesNotRedirectOldSessionToNewHost() {
        val bindings = ScriptBindings<Any, Any>()
        val replacement = Any()
        bindings.enter(Any(), Any())
        bindings.attach(replacement)
        // 模拟引用已回收，避免测试依赖 JVM 何时触发 GC。
        bindings.activityRef!!.clear()
        bindings.cameraRef!!.clear()
        assertNull(bindings.activityRef?.get())
        assertNull(bindings.cameraRef?.get())
        bindings.leave()
        assertSame(replacement, bindings.activityRef?.get())
    }

    private class Host : LifecycleOwner {
        override val lifecycle: LifecycleRegistry = LifecycleRegistry.createUnsafe(this)
    }

    @Test fun hostCanDetachBeforeTheLastFrameIsReturned() {
        val host = Host()
        val camera = CameraLifetime(host) { LifecycleRegistry.createUnsafe(it) }
        host.lifecycle.currentState = Lifecycle.State.STARTED
        assertEquals(Lifecycle.State.STARTED, camera.lifecycle.currentState)
        host.lifecycle.currentState = Lifecycle.State.CREATED
        camera.detachHost()
        assertEquals(0, host.lifecycle.observerCount)
        host.lifecycle.currentState = Lifecycle.State.DESTROYED
        assertEquals(Lifecycle.State.CREATED, camera.lifecycle.currentState)
        // NativeCamera.reset() 成功后才走到这里。
        camera.destroy()
        assertEquals(Lifecycle.State.DESTROYED, camera.lifecycle.currentState)
    }

    @Test fun failedUnbindRebuildsOnlyForAttachedHost() {
        val host = Host()
        val camera = CameraLifetime(host) { LifecycleRegistry.createUnsafe(it) }
        host.lifecycle.currentState = Lifecycle.State.STARTED
        camera.reset()
        assertEquals(Lifecycle.State.STARTED, camera.lifecycle.currentState)
        camera.detachHost()
        camera.reset()
        assertEquals(Lifecycle.State.CREATED, camera.lifecycle.currentState)
        camera.destroy()
    }
}
