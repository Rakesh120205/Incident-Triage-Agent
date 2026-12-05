# DNS resolution failure
Category: dns_failure

Symptoms: no such host, temporary failure in name resolution, SERVFAIL, NXDOMAIN, lookup timeouts, one service cannot reach another by name while the IP address still works.

Investigate:
- Run lookups against each configured resolver and compare results.
- Check whether the target IP is reachable directly to separate DNS from network problems.
- Check the resolver or CoreDNS health and recent DNS record changes.

Mitigate:
- Fail over to a healthy resolver or restart the failing resolver.
- Restore the missing DNS record if it was changed or deleted.
