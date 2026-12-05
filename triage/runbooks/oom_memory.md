# Out-of-memory crashes and pod restarts
Category: oom_memory

Symptoms: service restarts repeatedly, exit code 137, OOMKilled, java.lang.OutOfMemoryError, heap exhaustion, garbage collection overhead, container memory near its limit.

Investigate:
- Check container memory usage against the limit and the last termination reason.
- Look for growing caches, unbounded queues or a memory leak after a recent release.
- Capture a heap dump before restarting if the service is still up.

Mitigate:
- Restart the affected pods; raise the memory limit temporarily if traffic is high.
- Roll back the release if the leak started with a deployment.
