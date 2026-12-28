# Security Policy

## Reporting a vulnerability

Please report security issues privately, with **Security > Report a vulnerability** on this GitHub repository. If that option is unavailable, contact the maintainer through the GitHub profile. Do not open a public issue or pull request with details that could help someone exploit the problem.

Include the affected version or commit, the steps to reproduce the issue, its possible impact and any suggested fix. Never send real passwords, tokens, keys or email content: use test values.

Please allow time to investigate and prepare a fix before sharing details publicly. The project does not guarantee a response time.

## Supported versions

Security fixes target the latest code on the `main` branch.

## What the server protects

- Access to the tools requires signing in through OAuth with a mailbox.
- Stored passwords and tokens are encrypted with `ENCRYPTION_KEY`.
- Only known OAuth redirect URIs are accepted.
- Failed logins, login requests, sent emails and registrations of assistants are rate limited.
- Signing out deletes the stored password and tokens of the session.
- Sending and deleting require the user's confirmation.

## Known limits

- Whoever runs the server holds the encryption key and can decrypt the stored passwords. Only sign in to a server you trust.
- Rate limits are kept in memory and start again after a restart.
- Emails can contain text written to manipulate an assistant. Read each confirmation before you accept it.
- The project is in early development and has not been independently audited. Use HTTPS, and do not offer it to other people without reviewing the deployment first.
