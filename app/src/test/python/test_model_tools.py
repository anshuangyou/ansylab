"""Offline checks for the desktop conversion tools. Only the standard library is needed."""

from contextlib import redirect_stdout
import importlib.util
from io import StringIO
import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch


ROOT = Path(__file__).resolve().parents[4]


def tool(relative_path):
    path = ROOT / "tools" / relative_path
    spec = importlib.util.spec_from_file_location(path.stem, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def cli(module, *args):
    text = StringIO()
    with patch.object(sys, "argv", [module.__file__, *map(str, args)]), redirect_stdout(text):
        code = module.main()
    return code, text.getvalue()


class ModelToolTest(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.weights = Path(tmp.name) / "demo.pt"
        self.convert = tool("model_convert/convert.py")
        self.convert._require = Mock()
        self.convert.export = Mock(return_value=str(self.weights.with_suffix(".onnx")))
        self.convert.inspect = Mock(return_value={"ok": True, "in_shape": [1, 3, 4, 4]})
        self.session = Mock()
        self.session.get_inputs.return_value = [SimpleNamespace(name="images")]
        self.session.run.return_value = [SimpleNamespace(shape=(1, 5, 1))]
        self.modules = {
            "numpy": Mock(),
            "onnxruntime": SimpleNamespace(InferenceSession=Mock(return_value=self.session)),
        }

    def invoke(self, *args):
        with patch.dict(sys.modules, self.modules):
            return cli(self.convert, self.weights, *args)

    def test_cpu_failure_is_not_reported_as_success(self):
        self.session.run.side_effect = RuntimeError("unsupported operator")
        rc, output = self.invoke()
        self.assertEqual(rc, 2)
        self.assertIn("unsupported operator", output)
        self.assertIn("CPU 试跑失败", output)
        self.assertNotIn("ansylab.probe_model(", output)

    def test_missing_runtime_dependency_is_not_a_pass(self):
        self.modules["onnxruntime"] = None
        rc, output = self.invoke()
        self.assertEqual(rc, 2)
        self.assertIn("跳过 CPU 试跑", output)
        self.assertNotIn("均通过", output)

    def test_no_verify_skips_runtime_only(self):
        rc, output = self.invoke("--no-verify")
        self.assertEqual(rc, 0)
        self.assertIn("--no-verify", output)
        self.assertNotIn("均通过", output)
        self.convert.inspect.return_value["ok"] = False
        self.assertEqual(self.invoke("--no-verify")[0], 2)
        self.modules["onnxruntime"].InferenceSession.assert_not_called()

    def test_static_failure_survives_successful_cpu_check(self):
        self.convert.inspect.return_value["ok"] = False
        rc, output = self.invoke()
        self.session.run.assert_called_once()
        self.assertEqual(rc, 2)
        self.assertIn("静态校验未通过", output)

    def test_valid_export_still_runs_cpu_check(self):
        rc, output = self.invoke("--imgsz", 4, "--opset", 17, "--no-simplify")
        self.convert.export.assert_called_once_with(str(self.weights), 4, 17, False, 1)
        self.session.run.assert_called_once()
        self.assertEqual(rc, 0)
        self.assertIn("ansylab.probe_model(", output)

    def test_invalid_or_nonfinite_outputs_are_not_a_pass(self):
        for outs in ([], [SimpleNamespace(shape=(1, 5, 0))],
                     [SimpleNamespace(shape=(1, 5, 1))] * 2):
            self.session.run.return_value = outs
            self.assertEqual(self.invoke()[0], 2)
        self.session.run.return_value = [SimpleNamespace(shape=(1, 5, 1))]
        self.modules["numpy"].isfinite.return_value.all.return_value = False
        rc, report = self.invoke()
        self.assertEqual(rc, 2)
        self.assertIn("NaN", report)
        self.assertNotIn("均通过", report)

    def test_static_check_requires_mobile_input_and_detection_output(self):
        def tensor(*dims):
            shape = SimpleNamespace(dim=[SimpleNamespace(dim_value=d, dim_param="") for d in dims])
            data = SimpleNamespace(shape=shape, elem_type=1)
            return SimpleNamespace(type=SimpleNamespace(tensor_type=data))

        convert = tool("model_convert/convert.py")
        graph = SimpleNamespace(node=[], input=[], output=[])
        model = SimpleNamespace(graph=graph, opset_import=[SimpleNamespace(domain="", version=17)],
                                metadata_props=[SimpleNamespace(key="names", value="{0: 'a'}")])
        onnx = SimpleNamespace(load=Mock(return_value=model), TensorProto=SimpleNamespace(FLOAT=1))
        self.weights.write_bytes(b"fixture")
        image, boxes = tensor(1, 3, 4, 4), tensor(1, 5, 16)
        cases = [
            ([image], [boxes], True),
            ([image, image], [boxes], False),
            ([image], [boxes, boxes], False),
            ([tensor(2, 3, 4, 4)], [boxes], False),
            ([tensor(1, 3, 4, 8)], [boxes], False),
            ([image], [tensor(1, 16)], False),
            ([image], [tensor(1, 16, 5)], False),
            ([image], [tensor(1, 5, 0)], False),
        ]
        with patch.dict(sys.modules, onnx=onnx), redirect_stdout(StringIO()):
            for inputs, outputs, valid in cases:
                graph.input, graph.output = inputs, outputs
                self.assertEqual(convert.inspect(str(self.weights), 4)["ok"], valid)


class DatasetToolTest(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.source = Path(tmp.name) / "data.ndjson"
        self.out = Path(tmp.name) / "dataset"
        self.dataset = tool("ndjson_to_yolo.py")
        self.dataset.download = Mock(side_effect=self.retrieve)
        self.payloads = {"train": b"training", "val": b"validation"}

    def retrieve(self, name, target):
        payload = self.payloads.get(name)
        if payload is None:
            return False
        Path(target).write_bytes(payload)
        return True

    def invoke(self, splits, *args):
        rows = [{"type": "dataset", "class_names": {"0": "sample"}}]
        for split in splits:
            rows.append({"type": "image", "file": split + ".png", "url": split,
                         "split": split, "annotations": {"boxes": [[0, .5, .5, .2, .2]]}})
        self.source.write_text("\n".join(map(json.dumps, rows)), encoding="utf-8")
        return cli(self.dataset, self.source, "--out", self.out, *args)

    def config(self):
        return (self.out / "data.yaml").read_text(encoding="utf-8").splitlines()

    def test_stale_images_do_not_replace_missing_split(self):
        self.assertEqual(self.invoke(["train", "val"])[0], 0)
        old = self.out / "images/val/val.png"
        rc, output = self.invoke(["train"])
        self.assertEqual(rc, 2)
        self.assertIn("警告", output)
        self.assertIn("val: null", self.config())
        self.assertNotIn("val: images/train", self.config())
        self.assertEqual(old.read_bytes(), b"validation")

    def test_empty_or_failed_validation_downloads_are_not_valid(self):
        for bad in (b"", None):
            with self.subTest(payload=bad):
                self.payloads["val"] = bad
                rc, output = self.invoke(["train", "val"])
                self.assertEqual(rc, 1)
                self.assertIn("独立验证集", output)
                self.assertIn("val: null", self.config())

    def test_check_only_never_downloads(self):
        self.assertEqual(self.invoke(["train"], "--check-only")[0], 2)
        self.assertEqual(self.invoke(["train", "val"], "--check-only")[0], 0)
        self.dataset.download.assert_not_called()
        self.assertFalse(self.out.exists())

    def test_valid_split_uses_own_labels_and_images(self):
        self.assertEqual(self.invoke(["train", "val"])[0], 0)
        self.assertIn("train: images/train", self.config())
        self.assertIn("val: images/val", self.config())
        self.assertTrue((self.out / "labels/val/val.txt").is_file())
        self.assertEqual((self.out / "images/val/val.png").read_bytes(), b"validation")

    def test_validation_only_or_empty_data_has_no_training_path(self):
        for splits in (["val"], []):
            self.assertEqual(self.invoke(splits, "--check-only")[0], 2)
            self.assertEqual(self.invoke(splits)[0], 2)
            self.assertIn("train: null", self.config())

    def test_same_image_source_is_flagged_even_without_download(self):
        self.invoke(["train", "val"], "--check-only")
        text = self.source.read_text(encoding="utf-8").replace('"url": "val"', '"url": "train"')
        self.source.write_text(text, encoding="utf-8")
        rc, report = cli(self.dataset, self.source, "--out", self.out, "--check-only")
        self.assertEqual(rc, 2)
        self.assertIn("相同的图片来源", report)
        self.dataset.download.assert_not_called()

    def test_identical_images_with_distinct_sources_do_not_form_independent_sets(self):
        self.payloads["val"] = self.payloads["train"]
        rc, report = self.invoke(["train", "val"])
        self.assertEqual(rc, 2)
        self.assertIn("内容完全相同", report)
        self.assertIn("val: null", self.config())

    def test_reusing_directory_cannot_hide_cross_split_duplicates(self):
        old = self.out / "images/val/previous.jpg"
        old.parent.mkdir(parents=True)
        old.write_bytes(self.payloads["train"])
        self.assertEqual(self.invoke(["train", "val"])[0], 2)
        self.assertIn("val: null", self.config())
        self.assertEqual(old.read_bytes(), self.payloads["train"])


if __name__ == "__main__":
    unittest.main()
