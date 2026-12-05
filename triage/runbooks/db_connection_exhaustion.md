# Database connection exhaustion
Category: db_connection_exhaustion

Symptoms: HTTP 500 errors, "too many connections", "remaining connection slots are reserved", connection pool timeouts, many sessions idle in transaction, application cannot reach the database.

Investigate:
- Count connections per application and state; look for idle in transaction sessions.
- Identify which service holds the most connections and whether it leaks them.
- Compare current connections with max_connections.

Mitigate:
- Terminate long-lived idle in transaction sessions from the leaking application.
- Fix the leaking client (missing commit or close), cap its pool size, consider a connection pooler.
