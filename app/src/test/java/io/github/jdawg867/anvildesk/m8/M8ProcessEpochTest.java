package io.github.jdawg867.anvildesk.m8;

import static org.junit.Assert.*;
import org.junit.Test;
import static io.github.jdawg867.anvildesk.m8.M8ProcessEpoch.Role.*;

public final class M8ProcessEpochTest {
    @Test public void requiresBothExactDeathsAndFreshIdentity() {
        M8ProcessEpoch gate = new M8ProcessEpoch();
        Object server = new Object(), renderer = new Object();
        M8ProcessEpoch.Ticket first = gate.begin();
        assertNotNull(first);
        assertFalse(gate.diagnosticBackingAllowed(first));
        assertTrue(gate.register(first, SERVER, server, "s1"));
        assertFalse(gate.register(first, RENDERER, server, "r1"));
        assertFalse(gate.register(first, RENDERER, renderer, "s1"));
        assertTrue(gate.watched(first, SERVER, server));
        assertFalse(gate.diagnosticBackingAllowed(first));
        assertTrue(gate.register(first, RENDERER, renderer, "r1"));
        assertTrue(gate.watched(first, RENDERER, renderer));
        assertTrue(gate.diagnosticBackingAllowed(first));
        assertTrue(gate.unavailable(first, SERVER, server));
        assertNull(gate.begin());
        assertFalse(gate.diagnosticBackingAllowed(first));
        assertFalse(gate.died(first, SERVER, renderer));
        assertTrue(gate.died(first, SERVER, server));
        assertFalse(gate.died(first, SERVER, server));
        assertNull(gate.begin());
        assertTrue(gate.died(first, RENDERER, renderer));
        assertEquals(M8ProcessEpoch.Phase.RETIRED, gate.phase());
        M8ProcessEpoch.Ticket next = gate.begin();
        assertNotNull(next);
        assertEquals(first.generation() + 1, next.generation());
        assertFalse(gate.register(next, SERVER, new Object(), "s1"));
        assertFalse(gate.died(first, RENDERER, renderer));
        assertFalse(gate.diagnosticBackingAllowed(next));
        Object server2 = new Object(), renderer2 = new Object();
        assertTrue(gate.register(next, SERVER, server2, "s2"));
        assertTrue(gate.register(next, RENDERER, renderer2, "r2"));
        assertTrue(gate.watched(next, SERVER, server2));
        assertTrue(gate.watched(next, RENDERER, renderer2));
        assertTrue(gate.diagnosticBackingAllowed(next));
        assertFalse(gate.unavailable(first, SERVER, server));
        assertFalse(gate.died(next, SERVER, server));
        assertTrue(gate.diagnosticBackingAllowed(next));
    }

    @Test public void partialAdmissionAndUncertainOwnershipFailClosed() {
        M8ProcessEpoch gate = new M8ProcessEpoch();
        Object server = new Object();
        M8ProcessEpoch.Ticket ticket = gate.begin();
        assertTrue(gate.register(ticket, SERVER, server, "s"));
        assertTrue(gate.died(ticket, SERVER, server));
        assertFalse(gate.watched(ticket, SERVER, server));
        assertFalse(gate.register(ticket, RENDERER, new Object(), "r"));
        assertNull(gate.begin());
        gate.fail(ticket);
        assertEquals(M8ProcessEpoch.Phase.FAILED, gate.phase());
        assertNull(gate.begin());
        assertFalse(gate.diagnosticBackingAllowed(ticket));
    }
}
