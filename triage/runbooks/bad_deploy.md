# Bad deployment / regression after release
Category: bad_deploy

Symptoms: error rate jumps right after a release, new exceptions such as NullPointerException or stack traces, 5xx errors starting at a precise time, behavior that was fine on the previous version.

Investigate:
- Compare the first error timestamp with the most recent deployment time.
- Check the release diff and the new code path named in the stack trace.
- Confirm resource metrics are normal so the regression is code, not capacity.

Mitigate:
- Roll back to the previous release, then fix forward with a test for the failing path.
- Pause further rollouts until the cause is confirmed.
