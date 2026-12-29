package com.ansylab.vision

import android.graphics.BitmapFactory
import android.net.Uri
import android.os.Bundle
import android.view.LayoutInflater
import android.view.MotionEvent
import android.view.View
import android.view.ViewGroup
import android.widget.ImageView
import android.widget.TextView
import android.widget.Toast
import androidx.activity.result.contract.ActivityResultContracts
import androidx.appcompat.app.AlertDialog
import androidx.core.view.ViewCompat
import androidx.fragment.app.Fragment
import androidx.recyclerview.widget.GridLayoutManager
import androidx.recyclerview.widget.ItemTouchHelper
import androidx.recyclerview.widget.RecyclerView
import com.ansylab.vision.databinding.FragmentHomeBinding
import java.util.concurrent.ExecutorService
import java.util.concurrent.Executors
import java.util.concurrent.Future

/**
 * 主页：4 列图标网格。
 *
 * 每个图标对应 files/apps/ 下的一个文件夹，文件夹名就是程序名。
 * 右上角「+」支持两种导入：项目文件夹 / 项目压缩包。
 * 长按由系统识别，拖动排序同时进入「卸载模式」，图标右上角出现 ×。
 */
class HomeFragment : Fragment() {

    private var _binding: FragmentHomeBinding? = null
    private val binding get() = _binding!!

    private lateinit var adapter: AppGridAdapter
    private lateinit var worker: ExecutorService
    private lateinit var reloads: HomeReload
    private var dragHelper: ItemTouchHelper? = null
    private var importedName: String? = null

    /** 卸载模式：每个图标右上角显示 ×。 */
    private var selectMode = false

    /** 拖拽排序：长按起拖、松手保存顺序。 */
    private val dragCallback = object :
        ItemTouchHelper.SimpleCallback(
            ItemTouchHelper.UP or ItemTouchHelper.DOWN or
                ItemTouchHelper.START or ItemTouchHelper.END,
            0
        ) {

        override fun onMove(
            rv: RecyclerView,
            holder: RecyclerView.ViewHolder,
            target: RecyclerView.ViewHolder
        ): Boolean = adapter.moveItem(holder.bindingAdapterPosition, target.bindingAdapterPosition)

        override fun onSwiped(holder: RecyclerView.ViewHolder, direction: Int) = Unit

        override fun isLongPressDragEnabled(): Boolean = true

        override fun onSelectedChanged(viewHolder: RecyclerView.ViewHolder?, actionState: Int) {
            super.onSelectedChanged(viewHolder, actionState)
            if (actionState == ItemTouchHelper.ACTION_STATE_DRAG) {
                reloads.beginDrag()
                viewHolder?.itemView?.let {
                    // 长按后直接抬手也应停留在选择模式，不能再派发一次单击。
                    it.findViewById<View>(R.id.appCell).isPressed = false
                    it.alpha = 0.85f
                    it.scaleX = 1.06f
                    it.scaleY = 1.06f
                    it.elevation = 12f * resources.displayMetrics.density
                    it.performHapticFeedback(android.view.HapticFeedbackConstants.LONG_PRESS)
                }
                // 拖动中不能整表刷新（会打断 ItemTouchHelper），
                // 只改标志并把已绑定 holder 的 × 直接显示出来。
                // 注意 fragment 自己的 selectMode 也要置上，否则空白处点击不会退出。
                setSelectMode(true)
            }
        }

        override fun clearView(rv: RecyclerView, viewHolder: RecyclerView.ViewHolder) {
            super.clearView(rv, viewHolder)
            viewHolder.itemView.alpha = 1f
            viewHolder.itemView.scaleX = 1f
            viewHolder.itemView.scaleY = 1f
            viewHolder.itemView.elevation = 0f
            // 松手：把当前顺序存下来，下次进来保持一致
            if (_binding?.appGrid !== rv) return
            Storage.setAppOrder(rv.context, adapter.names())
            if (reloads.finishDrag()) reload()
        }
    }

    private val pickFolder =
        registerForActivityResult(ActivityResultContracts.OpenDocumentTree()) { uri: Uri? ->
            if (uri != null) importFolder(uri)
        }

    private val pickZip =
        registerForActivityResult(ActivityResultContracts.OpenDocument()) { uri: Uri? ->
            if (uri != null) importZip(uri)
        }

    override fun onCreateView(
        inflater: LayoutInflater,
        container: ViewGroup?,
        savedInstanceState: Bundle?
    ): View {
        _binding = FragmentHomeBinding.inflate(inflater, container, false)
        return binding.root
    }

    override fun onViewCreated(view: View, savedInstanceState: Bundle?) {
        worker = Executors.newSingleThreadExecutor { task -> Thread(task, "ansylab-home") }
        reloads = HomeReload()
        adapter = AppGridAdapter(worker, { selectMode }, { app ->
            if (selectMode) exitSelectMode() else (activity as? MainActivity)?.openApp(app)
        }, ::confirmRemove)
        binding.appGrid.layoutManager = GridLayoutManager(requireContext(), COLUMNS)
        binding.appGrid.adapter = adapter
        binding.btnImport.setOnClickListener { showImportMenu() }

        // 卸载模式下「点任意位置」都退出：
        //   - 根布局覆盖标题栏和四周空白
        //   - RecyclerView 自己会吃掉触摸，所以单独监听「点在空白处」
        // 注册顺序有意义：RecyclerView 会依次询问 OnItemTouchListener，
        // ItemTouchHelper 会先拦截事件，排在它后面的监听器收不到点击，
        // 所以空白点击的监听必须在 attach ItemTouchHelper 之前注册。
        binding.root.setOnClickListener { exitSelectMode() }
        binding.appGrid.addOnItemTouchListener(
            object : RecyclerView.SimpleOnItemTouchListener() {
                override fun onInterceptTouchEvent(rv: RecyclerView, e: MotionEvent): Boolean {
                    if (selectMode && e.actionMasked == MotionEvent.ACTION_DOWN &&
                        rv.findChildViewUnder(e.x, e.y) == null
                    ) {
                        exitSelectMode()
                    }
                    return false
                }
            }
        )

        // 长按图标 → 浮起可拖动；拖动时顺带进入卸载模式（显示 ×），
        // 松手后停在卸载模式，点空白处退出。
        dragHelper = ItemTouchHelper(dragCallback).apply { attachToRecyclerView(binding.appGrid) }
        // 初次进入由 onResume 统一加载，避免连续枚举文件夹和重复绑定图标。
    }

    override fun onResume() {
        super.onResume()
        reload()
    }

    // ---------------------------------------------------------------- 导入菜单

    private fun showImportMenu() {
        exitSelectMode()   // 点「+」也算点了别处
        // 系统弹出的列表菜单：宽度按文字自适应。
        // PopupMenu 没有偏移接口（宽菜单会一直顶到屏幕右边），所以用同样属于
        // 系统控件的 ListPopupWindow：右对齐 + 往左让 20dp，不贴边。
        val items = arrayOf(
                getString(R.string.import_folder),
                getString(R.string.import_zip)
            )
        val popup = android.widget.ListPopupWindow(requireContext())
        popup.anchorView = binding.btnImport
        // 宽度按最长的一条文字测量（WRAP_CONTENT 会被锚点宽度限制成一条窄条）
        val textView = android.widget.TextView(requireContext())
        textView.textSize = 16f
        val textWidth = items.maxOf { textView.paint.measureText(it).toInt() }
        popup.width = textWidth + dp(48)
        popup.isModal = true
        popup.setDropDownGravity(android.view.Gravity.END)
        popup.horizontalOffset = -dp(12)
        popup.verticalOffset = dp(2)
        popup.setAdapter(
            android.widget.ArrayAdapter(
                requireContext(),
                android.R.layout.simple_list_item_1,
                items
            )
        )
        popup.setOnItemClickListener { _, _, position, _ ->
            popup.dismiss()
            when (position) {
                0 -> pickFolder.launch(null)
                1 -> pickZip.launch(arrayOf("application/zip", "application/x-zip-compressed", "*/*"))
            }
        }
        popup.show()
    }

    private fun dp(v: Int): Int = (v * resources.displayMetrics.density).toInt()

    private fun importFolder(uri: Uri) {
        try {
            requireContext().contentResolver.takePersistableUriPermission(
                uri, android.content.Intent.FLAG_GRANT_READ_URI_PERMISSION
            )
        } catch (_: Throwable) {
            // 不是所有 provider 都支持持久授权，失败不影响本次拷贝
        }
        importProgram(uri, folder = true)
    }

    private fun importZip(uri: Uri) {
        importProgram(uri, folder = false)
    }

    private var conflictDialog: AlertDialog? = null

    private fun importProgram(uri: Uri, folder: Boolean, replace: String? = null, copy: Boolean = false) {
        val host = activity as? MainActivity ?: return
        val context = host.applicationContext
        binding.btnImport.isEnabled = false
        host.changeApps({
            AppRepository.importSelection(context, uri, folder, replace, copy)
        }) { result ->
            val b = _binding ?: return@changeApps
            b.btnImport.isEnabled = true
            val reason = when (val error = result.exceptionOrNull()) {
                is AppInstaller.NameConflict -> {
                    conflictDialog = AlertDialog.Builder(requireContext())
                        .setTitle(getString(R.string.import_conflict_title, error.appName))
                        .setMessage(R.string.import_conflict_body)
                        .setPositiveButton(R.string.import_update) { _, _ ->
                            importProgram(uri, folder, replace = error.appName)
                        }
                        .setNeutralButton(R.string.import_copy) { _, _ ->
                            importProgram(uri, folder, copy = true)
                        }
                        .setNegativeButton(R.string.cancel, null)
                        .show()
                    return@changeApps
                }
                is java.util.zip.ZipException -> getString(R.string.unzip_failed, error.message.orEmpty())
                null -> getString(if (folder) R.string.no_py_in_folder else R.string.no_app_in_zip)
                else -> error.message ?: error.javaClass.simpleName
            }
            finishImport(result.getOrNull(), reason)
        }
    }

    private fun finishImport(app: AppEntry?, errorMessage: String) {
        if (app == null) {
            Toast.makeText(requireContext(), getString(R.string.import_failed, errorMessage), Toast.LENGTH_SHORT).show()
            return
        }
        importedName = app.name
        reload()
        Toast.makeText(requireContext(), getString(R.string.imported, app.name), Toast.LENGTH_SHORT).show()
    }

    // ---------------------------------------------------------------- 卸载

    private fun setSelectMode(on: Boolean) {
        if (selectMode == on) return
        selectMode = on
        val grid = _binding?.appGrid ?: return
        for (i in 0 until grid.childCount) {
            val holder = grid.getChildViewHolder(grid.getChildAt(i)) as? AppGridAdapter.Holder
            holder?.showBadge(on)
        }
    }

    private fun exitSelectMode() = setSelectMode(false)

    private fun confirmRemove(app: AppEntry) {
        AlertDialog.Builder(requireContext())
            .setTitle(getString(R.string.remove_title, app.name))
            .setMessage(getString(R.string.remove_message))
            .setNegativeButton(getString(R.string.cancel), null)
            .setPositiveButton(getString(R.string.remove)) { _, _ ->
                val host = activity as? MainActivity ?: return@setPositiveButton
                host.changeApps({ AppRepository.delete(host.applicationContext, app.name) }) { result ->
                    if (_binding == null) return@changeApps
                    val text = if (result.getOrDefault(false)) {
                        reload()
                        getString(R.string.removed, app.name)
                    } else getString(R.string.remove_failed)
                    Toast.makeText(requireContext(), text, Toast.LENGTH_SHORT).show()
                }
            }
            .show()
    }

    fun reload() {
        val page = _binding ?: return
        val token = reloads.request() ?: return
        val ctx = page.root.context.applicationContext
        worker.execute {
            val apps = AppRepository.list(ctx).map { HomeTile(it) }
            ctx.mainExecutor.execute update@{
                if (_binding !== page || !reloads.accept(token)) return@update
                adapter.submit(apps, importedName)
                importedName = null
                page.emptyHint.visibility = if (apps.isEmpty()) View.VISIBLE else View.GONE
                page.appGrid.visibility = if (apps.isEmpty()) View.GONE else View.VISIBLE
                if (apps.isEmpty()) exitSelectMode()
            }
        }
    }

    override fun onDestroyView() {
        conflictDialog?.dismiss()
        conflictDialog = null
        dragHelper?.attachToRecyclerView(null)
        dragHelper = null
        binding.appGrid.adapter = null
        worker.shutdownNow()
        super.onDestroyView()
        _binding = null
    }

    companion object {
        private const val COLUMNS = 4

        private class AppGridAdapter(
            private val worker: ExecutorService,
            private val selecting: () -> Boolean,
            private val onClick: (AppEntry) -> Unit,
            private val onRemove: (AppEntry) -> Unit
        ) : RecyclerView.Adapter<AppGridAdapter.Holder>() {

            private val items = HomeGrid()

            fun submit(list: List<HomeTile>, imported: String?) {
                items.replace(list, imported)?.dispatchUpdatesTo(this)
            }

            /** 拖动排序：交换两项。 */
            fun moveItem(from: Int, to: Int): Boolean {
                if (!items.move(from, to)) return false
                notifyItemMoved(from, to)
                return true
            }

            fun names(): List<String> = items.names()

            override fun onCreateViewHolder(parent: ViewGroup, viewType: Int): Holder {
                val v = LayoutInflater.from(parent.context)
                    .inflate(R.layout.item_app, parent, false)
                return Holder(v, onClick, onRemove)
            }

            override fun onBindViewHolder(holder: Holder, position: Int) {
                holder.bind(items[position], selecting(), worker)
            }

            override fun onViewAttachedToWindow(holder: Holder) {
                // 缓存中的 holder 重新上屏时可能不会再次 bind。
                holder.showBadge(selecting())
            }

            override fun onViewRecycled(holder: Holder) {
                holder.recycle()
            }

            override fun getItemCount(): Int = items.size

            class Holder(
                view: View,
                onClick: (AppEntry) -> Unit,
                onRemove: (AppEntry) -> Unit
            ) : RecyclerView.ViewHolder(view) {
                private val cell: View = view.findViewById(R.id.appCell)
                private val icon: ImageView = view.findViewById(R.id.appIcon)
                private val name: TextView = view.findViewById(R.id.appName)
                private val badge: ImageView = view.findViewById(R.id.removeBadge)
                private var bound: HomeTile? = null
                private var task: Future<*>? = null

                init {
                    cell.setOnClickListener { bound?.app?.let(onClick) }
                    badge.setOnClickListener { bound?.app?.let(onRemove) }
                    // 普通点击交给 View，长按由 ItemTouchHelper 处理。读屏用户可直接打开同一确认框。
                    ViewCompat.addAccessibilityAction(cell, view.context.getString(R.string.remove_app)) { _, _ ->
                        val app = bound?.app ?: return@addAccessibilityAction false
                        onRemove(app)
                        true
                    }
                }

                fun showBadge(on: Boolean) {
                    badge.visibility = if (on) View.VISIBLE else View.GONE
                }

                fun bind(tile: HomeTile, selectMode: Boolean, worker: ExecutorService) {
                    recycle()
                    bound = tile
                    name.text = tile.app.name
                    badge.contentDescription = itemView.context.getString(R.string.remove_title, tile.app.name)
                    showBadge(selectMode)
                    val path = tile.app.icon?.absolutePath ?: return
                    val size = icon.layoutParams.width
                    val main = itemView.context.mainExecutor
                    task = worker.submit {
                        val opts = BitmapFactory.Options().apply { inJustDecodeBounds = true }
                        BitmapFactory.decodeFile(path, opts)
                        if (opts.outWidth <= 0 || opts.outHeight <= 0) return@submit
                        opts.inSampleSize = iconSampleSize(opts.outWidth, opts.outHeight, size)
                        opts.inJustDecodeBounds = false
                        val bmp = BitmapFactory.decodeFile(path, opts) ?: return@submit
                        main.execute {
                            // 旧图标解码期间，网格可能已复用此 holder 或覆盖安装了同名程序。
                            if (bound === tile) icon.setImageBitmap(bmp)
                        }
                    }
                }

                fun recycle() {
                    task?.cancel(false)
                    task = null
                    bound = null
                    icon.setImageResource(R.drawable.ic_app_default)
                }
            }
        }
    }
}
