#!/usr/bin/env bash
# 从 QNN/QAIRT SDK 里把 APK 需要的运行库铺到 app/src/main/jniLibs/arm64-v8a/。
#
# 仓库不分发 Qualcomm 的 .so（体积大 + 非开源），所以新克隆的工程必须先跑这个，
# 否则编出来的 APK 里没有 libQnnHtp.so —— 表现是设置页「没有 NPU 运行库」、
# YOLO 直接回退 CPU，而 Gradle 不会报任何错。
#
# 用法：
#   QNN_SDK_ROOT=/c/Qualcomm/AIStack/QAIRT/2.42.0.251225 bash tools/stage_qnn_libs.sh
#
# 需要的文件：
#   $SDK/lib/aarch64-android/libQnnHtp.so
#   $SDK/lib/aarch64-android/libQnnHtpPrepare.so      <- 设备端编译图必需，别漏
#   $SDK/lib/aarch64-android/libQnnSystem.so
#   $SDK/lib/aarch64-android/libQnnHtpV<N>Stub.so     <- 主机侧，每档一份
#   $SDK/lib/hexagon-v<N>/unsigned/libQnnHtpV<N>Skel.so  <- DSP 侧，每档一份
#
# 六档都要在：V68=骁龙888  V69=8 Gen1/8+  V73=8 Gen2/8s Gen3
#             V75=8 Gen3   V79=8 Elite   V81=8 Elite Gen5
set -euo pipefail

HERE=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)
APP="$HERE/../app/src/main"
DEST="$APP/jniLibs/arm64-v8a"
SDK=${QNN_SDK_ROOT:-${QAIRT_SDK_ROOT:-}}
TIERS=${QNN_HTP_TIERS:-"68 69 73 75 79 81"}

if [ -z "$SDK" ]; then
    echo "请先设置 QNN_SDK_ROOT 指向解压后的 QAIRT/QNN SDK 根目录" >&2
    exit 2
fi
if [ ! -d "$SDK/lib/aarch64-android" ]; then
    echo "SDK 里没有 lib/aarch64-android：$SDK" >&2
    exit 2
fi

# 先把所有源文件检查一遍，避免铺到一半失败留下半套库
files=()
for lib in libQnnHtp.so libQnnHtpPrepare.so libQnnSystem.so; do
    [ -f "$SDK/lib/aarch64-android/$lib" ] || { echo "缺少 $SDK/lib/aarch64-android/$lib" >&2; exit 1; }
    files+=("$SDK/lib/aarch64-android/$lib")
done
for t in $TIERS; do
    stub="$SDK/lib/aarch64-android/libQnnHtpV${t}Stub.so"
    skel="$SDK/lib/hexagon-v${t}/unsigned/libQnnHtpV${t}Skel.so"
    [ -f "$stub" ] || { echo "缺少 $stub" >&2; exit 1; }
    [ -f "$skel" ] || { echo "缺少 $skel" >&2; exit 1; }
    files+=("$stub" "$skel")
done

mkdir -p "$DEST"
rm -f "$DEST"/libQnn*
for f in "${files[@]}"; do
    cp -a "$f" "$DEST/$(basename "$f")"
done

echo "已铺到 $DEST："
ls -1 "$DEST" | sed 's/^/  /'
echo
echo "注意：换过 QNN 库之后要 ./gradlew :app:clean，Gradle 的增量构建对 .so 替换不可靠。"
