"""脚本执行器：由 Kotlin 的 MainActivity 调用 runner.run_file(path)。

职责：
  1. 让 cv2.imshow 报错（显示统一走 ansylab.display().show()），waitKey 变成空操作
  2. 把 stdout / stderr 接到 App 的日志窗口
  3. exec 用户脚本，并保证异常能显示出行号
  4. 同时把输出写一份到 files/logs/last_run.log
     （手机 logcat 有时是空的，只能靠这个文件把完整 traceback 拉出来）
"""

from contextlib import contextmanager
from importlib.machinery import FileFinder, SOURCE_SUFFIXES, SourceFileLoader
import io
import linecache
import os
import sys
import traceback

import cv2
from java import jclass

_Bridge = jclass("com.ansylab.vision.PyBridge")
_Log = jclass("android.util.Log")
_LOG_TAG = "ansylab-py"

_log_file = None


def _open_log_file():
    """每次运行覆盖写一份，路径 files/logs/last_run.log。"""
    try:
        base = _Bridge.appFilesDir()
        if not base:
            return None
        d = os.path.join(base, "logs")
        os.makedirs(d, exist_ok=True)
        return open(os.path.join(d, "last_run.log"), "w", encoding="utf-8", buffering=1)
    except BaseException:
        return None


class _Stream(io.TextIOBase):
    """把 print 的内容同时转发到 App 日志区、logcat 和文件。"""

    def __init__(self, target):
        super().__init__()
        self.target = target
        self.original = (sys.stdout, sys.stderr)
        if isinstance(sys.stdout, _Stream):
            self.original = sys.stdout.original
        #: 未成行的残余内容，等换行再一起发
        self._buf = ""

    def writable(self):
        return True

    def write(self, text):
        if not text:
            return 0
        # print(a, b) 会分多次 write（"a" / " " / "b" / "\n"），如果每次都直接
        # 落日志，一行输出会被拆成好几条、顺序还乱。这里按行缓冲，攒够一整行再发。
        try:
            self._buf += str(text)
            if "\n" in self._buf or "\r" in self._buf:
                parts = self._buf.replace("\r", "\n").split("\n")
                self._buf = parts.pop()
                for line in parts:
                    self._emit(line)
            elif len(self._buf) > 8192:   # 长时间不换行的进度输出，别无限攒
                self._emit(self._buf)
                self._buf = ""
        except BaseException:
            pass
        return len(text)

    def _emit(self, message):
        if not message:
            return
        try:
            _Bridge.log(message)
        except BaseException:
            pass
        try:
            _Log.i(_LOG_TAG, message)
        except BaseException:
            pass
        try:
            if self.target is not None:
                self.target.write(message + "\n")
        except BaseException:
            pass

    def flush(self):
        try:
            if self._buf:
                self._emit(self._buf)
                self._buf = ""
        except BaseException:
            pass
        try:
            if self.target is not None:
                self.target.flush()
        except BaseException:
            pass


def _patch_cv2():
    """显示不再走 cv2.imshow：调用时直接报错并给出用法提示。"""

    def imshow(*args, **kwargs):
        raise RuntimeError(
            "cv2.imshow 已不再支持，请改用 ansylab.display().show(frame)：\n"
            "    view = ansylab.display()\n"
            "    ...\n"
            "    view.show(frame)"
        )

    cv2.imshow = imshow
    cv2.namedWindow = lambda *args, **kwargs: None
    cv2.waitKey = lambda delay=0: -1
    cv2.destroyWindow = lambda *args, **kwargs: None
    cv2.destroyAllWindows = lambda *args, **kwargs: None


# 只隔离用户项目。标准库和应用自身的桥接模块始终从运行时加载。
_RUNTIME_NAMES = getattr(sys, "stdlib_module_names", frozenset()) | {
    "ansylab", "ansylab_web", "ansylab_speaker", "ansylab_microphone", "ansylab_bluetooth", "runner", "java", "android", "chaquopy", "cv2", "numpy",
}


class _ProjectSource(SourceFileLoader):
    def get_code(self, fullname):
        # 快速更新可能同时保持文件长度和秒级时间戳，不复用、也不写入项目的 pyc。
        linecache.cache.pop(self.path, None)
        return self.source_to_code(self.get_data(self.path), self.path)


class _ProjectPath(list):
    def __init__(self, root):
        # 通常由 ScriptQueue 串行执行。即使前次退出迟到，也不继承它的搜索路径。
        self.original = sys.path.original if isinstance(sys.path, _ProjectPath) else sys.path
        super().__init__([root, *self.original])


@contextmanager
def _project_imports(path, generation):
    root = os.path.dirname(os.path.abspath(path))
    folder = os.path.normcase(root)
    prefix = folder.rstrip(os.sep) + os.sep
    search = _ProjectPath(root)
    found = {}
    existing = set(sys.modules)

    def local(entry):
        if not isinstance(entry, str):
            return False
        name = os.path.normcase(os.path.abspath(entry))
        return name == folder or name.startswith(prefix)

    class ProjectFinder(FileFinder):
        def find_spec(self, fullname, target=None):
            if fullname.partition(".")[0] in _RUNTIME_NAMES:
                return None
            spec = super().find_spec(fullname, target)
            if spec is not None:
                found[fullname] = spec
            return spec

    def hook(entry):
        if not local(entry):
            raise ImportError
        return ProjectFinder(entry, (_ProjectSource, SOURCE_SUFFIXES))

    cache = sys.path_importer_cache
    for entry in tuple(cache):
        if local(entry):
            cache.pop(entry, None)
    linecache.cache.pop(path, None)
    sys.path_hooks.insert(0, hook)
    sys.path = search
    try:
        yield
    finally:
        if sys.path is search or int(_Bridge.sessionGen()) == generation:
            sys.path = search.original
        if hook in sys.path_hooks:
            sys.path_hooks.remove(hook)
        for entry, finder in list(cache.items()):
            if isinstance(finder, ProjectFinder):
                cache.pop(entry, None)
        # 只移除本次加载的模块。命名空间包的 spec 由 PathFinder 合并生成。
        for name, spec in found.items():
            module = sys.modules.get(name)
            current = getattr(module, "__spec__", None)
            if current is spec or (spec.loader is None and current and current.origin is None):
                sys.modules.pop(name, None)
        # spec_from_file_location 和手动设置的模块别名可能绕开 ProjectFinder。
        # 仅清理本次新增的项目源码，保留已有缓存、系统依赖和原生扩展。
        for name in set(sys.modules).difference(existing):
            if not isinstance(name, str) or name.partition(".")[0] in _RUNTIME_NAMES:
                continue
            module = sys.modules.get(name)
            if type(module) is not type(sys):
                continue
            loader = vars(module).get("__loader__")
            if isinstance(loader, SourceFileLoader) and local(loader.path) and sys.modules.get(name) is module:
                sys.modules.pop(name, None)


def run_file(path, generation=None):
    global _log_file
    gen = int(_Bridge.sessionGen() if generation is None else generation)
    if _Bridge.shouldStop() or int(_Bridge.sessionGen()) != gen:
        return
    _patch_cv2()
    _log_file = _open_log_file()
    stream = _Stream(_log_file)
    sys.stdout = stream
    sys.stderr = stream

    try:
        import ansylab

        ansylab._bind_session(gen)
        ansylab._check_stop()
        # 入口目录与项目导入路径一致，脚本可自行修改 sys.path 而不改变资源根目录。
        ansylab._script_dir = os.path.dirname(os.path.abspath(path))
        ansylab._autostart_web()      # 设置里开了「网页控制」就自动起服务
        ansylab.log("[py] 开始执行 " + str(path))
        with open(path, encoding="utf-8-sig") as f:
            source = f.read()

        code = compile(source, path, "exec")
        globs = {"__name__": "__main__", "__file__": path}
        ansylab._check_stop()
        with _project_imports(path, gen):
            exec(code, globs)

    except KeyboardInterrupt:
        print("[py] 已被停止")
    except BaseException:
        traceback.print_exc()
        # 把错误摘要顶到界面，不用连电脑也能看到原因
        try:
            import traceback as _tb
            text = "".join(_tb.format_exception(*sys.exc_info()))
            if int(_Bridge.sessionGen()) == gen and not _Bridge.shouldStop():
                _Bridge.scriptError(text.strip())
        except BaseException:
            pass
    finally:
        try:
            # 只有当自己还是「当前会话」时才关相机。
            # 快速开关时旧脚本会比新会话晚退出，若无条件 stopCamera，
            # 会把新会话的相机一起关掉 —— 新脚本随即读不到帧、打印「脚本结束」。
            if int(_Bridge.sessionGen()) == gen:
                # 先停网页服务，再统一释放：YOLO 会话 / 串口 / IMU / 相机
                import ansylab as _ansylab
                try:
                    _ansylab._shutdown_web()
                finally:
                    _ansylab._close_all()
        finally:
            # 每个执行器只关闭自己的文件，迟到的清理不能重定向新脚本的输出。
            stream.flush()
            current = int(_Bridge.sessionGen()) == gen
            if current or sys.stdout is stream:
                sys.stdout = stream.original[0]
            if current or sys.stderr is stream:
                sys.stderr = stream.original[1]
            if _log_file is stream.target:
                _log_file = None
            if stream.target is not None:
                stream.target.close()
