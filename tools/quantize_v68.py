#!/usr/bin/env python3
"""为骁龙 888 的 QNN HTP 生成 YOLO 检测模型的整图 A16W8 QDQ ONNX。

复现实测环境（Python 3.10.11、Windows x64）
  python -m pip install onnx==1.17.0 onnxruntime==1.20.1 numpy==1.23.3 opencv-python-headless==4.5.5.64 protobuf==5.29.6

从仓库根目录执行
  python tools/quantize_v68.py --model app/src/main/assets/demo/yolo/yolov8n.onnx --calib coco128.zip --limit 96 --out yolov8n_a16w8.onnx

--calib 也可指向图片目录。按相对路径排序，默认使用全部图片。
自定义模型请用能代表实际场景的图片，检查精度并在目标设备验证后端。
本工具只在主机量化并检查模型结构，无法验证手机上的 NPU 执行情况。
"""

import argparse
import hashlib
import sys
import tempfile
import zipfile
from contextlib import contextmanager
from pathlib import Path


IMAGE_EXTENSIONS = {".jpg", ".jpeg", ".png", ".bmp", ".webp"}


@contextmanager
def calibration_images(source, limit):
    """不解压 ZIP。目录和 ZIP 按相同规则选择图片。"""
    if limit is not None and limit < 1:
        raise ValueError("--limit 必须为正整数")
    archive = None
    try:
        if source.is_dir():
            names = (p.relative_to(source).as_posix() for p in source.rglob("*") if p.is_file())

            def read(name):
                return (source / name).read_bytes()
        elif source.is_file() and zipfile.is_zipfile(source):
            archive = zipfile.ZipFile(source)
            names = (item.filename for item in archive.infolist() if not item.is_dir())
            read = archive.read
        else:
            raise ValueError("--calib 必须是图片目录或有效的 ZIP 文件")
        files = sorted(n for n in names if Path(n).suffix.lower() in IMAGE_EXTENSIONS)
        if not files:
            raise ValueError("未找到校准图片")
        if limit is not None and limit > len(files):
            raise ValueError(f"要求 {limit} 张校准图片，实际仅有 {len(files)} 张")
        yield files[:limit], read
    finally:
        if archive is not None:
            archive.close()


def model_info(graph, float_type):
    """匹配应用使用的静态单输入、单输出 YOLO 检测模型。"""
    if len(graph.input) != 1 or len(graph.output) != 1:
        raise ValueError("需要单输入、单输出的 YOLO 检测模型")

    def dims(value):
        tensor = value.type.tensor_type
        shape = tuple(d.dim_value for d in tensor.shape.dim)
        if tensor.elem_type != float_type or not shape or min(shape) < 1:
            raise ValueError(f"{value.name} 必须是静态形状的 FLOAT32 张量")
        return shape

    x, y = graph.input[0], graph.output[0]
    src, dst = dims(x), dims(y)
    if len(src) != 4 or src[:2] != (1, 3) or src[2] != src[3]:
        raise ValueError("输入形状应为 [1, 3, S, S]")
    if len(dst) != 3 or dst[0] != 1 or dst[1] < 5:
        raise ValueError("输出形状应为 [1, 4 + 类别数, 候选框数]")
    return x.name, src, y.name, dst


def letterbox(data, size, cv2, np):
    if not data:
        raise ValueError("空图片")
    image = cv2.imdecode(np.frombuffer(data, dtype=np.uint8), cv2.IMREAD_COLOR)
    if image is None:
        raise ValueError("无法解码图片")
    h, w = image.shape[:2]
    factor = size / max(h, w)
    h, w = round(h * factor), round(w * factor)
    if min(h, w) < 1:
        raise ValueError("图片长宽比过大")
    canvas = np.full((size, size, 3), 114, np.uint8)
    y, x = (size - h) // 2, (size - w) // 2
    canvas[y:y+h, x:x+w] = cv2.resize(image, (w, h))
    return np.ascontiguousarray(canvas[:, :, ::-1].transpose(2, 0, 1)[None], dtype=np.float32) / 255


def convert(model_path, calib, out, limit=None):
    if not model_path.is_file() or not model_path.stat().st_size:
        raise ValueError("找不到输入 ONNX 文件，或文件为空")
    if out.suffix.lower() != ".onnx" or not out.parent.is_dir():
        raise ValueError("--out 应指定已有目录下的 .onnx 文件")
    if out.exists() or out.is_symlink():
        raise ValueError("输出路径已存在，请选择新文件，避免覆盖原模型")

    with calibration_images(calib, limit) as (files, read):
        try:
            import cv2
            import numpy as np
            import onnx
            from onnxruntime.quantization import CalibrationDataReader, QuantType, quantize
            from onnxruntime.quantization.execution_providers.qnn import get_qnn_qdq_config
        except ImportError as exc:
            raise RuntimeError(f"无法导入量化依赖，请按 --help 中的版本安装。{exc}") from exc

        model = onnx.shape_inference.infer_shapes(onnx.load(model_path))
        onnx.checker.check_model(model)
        info = model_info(model.graph, onnx.TensorProto.FLOAT)
        input_name, shape, _, _ = info
        ops = {node.op_type for node in model.graph.node}
        if ops.intersection({"QuantizeLinear", "DequantizeLinear", "DynamicQuantizeLinear", "QLinearConv"}):
            raise ValueError("输入已量化，请使用原始浮点模型")
        if "Conv" not in ops:
            raise ValueError("未找到 YOLO 卷积层")

        class Reader(CalibrationDataReader):
            def __init__(self):
                self.index = 0

            def get_next(self):
                if self.index == len(files):
                    return None
                name = files[self.index]
                try:
                    tensor = letterbox(read(name), shape[2], cv2, np)
                except Exception as exc:
                    raise ValueError(f"校准图片读取失败 {name}，{exc}") from exc
                self.index += 1
                if self.index % 8 == 0 or self.index == len(files):
                    print(f"校准 {self.index}/{len(files)}", flush=True)
                return {input_name: tensor}

        with tempfile.TemporaryDirectory(dir=out.parent) as temp:
            fp = Path(temp) / "allpca16_fp.onnx"
            result = Path(temp) / "allpca16.onnx"
            onnx.save(model, fp)
            reader = Reader()
            config = get_qnn_qdq_config(
                fp, reader, activation_type=QuantType.QUInt16,
                weight_type=QuantType.QInt8, per_channel=True,
            )
            # 保留完整检测头和原始输出。Sub、Div 等也必须参与 QDQ 量化。
            config.op_types_to_quantize = sorted(ops)
            quantize(fp, result, config)
            quantized = onnx.load(result)
            onnx.checker.check_model(quantized)
            if reader.index != len(files):
                raise RuntimeError("校准图片未全部使用")
            if model_info(quantized.graph, onnx.TensorProto.FLOAT) != info:
                raise RuntimeError("量化改变了输入或输出的名称、形状或类型")
            types = {t.data_type for t in quantized.graph.initializer}
            qops = {n.op_type for n in quantized.graph.node}
            if not {onnx.TensorProto.UINT16, onnx.TensorProto.INT8} <= types or not {
                "QuantizeLinear", "DequantizeLinear"
            } <= qops:
                raise RuntimeError("未生成预期的 A16W8 QDQ 模型")
            digest = hashlib.sha256(result.read_bytes()).hexdigest()
            result.replace(out)
    print(f"已生成 {out}，ONNX 结构检查通过，尚未验证真机 NPU 和检测精度。")
    print(f"SHA256 {digest}")


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--model", type=Path, required=True, help="静态 FLOAT32 YOLO 检测模型")
    parser.add_argument("--calib", type=Path, required=True, help="校准图片目录或 ZIP")
    parser.add_argument("--out", type=Path, required=True, help="新的 .onnx 输出路径")
    parser.add_argument("--limit", type=int, help="只使用按相对路径排序后的前 N 张图片")
    args = parser.parse_args(argv)
    try:
        convert(args.model, args.calib, args.out, args.limit)
    except Exception as exc:
        print(f"量化失败，{exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
