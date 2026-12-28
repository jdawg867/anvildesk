package io.github.jdawg867.anvildesk.m8;

/**
 * Passive admission gate for diagnostic two-peer generations. The caller must
 * supply exact Binder death-recipient evidence, never PID or socket-EOF evidence.
 * Does not bind, kill, map, restart, or authorize native loading.
 */
public final class M8ProcessEpoch {
    public enum Role { SERVER, RENDERER }
    public enum Phase { IDLE, ADMITTING, ACTIVE, QUARANTINED, RETIRED, FAILED }

    public static final class Ticket {
        private final long generation;
        private Ticket(long generation) { this.generation = generation; }
        public long generation() { return generation; }
    }

    private static final class Peer {
        final Object endpoint;
        final String incarnation;
        boolean watched;
        boolean dead;
        Peer(Object endpoint, String incarnation) {
            this.endpoint = endpoint;
            this.incarnation = incarnation;
        }
    }

    private final Peer[] peers = new Peer[Role.values().length];
    private final String[] previous = new String[Role.values().length];
    private Phase phase = Phase.IDLE;
    private Ticket current;
    private long generation;

    public synchronized Ticket begin() {
        if (phase != Phase.IDLE && phase != Phase.RETIRED) return null;
        if (generation == Long.MAX_VALUE) { phase = Phase.FAILED; return null; }
        for (int i = 0; i < peers.length; i++) {
            previous[i] = peers[i] == null ? null : peers[i].incarnation;
            peers[i] = null;
        }
        current = new Ticket(++generation);
        phase = Phase.ADMITTING;
        return current;
    }

    public synchronized boolean register(Ticket ticket, Role role, Object endpoint,
                                         String incarnation) {
        if (ticket == null || ticket != current || phase != Phase.ADMITTING
                || role == null || endpoint == null || incarnation == null
                || incarnation.trim().isEmpty() || peers[role.ordinal()] != null) return false;
        for (Peer peer : peers) {
            if (peer != null && (peer.endpoint == endpoint
                    || peer.incarnation.equals(incarnation))) return false;
        }
        for (String old : previous) if (incarnation.equals(old)) return false;
        peers[role.ordinal()] = new Peer(endpoint, incarnation);
        return true;
    }

    private Peer exact(Ticket ticket, Role role, Object endpoint) {
        if (ticket == null || ticket != current || role == null || endpoint == null) return null;
        Peer peer = peers[role.ordinal()];
        return peer != null && peer.endpoint == endpoint ? peer : null;
    }

    /** Called only after linkToDeath succeeds for this exact endpoint. */
    public synchronized boolean watched(Ticket ticket, Role role, Object endpoint) {
        Peer peer = exact(ticket, role, endpoint);
        if (phase != Phase.ADMITTING || peer == null || peer.dead || peer.watched) return false;
        peer.watched = true;
        for (Peer p : peers) if (p == null || !p.watched || p.dead) return true;
        phase = Phase.ACTIVE;
        return true;
    }

    /** Transport loss is quarantine, not death evidence. */
    public synchronized boolean unavailable(Ticket ticket, Role role, Object endpoint) {
        Peer peer = exact(ticket, role, endpoint);
        if (peer == null || peer.dead || phase == Phase.FAILED || phase == Phase.RETIRED) return false;
        phase = Phase.QUARANTINED;
        return true;
    }

    /** Only exact remote Binder death recipients may deliver this observation. */
    public synchronized boolean died(Ticket ticket, Role role, Object endpoint) {
        Peer peer = exact(ticket, role, endpoint);
        if (peer == null || peer.dead || phase == Phase.FAILED || phase == Phase.RETIRED) return false;
        peer.dead = true;
        phase = Phase.QUARANTINED;
        for (Peer p : peers) if (p == null || !p.dead) return true;
        phase = Phase.RETIRED;
        return true;
    }

    /** Uncertain ownership or failed death registration never grants a new epoch. */
    public synchronized void fail(Ticket ticket) {
        if (ticket != null && ticket == current) phase = Phase.FAILED;
    }

    public synchronized Phase phase() { return phase; }

    public synchronized boolean diagnosticBackingAllowed(Ticket ticket) {
        return ticket != null && ticket == current && phase == Phase.ACTIVE;
    }
}
