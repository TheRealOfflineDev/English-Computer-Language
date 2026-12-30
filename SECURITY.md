# Security policy

## Supported versions

Security reports are currently accepted for the latest source on the default branch. ECL is an early-stage project and does not yet publish signed binary releases.

## Reporting a vulnerability

Please do not report exploitable issues in a public issue. Contact the repository owner privately through GitHub's private vulnerability reporting feature when enabled. Include the affected commit/version, impact, and a minimal safe reproduction. Do not include real credentials, personal data, or third-party targets.

## Important trust boundaries

- ECL's normal parser does not expose arbitrary Python evaluation.
- The `raw` library is disabled by default, but when enabled its code runs with the user's permissions and is not sandboxed.
- Python files launched by ECL run as ordinary Python with the user's permissions and are not sandboxed.
- Network access is opt-in. ECL file access is intended to be restricted to the script directory; report any demonstrated path escape.
- The runtime control endpoint is intended to bind to loopback and authenticate using a per-user token.

Do not run untrusted ECL, Python, or custom-library files with raw Python enabled.
