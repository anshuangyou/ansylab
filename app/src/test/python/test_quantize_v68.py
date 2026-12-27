"""基础测试只需 Python 标准库，装好量化依赖后会额外跑小型 ONNX 转换。"""

import importlib.util
import io
import subprocess
import sys
import tempfile
import unittest
import zipfile
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from types import SimpleNamespace


SCRIPT = Path(__file__).resolve().parents[4] / "tools" / "quantize_v68.py"
SPEC = importlib.util.spec_from_file_location("quantize_v68", SCRIPT)
tool = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(tool)


class TempCase(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.model = self.root / "source.onnx"
        self.out = self.root / "result.onnx"
        self.calib = self.root / "calib"
        self.calib.mkdir()

    def convert(self, *args):
        stdout, stderr = io.StringIO(), io.StringIO()
        with redirect_stdout(stdout), redirect_stderr(stderr):
            status = tool.main(["--model", str(self.model), "--calib", str(self.calib),
                                "--out", str(self.out), *args])
        return status, stdout.getvalue(), stderr.getvalue()


class TestCli(TempCase):
    def test_help_without_site_packages(self):
        proc = subprocess.run(
            [sys.executable, "-I", "-S", "-B", "-X", "utf8", str(SCRIPT), "--help"],
            capture_output=True, encoding="utf-8",
        )
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertIn("--limit 96", proc.stdout)
        self.assertIn("onnxruntime==1.20.1", proc.stdout)

    def test_directory_and_zip_use_same_order_and_limit(self):
        archive = self.root / "pictures.zip"
        with zipfile.ZipFile(archive, "w") as z:
            for name in ["b.jpg", "labels.txt", "a/2.JPG", "a/1.png", "d.jpeg"]:
                path = self.calib / name
                path.parent.mkdir(exist_ok=True)
                path.write_bytes(name.encode())
                z.write(path, name)
        for source in [archive, self.calib]:
            with tool.calibration_images(source, 2) as (files, read):
                self.assertEqual(files, ["a/1.png", "a/2.JPG"])
                self.assertEqual(read(files[1]), b"a/2.JPG")
            with tool.calibration_images(source, None) as (files, _):
                self.assertEqual(files, ["a/1.png", "a/2.JPG", "b.jpg", "d.jpeg"])

    def test_missing_or_empty_source(self):
        self.assertNotEqual(self.convert()[0], 0)
        self.model.touch()
        self.assertNotEqual(self.convert()[0], 0)
        self.assertFalse(self.out.exists())

    def test_invalid_calibration_source_or_limit(self):
        self.model.write_bytes(b"source")
        self.assertIn("未找到校准图片", self.convert()[2])
        (self.calib / "a.jpg").write_bytes(b"test")
        for limit in ["0", "-1", "2"]:
            status, _, error = self.convert("--limit", limit)
            self.assertNotEqual(status, 0)
            self.assertTrue(error)
        self.calib = self.root / "bad.zip"
        self.calib.write_bytes(b"bad zip")
        self.assertIn("ZIP", self.convert()[2])
        self.assertFalse(self.out.exists())

    def test_no_output_overwrite(self):
        self.model.write_bytes(b"source")
        self.out.write_bytes(b"user data")
        for target in [self.out, self.model]:
            self.out = target
            before = target.read_bytes()
            self.assertIn("已存在", self.convert()[2])
            self.assertEqual(target.read_bytes(), before)

    def test_static_yolo_contract(self):
        def value(name, dims, dtype=1):
            shape = SimpleNamespace(dim=[SimpleNamespace(dim_value=d) for d in dims])
            typ = SimpleNamespace(tensor_type=SimpleNamespace(elem_type=dtype, shape=shape))
            return SimpleNamespace(name=name, type=typ)

        good = value("frame", [1, 3, 320, 320])
        output = value("boxes", [1, 6, 2100])
        graph = SimpleNamespace(input=[good], output=[output])
        self.assertEqual(tool.model_info(graph, 1), ("frame", (1, 3, 320, 320), "boxes", (1, 6, 2100)))
        for inputs in ([], [good, good], [value("x", [1, 3, 0, 0])], [value("x", [1, 3, 64, 32])],
                       [value("x", [1, 3, 32, 32], 10)], [value("x", [1, 32, 32, 3])]):
            graph.input = inputs
            with self.assertRaises(ValueError):
                tool.model_info(graph, 1)
        graph.input = [good]
        for outputs in ([], [output, output], [value("y", [1, 4, 2100])], [value("y", [1, 5, 0])]):
            graph.output = outputs
            with self.assertRaises(ValueError):
                tool.model_info(graph, 1)


@unittest.skipUnless(
    all(importlib.util.find_spec(name) for name in ("cv2", "numpy", "onnx", "onnxruntime")),
    "未安装可选量化依赖",
)
class TestConversion(TempCase):
    def setUp(self):
        super().setUp()
        import cv2
        import numpy as np
        import onnx
        from onnx import TensorProto, helper, numpy_helper

        self.cv2, self.np, self.onnx = cv2, np, onnx
        weights = np.linspace(-1, 1, 18, dtype=np.float32).reshape(6, 3, 1, 1)
        initializers = [
            numpy_helper.from_array(weights, "weights"),
            numpy_helper.from_array(np.array([1, 6, 64], np.int64), "shape"),
            numpy_helper.from_array(np.array(0.25, np.float32), "offset"),
            numpy_helper.from_array(np.array(2.0, np.float32), "divisor"),
        ]
        nodes = [
            helper.make_node("Conv", ["frame", "weights"], ["features"], name="conv"),
            helper.make_node("Reshape", ["features", "shape"], ["flat"], name="reshape"),
            helper.make_node("Sub", ["flat", "offset"], ["shifted"], name="head/Sub"),
            helper.make_node("Div", ["shifted", "divisor"], ["boxes"], name="head/Div"),
        ]
        graph = helper.make_graph(
            nodes, "fixture",
            [helper.make_tensor_value_info("frame", TensorProto.FLOAT, [1, 3, 8, 8])],
            [helper.make_tensor_value_info("boxes", TensorProto.FLOAT, [1, 6, 64])],
            initializers,
        )
        model = helper.make_model(graph, opset_imports=[helper.make_opsetid("", 17)], ir_version=8)
        helper.set_model_props(model, {"names": "{0: 'a', 1: 'b'}"})
        onnx.save(model, self.model)
        image = np.full((2, 4, 3), [30, 60, 90], dtype=np.uint8)
        self.picture = cv2.imencode(".png", image)[1].tobytes()
        (self.calib / "a.png").write_bytes(self.picture)

    def test_letterbox_rgb_chw_padding(self):
        x = tool.letterbox(self.picture, 8, self.cv2, self.np)
        self.assertEqual(x.shape, (1, 3, 8, 8))
        self.assertEqual(x.dtype, self.np.float32)
        self.assertTrue(x.flags.c_contiguous)
        self.np.testing.assert_allclose(x[0, :, 0, 0], 114 / 255)
        self.np.testing.assert_allclose(x[0, :, 2, 0], self.np.array([90, 60, 30]) / 255)

    def test_full_graph_qdq(self):
        original = self.model.read_bytes()
        status, stdout, error = self.convert()
        self.assertEqual(status, 0, error)
        self.assertEqual(self.model.read_bytes(), original)
        self.assertIn("尚未验证真机 NPU", stdout)
        q = self.onnx.load(self.out)
        self.onnx.checker.check_model(q)
        self.assertEqual(dict((v.key, v.value) for v in q.metadata_props)["names"], "{0: 'a', 1: 'b'}")
        self.assertEqual(tool.model_info(q.graph, 1), ("frame", (1, 3, 8, 8), "boxes", (1, 6, 64)))
        producers = {key: n for n in q.graph.node for key in n.output}
        tensors = {t.name: t for t in q.graph.initializer}
        self.assertEqual(producers["boxes"].op_type, "DequantizeLinear")
        by_type = {n.op_type: n for n in q.graph.node}
        for op in ("Sub", "Div"):
            for name in by_type[op].input:
                self.assertEqual(producers[name].op_type, "DequantizeLinear")
        activation, weights = (producers[key] for key in by_type["Conv"].input[:2])
        self.assertEqual(tensors[activation.input[2]].data_type, self.onnx.TensorProto.UINT16)
        self.assertEqual(tensors[weights.input[0]].data_type, self.onnx.TensorProto.INT8)
        self.assertEqual(list(tensors[weights.input[1]].dims), [6])
        self.model, self.out = self.out, self.root / "twice.onnx"
        self.assertIn("已量化", self.convert()[2])
        self.assertFalse(self.out.exists())

    def test_corrupt_image_leaves_no_model(self):
        (self.calib / "b.jpg").write_bytes(b"invalid")
        status, stdout, error = self.convert()
        self.assertNotEqual(status, 0)
        self.assertIn("b.jpg", error)
        self.assertNotIn("结构检查通过", stdout)
        self.assertFalse(self.out.exists())


if __name__ == "__main__":
    unittest.main()
