package io.github.jdawg867.anvildesk.m8;

import android.app.Application;
import android.app.Service;
import android.content.Intent;
import android.os.Binder;
import android.os.IBinder;
import android.os.Parcel;
import android.os.Process;
import android.os.RemoteException;
import android.os.SharedMemory;
import java.util.UUID;
import java.util.concurrent.atomic.AtomicBoolean;

/** Disposable third process: owns a real local Binder lifetime token. */
public final class M8EpochSupervisorService extends Service {
    static final String DESCRIPTOR = "io.github.jdawg867.anvildesk.m8.IEpochSupervisorDiagnostic";
    static final int INFO = IBinder.FIRST_CALL_TRANSACTION;
    static final int FORWARD = INFO + 1;
    static final int RETIRE_SELF = INFO + 2;
    static final int ARM_EPOCH = INFO + 3;
    static final int ADMIT = 1, MAP = 2;
    private static final String INCARNATION = UUID.randomUUID().toString();
    private final Binder lifetime = new Binder();
    private final AtomicBoolean busy = new AtomicBoolean();
    private static final AtomicBoolean PROCESS_EPOCH_CONSUMED = new AtomicBoolean();
    private volatile EpochBinding armed;

    private static final class PeerBinding {
        final IBinder endpoint;
        final String incarnation;
        final int role;
        IBinder.DeathRecipient recipient;
        boolean watched;
        PeerBinding(IBinder endpoint, String incarnation, int role) {
            this.endpoint = endpoint; this.incarnation = incarnation; this.role = role;
        }
        void unlink() {
            if (watched) {
                try { endpoint.unlinkToDeath(recipient, 0); }
                catch (java.util.NoSuchElementException ignored) { }
                watched = false;
            }
        }
    }

    private static final class EpochBinding {
        final long generation;
        final int controllerPid;
        final PeerBinding server, renderer;
        final AtomicBoolean revoked = new AtomicBoolean();

        EpochBinding(long generation, int controllerPid, PeerBinding server, PeerBinding renderer) {
            this.generation = generation; this.controllerPid = controllerPid;
            this.server = server; this.renderer = renderer;
        }
        boolean live() {
            return !revoked.get() && server.endpoint.isBinderAlive() && renderer.endpoint.isBinderAlive();
        }
        boolean matches(IBinder endpoint, String incarnation, int role, long epoch, int caller) {
            PeerBinding peer = role == M8EpochPeerService.NATIVE_SERVER ? server
                    : role == M8EpochPeerService.NATIVE_RENDERER ? renderer : null;
            return peer != null && endpoint == peer.endpoint && peer.incarnation.equals(incarnation)
                    && generation == epoch && controllerPid == caller && live();
        }
        void watch(PeerBinding peer) throws RemoteException {
            peer.recipient = () -> revoked.set(true);
            peer.endpoint.linkToDeath(peer.recipient, 0);
            peer.watched = true;
        }
        void revoke() {
            revoked.set(true);
            server.unlink();
            renderer.unlink();
        }
    }

    private void requireDiagnosticProcess() {
        if (!getPackageName().equals("io.github.jdawg867.anvildesk.m8processdiag")
                || !Application.getProcessName().equals(getPackageName() + ":m8d3supervisor"))
            throw new SecurityException("not the dedicated diagnostic supervisor");
    }
    private void requireIncarnation(Parcel data) {
        if (!INCARNATION.equals(data.readString()))
            throw new SecurityException("supervisor incarnation mismatch");
    }
    private final Binder endpoint = new Binder() {
        @Override protected boolean onTransact(int code, Parcel data, Parcel reply, int flags)
                throws RemoteException {
            requireDiagnosticProcess();
            if (Binder.getCallingUid() != Process.myUid())
                throw new SecurityException("UID mismatch");
            if (code != INFO && code != FORWARD && code != RETIRE_SELF && code != ARM_EPOCH)
                return super.onTransact(code, data, reply, flags);
            data.enforceInterface(DESCRIPTOR);
            if (code == RETIRE_SELF) {
                if ((flags & IBinder.FLAG_ONEWAY) == 0)
                    throw new SecurityException("one-way self retirement required");
                requireIncarnation(data);
                data.enforceNoDataAvail();
                // Deliberately does not acquire the forward-operation guard:
                // real process death must interrupt an in-flight peer call.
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
                return true;
            }
            requireIncarnation(data);
            if (!busy.compareAndSet(false, true))
                throw new SecurityException("supervisor operation already in flight");
            try {
                if (code == ARM_EPOCH) arm(data);
                else forward(data);
                reply.writeNoException();
                return true;
            } finally {
                busy.set(false);
            }
        }
    };

    // Read the remote peer's actual diagnostic identity and initial state.
    // The controller supplied two exact endpoints; verify their role and
    // incarnation rather than trusting PID or binder address alone.
    private PeerBinding readPeer(Parcel request, int role) {
        IBinder endpoint = request.readStrongBinder();
        String incarnation = request.readString();
        if (endpoint == null || endpoint instanceof Binder || !endpoint.isBinderAlive()
                || incarnation == null || incarnation.isEmpty())
            throw new SecurityException("invalid epoch peer");
        return new PeerBinding(endpoint, incarnation, role);
    }

    private void verifyFresh(PeerBinding peer) {
        Parcel data = Parcel.obtain(), reply = Parcel.obtain();
        try {
            data.writeInterfaceToken(M8EpochPeerService.DESCRIPTOR);
            if (!peer.endpoint.transact(M8EpochPeerService.INFO, data, reply, 0))
                throw new SecurityException("peer identity unavailable");
            reply.readException();
            String actual = reply.readString();
            int pid = reply.readInt(); // consistency diagnostic, not death authority
            long mapped = reply.readLong();
            int marker = reply.readInt();
            int role = reply.readInt();
            long nativeEpoch = reply.readLong();
            int active = reply.readInt(), supervisorDied = reply.readInt();
            int quarantined = reply.readInt(), attempts = reply.readInt();
            int admitted = reply.readInt(), discarded = reply.readInt();
            reply.enforceNoDataAvail();
            if (!peer.incarnation.equals(actual) || pid <= 0 || pid == Process.myPid()
                    || role != peer.role || mapped != 0 || marker != 0 || nativeEpoch != 0
                    || active != 0 || supervisorDied != 0 || quarantined != 0
                    || attempts != 0 || admitted != 0 || discarded != 0)
                throw new SecurityException("peer is not a fresh exact diagnostic role");
        } catch (RemoteException unavailable) {
            // A transferred dead Binder proxy can look alive until its first
            // transaction. Never let a nested checked exception escape this
            // synchronous Binder protocol; return a parcelable denial instead.
            // No epoch has been consumed and this is not a death observation.
            throw new SecurityException("peer identity transport unavailable");
        } finally { data.recycle(); reply.recycle(); }
    }

    private void arm(Parcel request) {
        long generation = request.readLong();
        PeerBinding server = readPeer(request, M8EpochPeerService.NATIVE_SERVER);
        PeerBinding renderer = readPeer(request, M8EpochPeerService.NATIVE_RENDERER);
        request.enforceNoDataAvail();
        int caller = Binder.getCallingPid();
        if (armed != null || PROCESS_EPOCH_CONSUMED.get() || generation <= 0
                || caller <= 0 || caller == Process.myPid()
                || server.endpoint == renderer.endpoint
                || server.incarnation.equals(renderer.incarnation)
                || INCARNATION.equals(server.incarnation) || INCARNATION.equals(renderer.incarnation))
            throw new SecurityException("supervisor epoch admission mismatch");
        verifyFresh(server);
        verifyFresh(renderer);
        if (!PROCESS_EPOCH_CONSUMED.compareAndSet(false, true))
            throw new SecurityException("supervisor process epoch already consumed");
        EpochBinding candidate = new EpochBinding(generation, caller, server, renderer);
        try {
            candidate.watch(server);
            candidate.watch(renderer);
            if (!candidate.live()) throw new SecurityException("peer lost during supervisor arm");
            armed = candidate;
        } catch (RemoteException unavailable) {
            // The process latch has already been consumed. Revoke the partial
            // candidate without reopening it or treating loss as exact death.
            candidate.revoke();
            throw new SecurityException("peer watch transport unavailable");
        } catch (RuntimeException error) {
            candidate.revoke();
            throw error;
        }
    }

    // The only forwarded operations are diagnostic role admission and mapping.
    // The supplied lifetime token is always this supervisor's own local Binder.
    private void forward(Parcel request) {
        IBinder peer = request.readStrongBinder();
        String incarnation = request.readString();
        int role = request.readInt();
        long generation = request.readLong();
        int operation = request.readInt();
        IBinder observer = request.readStrongBinder();
        if (peer == null || peer instanceof Binder || !peer.isBinderAlive()
                || incarnation == null || incarnation.isEmpty() || generation <= 0
                || (role != M8EpochPeerService.NATIVE_SERVER && role != M8EpochPeerService.NATIVE_RENDERER)
                || (operation != ADMIT && operation != MAP))
            throw new SecurityException("invalid diagnostic forward");
        EpochBinding binding = armed;
        if (binding == null || !binding.matches(peer, incarnation, role, generation, Binder.getCallingPid()))
            throw new SecurityException("forward outside immutable supervisor epoch");
        SharedMemory mem = operation == MAP ? request.readTypedObject(SharedMemory.CREATOR) : null;
        Parcel data = Parcel.obtain(), reply = Parcel.obtain();
        long callingIdentity = Binder.clearCallingIdentity();
        try {
            request.enforceNoDataAvail();
            if (operation == MAP && mem == null) throw new IllegalArgumentException("missing memory");
            data.writeInterfaceToken(M8EpochPeerService.DESCRIPTOR);
            data.writeString(incarnation);
            data.writeInt(role);
            data.writeLong(generation);
            data.writeStrongBinder(lifetime);
            if (observer != null) data.writeStrongBinder(observer);
            if (operation == MAP) data.writeTypedObject(mem, 0);
            int transaction = operation == ADMIT
                    ? (observer == null ? M8EpochPeerService.ADMIT : M8EpochPeerService.ADMIT_PAUSED)
                    : (observer == null ? M8EpochPeerService.MAP : M8EpochPeerService.MAP_PAUSED);
            if (!peer.transact(transaction, data, reply, 0)) {
                binding.revoked.set(true);
                throw new SecurityException("peer rejected diagnostic transaction");
            }
            reply.readException();
            reply.enforceNoDataAvail();
            if (!binding.live()) throw new SecurityException("peer lost during forward");
        } catch (RemoteException unavailable) {
            // Once armed, a transport failure is sticky revocation, never
            // proof of death and never permission to arm another epoch.
            binding.revoked.set(true);
            throw new SecurityException("peer forward transport unavailable");
        } finally {
            Binder.restoreCallingIdentity(callingIdentity);
            data.recycle(); reply.recycle();
            if (mem != null) mem.close();
        }
    }

    @Override public IBinder onBind(Intent intent) {
        requireDiagnosticProcess();
        return endpoint;
    }
    @Override public void onDestroy() {
        EpochBinding binding = armed;
        if (binding != null) binding.revoke();
        super.onDestroy();
    }
    @Override public int onStartCommand(Intent intent, int flags, int startId) {
        stopSelf(startId);
        return START_NOT_STICKY;
    }
}
