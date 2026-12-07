# Demo service recovery
If the demo container is exited, inspect its identity and exit status before proposing start_container.
A restart requires explicit approval and a repairable target. Never restart to fix disk exhaustion.
Recovery requires a running container and three consecutive successful registered endpoint probes.
