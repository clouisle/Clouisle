# Security Policy

Clouisle is a self-hosted platform, so vulnerabilities in this repository can affect every deployment that runs it. We take security reports seriously and appreciate responsible disclosure.

## Supported Versions

| Version | Supported |
| --- | --- |
| Latest release on `main` (current `0.x` line) | ✅ |
| Older releases and pre-release tags (`-beta.*`) | ❌ |

Fixes are shipped on `main` and included in the next tagged release. If you run an older version, please reproduce the issue on the latest release before reporting.

Pre-release tags (`-beta.*`) publish versioned images only and never move the `latest` tag that the default Compose and Helm configurations pull, so a default deployment stays on a supported stable release.

## Reporting a Vulnerability

**Please do not open a public issue, discussion, or pull request for a security problem.**

Use GitHub's private vulnerability reporting:

👉 **[Report a vulnerability privately](https://github.com/clouisle/Clouisle/security/advisories/new)**

That channel is encrypted, visible only to the maintainers, and gives us a private advisory where we can coordinate a fix and a disclosure date with you.

If you cannot use GitHub, email the maintainers at `security@clouisle.asia` with the same information.

### What to include

- A description of the vulnerability and its impact (what an attacker can do).
- Affected version, commit SHA, or tag.
- Step-by-step reproduction, proof-of-concept, or request/response traces.
- Any suggested fix or mitigation, if you have one.
- Whether you intend to publish a write-up, and your preferred disclosure timeline.

### What to expect

| Stage | Target |
| --- | --- |
| Acknowledgement of the report | Within 3 business days |
| Initial assessment and severity triage | Within 7 business days |
| Fix or mitigation plan for confirmed issues | Communicated with the assessment; critical issues are prioritized |
| Coordinated disclosure | Default 90 days after acknowledgement, or earlier if a fix is released |

We will keep you updated through the private advisory and credit you in the published advisory unless you ask us not to.

### Scope

In scope:

- The backend (`backend/`) and frontend (`frontend/`) code in this repository.
- Sandboxed code and tool execution, authentication/authorization, tenant isolation, knowledge base and RAG pipelines.
- Official deployment assets in `deploy/` and `.github/workflows/`.

Out of scope:

- Vulnerabilities in third-party dependencies without a demonstrated impact in Clouisle — report those upstream and let us know.
- Misconfiguration of a self-hosted deployment (exposed ports, weak admin credentials, missing TLS, leaked `.env` files) that is not caused by a bug in this repository.
- Findings from automated scanners without a concrete, reproducible impact.

### Safe harbor

We will not pursue legal action against good-faith security research that follows this policy, avoids privacy violations, data destruction, and service disruption, and gives us reasonable time to fix the issue before disclosure.
