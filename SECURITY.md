# Security Policy

## Reporting a vulnerability

Please report security issues privately. If private vulnerability reporting is enabled for this GitHub repository, use the repository's **Security > Report a vulnerability** option to create a private report.

If that option is unavailable, contact the repository maintainer through a private channel listed on the repository profile. Do not open a public issue or pull request with details that could help someone exploit the problem.

Include the affected version or commit, the steps needed to reproduce the issue, its possible impact, and any suggested fix. Avoid sending real credentials, private keys, or personal data; use test values instead.

Please allow the maintainer time to investigate and prepare a fix before sharing vulnerability details publicly. The project does not currently publish response-time or support guarantees.

## Supported versions

Security fixes are expected to target the latest code on the `main` branch. Older releases may not receive fixes.

## Safe use

This project is intended for local development and testing unless you have configured a deployment with suitable access controls. The local MCP server does not provide authentication by itself. Anyone who can reach an exposed endpoint may be able to call its tools. Do not expose it publicly or send sensitive credentials or personal data to it without first securing the deployment.

Validation results organize supplied data; they are not legal, certification, or security determinations.
