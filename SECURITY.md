# Security Policy

## Supported Versions

| Version | Supported |
| :--- | :---: |
| `v2.3.x` | Yes |
| `< v2.3.0` | No |

## Reporting a Vulnerability

Please **do not** report security vulnerabilities through public GitHub issues, discussions, or pull requests.

Send a private report to **dilipsahuop@gmail.com** with:
- A clear description of the vulnerability and potential impact
- Steps to reproduce or a minimal proof of concept
- Affected components or endpoints

Reports are acknowledged within **48 hours**, with status updates provided as remediation progresses.

## Automated Security Controls

- **Static Analysis:** CodeQL scans Python and TypeScript/JavaScript code on every push and pull request.
- **Dependency Hygiene:** Dependabot monitors backend and frontend dependencies for known vulnerabilities.
- **Secret Protection:** Repository secret scanning and push protection are enabled; environment files containing credentials are excluded via `.gitignore`.
- **Database Isolation:** Tenant-scoped PostgreSQL tables enforce Row-Level Security (`FORCE ROW LEVEL SECURITY`).
