#include <jni.h>
#include <android/hardware_buffer.h>
#include <android/hardware_buffer_jni.h>
#include <android/log.h>
#if defined(__ARM_NEON)
#include <arm_neon.h>
#endif
#include <dlfcn.h>
#include <unistd.h>
#include <string>
#include <cstdlib>

#include <algorithm>
#include <atomic>
#include <cstdint>
#include <climits>
#include <cmath>
#include <cstring>
#include <mutex>
#include <vector>

#define LOG_TAG "ansylab-native"
#define LOGI(...) __android_log_print(ANDROID_LOG_INFO, LOG_TAG, __VA_ARGS__)
#define LOGE(...) __android_log_print(ANDROID_LOG_ERROR, LOG_TAG, __VA_ARGS__)

// 用纯 C 导出给 Python 的 ctypes 调用；Android 的 .so 默认可见性可能是 hidden，
// 所以每个导出都显式标注 default。
#define ANSYLAB_API __attribute__((visibility("default")))

namespace {

// 三个槽位，每个槽位借用一个 ImageProxy 或一个纹理读回缓冲。
// Python 直接读对应的 buffer，读完（release）再 close。
// 比「拷进 native 帧池」又省掉一次 3 MB/frame 的 memcpy。
constexpr int kSlots = 3;

struct BorrowedSlot {
    jobject proxy = nullptr;   // AutoCloseable 的 GlobalRef，release 时 close
    uint8_t *data = nullptr;   // direct buffer 的 CPU 指针（已加 position 偏移）
    int width = 0;
    int height = 0;
    int rowStride = 0;
    int rotation = 0;
};

BorrowedSlot gSlots[kSlots];
// 非零为对应读者的租约号。计数跨 reset 保留，迟到的 release 不得关闭复用后的槽。
std::atomic<int> gPinned[kSlots]{};
int gNextLease = 0;  // 由 gSlotLock 保护

int leasedSlot(int lease) {
    if (lease <= 0) return -1;
    for (int i = 0; i < kSlots; ++i) {
        if (gPinned[i].load() == lease) return i;
    }
    return -1;
}
std::atomic<long long> gSeq{0};
std::atomic<int> gLatest{-1};
std::atomic<int> gNext{0};
std::atomic<long long> gDropped{0};
std::atomic<int> gWidth{0};
std::atomic<int> gHeight{0};
std::atomic<long long> gBorrowed{0};   // 累计借出的帧数
std::atomic<int> gRotationDegrees{0};  // CameraX 给出的旋转角（0/90/180/270）
std::atomic<int> gRowStride{0};        // 相机每行的字节数（可能 > width*4）


// ---------------------------------------------------------------------------
// 模型输入缓冲（float32 NCHW）
//
// 以前：Python 用 cv2 做好 blob -> tobytes() 4.9 MB -> Chaquopy 再拷成 Java
//       byte[] -> ORT 再拷进 tensor。一次推理额外搬了 ~10 MB。
// 现在：native 里分配一块 float 缓冲，Python 把 numpy 视图直接建在上面，
//       cv2 写完后 Kotlin 从同一块内存建 tensor，只剩 ORT 自己那一次拷贝。
// ---------------------------------------------------------------------------
std::mutex gInputLock;
std::vector<float> gInputBuf;

// 帧槽 / 显示缓冲的并发保护。
//
// 会并发访问它们的有三方：
//   1. CameraX 分析线程：pushFrame → pushBorrowed
//   2. Python 线程：acquireFrame / releaseFrame / beginDraw / endDraw
//   3. 主线程：退出程序页时 NativeCamera.reset() 一次性清理
//
// 之前这三方没有互斥，reset 关掉槽位的同时 pushBorrowed 可能又把 ImageProxy
// 塞回去，导致那个 proxy 永远不会被 close —— CameraX 不再出帧，表现为
// 「多次开关后偶发卡死」。显示缓冲同理：释放时 Python 正在画，会留下悬空指针。
std::recursive_mutex gSlotLock;
std::recursive_mutex gHwLock;

std::mutex gDisplayLock;
std::vector<uint8_t> gDisplay;
std::atomic<int> gDisplayW{0};
std::atomic<int> gDisplayH{0};
std::atomic<long long> gDisplaySeq{0};

// ---------------------------------------------------------------------------
// 硬件显示缓冲（AHardwareBuffer 双缓冲）
//
// 软缓冲那条路要走 Bitmap.copyPixelsFromBuffer，等于每帧多一次 3 MB memcpy。
// 改成 AHardwareBuffer 之后，Python 直接写进 GPU 采样的那块内存，
// Bitmap 用 wrapHardwareBuffer 包一层，渲染时不再拷贝。
//
// 双缓冲是为了避免「Python 正在写、GPU 正在读」的撕裂。
// ---------------------------------------------------------------------------
constexpr int kHwBuffers = 2;

AHardwareBuffer *gHwBuf[kHwBuffers] = {nullptr, nullptr};
jobject gHwRef[kHwBuffers] = {nullptr, nullptr};
int gHwW = 0;
int gHwH = 0;
int gHwStrideBytes = 0;
bool gHwDirect = false;        // stride 是否正好等于 w*4（可以直接让 cv2 写）
bool gHwDrawing = false;
int gHwBack = 0;               // Python 正在画的缓冲
int gHwFront = 0;              // UI 正在显示的缓冲
uint8_t *gHwLocked = nullptr;
std::vector<uint8_t> gStaging; // stride 不匹配时的中转缓冲

void releaseHwLocked() {
    if (gHwDrawing && gHwLocked != nullptr) {
        AHardwareBuffer_unlock(gHwBuf[gHwBack], nullptr);
    }
    gHwLocked = nullptr;
    gHwDrawing = false;
}

void releaseHwBuffers(JNIEnv *env) {
    std::lock_guard<std::recursive_mutex> lock(gHwLock);
    releaseHwLocked();
    for (int i = 0; i < kHwBuffers; ++i) {
        if (gHwRef[i] != nullptr && env != nullptr) {
            env->DeleteGlobalRef(gHwRef[i]);
        }
        gHwRef[i] = nullptr;
        gHwBuf[i] = nullptr;
    }
    gHwW = 0;
    gHwH = 0;
    gHwStrideBytes = 0;
    gHwDirect = false;
    // 索引也要复位：否则下次绑定后 front/back 可能指到刚被清空的那一格。
    gHwFront = 0;
    gHwBack = 0;
}

int pickSlot() {
    const int start = gNext.load(std::memory_order_relaxed);
    for (int i = 0; i < kSlots; ++i) {
        const int idx = (start + i) % kSlots;
        if (gPinned[idx].load(std::memory_order_acquire) == 0) {
            return idx;
        }
    }
    return -1;
}

jmethodID proxyCloseMethod(JNIEnv *env) {
    // 不同机型或相机可交付不同的实现类，缓存接口方法而非首个实例的方法。
    static const jmethodID method = [env] {
        jclass cls = env->FindClass("java/lang/AutoCloseable");
        if (!cls) return static_cast<jmethodID>(nullptr);
        auto close = env->GetMethodID(cls, "close", "()V");
        env->DeleteLocalRef(cls);
        return close;
    }();
    return method;
}

/** 归还一帧给相机：close 之后 CameraX 才会交出下一帧。 */
void closeProxy(JNIEnv *env, jobject proxy) {
    if (proxy == nullptr || env == nullptr) {
        return;
    }
    jmethodID method = proxyCloseMethod(env);
    if (method != nullptr) {
        env->CallVoidMethod(proxy, method);
        if (env->ExceptionCheck()) {
            env->ExceptionClear();
        }
    }
}

/** 关闭槽位并释放 GlobalRef；之后该槽位可以被下一帧复用。调用方需持有 gSlotLock。 */
void closeSlot(JNIEnv *env, int idx) {
    BorrowedSlot &slot = gSlots[idx];
    if (gLatest.load() == idx) gLatest.store(-1);
    if (slot.proxy != nullptr) {
        if (env != nullptr) {
            closeProxy(env, slot.proxy);
            env->DeleteGlobalRef(slot.proxy);
        }
        slot.proxy = nullptr;
    }
    slot.data = nullptr;
    slot.width = 0;
    slot.height = 0;
    slot.rowStride = 0;
}

/**
 * 借出一帧：只记下缓冲持有者与指针，不拷贝像素。
 * 调用方负责在 Python 读完时 closeSlot（由 releaseFrame 触发）。
 */
void pushBorrowed(JNIEnv *env, jobject proxy, uint8_t *data, int rowStride, int w, int h,
                  int rotationDegrees) {
    std::lock_guard<std::recursive_mutex> lock(gSlotLock);

    const int idx = pickSlot();
    if (idx < 0) {
        // 三个槽都被 Python 占着：直接还给相机，丢这一帧。
        const long long dropped = gDropped.fetch_add(1, std::memory_order_relaxed) + 1;
        if (dropped % 30 == 1) {
            LOGE("帧池已满（累计丢弃 %lld），Python 可能没及时 release", dropped);
        }
        closeProxy(env, proxy);
        return;
    }

    BorrowedSlot &slot = gSlots[idx];
    if (slot.proxy != nullptr) {
        closeSlot(env, idx);  // 理论上不会发生
    }
    slot.proxy = env->NewGlobalRef(proxy);
    if (slot.proxy == nullptr) {
        if (env->ExceptionCheck()) env->ExceptionClear();
        closeProxy(env, proxy);
        return;
    }
    slot.rotation = rotationDegrees;
    slot.data = data;
    slot.width = w;
    slot.height = h;
    slot.rowStride = rowStride;

    gWidth.store(w);
    gHeight.store(h);
    gRotationDegrees.store(rotationDegrees);
    gRowStride.store(rowStride);
    gLatest.store(idx, std::memory_order_release);
    gSeq.fetch_add(1, std::memory_order_release);
    gBorrowed.fetch_add(1, std::memory_order_relaxed);
    gNext.store((idx + 1) % kSlots, std::memory_order_relaxed);
}

uint8_t *ensureDisplay(int w, int h) {
    std::lock_guard<std::mutex> lock(gDisplayLock);
    const size_t need = static_cast<size_t>(w) * static_cast<size_t>(h) * 4;
    if (gDisplay.size() < need || gDisplayW.load() != w || gDisplayH.load() != h) {
        gDisplay.assign(need, 0);
        gDisplayW.store(w);
        gDisplayH.store(h);
        LOGI("显示缓冲重建 %dx%d", w, h);
    }
    return gDisplay.data();
}

// --- 硬件显示缓冲 -----------------------------------------------------------

void hwProbeStride() {
    AHardwareBuffer_Planes planes{};
    if (AHardwareBuffer_lockPlanes(gHwBuf[0], AHARDWAREBUFFER_USAGE_CPU_WRITE_OFTEN,
                                   -1, nullptr, &planes) == 0) {
        gHwStrideBytes = planes.planes[0].rowStride;
        AHardwareBuffer_unlock(gHwBuf[0], nullptr);
    }
    gHwDirect = (gHwStrideBytes == gHwW * 4);
    if (!gHwDirect) {
        gStaging.assign(static_cast<size_t>(gHwW) * gHwH * 4, 0);
    }
    LOGI("硬件显示 %dx%d stride=%d %s", gHwW, gHwH, gHwStrideBytes,
         gHwDirect ? "直写" : "经中转");
}

}  // namespace

// ===========================================================================
// 给 Python（ctypes）用的纯 C 接口
// ===========================================================================
extern "C" {

ANSYLAB_API int ansylab_acquire() {
    std::lock_guard<std::recursive_mutex> lock(gSlotLock);
    const int idx = gLatest.load(std::memory_order_acquire);
    if (idx < 0 || gSlots[idx].data == nullptr) return -1;
    if (gPinned[idx].load() != 0) {
        return -1;  // 已经有一个读者占着这一帧
    }
    do {
        gNextLease = gNextLease == INT_MAX ? 1 : gNextLease + 1;
    } while (leasedSlot(gNextLease) >= 0);
    gPinned[idx].store(gNextLease, std::memory_order_release);
    return gNextLease;
}

ANSYLAB_API void ansylab_release(int lease) {
    std::lock_guard<std::recursive_mutex> lock(gSlotLock);
    const int idx = leasedSlot(lease);
    if (idx >= 0) {
        gPinned[idx].store(0, std::memory_order_release);
    }
}

/** 调试用：哪些槽位还被占着（bit i = slot i）。 */
ANSYLAB_API int ansylab_pinned_mask() {
    int mask = 0;
    for (int i = 0; i < kSlots; ++i) {
        if (gPinned[i].load(std::memory_order_acquire) != 0) {
            mask |= (1 << i);
        }
    }
    return mask;
}

ANSYLAB_API uint8_t *ansylab_slot_ptr(int lease) {
    std::lock_guard<std::recursive_mutex> lock(gSlotLock);
    const int slot = leasedSlot(lease);
    if (slot < 0 || gSlots[slot].data == nullptr) {
        return nullptr;
    }
    return gSlots[slot].data;
}

ANSYLAB_API int ansylab_width() { return gWidth.load(); }

ANSYLAB_API int ansylab_height() { return gHeight.load(); }

ANSYLAB_API long long ansylab_seq() { return gSeq.load(std::memory_order_acquire); }

ANSYLAB_API long long ansylab_dropped() { return gDropped.load(std::memory_order_relaxed); }

ANSYLAB_API uint8_t *ansylab_display_ptr() {
    std::lock_guard<std::mutex> lock(gDisplayLock);
    return gDisplay.empty() ? nullptr : gDisplay.data();
}

ANSYLAB_API int ansylab_display_width() { return gDisplayW.load(); }

ANSYLAB_API int ansylab_display_height() { return gDisplayH.load(); }

ANSYLAB_API uint8_t *ansylab_display_resize(int w, int h) { return ensureDisplay(w, h); }

ANSYLAB_API void ansylab_present() { gDisplaySeq.fetch_add(1, std::memory_order_release); }

ANSYLAB_API long long ansylab_display_seq() {
    return gDisplaySeq.load(std::memory_order_acquire);
}

ANSYLAB_API void ansylab_reset() {
    std::lock_guard<std::recursive_mutex> lock(gSlotLock);
    // 不能在这里 close ImageProxy：没有 JNIEnv。JNI 的 reset 会先调
    // closeSlot 归还未被占用的帧，再走这里清计数。
    // 仍在借用的帧保留全部字段，等对应的 releaseFrame 归还。
    gLatest.store(-1);
    gNext.store(0);
    gSeq.store(0);
    gDropped.store(0);
    gBorrowed.store(0);
    gWidth.store(0);
    gHeight.store(0);
    gRowStride.store(0);
    gRotationDegrees.store(0);
}

}  // extern "C"

// ===========================================================================
// JNI：推帧、取帧指针、显示缓冲
//
// 注意：这里不依赖 .so 解压到磁盘。AGP 默认 extractNativeLibs=false，库直接
// 从 APK 映射，`dlopen("<nativeLibraryDir>/libansylab.so")` 会失败，所以 Python
// 侧改为通过 JNI 拿「指针地址」，再用 ctypes 在该地址上建 numpy 视图。
// 下面的纯 C 导出只在开启 jniLibs.useLegacyPackaging=true 时才可 dlopen。
// ===========================================================================
extern "C" JNIEXPORT void JNICALL
Java_com_ansylab_vision_NativeCamera_pushFrame(JNIEnv *env, jclass /* clazz */,
                                               jobject image, jobject buffer,
                                               jint rowStride, jint width, jint height,
                                               jint rotationDegrees) {
    auto *base = static_cast<uint8_t *>(env->GetDirectBufferAddress(buffer));
    if (base == nullptr) {
        LOGE("pushFrame: 传入的不是 direct ByteBuffer");
        closeProxy(env, image);
        return;
    }

    // ByteBuffer 的 position 可能不是 0，指针要加上偏移。
    static const jmethodID positionMethod = [env] {
        jclass cls = env->FindClass("java/nio/Buffer");
        if (!cls) return static_cast<jmethodID>(nullptr);
        auto position = env->GetMethodID(cls, "position", "()I");
        env->DeleteLocalRef(cls);
        return position;
    }();
    const jint position = positionMethod ? env->CallIntMethod(buffer, positionMethod) : -1;
    if (env->ExceptionCheck()) {
        env->ExceptionClear();
        closeProxy(env, image);
        return;
    }
    // 末行可以不包含填充。只需保证实际要读取的像素均在该缓冲内。
    const jlong rowBytes = static_cast<jlong>(width) * 4;
    if (position < 0 || width <= 0 || height <= 0 || rowStride < rowBytes ||
        position + static_cast<jlong>(height - 1) * rowStride + rowBytes >
            env->GetDirectBufferCapacity(buffer)) {
        closeProxy(env, image);
        return;
    }
    pushBorrowed(env, image, base + position, rowStride, width, height, rotationDegrees);
}

/** 相机帧需要的旋转角：CameraX 已经转正时为 0。 */
extern "C" JNIEXPORT jint JNICALL
Java_com_ansylab_vision_NativeCamera_rotationDegrees(JNIEnv *, jclass) {
    return gRotationDegrees.load();
}

/** 相机帧的行字节数。真机常见 rowStride > width*4（行尾有 padding），
 *  Python 侧必须用它建 stride 视图，否则画面会斜向撕裂。 */
extern "C" JNIEXPORT jint JNICALL
Java_com_ansylab_vision_NativeCamera_frameRowStride(JNIEnv *, jclass) {
    return gRowStride.load();
}

// --- 模型输入缓冲 -----------------------------------------------------------

/** 分配（或复用）float32 输入缓冲，返回首地址；0 表示失败。 */
extern "C" JNIEXPORT jlong JNICALL
Java_com_ansylab_vision_NativeCamera_allocInput(JNIEnv *, jclass, jint floatCount) {
    if (floatCount <= 0) {
        return 0;
    }
    std::lock_guard<std::mutex> lock(gInputLock);
    if (gInputBuf.size() < static_cast<size_t>(floatCount)) {
        gInputBuf.assign(static_cast<size_t>(floatCount), 0.0f);
        LOGI("输入缓冲分配 %.2f MB", floatCount * 4.0 / 1048576.0);
    }
    return reinterpret_cast<jlong>(gInputBuf.data());
}

/** 输入缓冲的 direct ByteBuffer 视图（交给 ORT 建 tensor）。 */
extern "C" JNIEXPORT jobject JNICALL
Java_com_ansylab_vision_NativeCamera_inputBuffer(JNIEnv *env, jclass, jint floatCount) {
    std::lock_guard<std::mutex> lock(gInputLock);
    if (gInputBuf.empty() || floatCount <= 0 ||
        static_cast<size_t>(floatCount) > gInputBuf.size()) {
        return nullptr;
    }
    return env->NewDirectByteBuffer(gInputBuf.data(),
                                    static_cast<jlong>(floatCount) * 4);
}

namespace {

struct Candidate {
    float cx, cy, width, height, label, score;
};
static_assert(sizeof(Candidate) == 6 * sizeof(float));

// 输入按类别分行。逐行连续读取一块相邻锚点，让最大值和类别号留在一级缓存。
void collectCandidates(const float *data, int classes, int anchors, float threshold,
                       std::vector<Candidate> &result) {
    constexpr int kBlock = 512;
    alignas(16) float best[kBlock], labels[kBlock];
    for (int base = 0; base < anchors; base += kBlock) {
        const int n = std::min(kBlock, anchors - base);
        const float *row = data + 4 * anchors + base;
        std::memcpy(best, row, n * sizeof(float));
        std::memset(labels, 0, n * sizeof(float));
        for (int c = 1; c < classes; ++c) {
            row += anchors;
            // 严格大于保留首个同分项。任一分数为 NaN 时保留 NaN，最后按阈值丢弃。
            int i = 0;
#if defined(__ARM_NEON)
            const auto label = vdupq_n_f32(static_cast<float>(c));
            for (; i + 4 <= n; i += 4) {
                const auto score = vld1q_f32(row + i);
                const auto previous = vld1q_f32(best + i);
                // 同一掩码选择分数和类别，避免按单个锚点分支写回。
                const auto wins = vornq_u32(vcgtq_f32(score, previous), vceqq_f32(score, score));
                vst1q_f32(best + i, vbslq_f32(wins, score, previous));
                vst1q_f32(labels + i, vbslq_f32(wins, label, vld1q_f32(labels + i)));
            }
#endif
            for (; i < n; ++i) {
                const float score = row[i];
                const bool wins = score > best[i] || std::isnan(score);
                best[i] = wins ? score : best[i];
                labels[i] = wins ? static_cast<float>(c) : labels[i];
            }
        }
        for (int i = 0; i < n; ++i) {
            if (best[i] >= threshold) {
                const float *box = data + base + i;
                result.push_back({box[0], box[anchors], box[2 * anchors], box[3 * anchors],
                                  labels[i], best[i]});
            }
        }
    }
}

// JNI 的 direct buffer 地址指向缓冲起点，容量也不反映 position 和 limit。
const float *directFloatData(JNIEnv *env, jobject buffer, jlong bytes) {
    const jlong capacity = env->GetDirectBufferCapacity(buffer);
    if (capacity < bytes) return nullptr;
    const auto *data = static_cast<const uint8_t *>(env->GetDirectBufferAddress(buffer));
    if (!data) return nullptr;
    jclass type = env->GetObjectClass(buffer);
    if (!type) return nullptr;
    const auto position = env->GetMethodID(type, "position", "()I");
    if (!position) return nullptr;
    const auto limit = env->GetMethodID(type, "limit", "()I");
    if (!limit) return nullptr;
    const auto order = env->GetMethodID(type, "order", "()Ljava/nio/ByteOrder;");
    if (!order) return nullptr;
    const jint start = env->CallIntMethod(buffer, position);
    if (env->ExceptionCheck() || start < 0) return nullptr;
    const jint end = env->CallIntMethod(buffer, limit);
    if (env->ExceptionCheck() || end > capacity || start + bytes > end) return nullptr;
    if (reinterpret_cast<uintptr_t>(data + start) % alignof(float) != 0) return nullptr;

    jobject actual = env->CallObjectMethod(buffer, order);
    if (env->ExceptionCheck() || !actual) return nullptr;
    jclass byteOrder = env->GetObjectClass(actual);
    if (!byteOrder) return nullptr;
    const auto nativeOrder = env->GetStaticMethodID(byteOrder, "nativeOrder", "()Ljava/nio/ByteOrder;");
    if (!nativeOrder) return nullptr;
    jobject expected = env->CallStaticObjectMethod(byteOrder, nativeOrder);
    if (env->ExceptionCheck() || !env->IsSameObject(actual, expected)) return nullptr;
    return reinterpret_cast<const float *>(data + start);
}

}  // namespace

extern "C" JNIEXPORT jbyteArray JNICALL
Java_com_ansylab_vision_NativeCamera_selectCandidates(JNIEnv *env, jclass, jobject output,
                                                      jint classes, jint anchors, jfloat threshold) {
    if (!output || classes < 1 || classes > 1024 || anchors < 1 || anchors > 100000) return nullptr;
    const jlong count = static_cast<jlong>(classes + 4) * anchors;
    if (count > 16LL * 1024 * 1024) return nullptr;
    const float *data = directFloatData(env, output, count * sizeof(float));
    if (data) {
        try {
            std::vector<Candidate> result;
            result.reserve(std::min(anchors, 64));
            collectCandidates(data, classes, anchors, threshold, result);
            const auto size = static_cast<jsize>(result.size() * sizeof(Candidate));
            jbyteArray bytes = env->NewByteArray(size);
            if (bytes && size > 0) {
                env->SetByteArrayRegion(bytes, 0, size, reinterpret_cast<const jbyte *>(result.data()));
            }
            if (!env->ExceptionCheck()) return bytes;
        } catch (...) {
            // 临时数组分配失败时回退到原路径，不能让 C++ 异常穿过 JNI。
        }
    }
    if (env->ExceptionCheck()) env->ExceptionClear();
    return nullptr;
}

extern "C" JNIEXPORT jint JNICALL
Java_com_ansylab_vision_NativeCamera_acquireFrame(JNIEnv *, jclass) {
    return ansylab_acquire();
}

// 一次读出地址和全部元数据，避免跨帧读取不同尺寸或读到 reset 后的全局计数。
extern "C" JNIEXPORT jlongArray JNICALL
Java_com_ansylab_vision_NativeCamera_takeFrame(JNIEnv *env, jclass, jlong lastSeq) {
    std::lock_guard<std::recursive_mutex> lock(gSlotLock);
    const auto seq = gSeq.load();
    if (seq == lastSeq) return nullptr;
    const int lease = ansylab_acquire();
    if (lease < 0) return nullptr;
    const auto &slot = gSlots[leasedSlot(lease)];
    const jlong fields[] = {lease, reinterpret_cast<jlong>(slot.data), slot.width,
                            slot.height, slot.rotation, slot.rowStride, seq};
    jlongArray info = env->NewLongArray(7);
    if (info) env->SetLongArrayRegion(info, 0, 7, fields);
    if (!info || env->ExceptionCheck()) {
        ansylab_release(lease);
        return nullptr;
    }
    return info;
}

extern "C" JNIEXPORT void JNICALL
Java_com_ansylab_vision_NativeCamera_releaseFrame(JNIEnv *env, jclass, jint lease) {
    std::lock_guard<std::recursive_mutex> lock(gSlotLock);
    const int slot = leasedSlot(lease);
    if (slot < 0) return;
    // 先解引用计数把帧还给相机，再放开槽位让下一帧可以进来。
    closeSlot(env, slot);
    gPinned[slot].store(0, std::memory_order_release);
}

extern "C" JNIEXPORT jlong JNICALL
Java_com_ansylab_vision_NativeCamera_framePtr(JNIEnv *, jclass, jint slot) {
    return reinterpret_cast<jlong>(ansylab_slot_ptr(slot));
}

extern "C" JNIEXPORT jint JNICALL
Java_com_ansylab_vision_NativeCamera_frameWidth(JNIEnv *, jclass) {
    return gWidth.load();
}

extern "C" JNIEXPORT jint JNICALL
Java_com_ansylab_vision_NativeCamera_frameHeight(JNIEnv *, jclass) {
    return gHeight.load();
}

extern "C" JNIEXPORT jlong JNICALL
Java_com_ansylab_vision_NativeCamera_displayResize(JNIEnv *, jclass, jint w, jint h) {
    return reinterpret_cast<jlong>(ansylab_display_resize(w, h));
}

extern "C" JNIEXPORT void JNICALL
Java_com_ansylab_vision_NativeCamera_markPresented(JNIEnv *, jclass) {
    ansylab_present();
}

extern "C" JNIEXPORT jobject JNICALL
Java_com_ansylab_vision_NativeCamera_displayBuffer(JNIEnv *env, jclass /* clazz */) {
    const int w = gDisplayW.load();
    const int h = gDisplayH.load();
    if (w <= 0 || h <= 0 || gDisplay.empty()) {
        return nullptr;
    }
    return env->NewDirectByteBuffer(gDisplay.data(),
                                    static_cast<jlong>(w) * h * 4);
}

extern "C" JNIEXPORT jint JNICALL
Java_com_ansylab_vision_NativeCamera_displayWidth(JNIEnv *, jclass) {
    return gDisplayW.load();
}

extern "C" JNIEXPORT jint JNICALL
Java_com_ansylab_vision_NativeCamera_displayHeight(JNIEnv *, jclass) {
    return gDisplayH.load();
}

extern "C" JNIEXPORT jlong JNICALL
Java_com_ansylab_vision_NativeCamera_displaySeq(JNIEnv *, jclass) {
    return static_cast<jlong>(gDisplaySeq.load(std::memory_order_acquire));
}

extern "C" JNIEXPORT jlong JNICALL
Java_com_ansylab_vision_NativeCamera_droppedFrames(JNIEnv *, jclass) {
    return static_cast<jlong>(gDropped.load(std::memory_order_relaxed));
}

extern "C" JNIEXPORT jlong JNICALL
Java_com_ansylab_vision_NativeCamera_frameSeq(JNIEnv *, jclass) {
    return static_cast<jlong>(gSeq.load(std::memory_order_acquire));
}

extern "C" JNIEXPORT jint JNICALL
Java_com_ansylab_vision_NativeCamera_pinnedMask(JNIEnv *, jclass) {
    return ansylab_pinned_mask();
}

extern "C" JNIEXPORT jboolean JNICALL
Java_com_ansylab_vision_NativeCamera_reset(JNIEnv *env, jclass) {
    // 已借出的帧只能由读者归还。返回 false 时调用方需延迟解绑。
    // 加锁：分析线程可能正在 pushFrame，Python 线程可能在 beginDraw/endDraw。
    {
        std::lock_guard<std::recursive_mutex> lock(gSlotLock);
        for (int i = 0; i < kSlots; ++i) {
            if (gPinned[i].load() == 0) closeSlot(env, i);
        }
        ansylab_reset();
        if (ansylab_pinned_mask() != 0) return JNI_FALSE;
    }
    std::lock_guard<std::recursive_mutex> lock(gHwLock);
    if (gHwDrawing) return JNI_FALSE;
    releaseHwBuffers(env);
    return JNI_TRUE;
}

// --- 硬件显示：Kotlin 侧创建 AHardwareBuffer，这里只负责锁定/解锁 ---------

extern "C" JNIEXPORT jboolean JNICALL
Java_com_ansylab_vision_NativeCamera_setDisplayBuffers(
        JNIEnv *env, jclass, jobject buffer0, jobject buffer1, jint width, jint height) {
    std::lock_guard<std::recursive_mutex> lock(gHwLock);
    if (gHwDrawing) return JNI_FALSE;
    releaseHwBuffers(env);
    if (buffer0 == nullptr || buffer1 == nullptr || width <= 0 || height <= 0) {
        return JNI_FALSE;
    }

    jobject refs[kHwBuffers] = {buffer0, buffer1};
    for (int i = 0; i < kHwBuffers; ++i) {
        gHwRef[i] = env->NewGlobalRef(refs[i]);
        gHwBuf[i] = AHardwareBuffer_fromHardwareBuffer(env, refs[i]);
        if (gHwBuf[i] == nullptr) {
            LOGE("setDisplayBuffers: AHardwareBuffer_fromHardwareBuffer 返回空");
            releaseHwBuffers(env);
            return JNI_FALSE;
        }
    }

    gHwW = width;
    gHwH = height;
    gHwBack = 0;
    gHwFront = 1;
    // 让 displayWidth/Height 在硬件路径下也能返回正确值（UI 靠它判断尺寸）。
    gDisplayW.store(width);
    gDisplayH.store(height);
    hwProbeStride();
    return JNI_TRUE;
}

extern "C" JNIEXPORT jlong JNICALL
Java_com_ansylab_vision_NativeCamera_beginDraw(JNIEnv *, jclass) {
    std::lock_guard<std::recursive_mutex> lock(gHwLock);
    if (gHwBuf[gHwBack] == nullptr) {
        return 0;
    }
    if (gHwDrawing) {
        // 同一帧里多次 imshow：复用已经锁定的那块，避免重复 lock。
        return reinterpret_cast<jlong>(gHwDirect ? gHwLocked : gStaging.data());
    }

    AHardwareBuffer_Planes planes{};
    if (AHardwareBuffer_lockPlanes(gHwBuf[gHwBack], AHARDWAREBUFFER_USAGE_CPU_WRITE_OFTEN,
                                   -1, nullptr, &planes) != 0) {
        LOGE("beginDraw: lockPlanes 失败");
        return 0;
    }

    gHwLocked = static_cast<uint8_t *>(planes.planes[0].data);
    gHwStrideBytes = planes.planes[0].rowStride;
    gHwDrawing = true;

    // stride 和宽度对不上时，先写中转缓冲，endDraw 再按行搬过去。
    if (gHwStrideBytes == gHwW * 4) {
        gHwDirect = true;
        return reinterpret_cast<jlong>(gHwLocked);
    }
    gHwDirect = false;
    if (gStaging.size() < static_cast<size_t>(gHwW) * gHwH * 4) {
        gStaging.assign(static_cast<size_t>(gHwW) * gHwH * 4, 0);
    }
    return reinterpret_cast<jlong>(gStaging.data());
}

extern "C" JNIEXPORT void JNICALL
Java_com_ansylab_vision_NativeCamera_cancelDraw(JNIEnv *, jclass) {
    std::lock_guard<std::recursive_mutex> lock(gHwLock);
    releaseHwLocked();
}

extern "C" JNIEXPORT void JNICALL
Java_com_ansylab_vision_NativeCamera_endDraw(JNIEnv *, jclass) {
    std::lock_guard<std::recursive_mutex> lock(gHwLock);
    if (!gHwDrawing || gHwBuf[gHwBack] == nullptr) {
        return;
    }

    if (!gHwDirect) {
        const size_t rowBytes = static_cast<size_t>(gHwW) * 4;
        for (int y = 0; y < gHwH; ++y) {
            std::memcpy(gHwLocked + static_cast<size_t>(y) * gHwStrideBytes,
                        gStaging.data() + static_cast<size_t>(y) * rowBytes,
                        rowBytes);
        }
    }

    AHardwareBuffer_unlock(gHwBuf[gHwBack], nullptr);
    gHwLocked = nullptr;
    gHwDrawing = false;

    // 交换前后台：刚画完的变成前台，另一个留给下一帧。
    gHwFront = gHwBack;
    gHwBack = (gHwBack + 1) % kHwBuffers;
    gDisplaySeq.fetch_add(1, std::memory_order_release);
}

extern "C" JNIEXPORT jint JNICALL
Java_com_ansylab_vision_NativeCamera_frontIndex(JNIEnv *, jclass) {
    std::lock_guard<std::recursive_mutex> lock(gHwLock);
    return gHwFront;
}

extern "C" JNIEXPORT jboolean JNICALL
Java_com_ansylab_vision_NativeCamera_hasHardwareDisplay(JNIEnv *, jclass) {
    std::lock_guard<std::recursive_mutex> lock(gHwLock);
    return (gHwBuf[0] != nullptr && gHwBuf[1] != nullptr) ? JNI_TRUE : JNI_FALSE;
}

// 保留一个版本串，方便确认 native 库确实加载成功。
extern "C" JNIEXPORT jstring JNICALL
Java_com_ansylab_vision_MainActivity_nativeVersion(JNIEnv *env, jobject /* this */) {
    return env->NewStringUTF("ansylab-native/0.2 (zero-copy)");
}

// ===========================================================================
// NPU 诊断：QNN 在 Android 上要靠 ADSP_LIBRARY_PATH 找到 Hexagon skel。
// Java 层没法 setenv，这里提供两个小工具：设置环境变量、试探 dlopen。
// ===========================================================================
extern "C" JNIEXPORT jboolean JNICALL
Java_com_ansylab_vision_NativeCamera_setEnv(JNIEnv *env, jclass /* clazz */,
                                            jstring key, jstring value) {
    const char *k = env->GetStringUTFChars(key, nullptr);
    const char *v = env->GetStringUTFChars(value, nullptr);
    int rc = setenv(k, v, 1);
    env->ReleaseStringUTFChars(key, k);
    env->ReleaseStringUTFChars(value, v);
    return rc == 0 ? JNI_TRUE : JNI_FALSE;
}

/** 试着 dlopen 一个 .so，成功返回空串，失败返回 dlerror() 文本。 */
extern "C" JNIEXPORT jstring JNICALL
Java_com_ansylab_vision_NativeCamera_dlopenTest(JNIEnv *env, jclass /* clazz */,
                                                jstring path) {
    const char *p = env->GetStringUTFChars(path, nullptr);
    void *h = dlopen(p, RTLD_NOW | RTLD_LOCAL);
    env->ReleaseStringUTFChars(path, p);
    if (h != nullptr) {
        dlclose(h);
        return env->NewStringUTF("");
    }
    const char *err = dlerror();
    return env->NewStringUTF(err ? err : "dlopen failed");
}

/**
 * 用绝对路径把某个 .so 抢先进进程（RTLD_GLOBAL）。
 *
 * 用途：QNN 的 libQnnHtp.so 内部是按 **soname**（libQnnHtpV75Stub.so 这种）
 * 去 dlopen stub 的，而厂商 ROM 经常在 /vendor/lib64 放一份同名库。谁先被
 * 解析到取决于 linker 的搜索顺序，换个 ROM 就变。先用绝对路径把我们随包的
 * 那份载入，后续 soname 查找就会复用已加载的这一份，从而和 libQnnHtp.so
 * 的版本严格对齐。
 *
 * 成功返回空串，失败返回 dlerror() 文本（多数是 libcdsprpc.so 找不到）。
 */
extern "C" JNIEXPORT jstring JNICALL
Java_com_ansylab_vision_NativeCamera_preloadLib(JNIEnv *env, jclass /* clazz */,
                                                jstring path) {
    const char *p = env->GetStringUTFChars(path, nullptr);
    void *h = dlopen(p, RTLD_NOW | RTLD_GLOBAL);
    env->ReleaseStringUTFChars(path, p);
    if (h != nullptr) {
        return env->NewStringUTF("");
    }
    const char *err = dlerror();
    return env->NewStringUTF(err ? err : "dlopen failed");
}
// ===========================================================================
// NPU 自检：照 facefusion 的方式直接 dlopen QNN 后端，把原生错误暴露出来。
// ORT 的 QNN EP 会把 deviceCreate/skel 的错误吞掉，只报「节点落到 CPU」。
// ===========================================================================
extern "C" JNIEXPORT jstring JNICALL
Java_com_ansylab_vision_NativeCamera_qnnSelfTest(JNIEnv *env, jclass /* clazz */,
                                                 jstring dirStr) {
    const char *dirC = env->GetStringUTFChars(dirStr, nullptr);
    std::string dir(dirC);
    env->ReleaseStringUTFChars(dirStr, dirC);

    std::string out;
    // 注意：ADSP_LIBRARY_PATH 由 Kotlin 侧按「filesDir/qnn → nativeLibraryDir → 厂商目录」
    // 的顺序设好，这里只在没设时才兜底，不要覆盖——覆盖会把我们随包的 skel 挤到后面去。
    std::string adsp = dir + ";/vendor/lib/rfsa/adsp;/vendor/dsp/cdsp;/system/lib/rfsa/adsp";
    const char *cur = getenv("ADSP_LIBRARY_PATH");
    if (cur == nullptr || cur[0] == '\0') {
        setenv("ADSP_LIBRARY_PATH", adsp.c_str(), 1);
    }
    out += std::string("adsp=") + (getenv("ADSP_LIBRARY_PATH") ? "set" : "fail") + " ";

    // 每个 Stub 都 DT_NEEDED libcdsprpc.so（FastRPC 客户端，在 /vendor/lib64）。
    // 这个加载不了，后面 htp 一定跟着失败，所以单独报一行，别让它藏在 dlerror 里。
    {
        void *cdsp = dlopen("libcdsprpc.so", RTLD_NOW | RTLD_LOCAL);
        if (cdsp != nullptr) {
            out += "cdsp=ok ";
            dlclose(cdsp);
        } else {
            const char *e = dlerror();
            out += std::string("cdsp=FAIL(") + (e ? e : "?") + ") ";
        }
    }

    // QNN 的 HTP 后端在 backendCreate 阶段要靠 /sys/devices/soc0/* 识别芯片。
    // 个别 ROM 的 SELinux 不给第三方进程读这个节点，此时 QNN 只报一个笼统的
    // 4000，看起来像硬件坏了——所以单独测一下。
    out += (access("/sys/devices/soc0/soc_id", R_OK) == 0) ? "soc0=ok " : "soc0=deny ";

    std::string htpPath = dir + "/libQnnHtp.so";
    void *be = dlopen(htpPath.c_str(), RTLD_NOW | RTLD_LOCAL);
    if (be == nullptr) {
        const char *e = dlerror();
        out += std::string("htp=FAIL(") + (e ? e : "?") + ")";
        return env->NewStringUTF(out.c_str());
    }
    out += "htp=ok ";

    std::string sysPath = dir + "/libQnnSystem.so";
    void *sy = dlopen(sysPath.c_str(), RTLD_NOW | RTLD_LOCAL);
    out += sy != nullptr ? "sys=ok " : "sys=FAIL ";

    typedef uint64_t (*GetProvidersFn)(const void ***, uint32_t *);
    auto fn = reinterpret_cast<GetProvidersFn>(dlsym(be, "QnnInterface_getProviders"));
    if (fn == nullptr) {
        out += "getProviders=missing";
        return env->NewStringUTF(out.c_str());
    }
    const void **providers = nullptr;
    uint32_t count = 0;
    uint64_t rc = fn(reinterpret_cast<const void ***>(&providers), &count);
    out += "getProviders rc=" + std::to_string((unsigned long long) rc) +
           " n=" + std::to_string(count);

    long page = sysconf(_SC_PAGESIZE);
    out += " page=" + std::to_string(page / 1024) + "KB";

    return env->NewStringUTF(out.c_str());
}
