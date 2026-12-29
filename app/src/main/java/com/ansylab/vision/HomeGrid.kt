package com.ansylab.vision

import androidx.recyclerview.widget.DiffUtil

/** 文件夹覆盖安装后路径不变，必须记录读取列表当时的图标信息。 */
internal data class HomeTile(
    val app: AppEntry,
    val iconTime: Long = app.icon?.lastModified() ?: 0,
    val iconSize: Long = app.icon?.length() ?: 0
)

/** 拖动改变顺序时只移动单个图标。刷新用快照，避免把后来的拖动也算进差异。 */
internal class HomeGrid {
    private var items = mutableListOf<HomeTile>()
    val size get() = items.size
    operator fun get(position: Int) = items[position]
    fun names() = items.map { it.app.name }

    fun replace(next: List<HomeTile>, imported: String? = null): DiffUtil.DiffResult? {
        val old = items
        if (imported == null && old == next) return null
        val updates = DiffUtil.calculateDiff(object : DiffUtil.Callback() {
            override fun getOldListSize() = old.size
            override fun getNewListSize() = next.size
            override fun areItemsTheSame(oldItemPosition: Int, newItemPosition: Int) =
                old[oldItemPosition].app.name == next[newItemPosition].app.name

            override fun areContentsTheSame(oldItemPosition: Int, newItemPosition: Int) =
                next[newItemPosition].app.name != imported && old[oldItemPosition] == next[newItemPosition]
        })
        items = next.toMutableList()
        return updates
    }

    fun move(from: Int, to: Int): Boolean {
        if (from !in items.indices || to !in items.indices || from == to) return false
        items.add(to, items.removeAt(from))
        return true
    }
}

/** 下采样到图标尺寸附近，避免大图完整解码，极窄的长图也按长边限制。 */
internal fun iconSampleSize(width: Int, height: Int, target: Int): Int =
    Integer.highestOneBit((maxOf(width, height) / target.coerceAtLeast(1)).coerceAtLeast(1))

/** 主线程管理刷新令牌。拖动期间合并刷新，保存新顺序后再读，旧结果不能覆盖排序。 */
internal class HomeReload {
    private var version = 0L
    private var dragging = false
    private var pending = false

    fun request(): Long? {
        pending = true
        return if (dragging) null else ++version
    }

    fun accept(token: Long): Boolean {
        if (!pending || dragging || token != version) return false
        pending = false
        return true
    }

    fun beginDrag() {
        dragging = true
        version++
    }

    fun finishDrag(): Boolean {
        dragging = false
        return pending
    }
}
