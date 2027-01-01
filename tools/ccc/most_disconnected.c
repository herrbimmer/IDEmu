#include <jni.h>

/* CCC desktop test transport. No MOST bus or peer is connected. */
JNIEXPORT void JNICALL Java_vdo_most_impl_net_NetWrapper_RegisterSink(JNIEnv *env, jobject wrapper)
{
}

JNIEXPORT void JNICALL Java_vdo_most_impl_net_NetWrapper_UnregisterSink(JNIEnv *env, jobject wrapper)
{
}

JNIEXPORT void JNICALL Java_vdo_most_impl_net_NetWrapper_StartSink(JNIEnv *env, jobject wrapper)
{
}

JNIEXPORT jboolean JNICALL Java_vdo_most_impl_net_NetWrapper_AddMessageSink(
    JNIEnv *env, jobject wrapper, jbyte function_block, jbyte instance, jboolean shadow)
{
    return JNI_FALSE;
}

JNIEXPORT jboolean JNICALL Java_vdo_most_impl_net_NetWrapper_DeleteMessageSink(
    JNIEnv *env, jobject wrapper, jbyte function_block, jbyte instance, jboolean shadow)
{
    return JNI_FALSE;
}

JNIEXPORT jboolean JNICALL Java_vdo_most_impl_net_NetWrapper_IsRegistered(
    JNIEnv *env, jobject wrapper, jbyte function_block, jbyte instance)
{
    return JNI_FALSE;
}

JNIEXPORT jbyteArray JNICALL Java_vdo_most_impl_net_NetWrapper_ListFBlocks(
    JNIEnv *env, jobject wrapper, jbyte function_block)
{
    return (*env)->NewByteArray(env, 0);
}

JNIEXPORT jboolean JNICALL Java_vdo_most_impl_net_NetWrapper_SendMsgToNative(
    JNIEnv *env, jobject wrapper, jint handle, jshort a, jshort b, jshort c, jshort d, jint length, jbyteArray data)
{
    return JNI_FALSE;
}

JNIEXPORT jboolean JNICALL Java_vdo_most_impl_net_NetWrapper_RegisterHighSink(
    JNIEnv *env, jobject wrapper, jshort a, jshort b, jshort c, jshort d, jboolean e, jint f, jint g, jboolean h)
{
    return JNI_FALSE;
}
