#include <jni.h>
#include <sys/system_properties.h>
#include <string>

// Android 11 缺少 Build.SOC_MODEL。只查询系统向当前进程公开的两个只读属性。
// NDK 自 API 26 提供回调式读取。厂商未提供或不允许访问时交还空串。
extern "C" JNIEXPORT jstring JNICALL
Java_com_ansylab_vision_NpuInfo_legacyChipProperty(JNIEnv* env, jclass, jboolean board) {
    const prop_info* prop = __system_property_find(board ? "ro.board.platform" : "ro.soc.model");
    std::string value;
    if (prop) {
        __system_property_read_callback(prop, [](void* dest, const char*, const char* raw, uint32_t) {
            static_cast<std::string*>(dest)->assign(raw);
        }, &value);
    }
    return env->NewStringUTF(value.c_str());
}
