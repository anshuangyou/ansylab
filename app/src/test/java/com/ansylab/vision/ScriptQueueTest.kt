package com.ansylab.vision

import org.junit.Assert.*
import org.junit.Test
import java.util.concurrent.CountDownLatch
import java.util.concurrent.Executor
import java.util.concurrent.Executors
import java.util.concurrent.TimeUnit
import java.util.concurrent.atomic.AtomicInteger

class ScriptQueueTest {
    @Test fun cancelledPendingPagesNeverRunAndStaleStopCannotCancelLatest() {
        val tasks = java.util.ArrayDeque<Runnable>()
        val log = mutableListOf<String>()
        val queue = ScriptQueue({ log.add("begin"); 10 }, { log.add("cancel") }, Executor(tasks::addLast))
        val a = queue.start { _, _ -> log.add("a") }
        val b = queue.start { _, _ -> log.add("b") }
        queue.stop(a)
        queue.stop(b)
        queue.stop(b)
        val last = queue.start { _, gen -> log.add("c-$gen") }
        queue.stop(b)
        while (tasks.isNotEmpty()) tasks.removeFirst().run()
        assertTrue(queue.isCurrent(last))
        assertEquals(listOf("begin", "c-10"), log)
    }

    @Test fun replacementWaitsForRealExitAndCleanupBeyondOldTimeout() {
        val worker = Executors.newSingleThreadExecutor()
        val entered = CountDownLatch(1)
        val release = CountDownLatch(1)
        val saved = CountDownLatch(1)
        val next = CountDownLatch(1)
        val cancels = AtomicInteger()
        val generation = AtomicInteger()
        val log = java.util.Collections.synchronizedList(mutableListOf<String>())
        val queue = ScriptQueue(generation::incrementAndGet, { cancels.incrementAndGet() }, worker)
        try {
            val a = queue.start { _, gen ->
                log.add("A-$gen")
                entered.countDown()
                try {
                    release.await(10, TimeUnit.SECONDS)
                } finally {
                    log.add("cleanup")
                }
            }
            assertTrue(entered.await(5, TimeUnit.SECONDS))
            queue.stop(a)
            queue.stop(a)
            queue.afterScripts { log.add("import"); saved.countDown() }
            val b = queue.start { _, _ -> log.add("obsolete") }
            val c = queue.start { _, gen -> log.add("C-$gen"); next.countDown() }
            queue.stop(b)
            assertTrue(queue.waiting(c))
            assertFalse(next.await(1650, TimeUnit.MILLISECONDS))
            assertEquals(1, generation.get())
            assertEquals(1, cancels.get())
            release.countDown()
            assertTrue(next.await(5, TimeUnit.SECONDS))
            assertEquals(0L, saved.count)
            assertEquals(listOf("A-1","cleanup","import","C-2"), log)
        } finally {
            release.countDown()
            worker.shutdownNow()
        }
    }

    @Test fun activeRestartSignalsOnceEvenWhenFollowedByMoreStarts() {
        val tasks = java.util.ArrayDeque<Runnable>()
        val log = mutableListOf<String>()
        val queue = ScriptQueue({ 5 }, { log.add("stop") }, Executor(tasks::addLast))
        queue.start { _, _ ->
            queue.start { _, _ -> log.add("skipped") }
            queue.start { _, _ -> log.add("next") }
            log.add("old ended")
        }
        while (tasks.isNotEmpty()) tasks.removeFirst().run()
        assertEquals(listOf("stop", "old ended", "next"), log)
    }
}
