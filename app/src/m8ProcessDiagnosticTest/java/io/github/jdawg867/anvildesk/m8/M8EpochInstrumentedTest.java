package io.github.jdawg867.anvildesk.m8;

import static org.junit.Assert.*;
import static io.github.jdawg867.anvildesk.m8.M8ProcessEpoch.Role.*;
import android.content.ComponentName;
import android.content.Context;
import android.content.Intent;
import android.content.ServiceConnection;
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
        Info(Parcel reply) {
            incarnation = reply.readString();
            pid = reply.readInt();
            generation = reply.readLong();
            marker = reply.readInt();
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
        final CountDownLatch connected = new CountDownLatch(1);
        final CountDownLatch died = new CountDownLatch(1);
        volatile IBinder endpoint;
        String incarnation;
        int pid;
        boolean bound;
        IBinder.DeathRecipient recipient;

        Peer(Context context, M8ProcessEpoch gate, M8ProcessEpoch.Ticket ticket,
             M8ProcessEpoch.Role role) {
            this.context = context; this.gate = gate; this.ticket = ticket; this.role = role;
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

        void map(SharedMemory mem) throws Exception {
            assertTrue(gate.diagnosticBackingAllowed(ticket));
            Parcel data = Parcel.obtain(), reply = Parcel.obtain();
            try {
                data.writeInterfaceToken(M8EpochPeerService.DESCRIPTOR);
                data.writeString(incarnation);
                data.writeLong(ticket.generation());
                data.writeTypedObject(mem, 0);
                assertTrue(endpoint.transact(M8EpochPeerService.MAP, data, reply, 0));
                reply.readException();
                assertEquals(0, reply.dataAvail());
            } finally { data.recycle(); reply.recycle(); }
        }

        void retire() throws Exception {
            Parcel data = Parcel.obtain();
            try {
                data.writeInterfaceToken(M8EpochPeerService.DESCRIPTOR);
                data.writeString(incarnation);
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

    @Test public void twoPeersMustDieBeforeFreshMapping() throws Exception {
        Context context = InstrumentationRegistry.getInstrumentation().getTargetContext();
        assertEquals("io.github.jdawg867.anvildesk.m8processdiag", context.getPackageName());
        M8ProcessEpoch gate = new M8ProcessEpoch();
        M8ProcessEpoch.Ticket first = gate.begin();
        try (Peer server = new Peer(context, gate, first, SERVER);
             Peer renderer = new Peer(context, gate, first, RENDERER)) {
            server.bind(); renderer.bind();
            assertNotEquals(server.pid, renderer.pid);
            assertTrue(gate.diagnosticBackingAllowed(first));
            try (SharedMemory old = SharedMemory.create("m8d3-old", 4096)) {
                ByteBuffer oldMap = old.mapReadWrite();
                try {
                    oldMap.putInt(0, 0x12345678);
                    server.map(old); renderer.map(old);
                    assertEquals(0x12345678, server.info().marker);
                    assertEquals(0x12345678, renderer.info().marker);
                    assertEquals(first.generation(), renderer.info().generation);
                    // Simulated transport loss is not either peer's death.
                    assertTrue(gate.unavailable(first, SERVER, server.endpoint));
                    assertNull(gate.begin());
                    assertFalse(gate.diagnosticBackingAllowed(first));
                    server.retire(); server.close();
                    assertEquals(M8ProcessEpoch.Phase.QUARANTINED, gate.phase());
                    assertNull(gate.begin());
                    assertTrue(renderer.endpoint.isBinderAlive());
                    assertEquals(0x12345678, renderer.info().marker);
                    renderer.retire(); renderer.close();
                    assertEquals(M8ProcessEpoch.Phase.RETIRED, gate.phase());
                    M8ProcessEpoch.Ticket next = gate.begin();
                    assertNotNull(next);
                    assertFalse(gate.died(first, SERVER, server.endpoint));
                    try (Peer freshServer = new Peer(context, gate, next, SERVER);
                         Peer freshRenderer = new Peer(context, gate, next, RENDERER)) {
                        freshServer.bind(); freshRenderer.bind();
                        assertNotEquals(server.incarnation, freshServer.incarnation);
                        assertNotEquals(renderer.incarnation, freshRenderer.incarnation);
                        assertNotEquals(freshServer.pid, freshRenderer.pid);
                        assertTrue(gate.diagnosticBackingAllowed(next));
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
