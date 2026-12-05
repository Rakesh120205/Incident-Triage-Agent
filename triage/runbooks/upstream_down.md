# Upstream dependency down
Category: upstream_down

Symptoms: connection refused, circuit breaker open, calls to another internal service fail, stale or cached data being served, errors that name a downstream service and port.

Investigate:
- Identify the dependency named in the errors and check its service status and logs.
- Check why the dependency stopped: crash, failed deploy, permission or resource problem.
- Confirm the network path is fine so this is the dependency, not connectivity.

Mitigate:
- Restart or restore the dependency; keep the circuit breaker and cache fallbacks in place.
- Fix the dependency's startup failure before restarting it repeatedly.
