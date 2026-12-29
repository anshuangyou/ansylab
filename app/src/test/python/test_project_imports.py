"""Exercise project imports in the embedded runner without Android, NumPy or OpenCV."""

import importlib.util
import os
from pathlib import Path
import py_compile
import sys
import tempfile
import types
import unittest
from unittest.mock import Mock, patch


SOURCE = Path(__file__).resolve().parents[2] / "main/python/runner.py"


class ProjectImportTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.project = self.root / "first"
        self.bridge = Mock()
        self.bridge.appFilesDir.return_value = temp.name
        self.bridge.shouldStop.return_value = False
        self.bridge.sessionGen.return_value = 1
        self.app = Mock()
        self.app.results = []
        java = types.ModuleType("java")
        java.jclass = lambda name: self.bridge
        modules = patch.dict(sys.modules, {"java": java, "cv2": Mock(), "ansylab": self.app})
        modules.start()
        self.addCleanup(modules.stop)
        spec = importlib.util.spec_from_file_location("runner", SOURCE)
        self.runner = importlib.util.module_from_spec(spec)
        sys.modules["runner"] = self.runner
        spec.loader.exec_module(self.runner)
        self.path = sys.path
        self.hooks = list(sys.path_hooks)
        self.addCleanup(setattr, sys, "path", self.path)

    def write(self, name, source):
        path = self.project / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(source, encoding="utf-8")
        return path

    def execute(self, source, error=None):
        self.bridge.scriptError.reset_mock()
        self.runner.run_file(str(self.write("main.py", source)))
        if error is None:
            self.bridge.scriptError.assert_not_called()
        else:
            self.bridge.scriptError.assert_called_once()
            self.assertIn(error, self.bridge.scriptError.call_args.args[0])
        self.assertIs(sys.path, self.path)
        self.assertEqual(sys.path_hooks, self.hooks)
        self.assertFalse(any(str(k).startswith(str(self.project))
                             for k in sys.path_importer_cache))

    def test_utf8_bom_in_entry_and_imported_module(self):
        self.write("trial_helper.py", "\ufefflabel = '温度'\n")
        self.execute("\ufeffimport trial_helper, ansylab\nansylab.results.append(trial_helper.label)\n")
        self.assertEqual(self.app.results, ["温度"])

    def test_nested_packages_and_same_names_in_two_projects(self):
        source = ("import ansylab, sys\nfrom trial_helper import label\n"
                  "from trial_pkg import answer\n"
                  "ansylab.results.append((label, answer, sys.path[0]))\n")
        for name in ("first", "second", "first"):
            self.project = self.root / name
            self.write("trial_helper.py", "label = %r\n" % name)
            self.write("trial_pkg/__init__.py", "from .inner.answer import answer\n")
            self.write("trial_pkg/inner/__init__.py", "")
            self.write("trial_pkg/inner/answer.py", "answer = %r\n" % name)
            self.execute(source)
            self.assertEqual(self.app.results[-1], (name, name, str(self.project)))
            for key in ("trial_helper", "trial_pkg", "trial_pkg.inner", "trial_pkg.inner.answer"):
                self.assertNotIn(key, sys.modules)
        self.assertFalse(list(self.root.rglob("*.pyc")))

    def test_namespace_package_and_local_priority_over_other_directories(self):
        external = self.root / "other"
        external.mkdir()
        (external / "trial_helper.py").write_text("value = 'other'\n", encoding="utf-8")
        self.write("trial_helper.py", "value = 'local'\n")
        self.write("trial_namespace/child.py", "from trial_helper import value\n")
        self.path = sys.path = [str(external), *self.path]
        self.execute("from trial_namespace.child import value\nassert value == 'local'\n")
        self.assertNotIn("trial_namespace", sys.modules)
        self.assertNotIn("trial_namespace.child", sys.modules)
        self.assertNotIn("trial_helper", sys.modules)

    def test_old_timestamp_bytecode_does_not_survive_equal_size_edit(self):
        path = self.write("trial_helper.py", "value = 1\n")
        timestamp = path.stat().st_mtime_ns
        py_compile.compile(str(path), doraise=True,
                           invalidation_mode=py_compile.PycInvalidationMode.TIMESTAMP)
        self.execute("import trial_helper\nassert trial_helper.value == 1\n")
        self.write("trial_helper.py", "value = 2\n")
        os.utime(path, ns=(timestamp, timestamp))
        self.execute("import trial_helper\nassert trial_helper.value == 2\n")

    def test_errors_and_cancellation_restore_import_state(self):
        self.write("trial_helper.py", "value = 1\n")
        for failure, error in (("ValueError('broken')", "ValueError: broken"),
                               ("KeyboardInterrupt()", None)):
            self.execute("import trial_helper, sys\nsys.path = ['unrelated']\n"
                         "raise " + failure + "\n", error)
            self.assertNotIn("trial_helper", sys.modules)
        self.write("trial_helper.py", "raise RuntimeError('during import')\n")
        self.execute("import trial_helper\n", "RuntimeError: during import")
        self.assertNotIn("trial_helper", sys.modules)

    def test_runtime_and_standard_library_are_not_shadowed(self):
        for name in ("runner", "ansylab", "java", "cv2", "fractions", "sys"):
            self.write(name + ".py", "raise RuntimeError('wrong module')\n")
        sys.modules.pop("fractions", None)
        self.execute("import sys, fractions, runner, ansylab, java, cv2\n"
                     "ansylab.results.append(str(fractions.Fraction(1, 3)))\n")
        self.assertEqual(self.app.results, ["1/3"])
        self.assertIs(sys.modules["runner"], self.runner)
        self.assertIs(sys.modules["ansylab"], self.app)
        self.assertIn("fractions", sys.modules)

    def test_direct_source_load_and_alias_do_not_leak_into_next_project(self):
        self.write("trial_helper.py", "value = 'first'\n")
        self.execute(
            "import importlib.util, os, sys\n"
            "src = os.path.join(os.path.dirname(__file__), 'trial_helper.py')\n"
            "spec = importlib.util.spec_from_file_location('trial_helper', src)\n"
            "module = importlib.util.module_from_spec(spec)\n"
            "sys.modules['trial_helper'] = sys.modules['trial_alias'] = module\n"
            "spec.loader.exec_module(module)\n"
        )
        self.project = self.root / "second"
        self.write("trial_helper.py", "value = 'second'\n")
        self.execute("import trial_helper, ansylab\nansylab.results.append(trial_helper.value)\n")
        self.assertEqual(self.app.results, ["second"])
        self.assertNotIn("trial_helper", sys.modules)
        self.assertNotIn("trial_alias", sys.modules)

    def test_preloaded_modules_and_foreign_sources_remain_available(self):
        existing = types.ModuleType("trial_shared")
        existing.__file__ = str(self.write("trial_shared.py", "value = 1\n"))
        sys.modules["trial_shared"] = existing
        self.execute(
            "import sys, types\n"
            "for key, path in [('trial_foreign', '/other/site.py'), ('trial_native', __file__ + '.so')]:\n"
            "    m = sys.modules[key] = types.ModuleType(key)\n"
            "    m.__file__ = path\n"
        )
        self.assertIs(sys.modules["trial_shared"], existing)
        self.assertIn("trial_foreign", sys.modules)
        self.assertIn("trial_native", sys.modules)


if __name__ == "__main__":
    unittest.main()
