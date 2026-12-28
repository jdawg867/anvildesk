package io.github.jdawg867.anvildesk.m8;

import static org.junit.Assert.*;
import static io.github.jdawg867.anvildesk.m8.M8ProcessEpoch.Role.*;
import android.content.ComponentName;
import android.content.Context;
import android.content.Intent;
import android.content.ServiceConnection;
import android.os.Binder;
import android.os.IBinder;
import android.os.DeadObjectException;
import android.os.RemoteException;
import android.os.SystemClock;
import android.os.Parcel;
import android.os.Process;
import android.os.SharedMemory;
import androidx.test.ext.junit.runners.AndroidJUnit4;
import androidx.test.platform.app.InstrumentationRegistry;
import java.nio.ByteBuffer;
import java.util.concurrent.CountDownLatch;
import java.util.concurrent.ExecutionException;
import java.util.concurrent.ExecutorService;
import java.util.concurrent.Executors;
import java.util.concurrent.Future;
import java.util.concurrent.TimeUnit;
import org.junit.Test;
import org.junit.runner.RunWith;

/** Real Binder/process and shared-memory evidence; never loads Xlorie. */
@RunWith(AndroidJUnit4.class)
public final class M8EpochInstrumentedTest {
    private static final class Info {
        final String incarnation;
        final int pid;
        final long generation;
        final int marker;
        final int nativeRole;
        final long nativeGeneration;
        final boolean nativeActive;
        final boolean supervisorDied;
        final boolean quarantined;
        final int nativeAdmissionAttempts;
        final boolean nativeAdmittedOnce;
        final int discardedUnpublishedMappings;
        Info(Parcel reply) {
            incarnation = reply.readString();
            pid = reply.readInt();
            generation = reply.readLong();
            marker = reply.readInt();
            nativeRole = reply.readInt();
            nativeGeneration = reply.readLong();
            nativeActive = reply.readInt() == 1;
            supervisorDied = reply.readInt() == 1;
            quarantined = reply.readInt() == 1;
            nativeAdmissionAttempts = reply.readInt();
            nativeAdmittedOnce = reply.readInt() == 1;
            discardedUnpublishedMappings = reply.readInt();
            assertEquals(0, reply.dataAvail());
            assertNotNull(incarnation);
            assertTrue(pid > 0 && pid != Process.myPid());
        }
    }

    private static final class Peer implements ServiceConnection, AutoCloseable {
        final Context context;
        final M8ProcessEpoch gate;
        final M8DiagnosticRecoveryEpoch recovery;
        final M8ProcessEpoch.Ticket ticket;
        final M8ProcessEpoch.Role role;
        final IBinder supervisor;
        final CountDownLatch connected = new CountDownLatch(1);
        final CountDownLatch died = new CountDownLatch(1);
        volatile IBinder endpoint;
        String incarnation;
        int pid;
        boolean bound;
        IBinder.DeathRecipient recipient;

        Peer(Context context, M8ProcessEpoch gate, M8ProcessEpoch.Ticket ticket,
             M8ProcessEpoch.Role role, IBinder supervisor) {
            this.context = context; this.gate = gate; this.ticket = ticket; this.role = role;
            this.supervisor = supervisor; this.recovery = null;
        }
        Peer(Context context, M8DiagnosticRecoveryEpoch recovery, M8ProcessEpoch.Ticket ticket,
             M8ProcessEpoch.Role role) {
            this.context = context; this.gate = null; this.ticket = ticket; this.role = role;
            this.supervisor = null; this.recovery = recovery;
        }
        boolean backingAllowed() {
            return recovery == null ? gate.diagnosticBackingAllowed(ticket)
                    : recovery.peerBackingAllowed(ticket);
        }
        void unavailable() {
            if (recovery == null) gate.unavailable(ticket, role, endpoint);
            else recovery.peerUnavailable(ticket, role, endpoint);
        }
        void failWatch() {
            if (recovery == null) gate.fail(ticket);
            else recovery.fail(ticket);
        }

        @Override public synchronized void onServiceConnected(ComponentName name, IBinder binder) {
            // Automatic Android rebinding is not admission. Keep the first exact endpoint only.
            if (endpoint == null && connected.getCount() != 0) endpoint = binder;
            connected.countDown();
        }
        @Override public void onServiceDisconnected(ComponentName name) {
            unavailable();
        }
        @Override public void onBindingDied(ComponentName name) {
            unavailable();
            connected.countDown();
        }
        @Override public void onNullBinding(ComponentName name) {
            connected.countDown();
        }

        void bind() throws Exception {
            Class<?> service = role == SERVER ? M8EpochPeerService.Server.class
                    : M8EpochPeerService.Renderer.class;
            bound = context.bindService(new Intent(context, service), this, Context.BIND_AUTO_CREATE);
            assertTrue(bound);
            assertTrue("peer did not connect", connected.await(20, TimeUnit.SECONDS));
            IBinder exact = endpoint;
            assertNotNull(exact);
            assertNull("unexpected local Binder", exact.queryLocalInterface(M8EpochPeerService.DESCRIPTOR));
            Info info = info();
            incarnation = info.incarnation;
            pid = info.pid;
            assertEquals(0L, info.generation);
            assertEquals(0L, info.nativeGeneration);
            assertFalse(info.nativeActive);
            assertFalse(info.supervisorDied);
            assertFalse(info.quarantined);
            assertEquals(0, info.nativeAdmissionAttempts);
            assertFalse(info.nativeAdmittedOnce);
            assertEquals(0, info.discardedUnpublishedMappings);
            assertEquals(nativeRole(), info.nativeRole);
            assertTrue(recovery == null ? gate.register(ticket, role, exact, incarnation)
                    : recovery.registerPeer(ticket, role, exact, incarnation));
            recipient = () -> {
                boolean accepted = recovery == null ? gate.died(ticket, role, exact)
                        : recovery.peerDied(ticket, role, exact);
                if (accepted) died.countDown();
            };
            try {
                exact.linkToDeath(recipient, 0);
            } catch (Exception error) {
                failWatch();
                throw error;
            }
            assertTrue(recovery == null ? gate.watched(ticket, role, exact)
                    : recovery.watchedPeer(ticket, role, exact));
        }

        Info info() throws Exception {
            Parcel data = Parcel.obtain(), reply = Parcel.obtain();
            try {
                data.writeInterfaceToken(M8EpochPeerService.DESCRIPTOR);
                assertTrue(endpoint.transact(M8EpochPeerService.INFO, data, reply, 0));
                reply.readException();
                return new Info(reply);
            } finally { data.recycle(); reply.recycle(); }
        }

        int nativeRole() {
            return role == SERVER ? M8EpochPeerService.NATIVE_SERVER
                    : M8EpochPeerService.NATIVE_RENDERER;
        }
        int otherRole() {
            return role == SERVER ? M8EpochPeerService.NATIVE_RENDERER
                    : M8EpochPeerService.NATIVE_SERVER;
        }
        void identity(Parcel data, String peer, int claimedRole, long epoch, IBinder token) {
            data.writeInterfaceToken(M8EpochPeerService.DESCRIPTOR);
            data.writeString(peer);
            data.writeInt(claimedRole);
            data.writeLong(epoch);
            data.writeStrongBinder(token);
        }
        void admitRaw(String peer, int claimedRole, long epoch, IBinder token) throws Exception {
            Parcel data = Parcel.obtain(), reply = Parcel.obtain();
            try {
                identity(data, peer, claimedRole, epoch, token);
                assertTrue(endpoint.transact(M8EpochPeerService.ADMIT, data, reply, 0));
                reply.readException();
                assertEquals(0, reply.dataAvail());
            } finally { data.recycle(); reply.recycle(); }
        }
        void admit() throws Exception {
            assertTrue(backingAllowed());
            assertDenied(() -> admitRaw("wrong-incarnation", nativeRole(), ticket.generation(), supervisor));
            assertDenied(() -> admitRaw(incarnation, otherRole(), ticket.generation(), supervisor));
            assertDenied(() -> admitRaw(incarnation, nativeRole(), 0, supervisor));
            assertDenied(() -> admitRaw(incarnation, nativeRole(), ticket.generation(), null));
            assertFalse(info().nativeActive);
            admitRaw(incarnation, nativeRole(), ticket.generation(), supervisor);
            Info result = info();
            assertEquals(nativeRole(), result.nativeRole);
            assertEquals(ticket.generation(), result.nativeGeneration);
            assertTrue(result.nativeActive);
            assertTrue(probe(nativeRole(), ticket.generation()));
            assertFalse(probe(otherRole(), ticket.generation()));
            assertFalse(probe(nativeRole(), ticket.generation()+1));
            assertFalse(probe(nativeRole(), 0));
            assertDenied(() -> admitRaw(incarnation, nativeRole(), ticket.generation(), supervisor));
            assertDenied(() -> admitRaw(incarnation, nativeRole(), ticket.generation()+1, supervisor));
        }
        boolean probe(int candidateRole, long candidateEpoch) throws Exception {
            Parcel data = Parcel.obtain(), reply = Parcel.obtain();
            try {
                identity(data, incarnation, nativeRole(), ticket.generation(), supervisor);
                data.writeInt(candidateRole);
                data.writeLong(candidateEpoch);
                assertTrue(endpoint.transact(M8EpochPeerService.PROBE, data, reply, 0));
                reply.readException();
                boolean result = reply.readInt() == 1;
                assertEquals(0, reply.dataAvail());
                return result;
            } finally { data.recycle(); reply.recycle(); }
        }
        void mapRaw(SharedMemory mem, int claimedRole, long epoch, IBinder token) throws Exception {
            Parcel data = Parcel.obtain(), reply = Parcel.obtain();
            try {
                identity(data, incarnation, claimedRole, epoch, token);
                data.writeTypedObject(mem, 0);
                assertTrue(endpoint.transact(M8EpochPeerService.MAP, data, reply, 0));
                reply.readException();
                assertEquals(0, reply.dataAvail());
            } finally { data.recycle(); reply.recycle(); }
        }
        void map(SharedMemory mem) throws Exception {
            assertTrue(backingAllowed());
            assertDenied(() -> mapRaw(mem, otherRole(), ticket.generation(), supervisor));
            assertDenied(() -> mapRaw(mem, nativeRole(), ticket.generation()+1, supervisor));
            assertDenied(() -> mapRaw(mem, nativeRole(), ticket.generation(), new Binder()));
            assertEquals(0L, info().generation);
            mapRaw(mem, nativeRole(), ticket.generation(), supervisor);
            assertDenied(() -> mapRaw(mem, nativeRole(), ticket.generation(), supervisor));
        }
        void quarantine() throws Exception {
            Parcel data = Parcel.obtain(), reply = Parcel.obtain();
            try {
                identity(data, incarnation, nativeRole(), ticket.generation(), supervisor);
                assertTrue(endpoint.transact(M8EpochPeerService.QUARANTINE, data, reply, 0));
                reply.readException();
                assertEquals(0, reply.dataAvail());
                assertFalse(info().nativeActive);
                assertFalse(probe(nativeRole(), ticket.generation()));
                assertDenied(() -> admitRaw(incarnation, nativeRole(), ticket.generation()+1, supervisor));
            } finally { data.recycle(); reply.recycle(); }
        }

        boolean deathObserved(boolean expectedRevoked) throws Exception {
            Parcel data = Parcel.obtain(), reply = Parcel.obtain();
            try {
                data.writeInterfaceToken(M8EpochPeerService.DESCRIPTOR);
                data.writeString(incarnation);
                data.writeInt(nativeRole());
                data.writeLong(ticket.generation());
                assertTrue(endpoint.transact(M8EpochPeerService.DEATH_OBSERVED, data, reply, 0));
                reply.readException();
                boolean observed = reply.readInt() == 1;
                boolean attempted = reply.readInt() == 1;
                boolean revoked = reply.readInt() == 1;
                boolean active = reply.readInt() == 1;
                assertEquals(0, reply.dataAvail());
                if (observed && attempted) {
                    assertEquals(expectedRevoked, revoked);
                    assertFalse("native role still active after exact death", active);
                    return true;
                }
                return false;
            } finally { data.recycle(); reply.recycle(); }
        }
        void awaitSupervisorDeath(boolean expectedRevoked) throws Exception {
            long deadline = SystemClock.elapsedRealtime() + 20000;
            while (SystemClock.elapsedRealtime() < deadline) {
                if (deathObserved(expectedRevoked)) return;
                SystemClock.sleep(20);
            }
            fail("exact supervisor token death and native revocation were not observed");
        }
        Info awaitQuarantine() throws Exception {
            long deadline = SystemClock.elapsedRealtime() + 20000;
            do {
                Info result = info();
                if (result.supervisorDied && result.quarantined && !result.nativeActive) return result;
                SystemClock.sleep(20);
            } while (SystemClock.elapsedRealtime() < deadline);
            throw new AssertionError("native role did not retire after supervisor death");
        }
        void orphanRetirementRaw() throws Exception {
            Parcel data = Parcel.obtain(), reply = Parcel.obtain();
            try {
                data.writeInterfaceToken(M8EpochPeerService.DESCRIPTOR);
                data.writeString(incarnation);
                data.writeInt(nativeRole());
                data.writeLong(ticket.generation());
                assertTrue(endpoint.transact(M8EpochPeerService.RETIRE_ORPHAN_SELF, data, reply, 0));
                reply.readException();
            } finally { data.recycle(); reply.recycle(); }
        }
        void retireOrphan() throws Exception {
            try { orphanRetirementRaw(); }
            catch (DeadObjectException expected) { }
            assertTrue("exact orphan Binder death not observed", died.await(20, TimeUnit.SECONDS));
            assertFalse(endpoint.isBinderAlive());
        }

        void retire() throws Exception {
            Parcel data = Parcel.obtain();
            try {
                identity(data, incarnation, nativeRole(), ticket.generation(), supervisor);
                assertTrue(endpoint.transact(M8EpochPeerService.RETIRE_SELF, data, null,
                        IBinder.FLAG_ONEWAY));
            } finally { data.recycle(); }
            assertTrue("exact Binder death not observed", died.await(20, TimeUnit.SECONDS));
            assertFalse(endpoint.isBinderAlive());
        }

        @Override public void close() {
            if (endpoint != null && recipient != null && endpoint.isBinderAlive())
                endpoint.unlinkToDeath(recipient, 0);
            if (bound) { context.unbindService(this); bound = false; }
        }
    }

    private interface Operation { void run() throws Exception; }
    private static void assertDenied(Operation operation) throws Exception {
        try {
            operation.run();
            fail("expected exact ownership denial");
        } catch (SecurityException expected) { }
    }

    @Test public void twoPeersMustDieBeforeFreshMapping() throws Exception {
        Context context = InstrumentationRegistry.getInstrumentation().getTargetContext();
        assertEquals("io.github.jdawg867.anvildesk.m8processdiag", context.getPackageName());
        M8ProcessEpoch gate = new M8ProcessEpoch();
        IBinder supervisor = new Binder();
        M8ProcessEpoch.Ticket first = gate.begin();
        try (Peer server = new Peer(context, gate, first, SERVER, supervisor);
             Peer renderer = new Peer(context, gate, first, RENDERER, supervisor)) {
            server.bind(); renderer.bind();
            assertNotEquals(server.pid, renderer.pid);
            assertTrue(gate.diagnosticBackingAllowed(first));
            try (SharedMemory old = SharedMemory.create("m8d3-old", 4096)) {
                ByteBuffer oldMap = old.mapReadWrite();
                try {
                    oldMap.putInt(0, 0x12345678);
                    assertDenied(() -> server.mapRaw(old, server.nativeRole(), first.generation(), supervisor));
                    assertDenied(() -> renderer.mapRaw(old, renderer.nativeRole(), first.generation(), supervisor));
                    server.admit(); renderer.admit();
                    server.map(old); renderer.map(old);
                    assertEquals(0x12345678, server.info().marker);
                    assertEquals(0x12345678, renderer.info().marker);
                    assertEquals(first.generation(), renderer.info().generation);
                    // Simulated transport loss is not either peer's death.
                    assertTrue(gate.unavailable(first, SERVER, server.endpoint));
                    assertNull(gate.begin());
                    assertFalse(gate.diagnosticBackingAllowed(first));
                    server.quarantine(); renderer.quarantine();
                    assertDenied(() -> renderer.mapRaw(old, renderer.nativeRole(), first.generation(), supervisor));
                    server.retire(); server.close();
                    assertEquals(M8ProcessEpoch.Phase.QUARANTINED, gate.phase());
                    assertNull(gate.begin());
                    assertTrue(renderer.endpoint.isBinderAlive());
                    assertFalse(renderer.info().nativeActive);
                    assertFalse(renderer.probe(renderer.nativeRole(), first.generation()));
                    assertEquals(0x12345678, renderer.info().marker);
                    renderer.retire(); renderer.close();
                    assertEquals(M8ProcessEpoch.Phase.RETIRED, gate.phase());
                    M8ProcessEpoch.Ticket next = gate.begin();
                    assertNotNull(next);
                    assertFalse(gate.died(first, SERVER, server.endpoint));
                    try (Peer freshServer = new Peer(context, gate, next, SERVER, supervisor);
                         Peer freshRenderer = new Peer(context, gate, next, RENDERER, supervisor)) {
                        freshServer.bind(); freshRenderer.bind();
                        assertNotEquals(server.incarnation, freshServer.incarnation);
                        assertNotEquals(renderer.incarnation, freshRenderer.incarnation);
                        assertNotEquals(freshServer.pid, freshRenderer.pid);
                        assertTrue(gate.diagnosticBackingAllowed(next));
                        freshServer.admit(); freshRenderer.admit();
                        assertFalse(freshServer.probe(freshServer.nativeRole(), first.generation()));
                        assertFalse(freshRenderer.probe(freshRenderer.nativeRole(), first.generation()));
                        try (SharedMemory fresh = SharedMemory.create("m8d3-fresh", 4096)) {
                            ByteBuffer freshMap = fresh.mapReadWrite();
                            try {
                                freshMap.putInt(0, 0x23456789);
                                freshServer.map(fresh); freshRenderer.map(fresh);
                                assertEquals(0x23456789, freshServer.info().marker);
                                assertEquals(0x23456789, freshRenderer.info().marker);
                                assertEquals(next.generation(), freshRenderer.info().generation);
                                assertEquals(0x12345678, oldMap.getInt(0));
                                assertFalse(gate.died(first, RENDERER, renderer.endpoint));
                                assertTrue(gate.diagnosticBackingAllowed(next));
                                assertTrue(freshServer.probe(freshServer.nativeRole(), next.generation()));
                                assertTrue(freshRenderer.probe(freshRenderer.nativeRole(), next.generation()));
                                freshServer.quarantine(); freshRenderer.quarantine();
                                freshServer.retire(); freshServer.close();
                                assertNull(gate.begin());
                                freshRenderer.retire(); freshRenderer.close();
                                assertEquals(M8ProcessEpoch.Phase.RETIRED, gate.phase());
                            } finally { SharedMemory.unmap(freshMap); }
                        }
                    }
                } finally { SharedMemory.unmap(oldMap); }
            }
        }
    }

    private static final class Supervisor implements ServiceConnection, AutoCloseable {
        final Context context;
        final M8DiagnosticRecoveryEpoch recovery;
        final M8ProcessEpoch.Ticket ticket;
        final CountDownLatch connected = new CountDownLatch(1), died = new CountDownLatch(1);
        volatile IBinder endpoint;
        IBinder.DeathRecipient recipient;
        String incarnation;
        int pid;
        boolean bound;

        Supervisor(Context context) { this(context, null, null); }
        Supervisor(Context context, M8DiagnosticRecoveryEpoch recovery, M8ProcessEpoch.Ticket ticket) {
            this.context = context; this.recovery = recovery; this.ticket = ticket;
        }
        @Override public synchronized void onServiceConnected(ComponentName name, IBinder binder) {
            if (endpoint == null && connected.getCount() != 0) endpoint = binder;
            connected.countDown();
        }
        @Override public void onServiceDisconnected(ComponentName name) {
            if (recovery != null) recovery.supervisorUnavailable(ticket, endpoint);
        }
        @Override public void onBindingDied(ComponentName name) {
            if (recovery != null) recovery.supervisorUnavailable(ticket, endpoint);
            connected.countDown();
        }
        @Override public void onNullBinding(ComponentName name) { connected.countDown(); }

        void bind() throws Exception {
            bound = context.bindService(new Intent(context, M8EpochSupervisorService.class),
                    this, Context.BIND_AUTO_CREATE);
            assertTrue(bound);
            assertTrue(connected.await(20, TimeUnit.SECONDS));
            IBinder exact = endpoint;
            assertNotNull(exact);
            assertNull(exact.queryLocalInterface(M8EpochSupervisorService.DESCRIPTOR));
            Parcel data = Parcel.obtain(), reply = Parcel.obtain();
            try {
                data.writeInterfaceToken(M8EpochSupervisorService.DESCRIPTOR);
                assertTrue(exact.transact(M8EpochSupervisorService.INFO, data, reply, 0));
                reply.readException();
                incarnation = reply.readString();
                pid = reply.readInt();
                assertNotNull(incarnation);
                assertTrue(pid > 0 && pid != Process.myPid());
                assertEquals(0, reply.dataAvail());
            } finally { data.recycle(); reply.recycle(); }
            if (recovery != null)
                assertTrue(recovery.registerSupervisor(ticket, exact, incarnation));
            recipient = () -> {
                if (recovery == null || recovery.supervisorDied(ticket, exact)) died.countDown();
            };
            try {
                exact.linkToDeath(recipient, 0);
            } catch (Exception error) {
                if (recovery != null) recovery.fail(ticket);
                throw error;
            }
            if (recovery != null) assertTrue(recovery.watchedSupervisor(ticket, exact));
        }
        void armRaw(long epoch, IBinder server, String serverIncarnation,
                    IBinder renderer, String rendererIncarnation) throws Exception {
            Parcel data = Parcel.obtain(), reply = Parcel.obtain();
            try {
                data.writeInterfaceToken(M8EpochSupervisorService.DESCRIPTOR);
                data.writeString(incarnation);
                data.writeLong(epoch);
                data.writeStrongBinder(server);
                data.writeString(serverIncarnation);
                data.writeStrongBinder(renderer);
                data.writeString(rendererIncarnation);
                assertTrue(endpoint.transact(M8EpochSupervisorService.ARM_EPOCH, data, reply, 0));
                reply.readException();
                assertEquals(0, reply.dataAvail());
            } finally { data.recycle(); reply.recycle(); }
        }
        void arm(Peer server, Peer renderer) throws Exception {
            assertSame(server.ticket, renderer.ticket);
            assertTrue(server.backingAllowed() && renderer.backingAllowed());
            if (recovery != null) {
                assertSame(ticket, server.ticket);
                assertTrue(recovery.permits(ticket, endpoint));
            }
            armRaw(server.ticket.generation(), server.endpoint, server.incarnation,
                    renderer.endpoint, renderer.incarnation);
        }
        void forward(Peer peer, int operation, SharedMemory mem, IBinder observer) throws Exception {
            assertTrue(peer.backingAllowed());
            if (recovery != null) {
                assertSame(ticket, peer.ticket);
                assertTrue(recovery.permits(ticket, endpoint));
            }
            forwardRaw(peer.endpoint, peer.incarnation, peer.nativeRole(),
                    peer.ticket.generation(), operation, mem, observer);
        }
        void forwardRaw(IBinder peer, String peerIncarnation, int role, long generation,
                        int operation, SharedMemory mem, IBinder observer) throws Exception {
            Parcel data = Parcel.obtain(), reply = Parcel.obtain();
            try {
                data.writeInterfaceToken(M8EpochSupervisorService.DESCRIPTOR);
                data.writeString(incarnation);
                data.writeStrongBinder(peer);
                data.writeString(peerIncarnation);
                data.writeInt(role);
                data.writeLong(generation);
                data.writeInt(operation);
                data.writeStrongBinder(observer);
                if (operation == M8EpochSupervisorService.MAP) data.writeTypedObject(mem, 0);
                assertTrue(endpoint.transact(M8EpochSupervisorService.FORWARD, data, reply, 0));
                reply.readException();
                assertEquals(0, reply.dataAvail());
            } finally { data.recycle(); reply.recycle(); }
        }
        void admit(Peer peer) throws Exception {
            forward(peer, M8EpochSupervisorService.ADMIT, null, null);
            Info info = peer.info();
            assertTrue(info.nativeActive);
            assertTrue(info.nativeAdmittedOnce);
            assertEquals(1, info.nativeAdmissionAttempts);
            assertEquals(peer.ticket.generation(), info.nativeGeneration);
        }
        void map(Peer peer, SharedMemory mem) throws Exception {
            forward(peer, M8EpochSupervisorService.MAP, mem, null);
            assertEquals(peer.ticket.generation(), peer.info().generation);
        }
        void stop() throws Exception {
            Parcel data = Parcel.obtain();
            try {
                data.writeInterfaceToken(M8EpochSupervisorService.DESCRIPTOR);
                data.writeString(incarnation);
                assertTrue(endpoint.transact(M8EpochSupervisorService.RETIRE_SELF, data, null,
                        IBinder.FLAG_ONEWAY));
            } finally { data.recycle(); }
            assertTrue("exact supervisor process death not observed", died.await(20, TimeUnit.SECONDS));
            assertFalse(endpoint.isBinderAlive());
        }
        @Override public void close() {
            if (endpoint != null && recipient != null && endpoint.isBinderAlive())
                endpoint.unlinkToDeath(recipient, 0);
            if (bound) { context.unbindService(this); bound = false; }
        }
    }

    private static final class Pause extends Binder {
        final Peer peer;
        final int phase;
        final CountDownLatch reached = new CountDownLatch(1), release = new CountDownLatch(1);
        Pause(Peer peer, int phase) { this.peer = peer; this.phase = phase; }
        @Override protected boolean onTransact(int code, Parcel data, Parcel reply, int flags)
                throws RemoteException {
            if (code != IBinder.FIRST_CALL_TRANSACTION)
                return super.onTransact(code, data, reply, flags);
            if (Binder.getCallingUid() != Process.myUid() || Binder.getCallingPid() != peer.pid
                    || reply == null || (flags & IBinder.FLAG_ONEWAY) != 0)
                throw new SecurityException("unexpected diagnostic observer caller");
            data.enforceInterface(M8EpochPeerService.PAUSE_DESCRIPTOR);
            if (!peer.incarnation.equals(data.readString()) ||
                    data.readInt() != peer.nativeRole() ||
                    data.readLong() != peer.ticket.generation() || data.readInt() != phase)
                throw new SecurityException("unexpected diagnostic checkpoint");
            data.enforceNoDataAvail();
            reached.countDown();
            try {
                if (!release.await(45, TimeUnit.SECONDS))
                    throw new IllegalStateException("diagnostic checkpoint timeout");
            } catch (InterruptedException error) {
                Thread.currentThread().interrupt();
                throw new IllegalStateException(error);
            }
            reply.writeNoException();
            return true;
        }
    }

    private static Context diagnosticContext() {
        Context context = InstrumentationRegistry.getInstrumentation().getTargetContext();
        assertEquals("io.github.jdawg867.anvildesk.m8processdiag", context.getPackageName());
        return context;
    }

    private static void confirmThreeProcesses(Peer server, Peer renderer, Supervisor supervisor)
            throws Exception {
        assertNotEquals(server.pid, renderer.pid);
        assertNotEquals(server.pid, supervisor.pid);
        assertNotEquals(renderer.pid, supervisor.pid);
        assertTrue(server.backingAllowed() && renderer.backingAllowed());
        supervisor.arm(server, renderer);
    }

    private static void supervisorLost(M8ProcessEpoch gate, M8ProcessEpoch.Ticket ticket,
                                       Peer server, Peer renderer) throws Exception {
        // A supervisor death is neither of the two peer deaths.
        assertTrue(gate.unavailable(ticket, SERVER, server.endpoint));
        assertTrue(gate.unavailable(ticket, RENDERER, renderer.endpoint));
        assertFalse(gate.diagnosticBackingAllowed(ticket));
        assertNull(gate.begin());
        assertTrue(server.endpoint.isBinderAlive());
        assertTrue(renderer.endpoint.isBinderAlive());
        assertEquals(M8ProcessEpoch.Phase.QUARANTINED, gate.phase());
    }

    private static void retireBothOrphans(M8ProcessEpoch gate, M8ProcessEpoch.Ticket ticket,
                                           Peer server, Peer renderer) throws Exception {
        server.retireOrphan(); server.close();
        assertNull(gate.begin());
        assertEquals(M8ProcessEpoch.Phase.QUARANTINED, gate.phase());
        assertTrue(renderer.endpoint.isBinderAlive());
        renderer.retireOrphan(); renderer.close();
        assertEquals(M8ProcessEpoch.Phase.RETIRED, gate.phase());
        M8ProcessEpoch.Ticket next = gate.begin();
        assertNotNull(next);
        assertTrue(next.generation() > ticket.generation());
        assertFalse(gate.died(ticket, SERVER, server.endpoint));
    }

    @Test public void supervisorDeathRevokesLivePeers() throws Exception {
        Context context = diagnosticContext();
        M8ProcessEpoch gate = new M8ProcessEpoch();
        M8ProcessEpoch.Ticket ticket = gate.begin();
        try (Peer server = new Peer(context, gate, ticket, SERVER, null);
             Peer renderer = new Peer(context, gate, ticket, RENDERER, null);
             Supervisor supervisor = new Supervisor(context);
             SharedMemory mem = SharedMemory.create("m8d3d-live", 4096)) {
            server.bind(); renderer.bind(); supervisor.bind();
            confirmThreeProcesses(server, renderer, supervisor);
            ByteBuffer m = mem.mapReadWrite();
            try {
                m.putInt(0, 0x13572468);
                supervisor.admit(server); supervisor.admit(renderer);
                supervisor.map(server, mem); supervisor.map(renderer, mem);
                assertDenied(server::orphanRetirementRaw);
                assertDenied(renderer::orphanRetirementRaw);
                supervisor.stop();
                server.awaitSupervisorDeath(true); renderer.awaitSupervisorDeath(true);
                supervisorLost(gate, ticket, server, renderer);
                Info a = server.awaitQuarantine(), b = renderer.awaitQuarantine();
                assertTrue(a.nativeAdmittedOnce && b.nativeAdmittedOnce);
                assertEquals(ticket.generation(), a.generation);
                assertEquals(ticket.generation(), b.generation);
                assertEquals(0x13572468, a.marker);
                assertEquals(0x13572468, b.marker);
                assertDenied(() -> server.admitRaw(server.incarnation, server.nativeRole(),
                        ticket.generation()+1, new Binder()));
                assertDenied(() -> renderer.mapRaw(mem, renderer.nativeRole(),
                        ticket.generation(), new Binder()));
                retireBothOrphans(gate, ticket, server, renderer);
            } finally { SharedMemory.unmap(m); }
        }
    }

    private static void interruptedOperation(boolean duringMap) throws Exception {
        Context context = diagnosticContext();
        M8ProcessEpoch gate = new M8ProcessEpoch();
        M8ProcessEpoch.Ticket ticket = gate.begin();
        try (Peer server = new Peer(context, gate, ticket, SERVER, null);
             Peer renderer = new Peer(context, gate, ticket, RENDERER, null);
             Supervisor supervisor = new Supervisor(context);
             SharedMemory mem = SharedMemory.create("m8d3d-interrupted", 4096)) {
            server.bind(); renderer.bind(); supervisor.bind();
            confirmThreeProcesses(server, renderer, supervisor);
            ByteBuffer m = mem.mapReadWrite();
            try {
                m.putInt(0, 0x24681357);
                supervisor.admit(renderer);
                supervisor.map(renderer, mem);
                if (duringMap) supervisor.admit(server);
                Pause pause = new Pause(server, duringMap
                        ? M8EpochPeerService.BEFORE_MAPPING_PUBLICATION
                        : M8EpochPeerService.BEFORE_NATIVE_CLAIM);
                ExecutorService worker = Executors.newSingleThreadExecutor();
                Future<?> pending = worker.submit(() -> {
                    supervisor.forward(server, duringMap ? M8EpochSupervisorService.MAP
                            : M8EpochSupervisorService.ADMIT, duringMap ? mem : null, pause);
                    return null;
                });
                try {
                    try {
                        assertTrue("exact pause checkpoint not reached",
                                pause.reached.await(20, TimeUnit.SECONDS));
                        supervisor.stop();
                        // Read the sticky flag without waiting on the paused
                        // owner. This proves token death happened BEFORE resume.
                        server.awaitSupervisorDeath(duringMap);
                        renderer.awaitSupervisorDeath(true);
                        supervisorLost(gate, ticket, server, renderer);
                    } finally { pause.release.countDown(); }
                    try {
                        pending.get(20, TimeUnit.SECONDS);
                        fail("interrupted supervisor call returned success");
                    } catch (ExecutionException expected) {
                        assertTrue("unexpected interrupted call result: " + expected.getCause(),
                                expected.getCause() instanceof DeadObjectException);
                    }
                } finally {
                    pause.release.countDown();
                    worker.shutdownNow();
                    assertTrue(worker.awaitTermination(20, TimeUnit.SECONDS));
                }
                Info interrupted = server.awaitQuarantine(), other = renderer.awaitQuarantine();
                assertEquals(duringMap ? 1 : 0, interrupted.nativeAdmissionAttempts);
                assertEquals(duringMap, interrupted.nativeAdmittedOnce);
                assertEquals(duringMap ? 1 : 0, interrupted.discardedUnpublishedMappings);
                assertEquals(0L, interrupted.generation);
                assertEquals(0, interrupted.marker);
                assertTrue(other.nativeAdmittedOnce);
                assertEquals(ticket.generation(), other.generation);
                assertEquals(0x24681357, other.marker);
                assertDenied(() -> server.admitRaw(server.incarnation, server.nativeRole(),
                        ticket.generation()+1, new Binder()));
                retireBothOrphans(gate, ticket, server, renderer);
            } finally { SharedMemory.unmap(m); }
        }
    }

    @Test public void supervisorDeathBeforeNativeClaimDeniesAdmission() throws Exception {
        interruptedOperation(false);
    }
    @Test public void supervisorDeathBeforeMappingPublicationDiscardsCandidate() throws Exception {
        interruptedOperation(true);
    }

    @Test public void recoveryGateRequiresAllThreeExactDeaths() {
        M8DiagnosticRecoveryEpoch recovery = new M8DiagnosticRecoveryEpoch();
        M8ProcessEpoch.Ticket first = recovery.begin();
        Object server = new Object(), renderer = new Object(), supervisor = new Object();
        assertNotNull(first);
        assertTrue(recovery.registerPeer(first, SERVER, server, "s1"));
        assertTrue(recovery.watchedPeer(first, SERVER, server));
        assertTrue(recovery.registerPeer(first, RENDERER, renderer, "r1"));
        assertTrue(recovery.watchedPeer(first, RENDERER, renderer));
        assertFalse(recovery.peerBackingAllowed(first));
        assertFalse(recovery.registerSupervisor(first, server, "wrong"));
        assertTrue(recovery.registerSupervisor(first, supervisor, "c1"));
        assertFalse(recovery.permits(first, supervisor));
        assertFalse(recovery.watchedSupervisor(first, new Object()));
        assertTrue(recovery.watchedSupervisor(first, supervisor));
        assertTrue(recovery.permits(first, supervisor));
        assertFalse(recovery.permits(first, new Object()));

        // Transport unavailability is quarantine, not supervisor death.
        assertFalse(recovery.supervisorUnavailable(first, new Object()));
        assertTrue(recovery.supervisorUnavailable(first, supervisor));
        assertFalse(recovery.permits(first, supervisor));
        assertNull(recovery.begin());
        // Reverse failure order: even two exact peer deaths are insufficient
        // to admit a replacement while the old supervisor is still alive.
        assertTrue(recovery.peerDied(first, SERVER, server));
        assertFalse(recovery.permits(first, supervisor));
        assertNull(recovery.begin());
        assertTrue(recovery.peerDied(first, RENDERER, renderer));
        assertEquals(M8ProcessEpoch.Phase.RETIRED, recovery.peerPhase());
        assertNull(recovery.begin());
        assertFalse(recovery.supervisorDied(first, new Object()));
        assertNull(recovery.begin());
        assertTrue(recovery.supervisorDied(first, supervisor));

        M8ProcessEpoch.Ticket next = recovery.begin();
        assertNotNull(next);
        assertEquals(first.generation()+1, next.generation());
        Object s2 = new Object(), r2 = new Object(), c2 = new Object();
        assertFalse(recovery.registerSupervisor(next, c2, "c1"));
        assertTrue(recovery.registerSupervisor(next, c2, "c2"));
        assertTrue(recovery.watchedSupervisor(next, c2));
        assertFalse(recovery.peerBackingAllowed(next));
        assertFalse(recovery.registerPeer(next, SERVER, s2, "s1"));
        assertTrue(recovery.registerPeer(next, SERVER, s2, "s2"));
        assertTrue(recovery.watchedPeer(next, SERVER, s2));
        assertTrue(recovery.registerPeer(next, RENDERER, r2, "r2"));
        assertTrue(recovery.watchedPeer(next, RENDERER, r2));
        assertTrue(recovery.permits(next, c2));
        assertFalse(recovery.supervisorDied(first, supervisor));
        assertFalse(recovery.supervisorDied(next, supervisor));
        assertFalse(recovery.peerDied(first, SERVER, server));
        assertFalse(recovery.peerDied(next, RENDERER, renderer));
        assertTrue(recovery.permits(next, c2));

        // Supervisor-first failure also cannot turn old peers into death proof.
        assertTrue(recovery.supervisorDied(next, c2));
        assertFalse(recovery.permits(next, c2));
        assertNull(recovery.begin());
        assertTrue(recovery.peerDied(next, RENDERER, r2));
        assertNull(recovery.begin());
        assertTrue(recovery.peerDied(next, SERVER, s2));
        assertNotNull(recovery.begin());
    }

    private static void retireRecoveryEpoch(M8DiagnosticRecoveryEpoch recovery,
            M8ProcessEpoch.Ticket ticket, Supervisor supervisor, Peer server, Peer renderer)
            throws Exception {
        supervisor.stop();
        supervisor.close();
        server.awaitSupervisorDeath(true);
        renderer.awaitSupervisorDeath(true);
        assertFalse(recovery.permits(ticket, supervisor.endpoint));
        assertEquals(M8ProcessEpoch.Phase.QUARANTINED, recovery.peerPhase());
        assertNull(recovery.begin());
        assertTrue(server.endpoint.isBinderAlive() && renderer.endpoint.isBinderAlive());
        Info a = server.awaitQuarantine(), b = renderer.awaitQuarantine();
        assertTrue(a.nativeAdmittedOnce && b.nativeAdmittedOnce);
        assertEquals(ticket.generation(), a.generation);
        assertEquals(ticket.generation(), b.generation);
        server.retireOrphan(); server.close();
        assertNull("one surviving peer blocks replacement", recovery.begin());
        assertFalse(server.endpoint.isBinderAlive());
        assertTrue(renderer.endpoint.isBinderAlive());
        renderer.retireOrphan(); renderer.close();
        assertFalse(renderer.endpoint.isBinderAlive());
        assertEquals(M8ProcessEpoch.Phase.RETIRED, recovery.peerPhase());
    }

    @Test public void freshSupervisorAndPeersRecoverNewEpochAndBacking() throws Exception {
        Context context = diagnosticContext();
        M8DiagnosticRecoveryEpoch recovery = new M8DiagnosticRecoveryEpoch();
        M8ProcessEpoch.Ticket first = recovery.begin();
        assertNotNull(first);
        try (Peer oldServer = new Peer(context, recovery, first, SERVER);
             Peer oldRenderer = new Peer(context, recovery, first, RENDERER);
             Supervisor oldSupervisor = new Supervisor(context, recovery, first);
             SharedMemory old = SharedMemory.create("m8d3e-old", 4096)) {
            oldServer.bind(); oldRenderer.bind();
            assertFalse("no supervisor watch yet", recovery.peerBackingAllowed(first));
            oldSupervisor.bind();
            confirmThreeProcesses(oldServer, oldRenderer, oldSupervisor);
            ByteBuffer oldMap = old.mapReadWrite();
            try {
                oldMap.putInt(0, 0x13579ace);
                oldSupervisor.admit(oldServer); oldSupervisor.admit(oldRenderer);
                oldSupervisor.map(oldServer, old); oldSupervisor.map(oldRenderer, old);
                assertEquals(0x13579ace, oldServer.info().marker);
                assertEquals(0x13579ace, oldRenderer.info().marker);

                // Do not admit any replacement before exact death of all
                // three old processes. Retain old backing in the controller.
                retireRecoveryEpoch(recovery, first, oldSupervisor, oldServer, oldRenderer);
                M8ProcessEpoch.Ticket next = recovery.begin();
                assertNotNull(next);
                assertEquals(first.generation()+1, next.generation());
                assertFalse(recovery.registerSupervisor(next,
                        oldSupervisor.endpoint, oldSupervisor.incarnation));

                try (Peer freshServer = new Peer(context, recovery, next, SERVER);
                     Peer freshRenderer = new Peer(context, recovery, next, RENDERER);
                     Supervisor freshSupervisor = new Supervisor(context, recovery, next);
                     SharedMemory fresh = SharedMemory.create("m8d3e-fresh", 4096)) {
                    freshServer.bind(); freshRenderer.bind();
                    assertFalse(recovery.peerBackingAllowed(next));
                    freshSupervisor.bind();
                    assertTrue(recovery.permits(next, freshSupervisor.endpoint));
                    assertNotSame(oldSupervisor.endpoint, freshSupervisor.endpoint);
                    assertNotSame(oldServer.endpoint, freshServer.endpoint);
                    assertNotSame(oldRenderer.endpoint, freshRenderer.endpoint);
                    String[] oldIdentities = {oldServer.incarnation, oldRenderer.incarnation,
                            oldSupervisor.incarnation};
                    String[] newIdentities = {freshServer.incarnation, freshRenderer.incarnation,
                            freshSupervisor.incarnation};
                    for (String oldIdentity : oldIdentities)
                        for (String newIdentity : newIdentities)
                            assertNotEquals(oldIdentity, newIdentity);
                    assertNotEquals(freshSupervisor.incarnation, freshServer.incarnation);
                    assertNotEquals(freshSupervisor.incarnation, freshRenderer.incarnation);
                    assertNotEquals(freshServer.incarnation, freshRenderer.incarnation);

                    // Before arm, no forward can reach an unclaimed peer.
                    assertDenied(() -> freshSupervisor.forwardRaw(freshServer.endpoint,
                            freshServer.incarnation, freshServer.nativeRole(), next.generation(),
                            M8EpochSupervisorService.ADMIT, null, null));
                    // A swapped role pair and either transferred retired
                    // endpoint must produce a synchronous SecurityException,
                    // not an unhandled Binder transaction or transport error.
                    assertDenied(() -> freshSupervisor.armRaw(next.generation(),
                            freshRenderer.endpoint, freshRenderer.incarnation,
                            freshServer.endpoint, freshServer.incarnation));
                    assertFalse(oldServer.endpoint.isBinderAlive());
                    assertFalse(oldRenderer.endpoint.isBinderAlive());
                    assertDenied(() -> freshSupervisor.armRaw(next.generation(),
                            oldServer.endpoint, oldServer.incarnation,
                            freshRenderer.endpoint, freshRenderer.incarnation));
                    assertDenied(() -> freshSupervisor.armRaw(next.generation(),
                            freshServer.endpoint, freshServer.incarnation,
                            oldRenderer.endpoint, oldRenderer.incarnation));
                    assertDenied(() -> freshSupervisor.armRaw(next.generation(),
                            freshServer.endpoint, oldServer.incarnation,
                            freshRenderer.endpoint, freshRenderer.incarnation));
                    assertEquals(0, freshServer.info().nativeAdmissionAttempts);
                    assertEquals(0, freshRenderer.info().nativeAdmissionAttempts);
                    assertTrue(recovery.permits(next, freshSupervisor.endpoint));
                    // A denied preflight must not consume the one-shot latch.
                    confirmThreeProcesses(freshServer, freshRenderer, freshSupervisor);
                    assertDenied(() -> freshSupervisor.armRaw(next.generation(),
                            freshServer.endpoint, freshServer.incarnation,
                            freshRenderer.endpoint, freshRenderer.incarnation));

                    // Positive but stale epochs, swapped role, stale incarnation
                    // and stale endpoint are denied before the native claim.
                    assertDenied(() -> freshSupervisor.forwardRaw(freshServer.endpoint,
                            freshServer.incarnation, freshServer.nativeRole(), first.generation(),
                            M8EpochSupervisorService.ADMIT, null, null));
                    assertDenied(() -> freshSupervisor.forwardRaw(freshServer.endpoint,
                            oldServer.incarnation, freshServer.nativeRole(), next.generation(),
                            M8EpochSupervisorService.ADMIT, null, null));
                    assertDenied(() -> freshSupervisor.forwardRaw(freshServer.endpoint,
                            freshServer.incarnation, freshRenderer.nativeRole(), next.generation(),
                            M8EpochSupervisorService.ADMIT, null, null));
                    assertDenied(() -> freshSupervisor.forwardRaw(oldServer.endpoint,
                            oldServer.incarnation, freshServer.nativeRole(), next.generation(),
                            M8EpochSupervisorService.ADMIT, null, null));
                    assertDenied(() -> freshSupervisor.forwardRaw(oldRenderer.endpoint,
                            oldRenderer.incarnation, freshRenderer.nativeRole(), next.generation(),
                            M8EpochSupervisorService.ADMIT, null, null));
                    assertEquals(0, freshServer.info().nativeAdmissionAttempts);
                    assertEquals(0, freshRenderer.info().nativeAdmissionAttempts);

                    // Replaying old death observations cannot revoke the new epoch.
                    assertFalse(recovery.supervisorDied(first, oldSupervisor.endpoint));
                    assertFalse(recovery.supervisorDied(next, oldSupervisor.endpoint));
                    assertFalse(recovery.peerDied(first, SERVER, oldServer.endpoint));
                    assertFalse(recovery.peerDied(next, RENDERER, oldRenderer.endpoint));
                    assertFalse(recovery.permits(next, oldSupervisor.endpoint));
                    assertTrue(recovery.permits(next, freshSupervisor.endpoint));

                    ByteBuffer freshMap = fresh.mapReadWrite();
                    try {
                        assertEquals(0, freshMap.getInt(0));
                        freshMap.putInt(0, 0x2468bdf0);
                        freshSupervisor.admit(freshServer); freshSupervisor.admit(freshRenderer);
                        freshSupervisor.map(freshServer, fresh);
                        freshSupervisor.map(freshRenderer, fresh);
                        Info a = freshServer.info(), b = freshRenderer.info();
                        assertTrue(a.nativeActive && b.nativeActive);
                        assertEquals(next.generation(), a.generation);
                        assertEquals(next.generation(), b.generation);
                        assertEquals(next.generation(), a.nativeGeneration);
                        assertEquals(next.generation(), b.nativeGeneration);
                        assertEquals(0x2468bdf0, a.marker);
                        assertEquals(0x2468bdf0, b.marker);
                        assertEquals(0x13579ace, oldMap.getInt(0));

                        // Independent live writes prove this is a separate backing,
                        // not the old object resurfacing under a new ticket.
                        oldMap.putInt(0, 0x11223344);
                        assertEquals(0x2468bdf0, freshServer.info().marker);
                        assertEquals(0x2468bdf0, freshRenderer.info().marker);
                        freshMap.putInt(0, 0x55667788);
                        assertEquals(0x11223344, oldMap.getInt(0));
                        assertEquals(0x55667788, freshServer.info().marker);
                        assertEquals(0x55667788, freshRenderer.info().marker);

                        retireRecoveryEpoch(recovery, next, freshSupervisor, freshServer, freshRenderer);
                        assertEquals(0x11223344, oldMap.getInt(0));
                        assertEquals(0x55667788, freshMap.getInt(0));
                    } finally { SharedMemory.unmap(freshMap); }
                }
            } finally { SharedMemory.unmap(oldMap); }
        }
    }
}
