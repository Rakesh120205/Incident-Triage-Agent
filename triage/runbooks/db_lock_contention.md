# Database lock contention and deadlocks
Category: db_lock_contention

Symptoms: updates time out, deadlock detected, could not obtain lock, lock wait timeout, requests blocked by another process, long waiting transactions.

Investigate:
- Query the lock wait view to find blocked and blocking sessions and what the blocker is running.
- Look for long batch jobs or migrations holding row or table locks.
- Check lock ordering across code paths if deadlocks repeat.

Mitigate:
- Terminate the blocking session if it is a safe, restartable batch job.
- Reschedule the batch job off-peak and process it in smaller transactions.
