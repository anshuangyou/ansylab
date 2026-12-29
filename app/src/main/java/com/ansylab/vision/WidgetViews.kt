package com.ansylab.vision

import android.content.Context
import android.graphics.BitmapFactory
import android.graphics.Color
import android.graphics.Typeface
import android.graphics.drawable.Drawable
import android.text.InputType
import android.util.TypedValue
import android.view.Gravity
import android.view.View
import android.view.ViewGroup
import android.widget.CheckBox
import android.widget.EditText
import android.widget.FrameLayout
import android.widget.GridLayout
import android.widget.HorizontalScrollView
import android.widget.ImageView
import android.widget.LinearLayout
import android.widget.ProgressBar
import android.widget.RadioButton
import android.widget.ScrollView
import android.widget.TextView
import android.widget.TableLayout
import android.widget.TableRow
import androidx.appcompat.content.res.AppCompatResources
import androidx.appcompat.widget.SwitchCompat
import androidx.core.content.ContextCompat
import java.math.BigDecimal
import kotlin.math.max
import kotlin.math.pow
import kotlin.math.roundToInt

/**
 * 控件视图渲染器（PyQt 风格布局树 → Android View）。
 *
 * 页面根 [WidgetStore.ROOT_ID] 是一棵 vbox；布局节点渲染为 LinearLayout / GridLayout /
 * FrameLayout 等容器，控件节点渲染为对应 View。所有节点视图登记到 [Host.viewOf]，
 * 属性变化由 [Host.live] 注册的就地刷新回调处理，结构变化由页面整棵重建。
 */
object WidgetViews {

    interface Host {
        /** 注册某个节点属性变化时的就地刷新回调。 */
        fun live(id: String, updater: () -> Unit)

        /** 节点 id → 当前渲染出的根 View（用于启用/禁用与容器联动）。 */
        fun viewOf(id: String): View?

        fun registerView(id: String, view: View)

        /** 视频控件渲染出新的 [FramePreviewView] 时回调。 */
        fun setDisplayView(view: FramePreviewView?)
    }

    /** 进度条统一按 0..1000 的定点比例映射，支持小数区间与任意 min/max。 */
    private const val PROGRESS_SCALE = 1000

    /** 标记「被父容器（标签页 / 堆叠）暂时隐藏」，避免属性刷新时把隐藏页重新显示出来。 */
    private const val TAG_STACK_HIDDEN = "ansylab.stackHidden"

    private fun setStackVisible(view: View, selected: Boolean, visible: Boolean) {
        // 只有页签未选中才由父级隐藏。本页的 hide()/show() 不能永久锁定这个标记。
        view.tag = if (selected) null else TAG_STACK_HIDDEN
        view.visibility = if (selected && visible) View.VISIBLE else View.GONE
    }

    private val EXPANDING_TYPES = setOf(
        WidgetStore.TYPE_SLIDER, WidgetStore.TYPE_PROGRESS, WidgetStore.TYPE_TEXT_FIELD,
        WidgetStore.TYPE_TEXT_INPUT, WidgetStore.TYPE_TEXT_OUTPUT, WidgetStore.TYPE_COMBO,
        WidgetStore.TYPE_GAUGE, WidgetStore.TYPE_SPARKLINE,
        WidgetStore.TYPE_PLOT, WidgetStore.TYPE_IMAGE, WidgetStore.TYPE_DISPLAY,
        WidgetStore.TYPE_LIST, WidgetStore.TYPE_TABLE, WidgetStore.TYPE_SPINBOX,
        WidgetStore.TYPE_SCROLLAREA, WidgetStore.TYPE_PAGE, WidgetStore.TYPE_GROUPBOX,
        WidgetStore.TYPE_TABS, WidgetStore.TYPE_STACKED, WidgetStore.TYPE_SPLITTER
    )

    // ------------------------------------------------------------ 基础尺寸/样式

    private fun dp(ctx: Context, v: Float): Int =
        (v * ctx.resources.displayMetrics.density).roundToInt()

    private fun dpI(ctx: Context, v: Int): Int = dp(ctx, v.toFloat())

    private fun selectableForeground(ctx: Context): Drawable? {
        val tv = TypedValue()
        ctx.theme.resolveAttribute(android.R.attr.selectableItemBackground, tv, true)
        return ContextCompat.getDrawable(ctx, tv.resourceId)
    }

    private fun section(ctx: Context): LinearLayout = LinearLayout(ctx).apply {
        orientation = LinearLayout.VERTICAL
        // 布局、分组与只读数据显示在同一平面，仅可编辑区和按钮保留底色。
        setPadding(0, dp(ctx, 3f), 0, dp(ctx, 3f))
    }

    private fun caption(ctx: Context, text: String): TextView = TextView(ctx).apply {
        this.text = text
        setTextColor(ctx.getColor(R.color.ink))
        textSize = 14f
        maxLines = 2
        ellipsize = android.text.TextUtils.TruncateAt.END
        visibility = if (text.isEmpty()) View.GONE else View.VISIBLE
    }

    private fun smallValue(ctx: Context, text: String): TextView = TextView(ctx).apply {
        this.text = text
        setTextColor(ctx.getColor(R.color.ink_secondary))
        textSize = 12f
    }

    private fun formatByStep(v: Double, step: Double): String {
        val d = if (step > 0.0 && step.isFinite()) {
            BigDecimal.valueOf(step).stripTrailingZeros().scale().coerceIn(0, 6)
        } else 2
        return "%.${d}f".format(v)
    }

    // ------------------------------------------------------------ 根

    fun build(ctx: Context, host: Host): View {
        val container = LinearLayout(ctx).apply {
            orientation = LinearLayout.VERTICAL
            layoutParams = LinearLayout.LayoutParams(
                LinearLayout.LayoutParams.MATCH_PARENT, LinearLayout.LayoutParams.WRAP_CONTENT
            )
        }
        val root = WidgetStore.findLayout(WidgetStore.ROOT_ID) ?: return container
        host.registerView(WidgetStore.ROOT_ID, container)
        applyLayoutMargins(ctx, root, container, defaultPad = 16)
        val spacingPx = dpI(ctx, if (root.spacingDp >= 0) root.spacingDp else 6)
        var index = 0
        for (c in WidgetStore.childrenOf(root.id)) {
            if (addChildToBox(ctx, container, c, host, vertical = true, spacingPx = spacingPx, isFirst = index == 0)) {
                index++
            }
        }
        return container
    }

    private fun applyLayoutMargins(ctx: Context, layout: WidgetStore.LayoutModel, view: View, defaultPad: Int = 0) {
        val d = dpI(ctx, defaultPad)
        val l = if (layout.padLeft >= 0) dpI(ctx, layout.padLeft) else d
        val t = if (layout.padTop >= 0) dpI(ctx, layout.padTop) else 0
        val r = if (layout.padRight >= 0) dpI(ctx, layout.padRight) else d
        val b = if (layout.padBottom >= 0) dpI(ctx, layout.padBottom) else 0
        view.setPadding(l, t, r, b)
    }

    // ------------------------------------------------------------ 树递归

    fun isExpandingNode(node: WidgetStore.Node?): Boolean {
        if (node == null) return false
        if (node is WidgetStore.LayoutModel) return node.type != WidgetStore.LAYOUT_FORM
        if (node is WidgetStore.Model) return node.type in EXPANDING_TYPES
        return false
    }

    private fun fixedHeightPx(ctx: Context, node: WidgetStore.Node?): Int {
        if (node !is WidgetStore.Model) return -1
        if (node.minHeight > 0 && node.minHeight == node.maxHeight) return dpI(ctx, node.minHeight)
        return -1
    }

    private fun fixedWidthPx(ctx: Context, node: WidgetStore.Node?): Int {
        if (node !is WidgetStore.Model) return -1
        if (node.minWidth > 0 && node.minWidth == node.maxWidth) return dpI(ctx, node.minWidth)
        return -1
    }

    private fun renderChildView(ctx: Context, child: WidgetStore.Child, host: Host): View? {
        return when (child.kind) {
            WidgetStore.KIND_SPACER -> View(ctx)
            WidgetStore.KIND_LAYOUT -> WidgetStore.findLayout(child.id)?.let { renderLayout(ctx, it, host) }
            else -> WidgetStore.find(child.id)?.let { renderWidget(ctx, it, host) }
        }
    }

    private fun childNode(child: WidgetStore.Child): WidgetStore.Node? =
        if (child.kind == WidgetStore.KIND_LAYOUT) WidgetStore.findLayout(child.id) else WidgetStore.find(child.id)

    /** 往垂直/水平盒子加一个孩子。返回是否加成功。 */
    private fun addChildToBox(
        ctx: Context, box: LinearLayout, child: WidgetStore.Child, host: Host,
        vertical: Boolean, spacingPx: Int, isFirst: Boolean, defaultStretch: Boolean = false
    ): Boolean {
        val view = renderChildView(ctx, child, host) ?: return false
        val node = childNode(child)
        val fixedW = fixedWidthPx(ctx, node)
        val fixedH = fixedHeightPx(ctx, node)
        val lp = LinearLayout.LayoutParams(
            LinearLayout.LayoutParams.WRAP_CONTENT,
            LinearLayout.LayoutParams.WRAP_CONTENT
        )
        var stretch = child.stretch
        if (defaultStretch && child.kind != WidgetStore.KIND_SPACER && stretch <= 0) stretch = 1
        if (vertical) {
            lp.width = if (fixedW > 0) fixedW else LinearLayout.LayoutParams.MATCH_PARENT
            lp.height = if (fixedH > 0) fixedH else LinearLayout.LayoutParams.WRAP_CONTENT
            if (child.kind == WidgetStore.KIND_SPACER) {
                lp.height = 0
                lp.weight = max(1, stretch).toFloat()
            } else if (stretch > 0 && fixedH <= 0) {
                lp.weight = stretch.toFloat()
            }
            if (!isFirst) lp.topMargin = spacingPx
            if (fixedW > 0) lp.gravity = Gravity.CENTER_HORIZONTAL
        } else {
            if (child.kind == WidgetStore.KIND_SPACER) {
                lp.width = 0
                lp.weight = max(1, stretch).toFloat()
            } else if (fixedW > 0) {
                lp.width = fixedW
            } else if (stretch > 0 || isExpandingNode(node)) {
                lp.width = 0
                lp.weight = max(1, stretch).toFloat()
            } else {
                lp.width = LinearLayout.LayoutParams.WRAP_CONTENT
            }
            lp.height = if (fixedH > 0) fixedH else LinearLayout.LayoutParams.WRAP_CONTENT
            if (!isFirst) lp.leftMargin = spacingPx
        }
        view.layoutParams = lp
        box.addView(view)
        return true
    }

    private fun renderLayout(ctx: Context, layout: WidgetStore.LayoutModel, host: Host): View {
        val view: View = when (layout.type) {
            WidgetStore.LAYOUT_VBOX -> boxLayout(ctx, layout, host, true)
            WidgetStore.LAYOUT_HBOX -> boxLayout(ctx, layout, host, false)
            WidgetStore.LAYOUT_GRID -> gridLayout(ctx, layout, host)
            WidgetStore.LAYOUT_FORM -> formLayout(ctx, layout, host)
            WidgetStore.LAYOUT_STACK -> stackLayout(ctx, layout, host)
            else -> LinearLayout(ctx)
        }
        host.registerView(layout.id, view)
        return view
    }

    private fun boxLayout(
        ctx: Context, layout: WidgetStore.LayoutModel, host: Host, vertical: Boolean
    ): LinearLayout {
        val box = LinearLayout(ctx).apply {
            orientation = if (vertical) LinearLayout.VERTICAL else LinearLayout.HORIZONTAL
        }
        applyLayoutMargins(ctx, layout, box)
        val spacing = dpI(ctx, if (layout.spacingDp >= 0) layout.spacingDp else 6)
        var index = 0
        for (c in WidgetStore.childrenOf(layout.id)) {
            if (addChildToBox(ctx, box, c, host, vertical, spacing, index == 0)) index++
        }
        return box
    }

    private fun gridLayout(ctx: Context, layout: WidgetStore.LayoutModel, host: Host): GridLayout {
        val grid = GridLayout(ctx).apply {
            alignmentMode = GridLayout.ALIGN_BOUNDS
            useDefaultMargins = false
        }
        applyLayoutMargins(ctx, layout, grid)
        val spacing = dpI(ctx, if (layout.spacingDp >= 0) layout.spacingDp else 6)
        val colStretch = WidgetStore.colStretchOf(layout.id)
        val rowStretch = WidgetStore.rowStretchOf(layout.id)
        for (c in WidgetStore.childrenOf(layout.id)) {
            val view = renderChildView(ctx, c, host) ?: continue
            val node = childNode(c)
            val row = max(0, c.row)
            val col = max(0, c.col)
            val colWeight = colStretch[col] ?: (if (isExpandingNode(node)) 1 else 0)
            val rowWeight = rowStretch[row] ?: 0
            val colSpec = GridLayout.spec(col, c.colSpan, if (colWeight > 0) colWeight.toFloat() else 0f)
            val rowSpec = GridLayout.spec(row, c.rowSpan, if (rowWeight > 0) rowWeight.toFloat() else 0f)
            val lp = GridLayout.LayoutParams(rowSpec, colSpec)
            val fixedW = fixedWidthPx(ctx, node)
            val fixedH = fixedHeightPx(ctx, node)
            lp.width = when {
                fixedW > 0 -> fixedW
                colWeight > 0 -> 0
                else -> GridLayout.LayoutParams.WRAP_CONTENT
            }
            lp.height = when {
                fixedH > 0 -> fixedH
                rowWeight > 0 -> 0
                else -> GridLayout.LayoutParams.WRAP_CONTENT
            }
            lp.setMargins(spacing / 2, spacing / 2, spacing / 2, spacing / 2)
            val gravity = when {
                colWeight > 0 && rowWeight > 0 -> Gravity.FILL
                colWeight > 0 -> Gravity.FILL_HORIZONTAL or Gravity.TOP
                rowWeight > 0 -> Gravity.FILL_VERTICAL or Gravity.START
                else -> Gravity.START or Gravity.CENTER_VERTICAL
            }
            lp.setGravity(gravity)
            view.layoutParams = lp
            grid.addView(view)
        }
        return grid
    }

    private class FormRow(ctx: Context) : LinearLayout(ctx)

    private fun formLayout(ctx: Context, layout: WidgetStore.LayoutModel, host: Host): LinearLayout {
        val form = LinearLayout(ctx).apply { orientation = LinearLayout.VERTICAL }
        applyLayoutMargins(ctx, layout, form)
        val spacing = dpI(ctx, if (layout.spacingDp >= 0) layout.spacingDp else 8)
        var index = 0
        for (c in WidgetStore.childrenOf(layout.id)) {
            if (c.kind == WidgetStore.KIND_SPACER) continue
            val view = renderChildView(ctx, c, host) ?: continue
            val row = FormRow(ctx).apply {
                orientation = LinearLayout.HORIZONTAL
                gravity = Gravity.CENTER_VERTICAL
                visibility = view.visibility
            }
            val hasLabel = c.title.isNotEmpty()
            if (hasLabel) {
                val label = TextView(ctx).apply {
                    text = c.title
                    textSize = 13f
                    setTextColor(ctx.getColor(R.color.ink_secondary))
                    maxLines = 2
                    ellipsize = android.text.TextUtils.TruncateAt.END
                    maxWidth = dp(ctx, 112f)
                    minWidth = dp(ctx, 72f)
                }
                val lp = LinearLayout.LayoutParams(
                    LinearLayout.LayoutParams.WRAP_CONTENT, LinearLayout.LayoutParams.WRAP_CONTENT
                )
                lp.rightMargin = dp(ctx, 10f)
                row.addView(label, lp)
            }
            val fixedW = fixedWidthPx(ctx, childNode(c))
            val fixedH = fixedHeightPx(ctx, childNode(c))
            val fw = if (fixedW > 0) fixedW else 0
            val fh = if (fixedH > 0) fixedH else LinearLayout.LayoutParams.WRAP_CONTENT
            row.addView(view, LinearLayout.LayoutParams(fw, fh, if (fixedW > 0) 0f else 1f))
            val rowLp = LinearLayout.LayoutParams(
                LinearLayout.LayoutParams.MATCH_PARENT, LinearLayout.LayoutParams.WRAP_CONTENT
            )
            if (index > 0) rowLp.topMargin = spacing
            form.addView(row, rowLp)
            index++
        }
        return form
    }

    private fun stackLayout(ctx: Context, layout: WidgetStore.LayoutModel, host: Host): FrameLayout {
        val frame = FrameLayout(ctx)
        applyLayoutMargins(ctx, layout, frame)
        val pages = ArrayList<Pair<String, View>>()
        for (c in WidgetStore.childrenOf(layout.id)) {
            if (c.kind == WidgetStore.KIND_SPACER) continue
            val v = renderChildView(ctx, c, host) ?: continue
            frame.addView(
                v,
                FrameLayout.LayoutParams(
                    FrameLayout.LayoutParams.MATCH_PARENT, FrameLayout.LayoutParams.WRAP_CONTENT
                )
            )
            pages.add(c.id to v)
        }
        fun refresh() {
            val idx = WidgetStore.stackIndex(layout.id)
            pages.forEachIndexed { i, (cid, v) ->
                val node = WidgetStore.findNode(cid)
                val vis = node !is WidgetStore.Model || node.visible
                setStackVisible(v, i == idx, vis)
            }
        }
        host.live(layout.id) { refresh() }
        refresh()
        return frame
    }

    // ------------------------------------------------------------ 通用属性

    private fun effectiveEnabled(node: WidgetStore.Node): Boolean {
        var cur: WidgetStore.Node? = node
        while (cur != null) {
            if (cur is WidgetStore.Model) {
                if (!cur.enabled) return false
                // 可勾选的 GroupBox 未勾选时，子控件不可用
                if (cur !== node && cur.type == WidgetStore.TYPE_GROUPBOX && cur.checkable && !cur.flag) return false
            }
            val pid = cur.parentId ?: break
            cur = WidgetStore.findNode(pid)
        }
        return true
    }

    private fun setEnabledDeep(view: View, enabled: Boolean) {
        view.isEnabled = enabled
        if (view is ViewGroup) {
            for (i in 0 until view.childCount) setEnabledDeep(view.getChildAt(i), enabled)
        }
    }

    fun applyEnabledTree(host: Host, node: WidgetStore.Node) {
        val view = host.viewOf(node.id) ?: return
        val en = effectiveEnabled(node)
        // 只在叶节点降亮度，避免多层父控件透明度相乘。
        view.alpha = if (en || node is WidgetStore.LayoutModel ||
            WidgetStore.isContainerType(node.type)) 1f else 0.48f
        setEnabledDeep(view, en)
        if (node is WidgetStore.LayoutModel || (node is WidgetStore.Model && WidgetStore.isContainerType(node.type))) {
            for (c in WidgetStore.childrenOf(node.id)) {
                if (c.kind == WidgetStore.KIND_SPACER) continue
                WidgetStore.findNode(c.id)?.let { applyEnabledTree(host, it) }
            }
        }
    }

    /** 所有控件的通用属性刷新：可见、尺寸约束、启用/禁用。 */
    fun applyCommon(ctx: Context, host: Host, m: WidgetStore.Model) {
        val v = host.viewOf(m.id) ?: return
        val hiddenByStack = v.tag == TAG_STACK_HIDDEN
        v.visibility = if (m.visible && !hiddenByStack) View.VISIBLE else View.GONE
        (v.parent as? FormRow)?.visibility = v.visibility
        val curTip = v.tooltipText?.toString() ?: ""
        if (curTip != m.tooltip) v.tooltipText = m.tooltip.takeIf { it.isNotEmpty() }
        val minW = if (m.minWidth > 0) dpI(ctx, m.minWidth) else 0
        val minH = when {
            m.minHeight > 0 -> dpI(ctx, m.minHeight)
            m.type == WidgetStore.TYPE_TOGGLE || m.type == WidgetStore.TYPE_BUTTON ||
                m.type == WidgetStore.TYPE_CHECKBOX || m.type == WidgetStore.TYPE_RADIO -> dp(ctx, 48f)
            m.type == WidgetStore.TYPE_DISPLAY -> dp(ctx, 120f)
            m.type == WidgetStore.TYPE_DIVIDER -> dp(ctx, 1f)
            else -> 0
        }
        if (v.minimumWidth != minW) v.minimumWidth = minW
        if (v.minimumHeight != minH) v.minimumHeight = minH
        val lp = v.layoutParams
        if (lp != null) {
            val w = fixedWidthPx(ctx, m)
            val h = fixedHeightPx(ctx, m)
            if ((w > 0 && lp.width != w) || (h > 0 && lp.height != h)) {
                if (w > 0) lp.width = w
                if (h > 0) lp.height = h
                if (lp is LinearLayout.LayoutParams) {
                    val horizontal = (v.parent as? LinearLayout)?.orientation == LinearLayout.HORIZONTAL
                    if (if (horizontal) w > 0 else h > 0) lp.weight = 0f
                }
                v.layoutParams = lp
            }
        }
        applyEnabledTree(host, m)
    }

    // ------------------------------------------------------------ 控件分发

    private fun renderWidget(ctx: Context, m: WidgetStore.Model, host: Host): View {
        val view: View = when {
            WidgetStore.isContainerType(m.type) -> renderContainer(ctx, m, host)
            else -> when (m.type) {
                WidgetStore.TYPE_SLIDER -> renderSlider(ctx, m, host)
                WidgetStore.TYPE_BUTTON -> renderButton(ctx, m, host)
                WidgetStore.TYPE_TOGGLE -> renderSwitch(ctx, m, host)
                WidgetStore.TYPE_CHECKBOX -> renderCheckbox(ctx, m, host)
                WidgetStore.TYPE_RADIO -> renderRadio(ctx, m, host)
                WidgetStore.TYPE_LABEL -> renderLabel(ctx, m, host)
                WidgetStore.TYPE_HEADER -> renderHeader(ctx, m, host)
                WidgetStore.TYPE_DIVIDER -> renderDivider(ctx, m, host)
                WidgetStore.TYPE_TEXT_FIELD -> renderLineEdit(ctx, m, host)
                WidgetStore.TYPE_TEXT_INPUT -> renderTextEdit(ctx, m, host)
                WidgetStore.TYPE_TEXT_OUTPUT -> renderTextBrowser(ctx, m, host)
                WidgetStore.TYPE_COMBO -> renderCombo(ctx, m, host)
                WidgetStore.TYPE_PROGRESS -> renderProgress(ctx, m, host)
                WidgetStore.TYPE_SPINBOX -> renderSpinBox(ctx, m, host)
                WidgetStore.TYPE_DIAL -> renderDial(ctx, m, host)
                WidgetStore.TYPE_GAUGE, WidgetStore.TYPE_SPARKLINE -> renderMeter(ctx, m, host)
                WidgetStore.TYPE_LCD -> renderLcd(ctx, m, host)
                WidgetStore.TYPE_LIST -> renderList(ctx, m, host)
                WidgetStore.TYPE_TABLE -> renderTable(ctx, m, host)
                WidgetStore.TYPE_PLOT -> renderPlot(ctx, m, host)
                WidgetStore.TYPE_IMAGE -> renderImage(ctx, m, host)
                WidgetStore.TYPE_DISPLAY -> renderDisplay(ctx, m, host)
                WidgetStore.TYPE_JOYSTICK_1 -> renderJoystick(ctx, m, host)
                else -> renderLabel(ctx, m, host)
            }
        }
        host.registerView(m.id, view)
        applyCommon(ctx, host, m)
        return view
    }

    // ------------------------------------------------------------ 基础控件

    private fun renderLabel(ctx: Context, m: WidgetStore.Model, host: Host): View {
        // Label 既可以显示文字，也可以用 setPixmap() 显示图片（PyQt 风格）
        val root = LinearLayout(ctx).apply {
            orientation = LinearLayout.VERTICAL
            setPadding(0, dp(ctx, 2f), 0, dp(ctx, 2f))
        }
        val tv = TextView(ctx).apply {
            text = m.text
            textSize = 14f
            setTextColor(ctx.getColor(R.color.ink))
            setLineSpacing(0f, 1.15f)
        }
        val iv = ImageView(ctx).apply {
            scaleType = ImageView.ScaleType.FIT_CENTER
            adjustViewBounds = true
            visibility = View.GONE
            layoutParams = LinearLayout.LayoutParams(
                LinearLayout.LayoutParams.MATCH_PARENT, LinearLayout.LayoutParams.WRAP_CONTENT
            )
        }
        root.addView(tv)
        root.addView(iv)
        var lastBytes: ByteArray? = null
        fun apply() {
            tv.text = m.text
            tv.gravity = when (m.align) {
                1 -> Gravity.CENTER_HORIZONTAL
                2 -> Gravity.END
                else -> Gravity.START
            }
            tv.visibility = if (m.text.isEmpty() && m.imageBytes != null) View.GONE else View.VISIBLE
            val bytes = m.imageBytes
            if (bytes !== lastBytes) {
                lastBytes = bytes
                if (bytes == null) {
                    iv.setImageDrawable(null)
                    iv.visibility = View.GONE
                } else {
                    val bmp = BitmapFactory.decodeByteArray(bytes, 0, bytes.size)
                    iv.setImageBitmap(bmp)
                    iv.visibility = if (bmp != null) View.VISIBLE else View.GONE
                }
            }
            applyCommon(ctx, host, m)
        }
        host.live(m.id) { apply() }
        apply()
        return root
    }

    private fun renderHeader(ctx: Context, m: WidgetStore.Model, host: Host): View {
        val tv = TextView(ctx).apply {
            text = m.text
            setTextColor(ctx.getColor(R.color.ink))
            textSize = 15f
            setTypeface(typeface, Typeface.BOLD)
            isAccessibilityHeading = true
            setPadding(0, dp(ctx, 10f), 0, dp(ctx, 2f))
        }
        fun apply() {
            tv.text = m.text
            applyCommon(ctx, host, m)
        }
        host.live(m.id) { apply() }
        apply()
        return tv
    }

    private fun renderDivider(ctx: Context, m: WidgetStore.Model, host: Host): View {
        val v = View(ctx).apply {
            setBackgroundColor(ctx.getColor(R.color.line))
            minimumHeight = dp(ctx, 1f)
        }
        host.live(m.id) { applyCommon(ctx, host, m) }
        return v
    }

    private fun renderButton(ctx: Context, m: WidgetStore.Model, host: Host): View {
        val checkedBg = android.graphics.drawable.GradientDrawable().apply {
            cornerRadius = dp(ctx, 10f).toFloat()
            setColor(ctx.getColor(R.color.widget_accent))
        }
        val tv = TextView(ctx).apply {
            text = m.text
            setTextColor(ctx.getColor(R.color.ink))
            textSize = 14f
            gravity = Gravity.CENTER
            background = AppCompatResources.getDrawable(ctx, R.drawable.bg_clickable_row)
            isClickable = true
            isFocusable = true
            setPadding(dp(ctx, 16f), dp(ctx, 11f), dp(ctx, 16f), dp(ctx, 11f))
            setOnClickListener { WidgetStore.markClicked(m.id) }
        }
        fun apply() {
            tv.text = m.text
            val checked = m.checkable && m.flag
            tv.background = if (checked) checkedBg else AppCompatResources.getDrawable(ctx, R.drawable.bg_clickable_row)
            tv.setTextColor(ctx.getColor(if (checked) R.color.paper else R.color.ink))
            applyCommon(ctx, host, m)
        }
        host.live(m.id) { apply() }
        apply()
        return tv
    }

    private fun renderSwitch(ctx: Context, m: WidgetStore.Model, host: Host): View {
        val root = LinearLayout(ctx).apply {
            orientation = LinearLayout.HORIZONTAL
            gravity = Gravity.CENTER_VERTICAL
            foreground = selectableForeground(ctx)
            isClickable = true
            isFocusable = true
            setPadding(0, dp(ctx, 4f), 0, dp(ctx, 4f))
            minimumHeight = dp(ctx, 48f)
        }
        val label = TextView(ctx).apply {
            text = m.text
            setTextColor(ctx.getColor(R.color.ink))
            textSize = 14f
            layoutParams = LinearLayout.LayoutParams(0, LinearLayout.LayoutParams.WRAP_CONTENT, 1f)
        }
        val sw = SwitchCompat(ctx).apply {
            isChecked = m.flag
            isClickable = false
            isFocusable = false
        }
        root.addView(label)
        root.addView(sw)
        root.setOnClickListener {
            val next = !WidgetStore.boolValue(m.id)
            WidgetStore.setFlag(m.id, next)
            sw.isChecked = next
        }
        fun apply() {
            label.text = m.text
            if (sw.isChecked != m.flag) sw.isChecked = m.flag
            applyCommon(ctx, host, m)
        }
        host.live(m.id) { apply() }
        apply()
        return root
    }

    private fun renderCheckbox(ctx: Context, m: WidgetStore.Model, host: Host): View {
        val root = LinearLayout(ctx).apply {
            orientation = LinearLayout.HORIZONTAL
            gravity = Gravity.CENTER_VERTICAL
            isClickable = true
            isFocusable = true
            foreground = selectableForeground(ctx)
            setPadding(dp(ctx, 4f), dp(ctx, 8f), dp(ctx, 4f), dp(ctx, 8f))
        }
        val cb = CheckBox(ctx).apply {
            isClickable = false
            isFocusable = false
            isChecked = m.flag
        }
        val label = TextView(ctx).apply {
            text = m.text
            setTextColor(ctx.getColor(R.color.ink))
            textSize = 14f
            layoutParams = LinearLayout.LayoutParams(0, LinearLayout.LayoutParams.WRAP_CONTENT, 1f)
        }
        root.addView(cb)
        root.addView(label)
        root.setOnClickListener {
            val next = !WidgetStore.boolValue(m.id)
            WidgetStore.setFlag(m.id, next)
            cb.isChecked = next
        }
        fun apply() {
            label.text = m.text
            if (cb.isChecked != m.flag) cb.isChecked = m.flag
            applyCommon(ctx, host, m)
        }
        host.live(m.id) { apply() }
        apply()
        return root
    }

    private fun renderRadio(ctx: Context, m: WidgetStore.Model, host: Host): View {
        val root = LinearLayout(ctx).apply {
            orientation = LinearLayout.HORIZONTAL
            gravity = Gravity.CENTER_VERTICAL
            isClickable = true
            isFocusable = true
            foreground = selectableForeground(ctx)
            setPadding(dp(ctx, 4f), dp(ctx, 8f), dp(ctx, 4f), dp(ctx, 8f))
        }
        val rb = RadioButton(ctx).apply {
            isClickable = false
            isFocusable = false
            isChecked = m.flag
        }
        val label = TextView(ctx).apply {
            text = m.text
            setTextColor(ctx.getColor(R.color.ink))
            textSize = 14f
            layoutParams = LinearLayout.LayoutParams(0, LinearLayout.LayoutParams.WRAP_CONTENT, 1f)
        }
        root.addView(rb)
        root.addView(label)
        root.setOnClickListener { WidgetStore.setRadio(m.id, true) }
        fun apply() {
            label.text = m.text
            if (rb.isChecked != m.flag) rb.isChecked = m.flag
            applyCommon(ctx, host, m)
        }
        host.live(m.id) { apply() }
        apply()
        return root
    }

    private fun renderSlider(ctx: Context, m: WidgetStore.Model, host: Host): View {
        val root = section(ctx)
        val head = LinearLayout(ctx).apply {
            orientation = LinearLayout.HORIZONTAL
            gravity = Gravity.CENTER_VERTICAL
        }
        val title = caption(ctx, m.label)
        val valueTv = smallValue(ctx, formatByStep(m.number, m.step))
        head.addView(title, LinearLayout.LayoutParams(0, LinearLayout.LayoutParams.WRAP_CONTENT, 1f))
        head.addView(valueTv)
        root.addView(head)

        val slider = FastSliderView(ctx).apply {
            minValue = m.min
            maxValue = m.max
            stepValue = m.step
            vertical = m.orientation == WidgetStore.ORIENT_V
            value = m.number
            onValueChanged = { v ->
                WidgetStore.setNumber(m.id, v)
                valueTv.text = formatByStep(v, m.step)
            }
        }
        fun sliderParams(vertical: Boolean) = if (vertical) {
            LinearLayout.LayoutParams(dp(ctx, 48f), dp(ctx, 160f)).apply {
                gravity = Gravity.CENTER_HORIZONTAL
                topMargin = dp(ctx, 4f)
            }
        } else {
            LinearLayout.LayoutParams(LinearLayout.LayoutParams.MATCH_PARENT, dp(ctx, 40f)).apply {
                topMargin = dp(ctx, 2f)
            }
        }
        root.addView(slider, sliderParams(slider.vertical))
        fun apply() {
            title.text = m.label
            title.visibility = if (m.label.isEmpty()) View.GONE else View.VISIBLE
            val vertical = m.orientation == WidgetStore.ORIENT_V
            if (slider.vertical != vertical) {
                slider.vertical = vertical
                slider.layoutParams = sliderParams(vertical)
            }
            slider.inverted = m.inverted
            slider.minValue = m.min
            slider.maxValue = m.max
            slider.stepValue = m.step
            slider.value = WidgetStore.value(m.id)
            valueTv.text = formatByStep(slider.value, m.step)
            applyCommon(ctx, host, m)
        }
        host.live(m.id) { apply() }
        apply()
        return root
    }

    private fun renderProgress(ctx: Context, m: WidgetStore.Model, host: Host): View {
        val root = section(ctx)
        val head = LinearLayout(ctx).apply {
            orientation = LinearLayout.HORIZONTAL
            gravity = Gravity.CENTER_VERTICAL
        }
        val title = caption(ctx, m.label)
        val valueTv = smallValue(ctx, "")
        head.addView(title, LinearLayout.LayoutParams(0, LinearLayout.LayoutParams.WRAP_CONTENT, 1f))
        head.addView(valueTv)
        root.addView(head)
        val bar = ProgressBar(ctx, null, android.R.attr.progressBarStyleHorizontal).apply {
            max = PROGRESS_SCALE
            progressTintList = android.content.res.ColorStateList.valueOf(ctx.getColor(R.color.widget_accent))
            indeterminateTintList = progressTintList
            isIndeterminate = m.indeterminate
            layoutParams = LinearLayout.LayoutParams(
                LinearLayout.LayoutParams.MATCH_PARENT, dp(ctx, 8f)
            ).apply { topMargin = dp(ctx, 8f) }
        }
        root.addView(bar)
        fun fraction(): Double {
            val span = m.max - m.min
            return if (span > 0) ((m.number - m.min) / span).coerceIn(0.0, 1.0) else 0.0
        }
        fun text(): String {
            if (!m.progressTextVisible) return ""
            if (m.indeterminate) return "进行中"
            val pct = fraction() * 100.0
            return m.progressFormat
                .replace("%p", "%.0f".format(pct))
                .replace("%v", "%.0f".format(m.number))
                .replace("%m", "%.0f".format(m.max))
        }
        fun apply() {
            title.text = m.label
            title.visibility = if (m.label.isEmpty()) View.GONE else View.VISIBLE
            bar.max = PROGRESS_SCALE
            bar.isIndeterminate = m.indeterminate
            if (!m.indeterminate) bar.progress = (fraction() * PROGRESS_SCALE).roundToInt()
            val t = text()
            valueTv.text = t
            valueTv.visibility = if (t.isEmpty()) View.GONE else View.VISIBLE
            applyCommon(ctx, host, m)
        }
        host.live(m.id) { apply() }
        apply()
        return root
    }

    private fun renderSpinBox(ctx: Context, m: WidgetStore.Model, host: Host): View {
        val root = section(ctx)
        val title = caption(ctx, m.label)
        root.addView(title)
        val row = LinearLayout(ctx).apply {
            orientation = LinearLayout.HORIZONTAL
            gravity = Gravity.CENTER_VERTICAL
            layoutParams = LinearLayout.LayoutParams(
                LinearLayout.LayoutParams.MATCH_PARENT, LinearLayout.LayoutParams.WRAP_CONTENT
            ).apply { topMargin = dp(ctx, 4f) }
        }
        val prefixTv = smallValue(ctx, m.prefix)
        val suffixTv = smallValue(ctx, m.suffix)
        val edit = EditText(ctx).apply {
            setTextColor(ctx.getColor(R.color.ink))
            textSize = 15f
            background = AppCompatResources.getDrawable(ctx, R.drawable.bg_widget_input)
            setPadding(dp(ctx, 10f), dp(ctx, 8f), dp(ctx, 10f), dp(ctx, 8f))
            gravity = Gravity.CENTER
            isSingleLine = true
            inputType = if (m.decimals >= 0) {
                InputType.TYPE_CLASS_NUMBER or InputType.TYPE_NUMBER_FLAG_DECIMAL or InputType.TYPE_NUMBER_FLAG_SIGNED
            } else {
                InputType.TYPE_CLASS_NUMBER or InputType.TYPE_NUMBER_FLAG_SIGNED
            }
            layoutParams = LinearLayout.LayoutParams(0, LinearLayout.LayoutParams.WRAP_CONTENT, 1f)
        }
        fun fmt(v: Double): String {
            val d = m.decimals
            val pattern = if (d >= 0) "%." + d + "f" else "%.0f"
            return String.format(java.util.Locale.ROOT, pattern, v)
        }
        var formatting = false
        fun refreshEdit(v: Double) {
            val formatted = fmt(v)
            if (edit.text.toString() == formatted) return
            formatting = true
            try {
                edit.setText(formatted)
                edit.setSelection(edit.text.length)
            } finally {
                formatting = false
            }
        }
        fun setValueFrom(v: Double, writeEdit: Boolean) {
            val clamped = v.coerceIn(m.min, m.max)
            val span = m.step
            val snapped = if (span > 0) m.min + ((clamped - m.min) / span).let { kotlin.math.round(it) } * span else clamped
            val safe = snapped.coerceIn(m.min, m.max)
            WidgetStore.setNumber(m.id, safe)
            if (writeEdit) refreshEdit(safe)
        }
        val minus = TextView(ctx).apply {
            text = "−"
            textSize = 18f
            setTextColor(ctx.getColor(R.color.ink))
            gravity = Gravity.CENTER
            background = AppCompatResources.getDrawable(ctx, R.drawable.bg_clickable_row)
            isClickable = true
            setPadding(dp(ctx, 12f), dp(ctx, 6f), dp(ctx, 12f), dp(ctx, 6f))
            setOnClickListener {
                val cur = WidgetStore.value(m.id)
                var next = cur - m.step
                if (m.wrapping && next < m.min - 1e-9) next = m.max
                setValueFrom(next, true)
            }
        }
        val plus = TextView(ctx).apply {
            text = "+"
            textSize = 18f
            setTextColor(ctx.getColor(R.color.ink))
            gravity = Gravity.CENTER
            background = AppCompatResources.getDrawable(ctx, R.drawable.bg_clickable_row)
            isClickable = true
            setPadding(dp(ctx, 12f), dp(ctx, 6f), dp(ctx, 12f), dp(ctx, 6f))
            setOnClickListener {
                val cur = WidgetStore.value(m.id)
                var next = cur + m.step
                if (m.wrapping && next > m.max + 1e-9) next = m.min
                setValueFrom(next, true)
            }
        }
        // 始终加入，由 apply() 按内容控制可见性，这样创建后再 setPrefix/setSuffix 也能显示
        row.addView(prefixTv)
        row.addView(minus)
        row.addView(edit)
        row.addView(plus)
        row.addView(suffixTv)
        root.addView(row)

        edit.addTextChangedListener(object : android.text.TextWatcher {
            override fun beforeTextChanged(s: CharSequence?, a: Int, b: Int, c: Int) = Unit
            override fun onTextChanged(s: CharSequence?, a: Int, b: Int, c: Int) = Unit
            override fun afterTextChanged(s: android.text.Editable?) {
                if (formatting) return
                val txt = s?.toString()?.trim() ?: return
                if (txt.isEmpty() || txt == "-" || txt == ".") return
                val v = txt.replace(',', '.').toDoubleOrNull()?.takeIf { it.isFinite() } ?: return
                if (v != WidgetStore.value(m.id)) {
                    val clamped = v.coerceIn(m.min, m.max)
                    WidgetStore.setNumber(m.id, clamped)
                }
            }
        })
        edit.setOnFocusChangeListener { _, focused ->
            if (!focused) refreshEdit(WidgetStore.value(m.id))
        }
        fun apply() {
            title.text = m.label
            title.visibility = if (m.label.isEmpty()) View.GONE else View.VISIBLE
            prefixTv.text = m.prefix
            prefixTv.visibility = if (m.prefix.isEmpty()) View.GONE else View.VISIBLE
            suffixTv.text = m.suffix
            suffixTv.visibility = if (m.suffix.isEmpty()) View.GONE else View.VISIBLE
            if (!edit.isFocused) refreshEdit(WidgetStore.value(m.id))
            applyCommon(ctx, host, m)
        }
        host.live(m.id) { apply() }
        apply()
        return root
    }

    private fun renderDial(ctx: Context, m: WidgetStore.Model, host: Host): View {
        val root = section(ctx)
        val head = LinearLayout(ctx).apply {
            orientation = LinearLayout.HORIZONTAL
            gravity = Gravity.CENTER_VERTICAL
        }
        val title = caption(ctx, m.label)
        val valueTv = smallValue(ctx, formatByStep(m.number, m.step))
        head.addView(title, LinearLayout.LayoutParams(0, LinearLayout.LayoutParams.WRAP_CONTENT, 1f))
        head.addView(valueTv)
        root.addView(head)
        val dial = DialView(ctx).apply {
            minValue = m.min
            maxValue = m.max
            stepValue = m.step
            value = m.number
            onValueChanged = { v ->
                WidgetStore.setNumber(m.id, v)
                valueTv.text = formatByStep(v, m.step)
            }
        }
        val lp = LinearLayout.LayoutParams(
            LinearLayout.LayoutParams.MATCH_PARENT, LinearLayout.LayoutParams.WRAP_CONTENT
        )
        lp.gravity = Gravity.CENTER_HORIZONTAL
        lp.topMargin = dp(ctx, 4f)
        root.addView(dial, lp)
        fun apply() {
            title.text = m.label
            title.visibility = if (m.label.isEmpty()) View.GONE else View.VISIBLE
            dial.minValue = m.min
            dial.maxValue = m.max
            dial.stepValue = m.step
            dial.wrapping = m.wrapping
            dial.notches = m.notches
            dial.value = WidgetStore.value(m.id)
            valueTv.text = formatByStep(dial.value, m.step)
            applyCommon(ctx, host, m)
        }
        host.live(m.id) { apply() }
        apply()
        return root
    }

    private fun renderMeter(ctx: Context, m: WidgetStore.Model, host: Host): View {
        val root = section(ctx)
        val title = caption(ctx, m.label).apply { gravity = Gravity.CENTER }
        val meter = MeterView(ctx)
        root.addView(title)
        root.addView(meter, LinearLayout.LayoutParams(
            LinearLayout.LayoutParams.MATCH_PARENT, LinearLayout.LayoutParams.WRAP_CONTENT
        ))
        fun update() {
            title.text = m.label
            title.visibility = if (m.label.isEmpty()) View.GONE else View.VISIBLE
            meter.refresh(m)
            applyCommon(ctx, host, m)
        }
        host.live(m.id) { update() }
        update()
        return root
    }

    private fun renderLcd(ctx: Context, m: WidgetStore.Model, host: Host): View {
        val root = section(ctx)
        val title = caption(ctx, m.label)
        root.addView(title)
        val tv = TextView(ctx).apply {
            typeface = Typeface.MONOSPACE
            textSize = 28f
            gravity = Gravity.CENTER
            setTextColor(ctx.getColor(R.color.widget_accent))
            setPadding(dp(ctx, 4f), dp(ctx, 4f), dp(ctx, 4f), dp(ctx, 4f))
            layoutParams = LinearLayout.LayoutParams(
                LinearLayout.LayoutParams.MATCH_PARENT, LinearLayout.LayoutParams.WRAP_CONTENT
            ).apply { topMargin = dp(ctx, 6f) }
        }
        root.addView(tv)
        fun fmt(): String {
            val v = m.number
            val raw = when (m.digitMode) {
                16 -> java.lang.Long.toHexString(kotlin.math.round(v).toLong()).uppercase()
                8 -> java.lang.Long.toOctalString(kotlin.math.round(v).toLong())
                2 -> java.lang.Long.toBinaryString(kotlin.math.round(v).toLong())
                else -> {
                    val isInt = kotlin.math.abs(v - kotlin.math.round(v)) < 1e-9
                    if (isInt) "%.0f".format(v) else "%.2f".format(v)
                }
            }
            return raw.padStart(m.digits.coerceIn(1, 12), ' ')
        }
        fun apply() {
            title.text = m.label
            title.visibility = if (m.label.isEmpty()) View.GONE else View.VISIBLE
            tv.text = fmt()
            applyCommon(ctx, host, m)
        }
        host.live(m.id) { apply() }
        apply()
        return root
    }

    // ------------------------------------------------------------ 文本输入

    private fun renderLineEdit(ctx: Context, m: WidgetStore.Model, host: Host): View {
        val root = section(ctx)
        val title = caption(ctx, m.label)
        root.addView(title)
        val row = LinearLayout(ctx).apply {
            orientation = LinearLayout.HORIZONTAL
            gravity = Gravity.CENTER_VERTICAL
            layoutParams = LinearLayout.LayoutParams(
                LinearLayout.LayoutParams.MATCH_PARENT, LinearLayout.LayoutParams.WRAP_CONTENT
            ).apply { topMargin = dp(ctx, 4f) }
        }
        var appliedMaxLength = -1
        val edit = EditText(ctx).apply {
            setText(m.text)
            setSelection(text.length)
            setTextColor(ctx.getColor(R.color.ink))
            textSize = 14f
            background = AppCompatResources.getDrawable(ctx, R.drawable.bg_widget_input)
            isSingleLine = true
            hint = m.placeholder.ifEmpty { "输入内容" }
            setHintTextColor(ctx.getColor(R.color.ink_disabled))
            setPadding(dp(ctx, 10f), dp(ctx, 8f), dp(ctx, 10f), dp(ctx, 8f))
            layoutParams = LinearLayout.LayoutParams(0, LinearLayout.LayoutParams.WRAP_CONTENT, 1f)
            addTextChangedListener(object : android.text.TextWatcher {
                override fun beforeTextChanged(s: CharSequence?, a: Int, b: Int, c: Int) = Unit
                override fun onTextChanged(s: CharSequence?, a: Int, b: Int, c: Int) {
                    WidgetStore.setInputText(m.id, s?.toString() ?: "")
                }
                override fun afterTextChanged(s: android.text.Editable?) = Unit
            })
            setOnEditorActionListener { _, _, _ ->
                WidgetStore.markSubmitted(m.id)
                true
            }
        }
        val confirm = TextView(ctx).apply {
            text = "确定"
            setTextColor(ctx.getColor(R.color.ink))
            textSize = 14f
            gravity = Gravity.CENTER
            background = AppCompatResources.getDrawable(ctx, R.drawable.bg_clickable_row)
            isClickable = true
            isFocusable = false
            val lp = LinearLayout.LayoutParams(
                LinearLayout.LayoutParams.WRAP_CONTENT, dp(ctx, 40f)
            )
            lp.leftMargin = dp(ctx, 8f)
            layoutParams = lp
            setPadding(dp(ctx, 16f), 0, dp(ctx, 16f), 0)
            setOnClickListener { WidgetStore.markSubmitted(m.id) }
        }
        row.addView(edit)
        row.addView(confirm)
        root.addView(row)
        fun apply() {
            title.text = m.label
            title.visibility = if (m.label.isEmpty()) View.GONE else View.VISIBLE
            edit.hint = m.placeholder.ifEmpty { "输入内容" }
            // 回显模式：1 NoEcho / 2 Password / 3 PasswordEchoOnEdit 都按密码样式处理
            val wantPassword = m.echoMode != 0
            val wantedType = if (wantPassword) {
                InputType.TYPE_CLASS_TEXT or InputType.TYPE_TEXT_VARIATION_PASSWORD
            } else {
                InputType.TYPE_CLASS_TEXT
            }
            if (edit.inputType != wantedType) edit.inputType = wantedType
            if (appliedMaxLength != m.maxLength) {
                appliedMaxLength = m.maxLength
                edit.filters = if (m.maxLength > 0) arrayOf(android.text.InputFilter.LengthFilter(m.maxLength)) else emptyArray()
            }
            val editable = !m.readOnly
            confirm.visibility = if (editable) View.VISIBLE else View.GONE
            edit.isFocusable = editable
            edit.isFocusableInTouchMode = editable
            edit.isCursorVisible = editable
            val t = m.text
            if (edit.text.toString() != t) {
                edit.setText(t)
                edit.setSelection(edit.text.length)
            }
            applyCommon(ctx, host, m)
        }
        host.live(m.id) { apply() }
        apply()
        return root
    }

    private fun renderTextEdit(ctx: Context, m: WidgetStore.Model, host: Host): View {
        val root = section(ctx)
        val title = caption(ctx, m.label)
        root.addView(title)
        val edit = EditText(ctx).apply {
            setText(m.text)
            setSelection(text.length)
            setTextColor(ctx.getColor(R.color.ink))
            textSize = 14f
            hint = m.placeholder.ifEmpty { "多行输入" }
            setHintTextColor(ctx.getColor(R.color.ink_disabled))
            background = AppCompatResources.getDrawable(ctx, R.drawable.bg_widget_input)
            setPadding(dp(ctx, 10f), dp(ctx, 8f), dp(ctx, 10f), dp(ctx, 8f))
            gravity = Gravity.TOP or Gravity.START
            inputType = InputType.TYPE_CLASS_TEXT or InputType.TYPE_TEXT_FLAG_MULTI_LINE
            isVerticalScrollBarEnabled = true
            minLines = 3
            layoutParams = LinearLayout.LayoutParams(
                LinearLayout.LayoutParams.MATCH_PARENT, LinearLayout.LayoutParams.WRAP_CONTENT
            ).apply { topMargin = dp(ctx, 4f) }
            addTextChangedListener(object : android.text.TextWatcher {
                override fun beforeTextChanged(s: CharSequence?, a: Int, b: Int, c: Int) = Unit
                override fun onTextChanged(s: CharSequence?, a: Int, b: Int, c: Int) {
                    WidgetStore.setInputText(m.id, s?.toString() ?: "")
                }
                override fun afterTextChanged(s: android.text.Editable?) = Unit
            })
        }
        root.addView(edit)
        val confirm = TextView(ctx).apply {
            text = "确定"
            setTextColor(ctx.getColor(R.color.paper))
            textSize = 14f
            gravity = Gravity.CENTER
            background = android.graphics.drawable.GradientDrawable().apply {
                cornerRadius = dp(ctx, 10f).toFloat()
                setColor(ctx.getColor(R.color.widget_accent))
            }
            isClickable = true
            isFocusable = false
            layoutParams = LinearLayout.LayoutParams(
                LinearLayout.LayoutParams.MATCH_PARENT, dp(ctx, 40f)
            ).apply { topMargin = dp(ctx, 6f) }
            setOnClickListener { WidgetStore.markSubmitted(m.id) }
        }
        root.addView(confirm)
        fun apply() {
            title.text = m.label
            title.visibility = if (m.label.isEmpty()) View.GONE else View.VISIBLE
            edit.hint = m.placeholder.ifEmpty { "多行输入" }
            // 未设 max_height 时随内容自然撑开；设了才限高并内部滚动
            val budget = (ctx.resources.displayMetrics.heightPixels * 0.40f).toInt()
            val targetH = if (m.maxHeightDp > 0) minOf(dpI(ctx, m.maxHeightDp), budget) else LinearLayout.LayoutParams.WRAP_CONTENT
            val lp = edit.layoutParams as LinearLayout.LayoutParams
            if (lp.height != targetH) { lp.height = targetH; edit.layoutParams = lp; edit.isVerticalScrollBarEnabled = m.maxHeightDp > 0 }
            val editable = !m.readOnly
            confirm.visibility = if (editable) View.VISIBLE else View.GONE
            edit.isFocusable = editable
            edit.isFocusableInTouchMode = editable
            edit.isCursorVisible = editable
            val t = m.text
            if (edit.text.toString() != t) {
                edit.setText(t)
                edit.setSelection(edit.text.length)
            }
            applyCommon(ctx, host, m)
        }
        host.live(m.id) { apply() }
        apply()
        return root
    }

    private fun renderTextBrowser(ctx: Context, m: WidgetStore.Model, host: Host): View {
        val root = section(ctx)
        val title = caption(ctx, m.label)
        root.addView(title)
        val scroll = ScrollView(ctx).apply {
            isVerticalScrollBarEnabled = true
            layoutParams = LinearLayout.LayoutParams(
                LinearLayout.LayoutParams.MATCH_PARENT, LinearLayout.LayoutParams.WRAP_CONTENT
            ).apply { topMargin = dp(ctx, 4f) }
        }
        val tv = TextView(ctx).apply {
            text = m.text
            setTextColor(ctx.getColor(R.color.ink_secondary))
            textSize = 13f
            setLineSpacing(0f, 1.2f)
            setTextIsSelectable(false)
        }
        scroll.addView(tv)
        root.addView(scroll)
        fun apply() {
            title.text = m.label
            title.visibility = if (m.label.isEmpty()) View.GONE else View.VISIBLE
            val budget = (ctx.resources.displayMetrics.heightPixels * 0.42f).toInt()
            val targetH = if (m.maxHeightDp > 0) minOf(dpI(ctx, m.maxHeightDp), budget) else LinearLayout.LayoutParams.WRAP_CONTENT
            val lp = scroll.layoutParams as LinearLayout.LayoutParams
            if (lp.height != targetH) { lp.height = targetH; scroll.layoutParams = lp }
            val atBottom = run {
                val child = scroll.getChildAt(0)
                val contentHeight = child?.height ?: 0
                contentHeight - (scroll.height + scroll.scrollY) <= dp(ctx, 24f)
            }
            if (tv.text.toString() != m.text) {
                tv.text = m.text
                if (atBottom) scroll.post { scroll.fullScroll(View.FOCUS_DOWN) }
            }
            applyCommon(ctx, host, m)
        }
        host.live(m.id) { apply() }
        apply()
        return root
    }

    private fun renderCombo(ctx: Context, m: WidgetStore.Model, host: Host): View {
        val root = section(ctx)
        val title = caption(ctx, m.label)
        root.addView(title)
        val row = LinearLayout(ctx).apply {
            orientation = LinearLayout.HORIZONTAL
            gravity = Gravity.CENTER_VERTICAL
            background = AppCompatResources.getDrawable(ctx, R.drawable.bg_clickable_row)
            isClickable = true
            isFocusable = true
            setPadding(dp(ctx, 12f), dp(ctx, 10f), dp(ctx, 12f), dp(ctx, 10f))
            layoutParams = LinearLayout.LayoutParams(
                LinearLayout.LayoutParams.MATCH_PARENT, LinearLayout.LayoutParams.WRAP_CONTENT
            ).apply { topMargin = dp(ctx, 4f) }
        }
        val valueTv = TextView(ctx).apply {
            setTextColor(ctx.getColor(R.color.ink))
            textSize = 14f
            layoutParams = LinearLayout.LayoutParams(0, LinearLayout.LayoutParams.WRAP_CONTENT, 1f)
        }
        val arrow = TextView(ctx).apply {
            text = "▾"
            setTextColor(ctx.getColor(R.color.ink_secondary))
            textSize = 14f
        }
        row.addView(valueTv)
        row.addView(arrow)
        root.addView(row)
        fun render() {
            val list = WidgetStore.comboItems(m.id)
            val idx = WidgetStore.comboIndex(m.id)
            valueTv.text = list.getOrNull(idx) ?: "请选择"
        }
        row.setOnClickListener {
            val list = WidgetStore.comboItems(m.id)
            if (list.isEmpty()) return@setOnClickListener
            val current = WidgetStore.comboIndex(m.id)
            androidx.appcompat.app.AlertDialog.Builder(ctx)
                .setTitle(m.label.ifBlank { "请选择" })
                .setSingleChoiceItems(list.toTypedArray(), current) { dialog, which ->
                    WidgetStore.setComboIndex(m.id, which)
                    render()
                    dialog.dismiss()
                }
                .setNegativeButton("取消", null)
                .show()
        }
        fun apply() {
            title.text = m.label
            title.visibility = if (m.label.isEmpty()) View.GONE else View.VISIBLE
            render()
            applyCommon(ctx, host, m)
        }
        host.live(m.id) { apply() }
        apply()
        return root
    }

    // ------------------------------------------------------------ 列表 / 表格

    private fun renderList(ctx: Context, m: WidgetStore.Model, host: Host): View {
        val root = section(ctx)
        val title = caption(ctx, m.label)
        root.addView(title)
        val scroll = ScrollView(ctx).apply {
            layoutParams = LinearLayout.LayoutParams(
                LinearLayout.LayoutParams.MATCH_PARENT, LinearLayout.LayoutParams.WRAP_CONTENT
            ).apply { topMargin = dp(ctx, 4f) }
        }
        val listBox = LinearLayout(ctx).apply { orientation = LinearLayout.VERTICAL }
        scroll.addView(listBox)
        root.addView(scroll)
        var signature = ""
        fun rebuild() {
            listBox.removeAllViews()
            val items = m.items
            val current = m.index
            items.forEachIndexed { i, item ->
                val tv = TextView(ctx).apply {
                    text = item
                    textSize = 14f
                    setPadding(dp(ctx, 10f), dp(ctx, 10f), dp(ctx, 10f), dp(ctx, 10f))
                    isClickable = true
                    isFocusable = false
                    foreground = selectableForeground(ctx)
                    setTextColor(ctx.getColor(if (i == current) R.color.ink else R.color.ink_secondary))
                    setTypeface(typeface, if (i == current) Typeface.BOLD else Typeface.NORMAL)
                    isSelected = i == current
                    if (isSelected) setBackgroundColor(ctx.getColor(R.color.widget_selected))
                }
                tv.setOnClickListener {
                    WidgetStore.setComboIndex(m.id, i)
                    WidgetStore.markItemClicked(m.id)
                    rebuild()
                }
                listBox.addView(
                    tv,
                    LinearLayout.LayoutParams(
                        LinearLayout.LayoutParams.MATCH_PARENT, LinearLayout.LayoutParams.WRAP_CONTENT
                    )
                )
            }
            signature = m.items.joinToString("\u0001") + "#" + m.index
        }
        fun apply() {
            title.text = m.label
            title.visibility = if (m.label.isEmpty()) View.GONE else View.VISIBLE
            val sig = m.items.joinToString("\u0001") + "#" + m.index
            if (sig != signature) rebuild()
            // 高度由布局 / setFixedHeight / max_height 决定：未设置时随条目自然铺开
            val budget = (ctx.resources.displayMetrics.heightPixels * 0.35f).toInt()
            val targetH = if (m.maxHeightDp > 0) minOf(dpI(ctx, m.maxHeightDp), budget) else LinearLayout.LayoutParams.WRAP_CONTENT
            val lp = scroll.layoutParams as LinearLayout.LayoutParams
            if (lp.height != targetH) { lp.height = targetH; scroll.layoutParams = lp }
            applyCommon(ctx, host, m)
        }
        host.live(m.id) { apply() }
        rebuild()
        apply()
        return root
    }

    private fun renderTable(ctx: Context, m: WidgetStore.Model, host: Host): View {
        val root = section(ctx)
        val title = caption(ctx, m.label)
        root.addView(title)
        val hScroll = HorizontalScrollView(ctx).apply {
            layoutParams = LinearLayout.LayoutParams(
                LinearLayout.LayoutParams.MATCH_PARENT, LinearLayout.LayoutParams.WRAP_CONTENT
            ).apply { topMargin = dp(ctx, 4f) }
        }
        val vScroll = ScrollView(ctx)
        val grid = TableLayout(ctx).apply { isStretchAllColumns = true }
        hScroll.isFillViewport = true
        vScroll.addView(grid)
        hScroll.addView(vScroll)
        root.addView(hScroll)

        fun cellView(text: String, header: Boolean): TextView = TextView(ctx).apply {
            this.text = text
            textSize = if (header) 12f else 13f
            setTextColor(ctx.getColor(if (header) R.color.ink_secondary else R.color.ink))
            setTypeface(typeface, if (header) Typeface.BOLD else Typeface.NORMAL)
            minWidth = dp(ctx, 84f)
            maxLines = 1
            ellipsize = android.text.TextUtils.TruncateAt.END
            setPadding(dp(ctx, 8f), dp(ctx, 7f), dp(ctx, 8f), dp(ctx, 7f))
            if (header) setBackgroundColor(ctx.getColor(R.color.widget_fill))
        }
        fun rebuild() {
            grid.removeAllViews()
            val cols = m.tableCols
            if (cols <= 0) return
            if (m.tableHeader.isNotEmpty()) {
                val row = TableRow(ctx)
                for (c in 0 until cols) {
                    row.addView(cellView(m.tableHeader.getOrElse(c) { "" }, true))
                }
                grid.addView(row)
            }
            val cellsAll = WidgetStore.tableCellsOf(m.id)
            for (r in 0 until m.tableRows) {
                val cells = cellsAll.getOrNull(r)
                val row = TableRow(ctx)
                if (r % 2 == 1) row.setBackgroundColor(ctx.getColor(R.color.surface))
                for (c in 0 until cols) {
                    row.addView(cellView(cells?.getOrNull(c) ?: "", false))
                }
                grid.addView(row)
            }
        }
        fun apply() {
            title.text = m.label
            title.visibility = if (m.label.isEmpty()) View.GONE else View.VISIBLE
            rebuild()
            val budget = (ctx.resources.displayMetrics.heightPixels * 0.38f).toInt()
            val targetH = if (m.maxHeightDp > 0) minOf(dpI(ctx, m.maxHeightDp), budget) else LinearLayout.LayoutParams.WRAP_CONTENT
            val lp = hScroll.layoutParams as LinearLayout.LayoutParams
            if (lp.height != targetH) { lp.height = targetH; hScroll.layoutParams = lp }
            applyCommon(ctx, host, m)
        }
        host.live(m.id) { apply() }
        apply()
        return root
    }

    // ------------------------------------------------------------ 图表 / 图片 / 视频

    private fun renderPlot(ctx: Context, m: WidgetStore.Model, host: Host): View {
        val root = section(ctx)
        val title = caption(ctx, m.label)
        root.addView(title)
        val pv = PlotView(ctx).apply {
            bind(m)
            minimumHeight = dp(ctx, 150f)
            layoutParams = LinearLayout.LayoutParams(
                LinearLayout.LayoutParams.MATCH_PARENT, dp(ctx, 160f)
            ).apply { topMargin = dp(ctx, 4f) }
        }
        root.addView(pv)
        fun apply() {
            title.text = m.label
            title.visibility = if (m.label.isEmpty()) View.GONE else View.VISIBLE
            pv.invalidate()
            applyCommon(ctx, host, m)
        }
        var pending = false
        host.live(m.id) {
            if (!pending) {
                pending = true
                root.postOnAnimation {
                    pending = false
                    if (host.viewOf(m.id) === root) apply()
                }
            }
        }
        apply()
        return root
    }

    private fun renderImage(ctx: Context, m: WidgetStore.Model, host: Host): View {
        val root = section(ctx)
        val title = caption(ctx, m.label)
        root.addView(title)
        val iv = ImageView(ctx).apply {
            scaleType = ImageView.ScaleType.FIT_CENTER
            adjustViewBounds = true
            minimumHeight = dp(ctx, 60f)
            layoutParams = LinearLayout.LayoutParams(
                LinearLayout.LayoutParams.MATCH_PARENT, LinearLayout.LayoutParams.WRAP_CONTENT
            ).apply { topMargin = dp(ctx, 4f) }
        }
        root.addView(iv)
        var lastBytes: ByteArray? = null
        fun apply() {
            title.text = m.label
            title.visibility = if (m.label.isEmpty()) View.GONE else View.VISIBLE
            val budget = (ctx.resources.displayMetrics.heightPixels * 0.5f).toInt()
            val targetH = if (m.maxHeightDp > 0) minOf(dpI(ctx, m.maxHeightDp), budget) else LinearLayout.LayoutParams.WRAP_CONTENT
            val lp = iv.layoutParams as LinearLayout.LayoutParams
            if (lp.height != targetH) { lp.height = targetH; iv.layoutParams = lp }
            val bytes = m.imageBytes
            if (bytes !== lastBytes) {
                lastBytes = bytes
                if (bytes == null) {
                    iv.setBackgroundColor(ctx.getColor(R.color.surface))
                    iv.setImageDrawable(null)
                } else {
                    val bmp = BitmapFactory.decodeByteArray(bytes, 0, bytes.size)
                    if (bmp != null) {
                        iv.setBackgroundColor(Color.TRANSPARENT)
                        iv.setImageBitmap(bmp)
                    }
                }
            }
            applyCommon(ctx, host, m)
        }
        host.live(m.id) { apply() }
        apply()
        return root
    }

    private fun videoScaleType(mode: Int): ImageView.ScaleType = when (mode) {
        0 -> ImageView.ScaleType.FIT_CENTER
        2 -> ImageView.ScaleType.FIT_XY
        else -> ImageView.ScaleType.CENTER_CROP
    }

    private fun renderDisplay(ctx: Context, m: WidgetStore.Model, host: Host): View {
        val view = FramePreviewView(ctx, null).apply {
            setBackgroundColor(Color.BLACK)
            minimumHeight = dp(ctx, 120f)
            scaleType = videoScaleType(m.videoScale)
        }
        host.setDisplayView(view)
        fun apply() {
            // 缩放方式由控件自身决定（默认完整显示），不再受分辨率/全局设置影响
            view.scaleType = videoScaleType(m.videoScale)
            applyCommon(ctx, host, m)
        }
        host.live(m.id) { apply() }
        apply()
        return view
    }

    // ------------------------------------------------------------ 摇杆

    private fun renderJoystick(ctx: Context, m: WidgetStore.Model, host: Host): View {
        val root = section(ctx)
        val title = caption(ctx, m.label)
        root.addView(title)
        val valueTv = smallValue(ctx, "")
        valueTv.gravity = Gravity.CENTER
        valueTv.layoutParams = LinearLayout.LayoutParams(
            LinearLayout.LayoutParams.MATCH_PARENT, LinearLayout.LayoutParams.WRAP_CONTENT
        ).apply { topMargin = dp(ctx, 4f) }
        fun text(x: Float, y: Float) = "x=%+.2f  y=%+.2f".format(x, y)
        val stick = JoystickView(ctx).apply {
            normX = m.jx
            normY = m.jy
            layoutParams = LinearLayout.LayoutParams(
                LinearLayout.LayoutParams.MATCH_PARENT, LinearLayout.LayoutParams.WRAP_CONTENT
            ).apply {
                gravity = Gravity.CENTER_HORIZONTAL
                topMargin = dp(ctx, 6f)
            }
            onMove = { x, y ->
                WidgetStore.setJoystick(m.id, x, y, false)
                valueTv.text = text(x, y)
            }
        }
        root.addView(stick)
        root.addView(valueTv)
        fun apply() {
            title.text = m.label
            title.visibility = if (m.label.isEmpty()) View.GONE else View.VISIBLE
            val x = WidgetStore.joystickX(m.id, false)
            val y = WidgetStore.joystickY(m.id, false)
            stick.normX = x
            stick.normY = y
            valueTv.text = text(x, y)
            applyCommon(ctx, host, m)
        }
        host.live(m.id) { apply() }
        apply()
        return root
    }

    // ------------------------------------------------------------ 容器控件

    private fun renderContainer(ctx: Context, m: WidgetStore.Model, host: Host): View {
        return when (m.type) {
            WidgetStore.TYPE_PAGE -> renderPageContainer(ctx, m, host)
            WidgetStore.TYPE_GROUPBOX -> renderGroupBox(ctx, m, host)
            WidgetStore.TYPE_SCROLLAREA -> renderScrollArea(ctx, m, host)
            WidgetStore.TYPE_TABS -> renderTabs(ctx, m, host)
            WidgetStore.TYPE_STACKED -> renderStacked(ctx, m, host)
            WidgetStore.TYPE_SPLITTER -> renderSplitter(ctx, m, host)
            else -> renderPageContainer(ctx, m, host)
        }
    }

    private fun renderPageContainer(ctx: Context, m: WidgetStore.Model, host: Host): View {
        val box = LinearLayout(ctx).apply { orientation = LinearLayout.VERTICAL }
        val spacing = dp(ctx, 6f)
        var index = 0
        for (c in WidgetStore.childrenOf(m.id)) {
            if (addChildToBox(ctx, box, c, host, vertical = true, spacingPx = spacing, isFirst = index == 0)) index++
        }
        fun apply() { applyCommon(ctx, host, m) }
        host.live(m.id) { apply() }
        apply()
        return box
    }

    private fun renderGroupBox(ctx: Context, m: WidgetStore.Model, host: Host): View {
        val box = LinearLayout(ctx).apply {
            orientation = LinearLayout.VERTICAL
            setPadding(0, dp(ctx, 8f), 0, dp(ctx, 4f))
        }
        val head = LinearLayout(ctx).apply {
            orientation = LinearLayout.HORIZONTAL
            gravity = Gravity.CENTER_VERTICAL
        }
        val cb = CheckBox(ctx).apply {
            isClickable = false
            isFocusable = false
            visibility = View.GONE
        }
        val title = TextView(ctx).apply {
            text = m.text
            textSize = 15f
            isAccessibilityHeading = true
            setTypeface(typeface, Typeface.BOLD)
            setTextColor(ctx.getColor(R.color.ink))
            layoutParams = LinearLayout.LayoutParams(0, LinearLayout.LayoutParams.WRAP_CONTENT, 1f)
        }
        head.addView(cb)
        head.addView(title)
        box.addView(head, LinearLayout.LayoutParams(
            LinearLayout.LayoutParams.MATCH_PARENT, LinearLayout.LayoutParams.WRAP_CONTENT
        ).apply { bottomMargin = dp(ctx, 6f) })
        val spacing = dp(ctx, 6f)
        var index = 0
        for (c in WidgetStore.childrenOf(m.id)) {
            if (addChildToBox(ctx, box, c, host, vertical = true, spacingPx = spacing, isFirst = index == 0)) index++
        }
        fun apply() {
            title.text = m.text
            head.visibility = if (m.text.isEmpty() && !m.checkable) View.GONE else View.VISIBLE
            cb.visibility = if (m.checkable) View.VISIBLE else View.GONE
            if (cb.isChecked != m.flag) cb.isChecked = m.flag
            head.isClickable = m.checkable
            head.foreground = if (m.checkable) selectableForeground(ctx) else null
            applyCommon(ctx, host, m)
        }
        head.setOnClickListener {
            if (m.checkable) {
                WidgetStore.setFlag(m.id, !WidgetStore.boolValue(m.id))
                apply()
            }
        }
        host.live(m.id) { apply() }
        apply()
        return box
    }

    private fun renderScrollArea(ctx: Context, m: WidgetStore.Model, host: Host): View {
        val outer = object : ScrollView(ctx) {
            override fun onMeasure(widthMeasureSpec: Int, heightMeasureSpec: Int) {
                val bounded = m.maxHeightDp > 0 && MeasureSpec.getMode(heightMeasureSpec) != MeasureSpec.EXACTLY
                val spec = if (bounded) MeasureSpec.makeMeasureSpec(
                    resolveSize(dpI(ctx, m.maxHeightDp), heightMeasureSpec), MeasureSpec.EXACTLY
                ) else heightMeasureSpec
                super.onMeasure(widthMeasureSpec, spec)
            }
        }.apply {
            isVerticalScrollBarEnabled = true
            isFillViewport = false
        }
        val inner = LinearLayout(ctx).apply { orientation = LinearLayout.VERTICAL }
        outer.addView(inner)
        val spacing = dp(ctx, 6f)
        var index = 0
        for (c in WidgetStore.childrenOf(m.id)) {
            if (addChildToBox(ctx, inner, c, host, vertical = true, spacingPx = spacing, isFirst = index == 0)) index++
        }
        fun apply() { applyCommon(ctx, host, m) }
        host.live(m.id) { apply() }
        apply()
        return outer
    }

    private fun renderTabs(ctx: Context, m: WidgetStore.Model, host: Host): View {
        val root = LinearLayout(ctx).apply {
            orientation = LinearLayout.VERTICAL
            setPadding(0, 0, 0, dp(ctx, 6f))
        }
        val tabBar = LinearLayout(ctx).apply { orientation = LinearLayout.HORIZONTAL }
        val hBar = HorizontalScrollView(ctx).apply { isHorizontalScrollBarEnabled = false }
        hBar.addView(tabBar)
        root.addView(hBar)
        root.addView(View(ctx).apply { setBackgroundColor(ctx.getColor(R.color.line)) },
            LinearLayout.LayoutParams.MATCH_PARENT, dp(ctx, 1f))
        val content = FrameLayout(ctx).apply {
            layoutParams = LinearLayout.LayoutParams(
                LinearLayout.LayoutParams.MATCH_PARENT, LinearLayout.LayoutParams.WRAP_CONTENT
            ).apply { topMargin = dp(ctx, 6f) }
        }
        root.addView(content)
        val tabViews = ArrayList<TextView>()
        val pageViews = ArrayList<Pair<View, String>>()
        WidgetStore.childrenOf(m.id).forEachIndexed { i, c ->
            val pageView = renderChildView(ctx, c, host)
            if (pageView != null) {
                content.addView(
                    pageView,
                    FrameLayout.LayoutParams(
                        FrameLayout.LayoutParams.MATCH_PARENT, FrameLayout.LayoutParams.WRAP_CONTENT
                    )
                )
                pageViews.add(pageView to c.id)
            }
            val tab = TextView(ctx).apply {
                text = c.title.ifEmpty { "页 ${i + 1}" }
                textSize = 14f
                gravity = Gravity.CENTER
                minimumHeight = dp(ctx, 46f)
                setPadding(dp(ctx, 12f), 0, dp(ctx, 12f), 0)
                isClickable = true
                isFocusable = true
                foreground = selectableForeground(ctx)
                setOnClickListener { WidgetStore.setStackIndex(m.id, i) }
            }
            tabBar.addView(tab)
            tabViews.add(tab)
        }
        fun update() {
            val idx = WidgetStore.stackIndex(m.id)
            tabViews.forEachIndexed { i, tv ->
                val active = i == idx
                tv.isSelected = active
                tv.setTextColor(ctx.getColor(if (active) R.color.widget_accent else R.color.ink_secondary))
                tv.setTypeface(Typeface.DEFAULT, if (active) Typeface.BOLD else Typeface.NORMAL)
                tv.background = if (active) AppCompatResources.getDrawable(ctx, R.drawable.bg_widget_tab) else null
            }
            // 脚本或网页切到屏幕外的页签时，把选中项完整滚入可见区。
            tabViews.getOrNull(idx)?.let { tab ->
                hBar.post {
                    if (tab.isSelected) {
                        val left = tab.left
                        val right = tab.right - hBar.width
                        if (left < hBar.scrollX) hBar.scrollTo(left, 0)
                        else if (right > hBar.scrollX) hBar.scrollTo(right, 0)
                    }
                }
            }
            pageViews.forEachIndexed { i, (v, pid) ->
                val node = WidgetStore.findNode(pid)
                val vis = node !is WidgetStore.Model || node.visible
                setStackVisible(v, i == idx, vis)
            }
        }
        fun apply() {
            update()
            applyCommon(ctx, host, m)
        }
        host.live(m.id) { apply() }
        apply()
        return root
    }

    private fun renderStacked(ctx: Context, m: WidgetStore.Model, host: Host): View {
        val frame = FrameLayout(ctx)
        val pageViews = ArrayList<Pair<View, String>>()
        for (c in WidgetStore.childrenOf(m.id)) {
            val v = renderChildView(ctx, c, host) ?: continue
            frame.addView(
                v, FrameLayout.LayoutParams(
                    FrameLayout.LayoutParams.MATCH_PARENT, FrameLayout.LayoutParams.WRAP_CONTENT
                )
            )
            pageViews.add(v to c.id)
        }
        fun update() {
            val idx = WidgetStore.stackIndex(m.id)
            pageViews.forEachIndexed { i, (v, pid) ->
                val node = WidgetStore.findNode(pid)
                val vis = node !is WidgetStore.Model || node.visible
                setStackVisible(v, i == idx, vis)
            }
        }
        fun apply() {
            update()
            applyCommon(ctx, host, m)
        }
        host.live(m.id) { apply() }
        apply()
        return frame
    }

    private fun renderSplitter(ctx: Context, m: WidgetStore.Model, host: Host): View {
        val vertical = m.orientation == WidgetStore.ORIENT_V
        val box = LinearLayout(ctx).apply {
            orientation = if (vertical) LinearLayout.VERTICAL else LinearLayout.HORIZONTAL
        }
        val spacing = dp(ctx, 6f)
        var index = 0
        for (c in WidgetStore.childrenOf(m.id)) {
            if (addChildToBox(
                    ctx, box, c, host, vertical = vertical,
                    spacingPx = spacing, isFirst = index == 0, defaultStretch = true
                )
            ) index++
        }
        fun apply() { applyCommon(ctx, host, m) }
        host.live(m.id) { apply() }
        apply()
        return box
    }
}