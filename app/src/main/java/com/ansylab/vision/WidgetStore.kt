package com.ansylab.vision

import android.os.Handler
import android.os.Looper
import org.json.JSONArray
import java.util.concurrent.atomic.AtomicInteger

/**
 * 控件模型仓库（PyQt 风格布局树）。
 *
 * 页面不再分「固定区 / 折叠区」，而是一棵以 [ROOT_ID] 为根的树：
 *
 *   root (vbox)
 *    ├── layout: vbox / hbox / grid / form / stack
 *    ├── container widget: page / groupbox / scrollarea / tabs / stacked / splitter
 *    └── widget: slider / button / label / display / ...
 *
 * 约定：
 *  1. **创建是同步的**：`newWidget()` 返回时模型已经在表里，脚本可以立刻读写属性。
 *     界面刷新异步 post 到主线程。
 *  2. **结构变化**（增删节点、移动节点、改 stretch）走 [onChanged]，界面整棵重建。
 *     属性变化（值、文字、可见、可用、items…）走 [onLiveChanged]，就地刷新。
 *  3. 按钮 `clicked`、输入框 `submitted`、列表 `itemClicked` 用「取走即清零」的轮询语义。
 *  4. 高频数据（进度条、图片、折线图）只更新模型，由界面就地刷新。
 */
object WidgetStore {

    // ------------------------------------------------------------ 控件类型
    const val TYPE_SLIDER = "slider"
    const val TYPE_BUTTON = "button"
    const val TYPE_TOGGLE = "toggle"
    const val TYPE_LABEL = "label"
    const val TYPE_DISPLAY = "display"
    const val TYPE_TEXT_INPUT = "text_input"
    const val TYPE_TEXT_OUTPUT = "text_output"
    const val TYPE_JOYSTICK_1 = "joystick1"
    const val TYPE_COMBO = "combo"
    const val TYPE_PROGRESS = "progress"
    const val TYPE_PLOT = "plot"
    const val TYPE_IMAGE = "image"
    const val TYPE_CHECKBOX = "checkbox"
    const val TYPE_RADIO = "radio"
    const val TYPE_TEXT_FIELD = "text_field"
    const val TYPE_DIVIDER = "divider"
    const val TYPE_HEADER = "header"
    const val TYPE_SPINBOX = "spinbox"
    const val TYPE_DIAL = "dial"
    const val TYPE_LCD = "lcd"
    const val TYPE_GAUGE = "gauge"
    const val TYPE_SPARKLINE = "sparkline"
    const val TYPE_LIST = "list"
    const val TYPE_TABLE = "table"

    // ------------------------------------------------------------ 容器控件类型
    const val TYPE_PAGE = "page"
    const val TYPE_GROUPBOX = "groupbox"
    const val TYPE_SCROLLAREA = "scrollarea"
    const val TYPE_TABS = "tabs"
    const val TYPE_STACKED = "stacked"
    const val TYPE_SPLITTER = "splitter"

    // ------------------------------------------------------------ 布局类型
    const val LAYOUT_VBOX = "vbox"
    const val LAYOUT_HBOX = "hbox"
    const val LAYOUT_GRID = "grid"
    const val LAYOUT_FORM = "form"
    const val LAYOUT_STACK = "stack"

    const val ORIENT_H = 0
    const val ORIENT_V = 1

    const val KIND_WIDGET = "widget"
    const val KIND_LAYOUT = "layout"
    const val KIND_SPACER = "spacer"

    const val ROOT_ID = "root"

    fun isLayoutType(type: String): Boolean =
        type == LAYOUT_VBOX || type == LAYOUT_HBOX || type == LAYOUT_GRID ||
            type == LAYOUT_FORM || type == LAYOUT_STACK

    fun isContainerType(type: String): Boolean =
        type == TYPE_PAGE || type == TYPE_GROUPBOX || type == TYPE_SCROLLAREA ||
            type == TYPE_TABS || type == TYPE_STACKED || type == TYPE_SPLITTER

    /** 布局里的一个孩子引用（控件 / 子布局 / 弹簧）。 */
    class Child(
        val id: String,
        val kind: String,
        @Volatile var stretch: Int = 0,
        @Volatile var row: Int = -1,
        @Volatile var col: Int = -1,
        @Volatile var rowSpan: Int = 1,
        @Volatile var colSpan: Int = 1,
        /** 表单行的标签文字 / 标签页标题。 */
        @Volatile var title: String = ""
    )

    /** 树节点：布局节点或控件节点。 */
    sealed class Node(
        val id: String,
        val kind: String,
        val type: String
    ) {
        @Volatile var parentId: String? = null
        val children = ArrayList<Child>()
    }

    class LayoutModel(id: String, type: String) : Node(id, KIND_LAYOUT, type) {
        @Volatile var spacingDp: Int = -1
        @Volatile var padLeft: Int = -1
        @Volatile var padTop: Int = -1
        @Volatile var padRight: Int = -1
        @Volatile var padBottom: Int = -1
        /** QStackedLayout 当前页。 */
        @Volatile var currentIndex: Int = 0
        val colStretch = HashMap<Int, Int>()
        val rowStretch = HashMap<Int, Int>()
    }

    class Model(id: String, type: String) : Node(id, KIND_WIDGET, type) {
        /** 控件标题（可选，显示在控件上方；QFormLayout 用行标签代替）。 */
        @Volatile var label: String = ""
        @Volatile var min: Double = 0.0
        @Volatile var max: Double = 1.0
        @Volatile var step: Double = 0.01
        @Volatile var number: Double = 0.0
        @Volatile var flag: Boolean = false
        @Volatile var text: String = ""
        /** 多行输入/输出和图片的默认高度（dp）。 */
        @Volatile var maxHeightDp: Int = 0
        @Volatile var jx: Float = 0f
        @Volatile var jy: Float = 0f
        @Volatile var jx2: Float = 0f
        @Volatile var jy2: Float = 0f
        /** 下拉 / 单选选项 / 列表项。 */
        @Volatile var items: List<String> = emptyList()
        @Volatile var index: Int = 0
        @Volatile var visible: Boolean = true
        @Volatile var enabled: Boolean = true
        @Volatile var indeterminate: Boolean = false
        @Volatile var imageBytes: ByteArray? = null
        /** 折线图。 */
        @Volatile var plotMax: Int = 200
        @Volatile var plotChannels: Int = 1
        @Volatile var plotYMin: Float? = null
        @Volatile var plotYMax: Float? = null
        @Volatile var plotWindowSec: Float = 0f
        /** 0 = 水平，1 = 垂直（QSlider / QSplitter）。 */
        @Volatile var orientation: Int = ORIENT_H
        /** -1 表示整数 QSpinBox，>=0 表示 QDoubleSpinBox 的小数位。 */
        @Volatile var decimals: Int = -1
        /** QLCDNumber 位数。 */
        @Volatile var digits: Int = 4
        @Volatile var prefix: String = ""
        @Volatile var suffix: String = ""
        @Volatile var placeholder: String = ""
        /** QRadioButton 同组互斥。 */
        @Volatile var group: String = ""
        /** QLabel 对齐：0 左，1 中，2 右。 */
        @Volatile var align: Int = 0
        @Volatile var itemClicked: Boolean = false
        /** QTableWidget。 */
        @Volatile var tableRows: Int = 0
        @Volatile var tableCols: Int = 0
        @Volatile var tableHeader: List<String> = emptyList()
        val tableCells = ArrayList<ArrayList<String>>()
        /** 尺寸约束（dp，-1 表示未设置）。 */
        @Volatile var minWidth: Int = -1
        @Volatile var maxWidth: Int = -1
        @Volatile var minHeight: Int = -1
        @Volatile var maxHeight: Int = -1
        /** 长按提示（PyQt toolTip）。 */
        @Volatile var tooltip: String = ""
        /** 可勾选（PushButton.checkable / GroupBox.checkable），选中状态存在 flag 里。 */
        @Volatile var checkable: Boolean = false
        /** LineEdit / TextEdit 只读。 */
        @Volatile var readOnly: Boolean = false
        /** LineEdit 最大长度，0 = 不限。 */
        @Volatile var maxLength: Int = 0
        /** LineEdit 回显模式：0 普通 1 NoEcho 2 Password 3 PasswordEchoOnEdit。 */
        @Volatile var echoMode: Int = 0
        /** Slider 反向显示（值越大越靠左/上）。 */
        @Volatile var inverted: Boolean = false
        /** SpinBox / Dial 到达端点后环绕。 */
        @Volatile var wrapping: Boolean = false
        /** Dial 显示刻度点。 */
        @Volatile var notches: Boolean = false
        /** ProgressBar 文本格式（支持 %p 百分比、%v 值、%m 最大值）与是否显示文本。 */
        @Volatile var progressFormat: String = "%v / %m"
        @Volatile var progressTextVisible: Boolean = true
        /** LCDNumber 进制：10 / 16 / 8 / 2。 */
        @Volatile var digitMode: Int = 10
        /** VideoWidget 缩放：0 等比缩放完整显示（默认） 1 裁切填满 2 拉伸填满。 */
        @Volatile var videoScale: Int = 0

        /** 折线图数据，每项是 [x] / [x,y] / [x,y,z]。 */
        val plotData = java.util.ArrayDeque<FloatArray>()
        /** 与 plotData 对应的时间戳（毫秒），用于时间窗口。 */
        val plotTimes = java.util.ArrayDeque<Long>()
        // 原生和网页共用同一份历史。每次 setValue 记录一点，包括连续相同的读数。
        val samples = if (type == TYPE_SPARKLINE) java.util.ArrayDeque<Double>(60) else null

        @Volatile var clicked: Boolean = false
        @Volatile var submitted: Boolean = false

        // 左、右摇杆分别计时。零表示没有需要续期的远程输入。
        val remoteUntil = LongArray(2)
        var inputEpoch = 0L
    }

    private val main by lazy { Handler(Looper.getMainLooper()) }
    private val lock = Any()
    private val nodes = LinkedHashMap<String, Node>()
    private val seq = AtomicInteger(0)

    private val root = LayoutModel(ROOT_ID, LAYOUT_VBOX).also {
        it.parentId = null
        nodes[ROOT_ID] = it
    }

    init {
        root.spacingDp = 6
    }

    @Volatile
    var onChanged: (() -> Unit)? = null

    /** 单个节点的属性变化（就地刷新）。 */
    @Volatile
    var onLiveChanged: ((String) -> Unit)? = null

    /** 控件内容版本号：任何变化都会 +1。网页推送靠它判断「有没有变」。 */
    @Volatile
    var revision: Long = 0L
        private set

    private fun bumpLocked() {
        revision += 1
    }

    private fun bump() {
        synchronized(lock) { revision += 1 }
    }

    private fun structuralChanged() {
        bump()
        if (onChanged != null) main.post { onChanged?.invoke() }
    }

    // 同一控件在主线程刷新前又发生变化时不重复投递，避免高频数据刷屏阻塞主线程。
    private val pendingLive = java.util.concurrent.ConcurrentHashMap.newKeySet<String>()

    private fun scheduleLive(ids: Collection<String>) {
        if (ids.isEmpty() || onLiveChanged == null) return
        val added = ArrayList<String>(ids.size)
        for (id in ids) if (pendingLive.add(id)) added.add(id)
        if (added.isEmpty()) return
        main.post {
            for (id in added) {
                pendingLive.remove(id)
                onLiveChanged?.invoke(id)
            }
        }
    }

    private fun liveChanged(id: String) {
        bump()
        scheduleLive(listOf(id))
    }

    private fun liveChangedMany(ids: Collection<String>) {
        if (ids.isEmpty()) return
        bump()
        scheduleLive(ids)
    }

    private fun nextId(prefix: String): String = prefix + seq.incrementAndGet()

    // ------------------------------------------------------------ 查询

    fun findNode(id: String): Node? = synchronized(lock) { nodes[id] }

    fun find(id: String): Model? = synchronized(lock) { nodes[id] as? Model }

    fun findLayout(id: String): LayoutModel? = synchronized(lock) { nodes[id] as? LayoutModel }

    fun childrenOf(id: String): List<Child> =
        synchronized(lock) { nodes[id]?.children?.toList() ?: emptyList() }

    fun childCount(id: String): Int = synchronized(lock) { nodes[id]?.children?.size ?: 0 }

    /** 网格列权重快照（主线程渲染时用，避免与脚本线程并发读写 HashMap）。 */
    fun colStretchOf(id: String): Map<Int, Int> =
        synchronized(lock) { (nodes[id] as? LayoutModel)?.colStretch?.toMap() ?: emptyMap() }

    /** 网格行权重快照。 */
    fun rowStretchOf(id: String): Map<Int, Int> =
        synchronized(lock) { (nodes[id] as? LayoutModel)?.rowStretch?.toMap() ?: emptyMap() }

    /** 表格单元格快照。 */
    fun tableCellsOf(id: String): List<List<String>> {
        val m = synchronized(lock) { nodes[id] as? Model } ?: return emptyList()
        return synchronized(lock) { m.tableCells.map { it.toList() } }
    }

    fun allWidgets(): List<Model> = synchronized(lock) {
        nodes.values.filterIsInstance<Model>()
    }

    fun hasDisplay(): Boolean = synchronized(lock) {
        nodes.values.any { it is Model && it.type == TYPE_DISPLAY && it.visible }
    }

    fun nodeType(id: String): String = synchronized(lock) { nodes[id]?.type ?: "" }

    fun parentOf(id: String): String = synchronized(lock) { nodes[id]?.parentId ?: "" }

    // ------------------------------------------------------------ 创建节点

    private fun applyDefaults(m: Model) {
        when (m.type) {
            TYPE_SLIDER -> {
                m.min = 0.0; m.max = 100.0; m.step = 1.0; m.number = 0.0; m.orientation = ORIENT_H
            }
            TYPE_PROGRESS -> { m.min = 0.0; m.max = 100.0; m.number = 0.0 }
            TYPE_SPINBOX -> { m.min = 0.0; m.max = 100.0; m.step = 1.0; m.number = 0.0; m.decimals = -1 }
            TYPE_DIAL -> { m.min = 0.0; m.max = 100.0; m.step = 1.0; m.number = 0.0 }
            TYPE_LCD -> { m.number = 0.0; m.digits = 4 }
            TYPE_PLOT -> { m.plotMax = 200; m.plotChannels = 1 }
            TYPE_SPLITTER -> m.orientation = ORIENT_H
            TYPE_TABS, TYPE_STACKED -> m.index = 0
            TYPE_LIST -> m.index = -1   // 列表默认不选中任何行
        }
    }

    fun newWidget(type: String): String {
        val id = nextId("w")
        synchronized(lock) {
            val m = Model(id, type)
            applyDefaults(m)
            nodes[id] = m
        }
        bump()
        return id
    }

    fun newLayout(type: String): String {
        val id = nextId("l")
        synchronized(lock) {
            val l = LayoutModel(id, type)
            if (type != LAYOUT_FORM) l.spacingDp = 6
            nodes[id] = l
        }
        bump()
        return id
    }

    // ------------------------------------------------------------ 树操作

    private fun isAncestor(node: Node, candidateParentId: String): Boolean {
        var cur: String? = candidateParentId
        while (cur != null) {
            if (cur == node.id) return true
            cur = nodes[cur]?.parentId
        }
        return false
    }

    // 按实际布局判断触摸和一次性事件。脚本仍可给暂未显示的控件设置属性。
    private fun acceptsInputLocked(model: Model): Boolean {
        var child: Node = model
        while (child !== root) {
            if (child is Model && (!child.visible || !child.enabled)) return false
            val parent = nodes[child.parentId] ?: return false
            if (parent is Model && parent.type == TYPE_GROUPBOX && parent.checkable && !parent.flag)
                return false
            val page = pageIndex(parent)
            if (page != null && parent.children.getOrNull(page)?.id != child.id) return false
            child = parent
        }
        return true
    }

    // 页面被移走或切到后台时，丢弃尚未被脚本消费的输入。再次显示也不能恢复旧方向。
    private fun clearInputLocked(node: Node) {
        if (node is Model) {
            node.clicked = false
            node.submitted = false
            node.itemClicked = false
            if (node.type == TYPE_JOYSTICK_1) {
                node.inputEpoch++
                writeAxis(node, 0f, 0f, false, false)
                writeAxis(node, 0f, 0f, true, false)
            }
        }
        for (child in node.children) nodes[child.id]?.let { clearInputLocked(it) }
    }

    private fun pageIndex(node: Node): Int? = when (node) {
        is LayoutModel -> node.currentIndex.takeIf { node.type == LAYOUT_STACK }
        is Model -> node.index.takeIf { node.type == TYPE_TABS || node.type == TYPE_STACKED }
    }

    private fun updatePageLocked(node: Node, index: Int) {
        val current = pageIndex(node) ?: return
        val safe = index.coerceIn(0, (node.children.size - 1).coerceAtLeast(0))
        if (safe == current) return
        node.children.getOrNull(current)?.let { nodes[it.id]?.let(::clearInputLocked) }
        when (node) {
            is LayoutModel -> node.currentIndex = safe
            is Model -> node.index = safe
        }
    }

    private fun unlinkLocked(parent: Node, childId: String): Boolean {
        val at = parent.children.indexOfFirst { it.id == childId }
        if (at < 0) return false
        val page = pageIndex(parent)
        parent.children.removeAt(at)
        nodes[childId]?.let {
            it.parentId = null
            clearInputLocked(it)
        }
        if (page != null) {
            // 当前页之前的页面被删除，仍显示原内容，避免把输入交给另一页。
            val next = (if (at < page) page - 1 else page).coerceAtMost(parent.children.lastIndex)
                .coerceAtLeast(0)
            when (parent) {
                is LayoutModel -> parent.currentIndex = next
                is Model -> parent.index = next
            }
        }
        return true
    }

    /** 把节点从原父节点摘下（不删节点）。 */
    private fun detachLocked(node: Node) {
        val pid = node.parentId ?: return
        nodes[pid]?.let { unlinkLocked(it, node.id) }
    }

    private fun makeChild(child: Node, stretch: Int, row: Int, col: Int, rowSpan: Int, colSpan: Int, title: String) =
        Child(child.id, child.kind, stretch, row, col, rowSpan.coerceAtLeast(1), colSpan.coerceAtLeast(1), title)

    /**
     * 把 [childId] 加入 [parentId] 的孩子列表末尾。
     * parent 可以是 root、任意布局或任意容器控件；child 可以是控件、布局。
     */
    fun nodeAdd(
        parentId: String, childId: String, stretch: Int,
        row: Int, col: Int, rowSpan: Int, colSpan: Int, title: String
    ): Boolean {
        synchronized(lock) {
            val parent = nodes[parentId] ?: return false
            val child = nodes[childId] ?: return false
            if (child === root || child === parent) return false
            if (isAncestor(child, parentId)) return false
            detachLocked(child)
            parent.children.add(makeChild(child, stretch, row, col, rowSpan, colSpan, title))
            child.parentId = parentId
        }
        structuralChanged()
        return true
    }

    fun nodeInsert(
        parentId: String, index: Int, childId: String, stretch: Int,
        row: Int, col: Int, rowSpan: Int, colSpan: Int, title: String
    ): Boolean {
        synchronized(lock) {
            val parent = nodes[parentId] ?: return false
            val child = nodes[childId] ?: return false
            if (child === root || child === parent) return false
            if (isAncestor(child, parentId)) return false
            detachLocked(child)
            val at = index.coerceIn(0, parent.children.size)
            val selected = pageIndex(parent)?.takeIf { parent.children.isNotEmpty() && at <= it }
            parent.children.add(at, makeChild(child, stretch, row, col, rowSpan, colSpan, title))
            if (selected != null) {
                when (parent) {
                    is LayoutModel -> parent.currentIndex = selected + 1
                    is Model -> parent.index = selected + 1
                }
            }
            child.parentId = parentId
        }
        structuralChanged()
        return true
    }

    /** 往布局里加一个可伸缩空白（addStretch）。返回 sp 编号。 */
    fun nodeAddStretch(
        parentId: String, stretch: Int, row: Int, col: Int, rowSpan: Int, colSpan: Int
    ): String {
        val id = nextId("s")
        synchronized(lock) {
            val parent = nodes[parentId] ?: return ""
            parent.children.add(
                Child(id, KIND_SPACER, stretch, row, col, rowSpan.coerceAtLeast(1), colSpan.coerceAtLeast(1), "")
            )
        }
        structuralChanged()
        return id
    }

    /** 修改某个孩子（按下标）的伸缩权重。 */
    fun nodeSetStretch(parentId: String, index: Int, stretch: Int) {
        synchronized(lock) {
            val c = nodes[parentId]?.children?.getOrNull(index) ?: return
            if (c.stretch == stretch) return
            c.stretch = stretch
        }
        structuralChanged()
    }

    /** 修改某个孩子（按下标）的标题（标签页标题）。 */
    fun nodeSetChildTitle(parentId: String, index: Int, title: String) {
        synchronized(lock) {
            val c = nodes[parentId]?.children?.getOrNull(index) ?: return
            if (c.title == title) return
            c.title = title
        }
        structuralChanged()
    }

    /** 从父节点移除一个孩子（节点保留，可再挂到别处）。 */
    fun nodeRemove(parentId: String, childId: String): Boolean {
        var removed = false
        synchronized(lock) {
            val parent = nodes[parentId] ?: return false
            removed = unlinkLocked(parent, childId)
        }
        if (removed) structuralChanged()
        return removed
    }

    private fun removeSubtreeLocked(node: Node) {
        for (c in node.children) {
            val child = nodes[c.id]
            if (child != null) removeSubtreeLocked(child)
        }
        node.children.clear()
        nodes.remove(node.id)
    }

    /** 删除节点及其整棵子树。 */
    fun removeNode(id: String) {
        if (id == ROOT_ID) return
        synchronized(lock) {
            val n = nodes[id] ?: return
            detachLocked(n)
            removeSubtreeLocked(n)
        }
        structuralChanged()
    }

    fun clear() {
        synchronized(lock) {
            if (root.children.isEmpty()) {
                // 仍然可能残留孤立节点，一并与旧语义一致地清空
                val had = nodes.size > 1
                nodes.clear()
                nodes[ROOT_ID] = root
                if (!had) return
            } else {
                root.children.clear()
                nodes.clear()
                nodes[ROOT_ID] = root
            }
            bumpLocked()
        }
        if (onChanged == null) return
        if (Looper.myLooper() == Looper.getMainLooper()) onChanged?.invoke()
        else main.post { onChanged?.invoke() }
    }

    // ------------------------------------------------------------ 布局属性

    fun setLayoutSpacing(id: String, dp: Int) {
        val l = synchronized(lock) { nodes[id] as? LayoutModel } ?: return
        if (l.spacingDp == dp) return
        l.spacingDp = dp
        structuralChanged()
    }

    fun setLayoutMargins(id: String, left: Int, top: Int, right: Int, bottom: Int) {
        val l = synchronized(lock) { nodes[id] as? LayoutModel } ?: return
        if (l.padLeft == left && l.padTop == top && l.padRight == right && l.padBottom == bottom) return
        l.padLeft = left; l.padTop = top; l.padRight = right; l.padBottom = bottom
        structuralChanged()
    }

    fun setGridStretch(id: String, isRow: Boolean, index: Int, stretch: Int) {
        val l = synchronized(lock) { nodes[id] as? LayoutModel } ?: return
        if (isRow) l.rowStretch[index] = stretch else l.colStretch[index] = stretch
        structuralChanged()
    }

    /** 切换 QStackedLayout / QTabWidget / QStackedWidget 当前页。 */
    fun setStackIndex(id: String, index: Int) {
        synchronized(lock) {
            val node = nodes[id] ?: return
            updatePageLocked(node, index)
        }
        liveChanged(id)
    }

    fun stackIndex(id: String): Int = synchronized(lock) {
        when (val n = nodes[id]) {
            is LayoutModel -> n.currentIndex
            is Model -> n.index
            else -> 0
        }
    }

    // ------------------------------------------------------------ 控件属性（脚本侧，带通知）

    // 与 Android LengthFilter 和网页 maxlength 一致，以 UTF-16 长度计，不截断代理对。
    private fun boundedText(m: Model, text: String): String {
        val end = m.maxLength
        if (m.type != TYPE_TEXT_FIELD || end <= 0 || text.length <= end) return text
        return text.substring(0, if (text[end - 1].isHighSurrogate()) end - 1 else end)
    }

    fun setText(id: String, text: String) {
        val m = find(id) ?: return
        synchronized(lock) {
            val value = boundedText(m, text)
            if (m.text == value) return
            m.text = value
        }
        liveChanged(id)
    }

    fun setLabelOf(id: String, label: String) {
        val m = find(id) ?: return
        synchronized(lock) {
            if (m.label == label) return
            m.label = label
        }
        liveChanged(id)
    }

    fun setValueLive(id: String, v: Double) {
        if (!v.isFinite()) return
        synchronized(lock) {
            val m = nodes[id] as? Model ?: return
            m.number = clampFor(m, v)
            m.samples?.let {
                if (it.size >= 60) it.removeFirst()
                it.addLast(m.number)
            }
        }
        liveChanged(id)
    }

    fun sparklinePoints(id: String): DoubleArray = synchronized(lock) {
        (nodes[id] as? Model)?.samples?.toDoubleArray() ?: DoubleArray(0)
    }

    private fun clampFor(m: Model, v: Double): Double {
        val clampable = m.type == TYPE_SLIDER || m.type == TYPE_PROGRESS ||
            m.type == TYPE_GAUGE || m.type == TYPE_SPARKLINE ||
            m.type == TYPE_SPINBOX || m.type == TYPE_DIAL
        if (!clampable || !v.isFinite()) return v
        return v.coerceIn(m.min, m.max)
    }

    fun setRange(id: String, min: Double, max: Double, step: Double) {
        if (!min.isFinite() || !max.isFinite() || !(max - min).isFinite()) return
        val m = find(id) ?: return
        synchronized(lock) {
            m.min = min
            m.max = if (max > min) max else min + 1e-6
            m.step = if (step.isFinite() && step > 0) step else 1.0
            m.number = clampFor(m, m.number)
        }
        liveChanged(id)
    }

    fun setFlagLive(id: String, v: Boolean) {
        val m = find(id) ?: return
        synchronized(lock) {
            if (m.flag == v) return
            m.flag = v
            if (m.type == TYPE_GROUPBOX && m.checkable && !v) clearInputLocked(m)
        }
        liveChanged(id)
    }

    /** 单选按钮：同 group 内互斥。界面点击与脚本 setChecked 都走这里。 */
    fun setRadio(id: String, checked: Boolean) {
        val changed = ArrayList<String>()
        synchronized(lock) {
            val m = nodes[id] as? Model ?: return
            if (checked) {
                if (!m.flag) { m.flag = true; changed.add(m.id) }
                if (m.group.isNotEmpty()) {
                    for (n in nodes.values) {
                        if (n is Model && n !== m && n.type == TYPE_RADIO &&
                            n.group == m.group && n.flag
                        ) {
                            n.flag = false
                            changed.add(n.id)
                        }
                    }
                }
            } else if (m.flag) {
                m.flag = false
                changed.add(m.id)
            }
        }
        liveChangedMany(changed)
    }

    fun setIntProp(id: String, key: String, value: Int) {
        val m = find(id) ?: return
        var structural = false
        synchronized(lock) {
            when (key) {
                "orientation" -> { if (m.orientation == value) return; m.orientation = value; if (m.type == TYPE_SPLITTER) structural = true }
                "decimals" -> m.decimals = value.coerceIn(-1, 15)
                "digits" -> m.digits = value.coerceIn(1, 12)
                "align" -> m.align = value.coerceIn(0, 2)
                "maxHeight" -> m.maxHeightDp = if (value >= 0) value else m.maxHeightDp
                "minWidth" -> m.minWidth = value
                "maxWidth" -> m.maxWidth = value
                "minHeight" -> m.minHeight = value
                "maxHeightPx" -> m.maxHeight = value
                "plotPoints" -> m.plotMax = if (value > 1) value else 200
                "plotChannels" -> m.plotChannels = value.coerceIn(1, 5)
                "maxLength" -> {
                    m.maxLength = value.coerceAtLeast(0)
                    m.text = boundedText(m, m.text)
                }
                "echoMode" -> m.echoMode = value.coerceIn(0, 3)
                "digitMode" -> m.digitMode = if (value == 2 || value == 8 || value == 16) value else 10
                "videoScale" -> m.videoScale = value.coerceIn(0, 2)
                else -> return
            }
        }
        if (structural) structuralChanged() else liveChanged(id)
    }

    fun setFloatProp(id: String, key: String, value: Double) {
        val m = find(id) ?: return
        synchronized(lock) {
            when (key) {
                "plotYMin" -> m.plotYMin = if (value.isNaN()) null else value.toFloat()
                "plotYMax" -> m.plotYMax = if (value.isNaN()) null else value.toFloat()
                "plotWindow" -> m.plotWindowSec = if (value > 0) value.toFloat() else 0f
                else -> return
            }
        }
        liveChanged(id)
    }

    fun setStrProp(id: String, key: String, value: String) {
        val m = find(id) ?: return
        synchronized(lock) {
            when (key) {
                "prefix" -> m.prefix = value
                "suffix" -> m.suffix = value
                "placeholder" -> m.placeholder = value
                "group" -> m.group = value
                "tooltip" -> m.tooltip = value
                "format" -> m.progressFormat = value
                else -> return
            }
        }
        liveChanged(id)
    }

    fun setComboItems(id: String, newItems: List<String>, index: Int) {
        val m = find(id) ?: return
        val list = newItems.toList()
        synchronized(lock) {
            m.items = list
            // 列表允许 -1（不选中）；下拉框 / 单选组至少选中第 0 项
            m.index = when {
                list.isEmpty() -> if (m.type == TYPE_LIST) -1 else 0
                m.type == TYPE_LIST -> index.coerceIn(-1, list.size - 1)
                else -> index.coerceIn(0, list.size - 1)
            }
            m.text = list.getOrNull(m.index) ?: ""
        }
        liveChanged(id)
    }

    /** 列表控件选中行，-1 表示不选中。 */
    fun setIndexLive(id: String, index: Int) {
        val m = find(id) ?: return
        synchronized(lock) {
            val list = m.items
            if (m.type == TYPE_LIST) {
                val clamped = if (list.isEmpty()) -1 else index.coerceIn(-1, list.size - 1)
                if (m.index == clamped) return
                m.index = clamped
                m.text = list.getOrNull(clamped) ?: ""
                bumpLocked()
            } else {
                val clamped = if (list.isEmpty()) 0 else index.coerceIn(0, list.size - 1)
                m.index = clamped
                if (m.type == TYPE_COMBO || m.type == TYPE_RADIO) {
                    m.text = list.getOrNull(clamped) ?: ""
                }
            }
        }
        liveChanged(id)
    }

    fun setBoolProp(id: String, key: String, value: Boolean) {
        val m = find(id) ?: return
        synchronized(lock) {
            when (key) {
                "checkable" -> {
                    if (m.checkable == value) return
                    m.checkable = value
                    if (!value) m.flag = false
                    if (value && m.type == TYPE_GROUPBOX && !m.flag) clearInputLocked(m)
                }
                "readOnly" -> {
                    if (m.readOnly == value) return
                    m.readOnly = value
                    if (value) m.submitted = false
                }
                "inverted" -> { if (m.inverted == value) return; m.inverted = value }
                "wrapping" -> { if (m.wrapping == value) return; m.wrapping = value }
                "notches" -> { if (m.notches == value) return; m.notches = value }
                "showText" -> { if (m.progressTextVisible == value) return; m.progressTextVisible = value }
                else -> return
            }
        }
        liveChanged(id)
    }

    fun boolProp(id: String, key: String): Boolean {
        val m = find(id) ?: return false
        return when (key) {
            "checkable" -> m.checkable
            "readOnly" -> m.readOnly
            "inverted" -> m.inverted
            "wrapping" -> m.wrapping
            "notches" -> m.notches
            "showText" -> m.progressTextVisible
            else -> false
        }
    }

    fun setInputText(id: String, text: String) {
        val m = find(id) ?: return
        synchronized(lock) {
            if (m.readOnly || !acceptsInputLocked(m)) return
            val value = boundedText(m, text)
            if (m.text == value) return
            m.text = value
        }
        bump()
    }

    /** 在同一个锁内复核页面状态、保存用户输入、提交，避免切页后收到旧文本。 */
    fun submitText(id: String, text: String) {
        synchronized(lock) {
            val m = nodes[id] as? Model ?: return
            if (m.readOnly || !acceptsInputLocked(m)) return
            if (m.type != TYPE_TEXT_FIELD && m.type != TYPE_TEXT_INPUT) return
            m.text = boundedText(m, text)
            m.submitted = true
        }
        liveChanged(id)
    }

    /** 界面里选了某一项（下拉/单选/列表通用）。 */
    fun setComboIndex(id: String, index: Int) {
        val m = find(id) ?: return
        synchronized(lock) {
            if (!acceptsInputLocked(m)) return
            val list = m.items
            val clamped = if (list.isEmpty()) 0 else index.coerceIn(0, list.size - 1)
            val text = list.getOrNull(clamped) ?: ""
            if (m.index == clamped && m.text == text) return
            m.index = clamped
            m.text = text
            bumpLocked()
        }
    }

    fun markItemClicked(id: String) {
        synchronized(lock) {
            val m = nodes[id] as? Model ?: return
            if (acceptsInputLocked(m) && m.type == TYPE_LIST) m.itemClicked = true
        }
    }

    fun takeItemClick(id: String): Boolean = synchronized(lock) {
        val m = nodes[id] as? Model ?: return false
        val received = acceptsInputLocked(m) && m.type == TYPE_LIST && m.itemClicked
        m.itemClicked = false
        received
    }

    // ------------------------------------------------------------ 表格 / 图片 / 折线图

    fun setTable(id: String, rows: Int, cols: Int, header: String, cellsJson: String) {
        val m = find(id) ?: return
        val r = rows.coerceAtLeast(0)
        val c = cols.coerceAtLeast(0)
        val headerList = if (header.isEmpty()) emptyList() else header.split('\n')
        val parsed = ArrayList<ArrayList<String>>()
        try {
            val arr = JSONArray(cellsJson)
            for (i in 0 until arr.length()) {
                val row = arr.optJSONArray(i) ?: JSONArray()
                val list = ArrayList<String>()
                for (j in 0 until c) list.add(row.optString(j, ""))
                parsed.add(list)
            }
        } catch (_: Throwable) {
        }
        while (parsed.size < r) {
            val list = ArrayList<String>()
            for (j in 0 until c) list.add("")
            parsed.add(list)
        }
        synchronized(lock) {
            m.tableRows = r
            m.tableCols = c
            m.tableHeader = headerList
            m.tableCells.clear()
            m.tableCells.addAll(parsed.take(r))
        }
        liveChanged(id)
    }

    fun setImageBytes(id: String, bytes: ByteArray) {
        val m = find(id) ?: return
        m.imageBytes = if (bytes.isEmpty()) null else bytes
        liveChanged(id)
    }

    /** 折线图推入一个点（脚本主循环里调用）。 */
    fun pushPlot(id: String, values: FloatArray) {
        val m = find(id) ?: return
        synchronized(m) {
            val now = android.os.SystemClock.elapsedRealtime()
            m.plotData.addLast(values)
            m.plotTimes.addLast(now)
            trimPlotLocked(m, now)
        }
        liveChanged(id)
    }

    /** 批量推入多个等宽点，只触发一次界面刷新。 */
    fun pushPlotMany(id: String, values: FloatArray, stride: Int) {
        val m = find(id) ?: return
        if (stride <= 0 || values.isEmpty()) return
        synchronized(m) {
            val now = android.os.SystemClock.elapsedRealtime()
            var offset = 0
            while (offset + stride <= values.size) {
                m.plotData.addLast(values.copyOfRange(offset, offset + stride))
                m.plotTimes.addLast(now)
                offset += stride
            }
            trimPlotLocked(m, now)
        }
        liveChanged(id)
    }

    private fun trimPlotLocked(m: Model, now: Long) {
        if (m.plotWindowSec > 0f) {
            val cutoff = now - (m.plotWindowSec * 1000).toLong()
            while (m.plotTimes.size > 1 && m.plotTimes.first() < cutoff) {
                m.plotTimes.removeFirst()
                if (m.plotData.isNotEmpty()) m.plotData.removeFirst()
            }
        }
        while (m.plotData.size > m.plotMax) {
            m.plotData.removeFirst()
            if (m.plotTimes.isNotEmpty()) m.plotTimes.removeFirst()
        }
    }

    fun plotTimes(id: String): List<Long> {
        val m = find(id) ?: return emptyList()
        synchronized(m) { return m.plotTimes.toList() }
    }

    fun clearPlot(id: String) {
        val m = find(id) ?: return
        synchronized(lock) { m.samples?.clear() }
        synchronized(m) {
            m.plotData.clear()
            m.plotTimes.clear()
        }
        liveChanged(id)
    }

    fun plotSnapshot(id: String): List<FloatArray> {
        val m = find(id) ?: return emptyList()
        synchronized(m) {
            // setWindow / setPoints 后即使暂停采集，也应立刻按新范围显示。
            var skip = (m.plotData.size - m.plotMax).coerceAtLeast(0)
            if (m.plotWindowSec > 0 && m.plotTimes.isNotEmpty()) {
                val cutoff = m.plotTimes.last - (m.plotWindowSec * 1000).toLong()
                var expired = 0
                for (t in m.plotTimes) {
                    if (t >= cutoff) break
                    expired++
                }
                skip = maxOf(skip, expired)
            }
            return m.plotData.drop(skip)
        }
    }

    // ------------------------------------------------------------ 可见 / 可用 / 标签

    fun setVisible(id: String, v: Boolean) = setAvailability(id, visible = v)

    fun setEnabled(id: String, v: Boolean) = setAvailability(id, enabled = v)

    private fun setAvailability(id: String, visible: Boolean? = null, enabled: Boolean? = null) {
        var changed = false
        synchronized(lock) {
            val node = nodes[id] ?: return
            when (node) {
                is Model -> {
                    val nv = visible ?: node.visible
                    val ne = enabled ?: node.enabled
                    if (nv == node.visible && ne == node.enabled) return
                    node.visible = nv
                    node.enabled = ne
                    if (!node.enabled || !node.visible) clearInputLocked(node)
                    changed = true
                }
                is LayoutModel -> {
                    // 布局节点用不到可见/可用开关；忽略即可
                    return
                }
            }
        }
        if (changed) liveChanged(id)
    }

    fun setProgress(id: String, value: Double, indeterminate: Boolean? = null) {
        if (!value.isFinite()) return
        val m = find(id) ?: return
        m.number = clampFor(m, value)
        if (indeterminate != null) m.indeterminate = indeterminate
        liveChanged(id)
    }

    // ------------------------------------------------------------ 值读取

    fun value(id: String): Double = find(id)?.number ?: 0.0

    fun boolValue(id: String): Boolean = find(id)?.flag ?: false

    fun textValue(id: String): String = find(id)?.text ?: ""

    /** 按钮：读一次就把「被点过」标记清掉。 */
    fun takeClick(id: String): Boolean = synchronized(lock) {
        val m = nodes[id] as? Model ?: return false
        val received = acceptsInputLocked(m) && m.clicked && m.type == TYPE_BUTTON
        m.clicked = false
        received
    }

    /** 输入框：读一次就把「点过确定」标记清掉。 */
    fun takeSubmit(id: String): Boolean = synchronized(lock) {
        val m = nodes[id] as? Model ?: return false
        val received = acceptsInputLocked(m) && m.submitted
        m.submitted = false
        received
    }

    fun comboIndex(id: String): Int = find(id)?.index ?: 0

    fun comboText(id: String): String {
        val m = find(id) ?: return ""
        return m.items.getOrNull(m.index) ?: m.text
    }

    fun comboItems(id: String): List<String> = find(id)?.items ?: emptyList()

    fun progressValue(id: String): Double = find(id)?.number ?: 0.0

    fun intProp(id: String, key: String): Int {
        val m = find(id) ?: return 0
        return when (key) {
            "orientation" -> m.orientation
            "decimals" -> m.decimals
            "digits" -> m.digits
            "align" -> m.align
            "maxHeight" -> m.maxHeightDp
            "minWidth" -> m.minWidth
            "maxWidth" -> m.maxWidth
            "minHeight" -> m.minHeight
            "maxHeightPx" -> m.maxHeight
            "plotPoints" -> m.plotMax
            "plotChannels" -> m.plotChannels
            "maxLength" -> m.maxLength
            "echoMode" -> m.echoMode
            "digitMode" -> m.digitMode
            "videoScale" -> m.videoScale
            else -> 0
        }
    }

    fun strProp(id: String, key: String): String {
        val m = find(id) ?: return ""
        return when (key) {
            "prefix" -> m.prefix
            "suffix" -> m.suffix
            "placeholder" -> m.placeholder
            "group" -> m.group
            "tooltip" -> m.tooltip
            "format" -> m.progressFormat
            else -> ""
        }
    }

    // ------------------------------------------------------------ 界面 → 状态

    fun setNumber(id: String, v: Double) {
        if (!v.isFinite()) return
        val m = find(id) ?: return
        synchronized(lock) {
            if (!acceptsInputLocked(m)) return
            if (m.number == v) return
            m.number = v
            bumpLocked()
        }
    }

    fun setFlag(id: String, v: Boolean) {
        val m = find(id) ?: return
        synchronized(lock) {
            if (!acceptsInputLocked(m)) return
            if (m.flag == v) return
            m.flag = v
            if (m.type == TYPE_GROUPBOX && m.checkable && !v) clearInputLocked(m)
            bumpLocked()
        }
    }

    fun markClicked(id: String) {
        var toggle = false
        synchronized(lock) {
            val m = nodes[id] as? Model ?: return
            if (acceptsInputLocked(m) && m.type == TYPE_BUTTON) {
                m.clicked = true
                // 可勾选按钮：每点一次翻转选中状态
                if (m.checkable) {
                    m.flag = !m.flag
                    bumpLocked()
                    toggle = true
                }
            }
        }
        if (toggle) liveChanged(id)
    }

    fun markSubmitted(id: String) {
        synchronized(lock) {
            val m = nodes[id] as? Model ?: return
            if (!m.readOnly && acceptsInputLocked(m)) m.submitted = true
        }
    }

    /** 外部（网页）拖滑块 / 改数值：就地刷新。 */
    fun setNumberLive(id: String, v: Double) = setValueLive(id, v)

    /** 外部（网页）改选中项：就地刷新。 */
    fun setIndex(id: String, index: Int) = setIndexLive(id, index)

    // ------------------------------------------------------------ 摇杆

    const val REMOTE_HOLD_MS = 1000L

    /** 即使主线程正忙，脚本取值时也绝不返回过期的遥控量。调用时持有 lock。 */
    private fun expireRemote(m: Model) {
        if (m.remoteUntil[0] == 0L && m.remoteUntil[1] == 0L) return
        val now = android.os.SystemClock.elapsedRealtime()
        var changed = false
        for (side in 0..1) {
            val end = m.remoteUntil[side]
            if (end != 0L && now >= end) {
                writeAxis(m, 0f, 0f, side == 1, false)
                changed = true
            }
        }
        if (changed) notifyAxis(m.id)
    }

    /** 即使切走又切回时没有收到网页请求，旧的按住事件也不能恢复摇杆方向。 */
    fun joystickEpoch(id: String): Long = synchronized(lock) {
        (nodes[id] as? Model)?.inputEpoch ?: -1L
    }

    fun expireJoystick(id: String) {
        synchronized(lock) { (nodes[id] as? Model)?.let { expireRemote(it) } }
    }

    fun joystickX(id: String, second: Boolean = false): Float = synchronized(lock) {
        val m = nodes[id] as? Model ?: return 0f
        expireRemote(m)
        if (second) m.jx2 else m.jx
    }

    fun joystickY(id: String, second: Boolean = false): Float = synchronized(lock) {
        val m = nodes[id] as? Model ?: return 0f
        expireRemote(m)
        if (second) m.jy2 else m.jy
    }

    private fun writeAxis(m: Model, x: Float, y: Float, second: Boolean, remote: Boolean) {
        m.remoteUntil[if (second) 1 else 0] = if (remote && (x != 0f || y != 0f)) {
            android.os.SystemClock.elapsedRealtime() + REMOTE_HOLD_MS
        } else 0L
        if (second) {
            m.jx2 = x
            m.jy2 = y
        } else {
            m.jx = x
            m.jy = y
        }
    }

    fun setJoystick(id: String, x: Float, y: Float, second: Boolean) {
        synchronized(lock) {
            val m = nodes[id] as? Model ?: return
            if (!acceptsInputLocked(m)) return
            writeAxis(m, x, y, second, false)
            bumpLocked()
        }
    }

    private fun notifyAxis(id: String) {
        bump()
        scheduleLive(listOf(id))
    }

    /** 只有远程输入需要保活。脚本设置的坐标保持原有语义。 */
    fun setJoystickLive(id: String, x: Float, y: Float, second: Boolean, remote: Boolean = true) {
        synchronized(lock) {
            val m = nodes[id] as? Model ?: return
            if (remote && !acceptsInputLocked(m)) return
            if (!x.isFinite() || !y.isFinite()) return
            writeAxis(m, x.coerceIn(-1f, 1f), y.coerceIn(-1f, 1f), second, remote)
        }
        notifyAxis(id)
    }
}
