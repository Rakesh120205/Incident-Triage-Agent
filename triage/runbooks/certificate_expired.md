# Expired TLS certificate
Category: certificate_expired

Symptoms: TLS handshake failures, SSL errors, x509 certificate has expired, certificate verify failed, clients cannot connect over HTTPS, failures starting exactly at midnight or a known expiry time.

Investigate:
- Check the certificate notAfter date on the endpoint and on any intermediate certificates.
- Confirm renewal automation (certbot, cert-manager) ran and why it failed.

Mitigate:
- Renew or reissue the certificate and reload the proxy or gateway.
- Add expiry monitoring with alerts at 30, 14 and 7 days.
