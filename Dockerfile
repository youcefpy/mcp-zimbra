FROM python:3.14-slim
COPY --from=ghcr.io/astral-sh/uv:0.13.0 /uv /uvx /bin/

WORKDIR /app

# Copy only dependency metadata first
COPY pyproject.toml uv.lock ./

# Install dependencies without building the project itself
RUN uv sync --frozen --no-dev --no-install-project

# Now copy the source
COPY . .

# Install the project itself
RUN uv sync --frozen --no-dev

# Run without root rights; only the data folder is writable
RUN useradd --uid 1000 mcp-app && mkdir -p data && chown mcp-app:mcp-app data
USER mcp-app:mcp-app

# Listen outside the container; 127.0.0.1 would only be reachable from inside it
ENV SERVER_HOST=0.0.0.0
ENV IMAP_HOST=imap.mail.ovh.net
ENV SMTP_HOST=smtp.mail.ovh.net

# Make port 8000 available to the world outside this container (Optional, only for web apps)
EXPOSE 8000

# Start the installed server directly: uv is only needed to build the image
CMD ["/app/.venv/bin/mcp-zimbra"]
