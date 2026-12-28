package io.github.jdawg867.anvildesk.m8;

/** Only the opt-in peer processes may reach this diagnostic JNI bridge. */
final class M8EpochNative {
    static { System.loadLibrary("m8_epoch_role_diag"); }
    static void ensureLoaded() { }
    static native boolean admit(int role, long generation);
    static native boolean active(int role, long generation);
    static native boolean retire(int role, long generation);
    private M8EpochNative() { }
}
