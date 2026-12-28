package io.github.jdawg867.anvildesk.m8;

import android.app.Application;
import android.app.Service;
import android.content.Intent;
import android.os.Binder;
import android.os.IBinder;
import android.os.Parcel;
import android.os.Process;
import android.os.SharedMemory;
import java.nio.ByteBuffer;
import java.util.UUID;

/** Diagnostic-only peers. No native library, production app, or external PID target. */
public abstract class M8EpochPeerService extends Service {
    public static final String DESCRIPTOR = "io.github.jdawg867.anvildesk.m8.IEpochDiagnostic";
    public static final int INFO = IBinder.FIRST_CALL_TRANSACTION;
    public static final int MAP = INFO + 1;
    public static final int RETIRE_SELF = INFO + 2;
    private static final String INCARNATION = UUID.randomUUID().toString();
    private ByteBuffer mapping;
    private long generation;
    abstract String suffix();
    public static final class Server extends M8EpochPeerService {
        @Override String suffix() { return ":m8d3server"; }
    }
    public static final class Renderer extends M8EpochPeerService {
        @Override String suffix() { return ":m8d3renderer"; }
    }
    private void requireDiagnosticProcess() {
        if (!getPackageName().equals("io.github.jdawg867.anvildesk.m8processdiag")
                || !Application.getProcessName().equals(getPackageName() + suffix()))
            throw new SecurityException("not the dedicated diagnostic peer");
    }
    private final Binder binder = new Binder() {
        @Override protected synchronized boolean onTransact(int code, Parcel data, Parcel reply, int flags)
                throws android.os.RemoteException {
            requireDiagnosticProcess();
            if (Binder.getCallingUid() != Process.myUid())
                throw new SecurityException("UID mismatch");
            if (code != INFO && code != MAP && code != RETIRE_SELF)
                return super.onTransact(code, data, reply, flags);
            data.enforceInterface(DESCRIPTOR);
            if (code == RETIRE_SELF) {
                if ((flags & IBinder.FLAG_ONEWAY) == 0
                        || !INCARNATION.equals(data.readString()))
                    throw new SecurityException("retirement identity mismatch");
                data.enforceNoDataAvail();
                // The diagnostic peer terminates itself; the supervisor never targets a PID.
                Process.killProcess(Process.myPid());
                return true;
            }
            if (reply == null || (flags & IBinder.FLAG_ONEWAY) != 0)
                throw new SecurityException("reply required");
            if (code == INFO) {
                data.enforceNoDataAvail();
                reply.writeNoException();
                reply.writeString(INCARNATION);
                reply.writeInt(Process.myPid());
                reply.writeLong(generation);
                reply.writeInt(mapping == null ? 0 : mapping.getInt(0));
                return true;
            }
            if (!INCARNATION.equals(data.readString()) || mapping != null)
                throw new SecurityException("mapping admission mismatch");
            long proposed = data.readLong();
            SharedMemory mem = data.readTypedObject(SharedMemory.CREATOR);
            if (mem == null) throw new IllegalArgumentException("missing shared memory");
            try {
                data.enforceNoDataAvail();
                if (proposed <= 0 || mem.getSize() != 4096)
                    throw new IllegalArgumentException("invalid map");
                mapping = mem.mapReadOnly();
                generation = proposed;
            } catch (android.system.ErrnoException error) {
                throw new IllegalStateException(error);
            } finally {
                mem.close();
            }
            reply.writeNoException();
            return true;
        }
    };

    @Override public IBinder onBind(Intent intent) {
        requireDiagnosticProcess();
        return binder;
    }
    @Override public int onStartCommand(Intent intent, int flags, int startId) {
        stopSelf(startId);
        return START_NOT_STICKY;
    }
}
