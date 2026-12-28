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
import java.util.concurrent.atomic.AtomicBoolean;

/** Opt-in-only Binder peers with an isolated native role gate, never Xlorie. */
public abstract class M8EpochPeerService extends Service {
    public static final String DESCRIPTOR = "io.github.jdawg867.anvildesk.m8.IEpochDiagnostic";
    public static final int INFO = IBinder.FIRST_CALL_TRANSACTION;
    public static final int MAP = INFO + 1;
    public static final int RETIRE_SELF = INFO + 2;
    public static final int ADMIT = INFO + 3;
    public static final int PROBE = INFO + 4;
    public static final int QUARANTINE = INFO + 5;
    static final int ADMIT_PAUSED = INFO + 6;
    static final int MAP_PAUSED = INFO + 7;
    static final int DEATH_OBSERVED = INFO + 8;
    static final int RETIRE_ORPHAN_SELF = INFO + 9;
    static final String PAUSE_DESCRIPTOR = "io.github.jdawg867.anvildesk.m8.IEpochPauseDiagnostic";
    static final int BEFORE_NATIVE_CLAIM = 1, BEFORE_MAPPING_PUBLICATION = 2;
    static final int NATIVE_SERVER = 1, NATIVE_RENDERER = 2;
    private static final String INCARNATION = UUID.randomUUID().toString();
    // Even if Android recreates a Service instance, a failed pre-claim
    // attempt cannot reopen admission in the same process incarnation.
    private static final AtomicBoolean PROCESS_ADMISSION_CONSUMED = new AtomicBoolean();
    private final Object ownership = new Object();
    private ByteBuffer mapping;
    private long generation;
    private volatile long admittedGeneration;
    private IBinder supervisor;
    private IBinder.DeathRecipient supervisorDeath;
    private int supervisorPid;
    private boolean quarantined;
    // Written by the exact death recipient BEFORE it waits for ownership.
    // This is sticky for the instance; supervisor is never replaced.
    private volatile boolean supervisorDeathObserved;
    private boolean supervisorNativeRevoked;
    private volatile boolean supervisorRevocationAttempted;
    private int nativeAdmissionAttempts;
    private boolean nativeAdmittedOnce;
    private int discardedUnpublishedMappings;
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
            if (!M8EpochNative.retire(nativeRole(), admittedGeneration)
                    && M8EpochNative.active(nativeRole(), admittedGeneration))
                throw new IllegalStateException("native role retirement failed");
        }
    }

    private void requireIncarnation(Parcel data) {
        if (!INCARNATION.equals(data.readString()))
            throw new SecurityException("peer incarnation mismatch");
    }

    private boolean supervisorLive() {
        return supervisor != null && !supervisorDeathObserved && supervisor.isBinderAlive();
    }

    // Test-only checkpoint, invoked from a peer to the independent
    // instrumentation observer. No pause path exists in a normal APK.
    private IBinder readObserver(Parcel data, boolean paused) {
        if (!paused) return null;
        IBinder observer = data.readStrongBinder();
        if (observer == null || observer instanceof Binder || !observer.isBinderAlive())
            throw new SecurityException("invalid pause observer");
        return observer;
    }

    private void pause(IBinder observer, int phase) throws android.os.RemoteException {
        if (observer == null) return;
        Parcel data = Parcel.obtain(), reply = Parcel.obtain();
        try {
            data.writeInterfaceToken(PAUSE_DESCRIPTOR);
            data.writeString(INCARNATION);
            data.writeInt(nativeRole());
            data.writeLong(admittedGeneration);
            data.writeInt(phase);
            if (!observer.transact(IBinder.FIRST_CALL_TRANSACTION, data, reply, 0))
                throw new SecurityException("pause observer rejected");
            reply.readException();
            reply.enforceNoDataAvail();
        } finally {
            data.recycle(); reply.recycle();
        }
    }

    private void admit(Parcel data, boolean paused) throws android.os.RemoteException {
        requireIncarnation(data);
        int role = data.readInt();
        long proposed = data.readLong();
        IBinder token = data.readStrongBinder();
        IBinder observer = readObserver(data, paused);
        data.enforceNoDataAvail();
        int caller = Binder.getCallingPid();
        if (role != nativeRole() || proposed <= 0 || token == null
                || token instanceof Binder || !token.isBinderAlive()
                || caller <= 0 || caller == Process.myPid()
                || supervisor != null || quarantined) {
            throw new SecurityException("diagnostic role admission mismatch");
        }
        if (!PROCESS_ADMISSION_CONSUMED.compareAndSet(false, true))
            throw new SecurityException("process admission already consumed");
        // Capture the exact supervisor Binder before any native claim. Bind
        // the caller PID only as an additional synchronous-call consistency
        // check; it is never used as process-death evidence or a kill target.
        supervisor = token;
        supervisorPid = caller;
        admittedGeneration = proposed;
        supervisorDeath = () -> {
            // Captured token is the only supervisor this instance can ever
            // accept. Signal the in-flight owner even while it holds the lock.
            supervisorDeathObserved = true;
            // The D3B native transition is lock-free, so revoke the exact
            // admitted epoch immediately even if its Java owner is paused.
            // Before claim this can return false; the owner rechecks death
            // before and after its own admission and quarantines on failure.
            supervisorNativeRevoked = M8EpochNative.retire(nativeRole(), proposed);
            supervisorRevocationAttempted = true;
            synchronized (ownership) {
                if (supervisor == token) quarantine();
            }
        };
        try {
            token.linkToDeath(supervisorDeath, 0);
            pause(observer, BEFORE_NATIVE_CLAIM);
            if (!supervisorLive()) throw new SecurityException("supervisor died before claim");
            ++nativeAdmissionAttempts;
            nativeAdmittedOnce = M8EpochNative.admit(nativeRole(), proposed);
            if (!nativeAdmittedOnce || !supervisorLive())
                throw new SecurityException("native admission denied");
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
        if (!supervisorLive()) quarantine();
    }

    private final Binder binder = new Binder() {
        @Override protected boolean onTransact(int code, Parcel data, Parcel reply, int flags)
                throws android.os.RemoteException {
            requireDiagnosticProcess();
            if (Binder.getCallingUid() != Process.myUid())
                throw new SecurityException("UID mismatch");
            if (code < INFO || code > RETIRE_ORPHAN_SELF)
                return super.onTransact(code, data, reply, flags);
            data.enforceInterface(DESCRIPTOR);
            // Read-only observation outside the owner lock, so tests can
            // prove the exact death recipient fired while an operation pauses.
            if (code == DEATH_OBSERVED) {
                if (reply == null || (flags & IBinder.FLAG_ONEWAY) != 0)
                    throw new SecurityException("reply required");
                requireIncarnation(data);
                int role = data.readInt();
                long epoch = data.readLong();
                data.enforceNoDataAvail();
                if (role != nativeRole() || epoch <= 0 || epoch != admittedGeneration)
                    throw new SecurityException("death observation identity mismatch");
                boolean observed = supervisorDeathObserved;
                boolean attempted = supervisorRevocationAttempted;
                reply.writeNoException();
                reply.writeInt(observed ? 1 : 0);
                reply.writeInt(attempted ? 1 : 0);
                reply.writeInt(attempted && supervisorNativeRevoked ? 1 : 0);
                reply.writeInt(M8EpochNative.active(role, epoch) ? 1 : 0);
                return true;
            }
            synchronized (ownership) {
                if (code == RETIRE_ORPHAN_SELF) {
                    if (reply == null || (flags & IBinder.FLAG_ONEWAY) != 0)
                        throw new SecurityException("synchronous orphan retirement required");
                    requireIncarnation(data);
                    int role = data.readInt();
                    long proposed = data.readLong();
                    data.enforceNoDataAvail();
                    if (role != nativeRole() || proposed <= 0 || proposed != admittedGeneration
                            || !supervisorDeathObserved || !quarantined ||
                            M8EpochNative.active(nativeRole(), admittedGeneration))
                        throw new SecurityException("exact supervisor death and quarantine required");
                    // Dedicated diagnostic process only, never an arbitrary PID.
                    reply.writeNoException();
                    Process.killProcess(Process.myPid());
                    return true;
                }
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
                    reply.writeInt(M8EpochNative.active(nativeRole(),
                            admittedGeneration) ? 1 : 0);
                    reply.writeInt(supervisorDeathObserved ? 1 : 0);
                    reply.writeInt(quarantined ? 1 : 0);
                    reply.writeInt(nativeAdmissionAttempts);
                    reply.writeInt(nativeAdmittedOnce ? 1 : 0);
                    reply.writeInt(discardedUnpublishedMappings);
                    return true;
                }
                if (code == ADMIT || code == ADMIT_PAUSED) {
                    admit(data, code == ADMIT_PAUSED);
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
                if ((code != MAP && code != MAP_PAUSED) || quarantined || mapping != null ||
                        !M8EpochNative.active(nativeRole(), admittedGeneration))
                    throw new SecurityException("native mapping admission denied");
                // Observer parsed before acquiring a native mapping.
                IBinder observer = readObserver(data, code == MAP_PAUSED);
                SharedMemory mem = data.readTypedObject(SharedMemory.CREATOR);
                if (mem == null) throw new IllegalArgumentException("missing shared memory");
                ByteBuffer candidate = null;
                try {
                    data.enforceNoDataAvail();
                    if (mem.getSize() != 4096) throw new IllegalArgumentException("invalid map");
                    candidate = mem.mapReadOnly();
                    pause(observer, BEFORE_MAPPING_PUBLICATION);
                    if (!supervisorLive() ||
                            !M8EpochNative.active(nativeRole(), admittedGeneration))
                        throw new SecurityException("mapping ownership lost");
                    mapping = candidate;
                    generation = admittedGeneration;
                    if (!supervisorLive() ||
                            !M8EpochNative.active(nativeRole(), admittedGeneration)) {
                        mapping = null;
                        generation = 0;
                        throw new SecurityException("mapping ownership lost at publication");
                    }
                    candidate = null;
                } catch (android.system.ErrnoException error) {
                    quarantine();
                    throw new IllegalStateException(error);
                } catch (android.os.RemoteException | RuntimeException error) {
                    quarantine();
                    throw error;
                } finally {
                    if (candidate != null) {
                        SharedMemory.unmap(candidate);
                        ++discardedUnpublishedMappings;
                    }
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
