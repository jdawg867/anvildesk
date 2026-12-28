package io.github.jdawg867.anvildesk.m8;

import static org.junit.Assert.*;
import static io.github.jdawg867.anvildesk.m8.M8ProcessEpoch.Role.*;
import android.content.ComponentName;
import android.content.Context;
import android.content.Intent;
import android.content.ServiceConnection;
import android.os.Binder;
import android.os.IBinder;
import android.os.Parcel;
import android.os.Process;
import android.os.SharedMemory;
import androidx.test.ext.junit.runners.AndroidJUnit4;
import androidx.test.platform.app.InstrumentationRegistry;
import java.nio.ByteBuffer;
import java.util.concurrent.CountDownLatch;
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
        Info(Parcel reply) {
            incarnation = reply.readString();
            pid = reply.readInt();
            generation = reply.readLong();
            marker = reply.readInt();
            nativeRole = reply.readInt();
            nativeGeneration = reply.readLong();
            nativeActive = reply.readInt() == 1;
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
}
