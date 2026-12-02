# -*- coding: utf-8 -*-
"""NPU 排障脚本：在任意 AnsyLab 机型上跑一次，把输出发给维护者。

用法（二选一）：
  1. App 内：设置 → 日志，把脚本放进程序目录跑；
  2. adb：
       adb push tools/npu_diag.py /sdcard/Android/data/com.ansylab.vision/files/
       adb shell am start -n com.ansylab.vision/.MainActivity \
           -e script /sdcard/Android/data/com.ansylab.vision/files/npu_diag.py \
           -e autorun true

输出同时会写进 native.log（外部存储下是 files/ansylab.log），
搜 [yolo-diag] 就能找到那一行。
"""
import os

import ansylab

MODEL = "/data/user/0/com.ansylab.vision/files/ansylab/apps/yolo/yolov8n.onnx"


def main():
    print("[diag] AnsyLab NPU 诊断")
    print("[diag] 数据根目录:", ansylab.data_root())
    path = MODEL
    if not os.path.exists(path):
        # 没有内置示例时，退回数据目录里的第一个 onnx
        root = ansylab.data_root()
        for base, _, files in os.walk(root):
            for f in files:
                if f.endswith(".onnx"):
                    path = os.path.join(base, f)
                    break
            if os.path.exists(path):
                break
    print("[diag] 模型:", path)
    if not os.path.exists(path):
        print("[diag] 没找到 onnx 模型，先导入一个程序再跑")
        return
    print(ansylab.npu_diag(path))
    print("[diag] 完成")


main()
