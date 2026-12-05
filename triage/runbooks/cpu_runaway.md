# Runaway process saturating CPU
Category: cpu_runaway

Symptoms: CPU at 100%, load average very high, other jobs starved, one process using several cores, retry loops with no progress, job running far longer than expected.

Investigate:
- List top CPU consumers and the start time and command of the worst one.
- Check its logs for an infinite loop or retry storm.
- Check whether it was started by a scheduler and is safe to kill.

Mitigate:
- Terminate the runaway process (SIGTERM first) and let the scheduler re-run it after a fix.
- Add a runtime limit and retry cap to the job.
