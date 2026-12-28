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
import java.util.NoSuchElementException;
import java.util.UUID;

/** Opt-in-only Binder peers with an isolated native role gate, never Xlorie. */
public abstract class M8EpochPeerService extends Service {
    public static final String DESCRIPTOR = "io.github.jdawg867.anvildesk.m8.IEpochDiagnostic";
    public static final int INFO = IBinder.FIRST_CALL_TRANSACTION;
    public static final int MAP = INFO + 1;
    public static final int RETIRE_SELF = INFO + 2;
    public static final int ADMIT = INFO + 3;
    public static final int PROBE = INFO + 4;
    public static final int QUARANTINE = INFO + 5;
    static final int NATIVE_SERVER = 1, NATIVE_RENDERER = 2;
    private static final String INCARNATION = UUID.randomUUID().toString();
    private final Object ownership = new Object();
    private ByteBuffer mapping;
    private long generation;
    private long admittedGeneration;
    private IBinder supervisor;
    private IBinder.DeathRecipient supervisorDeath;
    private int supervisorPid;
    private boolean quarantined;
    private boolean loaded;
    abstract String suffix();
    abstract int nativeRole();

    public static final class Server extends M8EpochPeerService {
        @Override String suffix() { return ":m8d3server"; }
        @Override int nativeRole() { return NATIVE_SERVER; }
    }
    public static final class Renderer extends M8EpochPeerService {
        @Override String suffix() { return ":m8d3renderer"; }
        @Override int nativeRole() { return NATIVE_RENDERER; }
    }
    private void requireDiagnosticProcess() {
        if (!getPackageName().equals("io.github.jdawg867.anvildesk.m8processdiag")
                || !Application.getProcessName().equals(getPackageName() + suffix()))
            throw new SecurityException("not the dedicated diagnostic peer");
    }

    // Called under ownership. Keep old mapping only for diagnostic INFO until
    // process death; neither a new map nor another native claim is allowed.
    private void quarantine() {
        quarantined = true;
        if (loaded && admittedGeneration > 0
                && M8EpochNative.active(nativeRole(), admittedGeneration)) {
            if (!M8EpochNative.retire(nativeRole(), admittedGeneration))
                throw new IllegalStateException("native role retirement failed");
        }
    }

    private void requireIncarnation(Parcel data) {
        if (!INCARNATION.equals(data.readString()))
            throw new SecurityException("peer incarnation mismatch");
    }

    private void admit(Parcel data) throws android.os.RemoteException {
        requireIncarnation(data);
        int role = data.readInt();
        long proposed = data.readLong();
        IBinder token = data.readStrongBinder();
        data.enforceNoDataAvail();
        int caller = Binder.getCallingPid();
        if (role != nativeRole() || proposed <= 0 || token == null
                || token instanceof Binder || !token.isBinderAlive()
                || caller <= 0 || caller == Process.myPid()
                || supervisor != null || quarantined) {
            throw new SecurityException("diagnostic role admission mismatch");
        }
        // Capture the exact supervisor Binder before any native claim. Bind
        // the caller PID only as an additional synchronous-call consistency
        // check; it is never used as process-death evidence or a kill target.
        supervisor = token;
        supervisorPid = caller;
        admittedGeneration = proposed;
        supervisorDeath = () -> {
            synchronized (ownership) {
                if (supervisor == token) quarantine();
            }
        };
        try {
            token.linkToDeath(supervisorDeath, 0);
            if (!token.isBinderAlive() || !M8EpochNative.admit(nativeRole(), proposed)
                    || !token.isBinderAlive()) {
                quarantine();
                throw new SecurityException("native admission denied");
            }
        } catch (android.os.RemoteException | RuntimeException error) {
            quarantine();
            throw error;
        }
    }

    private void requireOwner(Parcel data, boolean oneWay) {
        requireIncarnation(data);
        int role = data.readInt();
        long proposed = data.readLong();
        IBinder token = data.readStrongBinder();
        if (supervisor == null || token != supervisor || role != nativeRole()
                || proposed <= 0 || proposed != admittedGeneration
                || (!oneWay && Binder.getCallingPid() != supervisorPid))
            throw new SecurityException("diagnostic owner mismatch");
        if (!supervisor.isBinderAlive()) quarantine();
    }

    private final Binder binder = new Binder() {
        @Override protected boolean onTransact(int code, Parcel data, Parcel reply, int flags)
                throws android.os.RemoteException {
            requireDiagnosticProcess();
            if (Binder.getCallingUid() != Process.myUid())
                throw new SecurityException("UID mismatch");
            if (code < INFO || code > QUARANTINE)
                return super.onTransact(code, data, reply, flags);
            data.enforceInterface(DESCRIPTOR);
            synchronized (ownership) {
                if (code == RETIRE_SELF) {
                    // Calling PID is unavailable for a one-way Binder call.
                    if ((flags & IBinder.FLAG_ONEWAY) == 0)
                        throw new SecurityException("one-way retirement required");
                    requireOwner(data, true);
                    data.enforceNoDataAvail();
                    quarantine();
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
                    reply.writeInt(nativeRole());
                    reply.writeLong(admittedGeneration);
                    reply.writeInt(!quarantined && M8EpochNative.active(nativeRole(),
                            admittedGeneration) ? 1 : 0);
                    return true;
                }
                if (code == ADMIT) {
                    admit(data);
                    reply.writeNoException();
                    return true;
                }
                requireOwner(data, false);
                if (code == PROBE) {
                    // Read-only negative-control probe of the actual native gate.
                    int role = data.readInt();
                    long proposed = data.readLong();
                    data.enforceNoDataAvail();
                    reply.writeNoException();
                    reply.writeInt(M8EpochNative.active(role, proposed) ? 1 : 0);
                    return true;
                }
                if (code == QUARANTINE) {
                    data.enforceNoDataAvail();
                    quarantine();
                    reply.writeNoException();
                    return true;
                }
                if (code != MAP || quarantined || mapping != null ||
                        !M8EpochNative.active(nativeRole(), admittedGeneration))
                    throw new SecurityException("native mapping admission denied");
                SharedMemory mem = data.readTypedObject(SharedMemory.CREATOR);
                if (mem == null) throw new IllegalArgumentException("missing shared memory");
                try {
                    data.enforceNoDataAvail();
                    if (mem.getSize() != 4096) throw new IllegalArgumentException("invalid map");
                    ByteBuffer candidate = mem.mapReadOnly();
                    if (!supervisor.isBinderAlive() ||
                            !M8EpochNative.active(nativeRole(), admittedGeneration)) {
                        SharedMemory.unmap(candidate);
                        quarantine();
                        throw new SecurityException("mapping ownership lost");
                    }
                    mapping = candidate;
                    generation = admittedGeneration;
                } catch (android.system.ErrnoException error) {
                    throw new IllegalStateException(error);
                } finally {
                    mem.close();
                }
                reply.writeNoException();
                return true;
            }
        }
    };

    @Override public IBinder onBind(Intent intent) {
        requireDiagnosticProcess();
        synchronized (ownership) {
            M8EpochNative.ensureLoaded();
            loaded = true;
        }
        return binder;
    }
    @Override public void onDestroy() {
        synchronized (ownership) {
            quarantine();
            if (supervisor != null && supervisorDeath != null) {
                try { supervisor.unlinkToDeath(supervisorDeath, 0); }
                catch (NoSuchElementException ignored) { }
            }
            if (mapping != null) { SharedMemory.unmap(mapping); mapping = null; }
        }
        super.onDestroy();
    }
    @Override public int onStartCommand(Intent intent, int flags, int startId) {
        stopSelf(startId);
        return START_NOT_STICKY;
    }
}
