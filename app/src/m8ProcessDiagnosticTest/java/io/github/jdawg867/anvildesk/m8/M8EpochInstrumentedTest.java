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
            this.supervisor = supervisor;
        }

        @Override public synchronized void onServiceConnected(ComponentName name, IBinder binder) {
            // Automatic Android rebinding is not admission. Keep the first exact endpoint only.
            if (endpoint == null && connected.getCount() != 0) endpoint = binder;
            connected.countDown();
        }
        @Override public void onServiceDisconnected(ComponentName name) {
            gate.unavailable(ticket, role, endpoint);
        }
        @Override public void onBindingDied(ComponentName name) {
            gate.unavailable(ticket, role, endpoint);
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
            assertTrue(gate.register(ticket, role, exact, incarnation));
            recipient = () -> {
                if (gate.died(ticket, role, exact)) died.countDown();
            };
            try {
                exact.linkToDeath(recipient, 0);
            } catch (Exception error) {
                gate.fail(ticket);
                throw error;
            }
            assertTrue(gate.watched(ticket, role, exact));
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
            assertTrue(gate.diagnosticBackingAllowed(ticket));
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
            assertTrue(gate.diagnosticBackingAllowed(ticket));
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
        final CountDownLatch connected = new CountDownLatch(1), died = new CountDownLatch(1);
        volatile IBinder endpoint;
        IBinder.DeathRecipient recipient;
        String incarnation;
        int pid;
        boolean bound;

        Supervisor(Context context) { this.context = context; }
        @Override public synchronized void onServiceConnected(ComponentName name, IBinder binder) {
            if (endpoint == null && connected.getCount() != 0) endpoint = binder;
            connected.countDown();
        }
        @Override public void onServiceDisconnected(ComponentName name) { }
        @Override public void onBindingDied(ComponentName name) { connected.countDown(); }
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
            recipient = died::countDown;
            exact.linkToDeath(recipient, 0);
        }
        void forward(Peer peer, int operation, SharedMemory mem, IBinder observer) throws Exception {
            assertTrue(peer.gate.diagnosticBackingAllowed(peer.ticket));
            Parcel data = Parcel.obtain(), reply = Parcel.obtain();
            try {
                data.writeInterfaceToken(M8EpochSupervisorService.DESCRIPTOR);
                data.writeString(incarnation);
                data.writeStrongBinder(peer.endpoint);
                data.writeString(peer.incarnation);
                data.writeInt(peer.nativeRole());
                data.writeLong(peer.ticket.generation());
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

    private static void confirmThreeProcesses(Peer server, Peer renderer, Supervisor supervisor) {
        assertNotEquals(server.pid, renderer.pid);
        assertNotEquals(server.pid, supervisor.pid);
        assertNotEquals(renderer.pid, supervisor.pid);
        assertTrue(server.gate.diagnosticBackingAllowed(server.ticket));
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
}
