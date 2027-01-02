#include <jni.h>
#include "m8-epoch-role-diagnostic.h"

// This translation unit is compiled ONLY for the diagnostic APK. No symbol
// from here is linked to Xlorie or included in the production application.
JNIEXPORT jboolean JNICALL
Java_io_github_jdawg867_anvildesk_m8_M8EpochNative_admit(
        JNIEnv *env, jclass cls, jint role, jlong generation) {
    (void)env; (void)cls;
    return m8_epoch_role_admit((M8LorieRole)role, generation) ? JNI_TRUE : JNI_FALSE;
}
JNIEXPORT jboolean JNICALL
Java_io_github_jdawg867_anvildesk_m8_M8EpochNative_active(
        JNIEnv *env, jclass cls, jint role, jlong generation) {
    (void)env; (void)cls;
    return m8_epoch_role_active((M8LorieRole)role, generation) ? JNI_TRUE : JNI_FALSE;
}
JNIEXPORT jboolean JNICALL
Java_io_github_jdawg867_anvildesk_m8_M8EpochNative_retire(
        JNIEnv *env, jclass cls, jint role, jlong generation) {
    (void)env; (void)cls;
    return m8_epoch_role_retire((M8LorieRole)role, generation) ? JNI_TRUE : JNI_FALSE;
}
