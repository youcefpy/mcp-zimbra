# mcp-zimbra

An [MCP](https://modelcontextprotocol.io) server that lets an AI assistant, such as Claude or Mistral, work with your mailbox: search and read emails, prepare drafts, send messages and clean up folders.

It talks to your mailbox over standard **IMAP** and **SMTP**. It was first built for Zimbra mailboxes hosted by OVHcloud, and **the goal is to support any email provider**. See [Roadmap](#roadmap).

> **Project status:** early development. Run it for yourself, and read [Security](#security) before exposing it to other people.

## What it does

You ask in plain language, and the assistant picks the right tool:

- "Show me the emails I received from alice@example.com this week."
- "Draft a reply to Bob to confirm Tuesday's meeting."
- "Delete all my drafts addressed to test@example.com."

You sign in with your own mailbox on a login page served by this server, so your password never goes through the chat. Sending and deleting always ask for your confirmation first.

## Tools

| Tool | What it does | Parameters | Asks for confirmation |
|---|---|---|---|
| `search_emails` | Searches the inbox and returns summaries. Without a filter, returns the latest emails. | `sender`, `text`, `since`, `limit` (default 10) | No |
| `read_email` | Reads one email, without marking it as read. Long bodies are truncated, and only the start of a large email is downloaded, so some attachment names may be missing. | `uid` (from `search_emails`) | No |
| `list_trash` | Lists the newest messages of the Trash, and how many it contains. Their content cannot be read. | `limit` (default 10) | No |
| `list_drafts` | Lists the newest drafts, and how many there are. Their content cannot be read. | `limit` (default 10) | No |
| `create_draft` | Saves a draft in the Drafts folder. Nothing is sent. | `to`, `subject`, `body` | No |
| `send_email` | Sends an email to one recipient. | `to`, `subject`, `body` | **Yes** |
| `send_draft` | Sends an existing draft as it is now, including your changes and the sender chosen in the webmail, then moves the draft to the Trash. Drafts with attachments or images are refused. | `draft_id` (from `create_draft`), or `to` and `subject` | **Yes** |
| `delete_emails` | Moves inbox emails to the Trash. | `subject`, `on` (at least one) | **Yes** |
| `delete_drafts` | Moves drafts to the Trash. Without a filter, targets all drafts. | `recipient`, `subject`, `on` | **Yes** |
| `delete_spams` | Moves spam to the Trash. Without a filter, targets the whole spam folder. | `sender`, `text`, `on` | **Yes** |
| `delete_trash` | **Permanently** deletes everything in the Trash. This cannot be undone. | None | **Yes** |
| `sign_out` | Closes the session and deletes the saved password from the server. No email is deleted. | None | No |

Dates (`since`, `on`) use the `YYYY-MM-DD` format. `delete_emails`, `delete_drafts` and `delete_spams` handle up to 50 messages per call.

## Getting started

### Requirements

- Python 3.13 or later and [uv](https://docs.astral.sh/uv/)
- A mailbox that accepts IMAP and SMTP over SSL/TLS with an email address and a password
- An MCP client that supports remote servers, OAuth and user confirmation (*elicitation*)

### 1. Install

```bash
git clone https://github.com/youcefpy/mcp-zimbra
cd mcp-zimbra
uv sync
```

### 2. Configure

Generate the `ENCRYPTION_KEY`. It must be a [Fernet](https://cryptography.io/en/latest/fernet/) key, not a password of your choice:

```bash
uv run python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"
```

Or from a Python terminal, opened with `uv run python`:

```python
>>> from cryptography.fernet import Fernet
>>> Fernet.generate_key().decode()
```

Copy the result without the quotes. Keep this key secret, and do not change it: otherwise, users must sign in again.

Copy `.env-example` to `.env` and replace the values. Never commit `.env`:

```dotenv
IMAP_HOST=imap.mail.ovh.net
SMTP_HOST=smtp.mail.ovh.net
SMTP_PORT=465
ENCRYPTION_KEY=your-generated-key
BASE_URL=http://localhost:8000
DATABASE_PATH=data/mcp.db
```

| Variable | Description |
|---|---|
| `IMAP_HOST` | Required. IMAP server of your provider (SSL/TLS) |
| `SMTP_HOST`, `SMTP_PORT` | `SMTP_HOST` is required. SMTP server of your provider. The connection uses SSL/TLS from the start, on port 465 by default. |
| `ENCRYPTION_KEY` | Required. Key used to encrypt mailbox passwords. If it changes, users must sign in again. |
| `BASE_URL` | Public address of the server, without `/mcp` or a trailing slash |
| `DATABASE_PATH` | SQLite file that keeps the sessions after a restart. Without it, they stay in memory. |
| `SERVER_HOST` | Optional. Address the server listens on: `127.0.0.1` by default, `0.0.0.0` in the Docker image. |
| `LOG_LEVEL` | Optional. `DEBUG`, `INFO`, `WARNING` (default) or `ERROR`. Avoid `DEBUG` in production: it may log private data. |
| `FASTMCP_HTTP_ALLOWED_HOSTS` | Public hostnames allowed to reach the server, needed behind a tunnel or proxy |
| `ALLOWED_REDIRECT_URIS` | Optional. Extra OAuth redirect URIs, separated by commas, for other MCP clients. Claude and Mistral are always allowed. |
| `MAX_REGISTRATIONS` | Optional. Registrations of assistants allowed per hour for each IP address, 20 by default. Increase it for a public server: an assistant can register all its users from the same address. |
| `FORWARDED_ALLOW_IPS` | Optional. Address of the proxy in front of the server, `127.0.0.1` and `::1` by default. See [Behind a proxy with Docker](#behind-a-proxy-with-docker). |

The values above are for OVHcloud. For another provider, use the IMAP and SMTP settings from its documentation.

### 3. Run

```bash
uv run --env-file .env python -m mcp_zimbra.server
```

The MCP endpoint is `http://localhost:8000/mcp`.

Or with Docker. The image contains neither your `.env` nor your database, so give them when you start it:

```bash
docker build -t mcp-zimbra .
mkdir -p data
docker run --user "$(id -u):$(id -g)" -p 127.0.0.1:8000:8000 -v "$(pwd)/.env:/app/.env:ro" -v "$(pwd)/data:/app/data" mcp-zimbra
```

The server does not run as root. `--user` makes it use your own account, so that it can read `.env` and write in `data`. If an older version of the image created `data/mcp.db` as root, take it back first: `sudo chown -R "$(id -u):$(id -g)" data`.

#### Docker without a `.env` file

You can also give the settings with `-e`. `IMAP_HOST`, `SMTP_HOST` and `ENCRYPTION_KEY` are required: without them, the container stops at startup.

Generate a key once, and keep it:

```bash
docker run --rm mcp-zimbra /app/.venv/bin/python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"
```

Then start the server with your own values:

```bash
docker run -p 127.0.0.1:8000:8000 -e IMAP_HOST=imap.mail.ovh.net -e SMTP_HOST=smtp.mail.ovh.net -e ENCRYPTION_KEY=your-generated-key -e DATABASE_PATH=data/mcp.db -v mcp-zimbra-data:/app/data mcp-zimbra
```

Each variable needs its own `-e`, before the name of the image. The `mcp-zimbra-data` volume keeps the sessions when you replace the container, as long as you use the same key. To [make the server reachable over HTTPS](#4-make-it-reachable-over-https), also add these settings:

```bash
-e BASE_URL=https://your-tunnel.trycloudflare.com -e FORWARDED_ALLOW_IPS=172.17.0.1 -e 'FASTMCP_HTTP_ALLOWED_HOSTS=["your-tunnel.trycloudflare.com"]'
```

`FORWARDED_ALLOW_IPS` is the address of the Docker gateway, see [Behind a proxy with Docker](#behind-a-proxy-with-docker). Without it, all visitors share the same limit of failed logins. In Windows PowerShell 5.1, write `\"` instead of `"` inside the brackets.

#### Behind a proxy with Docker

Failed logins and registrations of assistants are limited per IP address. In a container, a proxy or tunnel running on the host is seen with the address of the Docker gateway, so all visitors would share one limit: 20 failed logins by anyone would block everyone for 15 minutes. Find the gateway address:

```bash
docker network inspect bridge --format '{{(index .IPAM.Config 0).Gateway}}'
```

Then add it to `.env`:

```dotenv
FORWARDED_ALLOW_IPS=172.17.0.1
```

Only do this when the port is published on `127.0.0.1`, as above, and the proxy sets `X-Forwarded-For`. Never use `*`: visitors could then choose their own address and avoid the limit.

### 4. Make it reachable over HTTPS

Assistants such as Claude connect to custom connectors from the internet, so they cannot reach `localhost`. For a quick test, open a tunnel with [cloudflared](https://developers.cloudflare.com/cloudflare-one/connections/connect-networks/):

```bash
cloudflared tunnel --url http://localhost:8000
```

Copy the address it prints into `.env`, then restart the server:

```dotenv
BASE_URL=https://your-tunnel.trycloudflare.com
FASTMCP_HTTP_ALLOWED_HOSTS='["your-tunnel.trycloudflare.com"]'
```

`BASE_URL` includes `https://`, but `FASTMCP_HTTP_ALLOWED_HOSTS` takes the hostname only. The address of a quick tunnel changes each time you start it.

### 5. Connect Assistants
#### 5.1 Connect Claude
1. Open **Customize > Connectors**.
2. Click **+ Add**, then **Add custom connector**.
3. Enter a name and your server URL, ending with `/mcp`: `https://your-tunnel.trycloudflare.com/mcp`.
4. Follow the remaining steps, then sign in with your email address and mailbox password.

#### 5.2 Connect ChatGPT

ChatGPT uses a different redirect address for each connector, so the server refuses it until you allow it. Copy the callback URL shown on the page of the connector in ChatGPT, add it to `.env`, then restart the server:

```dotenv
ALLOWED_REDIRECT_URIS=https://chatgpt.com/connector/oauth/YOUR_CONNECTOR_ID
```

The complete address is needed: the start of it is not enough. Separate several addresses with commas.

1. Open `Plugin`.
2. Click **+ Add**, then **Add custom connector**.
3. Enter a name and your server URL, ending with `/mcp`: `https://your-tunnel.trycloudflare.com/mcp`.
4. Follow the remaining steps, then sign in with your email address and mailbox password.

#### 5.3 Connect Mistral
1. Open **Context > Connectors**.
2. Click **+ Add**, then **Add custom connector**.
3. Enter a name and your server URL, ending with `/mcp`: `https://your-tunnel.trycloudflare.com/mcp`.
4. Follow the remaining steps, then sign in with your email address and mailbox password.

On Team and Enterprise plans, an owner has to add the connector first.

You can now ask: "Show me my last 5 emails."

### Troubleshooting

| Problem | What to check |
|---|---|
| The container stops with `Missing configuration` or `Invalid ENCRYPTION_KEY` | Give the three required settings, see [Docker without a `.env` file](#docker-without-a-env-file) |
| `403 Forbidden` when you send the login form | `BASE_URL` must be the public address shown in the browser, with `https://`. Restart the server after you change it |
| `421 Misdirected Request` | `FASTMCP_HTTP_ALLOWED_HOSTS` must contain the hostname only, without `https://` |
| The connector cannot connect | The server and the tunnel are running, `BASE_URL` matches the current tunnel address, and the connector URL ends with `/mcp` |
| You have to sign in again after a restart | Set `DATABASE_PATH`, and keep the same `ENCRYPTION_KEY` |
| `Redirect URI not allowed` | Add the complete callback URL of the assistant to `ALLOWED_REDIRECT_URIS`, then restart the server |
| `Mail server unreachable`, and `Certificate of the mail server refused` in the logs | `IMAP_HOST` and `SMTP_HOST` must be the names written in the certificate of your provider. For your own certificate authority, set `SSL_CERT_FILE` to its PEM file. |
| A new tool does not appear | Restart the server, reconnect the connector and start a new conversation |

## Security

- Mailbox passwords and tokens are encrypted before they are stored. With `DATABASE_PATH`, a session that is unused for 30 days is deleted. Without it, sessions stay in memory until the server stops.
- Whoever runs the server holds the encryption key. Only sign in to a server you trust.
- Failed logins, login requests, sent emails and registrations of assistants are rate limited.
- Removing the connector from an assistant may not tell this server. Ask the assistant to sign out first: this deletes your saved password. Otherwise it is deleted after 30 days without use, or, without `DATABASE_PATH`, when the server stops.
- If your mailbox refuses the saved password, for example after you changed it, the session is closed and you have to sign in again.
- The certificates of the IMAP and SMTP servers are always verified, so that nobody on the network can take their place.
- Only known OAuth redirect URIs are accepted.
- Emails can contain text written to manipulate an assistant. Read each confirmation before you accept it.

Please do not report vulnerabilities in a public issue. See [SECURITY.md](SECURITY.md).

## Roadmap

The main objective is to **make this server work with any email provider, not only OVHcloud**:

- [ ] Test and document other IMAP/SMTP providers
- [ ] Support STARTTLS as well as SSL/TLS
- [ ] Handle the folder names and special folders of each provider
- [ ] Support providers that require OAuth instead of a password
- [ ] Choose a provider-neutral project name

Also planned:

- [ ] Filter by sender in `delete_emails`
- [ ] Stable deployment guide

## Contributing

Contributions are welcome: bug reports, ideas, documentation, tests and code. **Trying the server with another email provider is one of the most useful ways to help**, even if you only report what works and what does not.

See [CONTRIBUTING.md](CONTRIBUTING.md) to get started.

## License

Released under the [MIT License](LICENSE). By contributing, you agree that your contributions are released under the same license.

## Disclaimer

This is an independent project. It is not affiliated with or endorsed by OVHcloud, Zimbra or Anthropic.
