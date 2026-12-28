package io.github.jdawg867.anvildesk.m8;

/**
 * Opt-in coordinator only. Reuses the two-peer D3 gate and adds the exact
 * supervisor incarnation/endpoint and watch. No process launch or restart.
 * Never treat a PID, transport loss, or automatic rebinding as death.
 */
final class M8DiagnosticRecoveryEpoch {
    private final M8ProcessEpoch peers = new M8ProcessEpoch();
    private final Object[] endpoints = new Object[M8ProcessEpoch.Role.values().length];
    private final String[] incarnations = new String[endpoints.length];
    private M8ProcessEpoch.Ticket current;
    private Object supervisor;
    private String supervisorIncarnation, previousSupervisor;
    private boolean supervisorWatched, supervisorUnavailable, supervisorDead, failed;

    synchronized M8ProcessEpoch.Ticket begin() {
        if (failed || (current != null &&
                (!supervisorDead || peers.phase() != M8ProcessEpoch.Phase.RETIRED))) return null;
        M8ProcessEpoch.Ticket next = peers.begin();
        if (next == null) return null;
        previousSupervisor = supervisorIncarnation;
        supervisor = null;
        supervisorIncarnation = null;
        supervisorWatched = supervisorUnavailable = supervisorDead = false;
        java.util.Arrays.fill(endpoints, null);
        java.util.Arrays.fill(incarnations, null);
        current = next;
        return current;
    }

    private boolean current(M8ProcessEpoch.Ticket ticket) {
        return !failed && ticket != null && ticket == current;
    }

    synchronized boolean registerPeer(M8ProcessEpoch.Ticket ticket, M8ProcessEpoch.Role role,
                                      Object endpoint, String incarnation) {
        if (!current(ticket) || supervisorUnavailable || supervisorDead || role == null || endpoint == null
                || incarnation == null || endpoint == supervisor
                || incarnation.equals(supervisorIncarnation)
                || incarnation.equals(previousSupervisor)) return false;
        if (!peers.register(ticket, role, endpoint, incarnation)) return false;
        endpoints[role.ordinal()] = endpoint;
        incarnations[role.ordinal()] = incarnation;
        return true;
    }

    synchronized boolean watchedPeer(M8ProcessEpoch.Ticket ticket, M8ProcessEpoch.Role role,
                                     Object endpoint) {
        return current(ticket) && !supervisorUnavailable && !supervisorDead && peers.watched(ticket, role, endpoint);
    }

    synchronized boolean peerUnavailable(M8ProcessEpoch.Ticket ticket, M8ProcessEpoch.Role role,
                                         Object endpoint) {
        return current(ticket) && peers.unavailable(ticket, role, endpoint);
    }

    synchronized boolean peerDied(M8ProcessEpoch.Ticket ticket, M8ProcessEpoch.Role role,
                                  Object endpoint) {
        return current(ticket) && peers.died(ticket, role, endpoint);
    }

    synchronized boolean registerSupervisor(M8ProcessEpoch.Ticket ticket, Object endpoint,
                                            String incarnation) {
        if (!current(ticket) || supervisor != null || supervisorDead || endpoint == null
                || incarnation == null || incarnation.trim().isEmpty()
                || incarnation.equals(previousSupervisor)
                || (peers.phase() != M8ProcessEpoch.Phase.ADMITTING
                    && peers.phase() != M8ProcessEpoch.Phase.ACTIVE)) return false;
        for (int i = 0; i < endpoints.length; ++i)
            if (endpoints[i] == endpoint || incarnation.equals(incarnations[i])) return false;
        supervisor = endpoint;
        supervisorIncarnation = incarnation;
        return true;
    }

    synchronized boolean watchedSupervisor(M8ProcessEpoch.Ticket ticket, Object endpoint) {
        if (!current(ticket) || endpoint == null || endpoint != supervisor
                || supervisorUnavailable || supervisorDead || supervisorWatched) return false;
        supervisorWatched = true;
        return true;
    }

    private void quarantinePeers(M8ProcessEpoch.Ticket ticket) {
        for (M8ProcessEpoch.Role role : M8ProcessEpoch.Role.values())
            if (endpoints[role.ordinal()] != null)
                peers.unavailable(ticket, role, endpoints[role.ordinal()]);
    }

    synchronized boolean supervisorUnavailable(M8ProcessEpoch.Ticket ticket, Object endpoint) {
        if (!current(ticket) || endpoint == null || endpoint != supervisor
                || supervisorDead || supervisorUnavailable) return false;
        supervisorUnavailable = true;
        quarantinePeers(ticket);
        return true;
    }

    synchronized boolean supervisorDied(M8ProcessEpoch.Ticket ticket, Object endpoint) {
        if (!current(ticket) || endpoint == null || endpoint != supervisor || supervisorDead)
            return false;
        supervisorDead = true;
        supervisorUnavailable = true;
        // Supervisor failure removes admission, but is NOT either peer death.
        quarantinePeers(ticket);
        return true;
    }

    synchronized void fail(M8ProcessEpoch.Ticket ticket) {
        if (ticket == current && ticket != null) {
            failed = true;
            peers.fail(ticket);
        }
    }

    synchronized boolean permits(M8ProcessEpoch.Ticket ticket, Object exactSupervisor) {
        return current(ticket) && exactSupervisor != null && exactSupervisor == supervisor
                && supervisorWatched && !supervisorUnavailable && !supervisorDead
                && peers.diagnosticBackingAllowed(ticket);
    }

    synchronized boolean peerBackingAllowed(M8ProcessEpoch.Ticket ticket) {
        return permits(ticket, supervisor);
    }

    synchronized M8ProcessEpoch.Phase peerPhase() { return peers.phase(); }
}
