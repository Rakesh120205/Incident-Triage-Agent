# Slow database query / missing index
Category: db_slow_query

Symptoms: p99 latency high, request timeouts, statement timeout errors, database CPU elevated, sequential scan on a large table, queries taking many seconds.

Investigate:
- List the slowest statements by mean time and look at the plan hint or EXPLAIN output.
- Look for Seq Scan on large tables, missing indexes, functions applied to indexed columns.
- Check whether the slowdown began after a schema change or data growth.

Mitigate:
- Add the missing index (concurrently), or rewrite the query.
- Cancel the worst offending queries if they are starving the database.
