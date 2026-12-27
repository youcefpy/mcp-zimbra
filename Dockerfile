FROM python:3.14-slim
COPY --from=ghcr.io/astral-sh/uv:latest /uv /uvx /bin/

WORKDIR /app

# Copy only dependency metadata first
COPY pyproject.toml uv.lock ./

# Install dependencies without building the project itself
RUN uv sync --frozen --no-install-project

# Now copy the source
COPY . .

# Install the project itself
RUN uv sync --frozen

# Listen outside the container; 127.0.0.1 would only be reachable from inside it
ENV SERVER_HOST=0.0.0.0

# Make port 8000 available to the world outside this container (Optional, only for web apps)
EXPOSE 8000

# Run app.py when the container launches
CMD ["uv", "run", "mcp-zimbra"]