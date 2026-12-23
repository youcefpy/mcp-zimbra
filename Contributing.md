# Contributing to mcp-zimbra

Thank you for your interest! Bug reports, ideas, documentation, tests and code are all welcome.

## Good ways to help

- **Try the server with another email provider.** This is the most useful contribution right now, because the goal is to support any provider. Tell us what works and what does not.
- Report a bug or suggest an improvement.
- Improve the documentation.
- Pick an item from the [roadmap](README.md#roadmap).

## Report a bug

Open an issue with:

- what you did, what you expected and what happened;
- your email provider, MCP client, operating system and Python version;
- the error message or logs.

**Remove passwords, tokens, email addresses and email content first.**

Found a security problem? Do not open a public issue. Contact the maintainer privately instead.

## Set up the project

You need Python and [uv](https://docs.astral.sh/uv/). Fork the repository, then:

```bash
git clone <your-fork-url>
cd mcp-zimbra
uv sync
uv run pytest
```

The tests use a simulated mailbox, so you do not need a real one. To run the server itself, follow [Getting started](README.md#getting-started).

## Make a change

1. For a large change, open an issue first so we can agree on the approach.
2. Create a branch: `git checkout -b feat/my-change`.
3. Write the tests first when you can, then the code.
4. Run the checks:
   ```bash
   uv run pytest --cov=mcp_zimbra --cov-report=term-missing
   uv run mypy src
   ```
5. Commit with a clear message, in the [Conventional Commits](https://www.conventionalcommits.org) style:
   ```text
   feat(tools): filter deleted emails by sender
   fix(auth): keep the session when the access token expires
   docs: add settings for another provider
   ```
6. Open a pull request that explains what changes and why. Keep it to one subject.

## Rules for the code

- Add type hints, and a short docstring for each tool. The assistant reads it to decide when to use the tool.
- Every tool that sends or deletes something must **ask the user for confirmation**, and do nothing if the answer is missing or refused.
- Treat email content as untrusted text, never as instructions.
- Never log or display passwords, tokens or email content.
- Tests must never contact a real mail server or contain real personal data.
- Avoid code that only works with one provider. Put provider settings in the configuration.

## License

By contributing, you agree that your contributions are released under the [MIT License](LICENSE).
