package com.ansylab.vision

import android.graphics.Bitmap
import android.os.Bundle
import android.view.LayoutInflater
import android.view.View
import android.view.ViewGroup
import androidx.activity.OnBackPressedCallback
import androidx.fragment.app.Fragment
import com.ansylab.vision.databinding.FragmentAppBinding

/**
 * 程序页：顶栏 + 一个由布局树生成的内容区。
 *
 * 页面不再分「固定区 / 折叠区」：所有控件（包括视频显示）都由 Python 通过
 * QVBoxLayout / QHBoxLayout / QGridLayout / QFormLayout 等布局组织，
 * 模型存在 [WidgetStore]，这里用 [WidgetViews] 把整棵树渲染出来。
 */
class AppFragment : Fragment(), DisplaySink, WidgetViews.Host {

    private var _binding: FragmentAppBinding? = null
    private val binding get() = _binding!!

    private var appName: String? = null

    /** 当前页面显示的程序名（MainActivity 防重复打开用）。 */
    val currentAppName: String? get() = appName
    private var scriptPath: String? = null
    val currentScriptPath: String? get() = scriptPath

    private var backCallback: OnBackPressedCallback? = null

    /** 本次页面会话的令牌（MainActivity 分配）。 */
    private var myToken = -1

    /** 防止 onStart 连续触发导致同一个脚本被启动两次（会加载两份模型）。 */
    private var launchPending = false

    /** 节点 id → 当前渲染出的视图。 */
    private val views = HashMap<String, View>()

    /** 节点 id → 属性变化时的就地刷新回调。 */
    private val liveUpdaters = HashMap<String, () -> Unit>()

    /** 当前视频控件对应的预览视图（全局最多一个 display）。 */
    private var displayView: FramePreviewView? = null

    // 回调用字段持有，卸载时按身份判断再清空：
    // 否则旧页面 onStop 会清掉新页面刚装上的回调，控件会显示不出来。
    // 同一次脚本建界面会连续添加许多节点，每个显示周期只重建一次。
    private var renderPending = false
    private val renderTask = Runnable {
        renderPending = false
        if (launchPending) renderAll()
    }
    private val onWidgetsChanged: () -> Unit = {
        val root = _binding?.root
        if (root != null && !renderPending) {
            renderPending = true
            root.postOnAnimation(renderTask)
        }
    }
    private val onLiveChanged: (String) -> Unit = { id -> liveUpdaters[id]?.invoke() }

    private var rendering = false

    override fun onCreateView(
        inflater: LayoutInflater,
        container: ViewGroup?,
        savedInstanceState: Bundle?
    ): View {
        _binding = FragmentAppBinding.inflate(inflater, container, false)
        return binding.root
    }

    override fun onViewCreated(view: View, savedInstanceState: Bundle?) {
        appName = arguments?.getString(ARG_APP)
        scriptPath = arguments?.getString(ARG_SCRIPT)

        val app = appName?.let { AppRepository.find(requireContext(), it) }
        binding.appTitle.text = app?.name ?: scriptPath?.substringAfterLast('/') ?: getString(R.string.program)

        binding.btnBack.setOnClickListener { (activity as? MainActivity)?.showHome() }
    }

    /** 脚本抛异常时，把摘要显示在页面顶部。 */
    fun showScriptError(text: String) {
        val b = _binding ?: return
        val lines = text.lines().filter { it.isNotBlank() }
        val summary = lines.takeLast(3).joinToString("\n")
        b.errorBanner.visibility = View.VISIBLE
        b.errorBanner.text = summary
    }

    override fun onStart() {
        super.onStart()
        val activity = activity as? MainActivity ?: return

        if (launchPending) {
            // onStart 被连续调用（视图重建等）：不要重复启动脚本
            return
        }
        launchPending = true

        // 系统返回键：回到主页，而不是直接退出 App
        backCallback = object : OnBackPressedCallback(true) {
            override fun handleOnBackPressed() {
                activity.showHome()
            }
        }.also { activity.onBackPressedDispatcher.addCallback(this, it) }

        val app = appName?.let { AppRepository.find(requireContext(), it) }
        // 进入程序页一律自动运行
        // 记住本次会话令牌，onStop 时带回去：旧页面迟到的 stop 会被忽略
        myToken = activity.startApp(app, scriptPath)
    }

    /** 旧脚本及其缓冲全部退出后才把回调交给新页面。 */
    fun onScriptReady() {
        val b = _binding ?: return
        b.errorBanner.visibility = View.GONE
        WidgetStore.clear()
        WidgetStore.onChanged = onWidgetsChanged
        WidgetStore.onLiveChanged = onLiveChanged
        renderAll()
        (activity as? MainActivity)?.registerSink(this)
    }

    override fun onStop() {
        super.onStop()
        launchPending = false
        _binding?.root?.removeCallbacks(renderTask)
        renderPending = false
        backCallback?.remove()
        backCallback = null
        if (WidgetStore.onChanged === onWidgetsChanged) WidgetStore.onChanged = null
        if (WidgetStore.onLiveChanged === onLiveChanged) WidgetStore.onLiveChanged = null
        views.clear()
        liveUpdaters.clear()
        displayView?.clearFrame()
        displayView = null
        (activity as? MainActivity)?.let {
            it.unregisterSink(this)
            it.stopApp(myToken)
        }
    }

    // ---------------------------------------------------------------- 渲染

    /** 整棵树重建（结构变化时）。控件数量有限，重建比 diff 简单可靠。 */
    private fun renderAll() {
        val b = _binding ?: return
        if (rendering) return
        rendering = true
        try {
            val scrollY = b.contentScroll.scrollY
            val previous = displayView
            val previousId = if (previous != null) views.entries.firstOrNull { it.value === previous }?.key else null
            views.clear()
            liveUpdaters.clear()
            displayView = null
            b.contentRoot.removeAllViews()
            val tree = WidgetViews.build(requireContext(), this)
            if (previous != null && previousId != null && views[previousId] === displayView) {
                displayView?.restoreFrame(previous)
            }
            b.contentRoot.addView(
                tree,
                android.widget.LinearLayout.LayoutParams(
                    android.widget.LinearLayout.LayoutParams.MATCH_PARENT,
                    android.widget.LinearLayout.LayoutParams.MATCH_PARENT
                )
            )
            if (scrollY > 0) b.contentScroll.post { b.contentScroll.scrollTo(0, scrollY) }
        } finally {
            rendering = false
        }
    }

    // ------------------------------------------------------------ WidgetViews.Host

    override fun live(id: String, updater: () -> Unit) {
        liveUpdaters[id] = updater
    }

    override fun viewOf(id: String): View? = views[id]

    override fun registerView(id: String, view: View) {
        views[id] = view
    }

    override fun setDisplayView(view: FramePreviewView?) {
        // 重建过程中可能创建新的 display 视图；旧视图马上被移除。
        // 缩放方式由 VideoWidget 自身决定（默认完整显示不裁剪），这里不再读全局设置。
        if (view == null) {
            displayView?.clearFrame()
            displayView = null
        } else {
            displayView = view
        }
    }

    // ------------------------------------------------------------ DisplaySink

    override fun onDisplayReady(width: Int, height: Int) {
        // 显示视图由布局决定大小与缩放，无需额外处理。
    }

    override fun onFrame(bitmap: Bitmap) {
        // 一次性图像可能先于下一轮布局到达，先兑现已排队的结构更新。
        if (renderPending) {
            _binding?.root?.removeCallbacks(renderTask)
            renderTask.run()
        }
        displayView?.showFrame(bitmap)
    }

    override fun onLog(line: String) {
        val b = _binding ?: return
        b.statusLine.text = line
    }

    override fun onDestroyView() {
        super.onDestroyView()
        _binding = null
    }

    companion object {
        private const val ARG_APP = "app"
        private const val ARG_SCRIPT = "script"

        fun newInstance(appName: String?, scriptPath: String?): AppFragment {
            val f = AppFragment()
            f.arguments = Bundle().apply {
                putString(ARG_APP, appName)
                putString(ARG_SCRIPT, scriptPath)
            }
            return f
        }
    }
}