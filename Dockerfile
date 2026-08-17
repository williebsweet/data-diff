FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy

# The SQL Server extra needs Microsoft's ODBC driver. The container must be
# started with access to the host/VPN network when the source is private.
RUN apt-get update \
    && apt-get install -y --no-install-recommends ca-certificates curl gcc gnupg unixodbc-dev \
    && curl -fsSL https://packages.microsoft.com/keys/microsoft.asc | gpg --dearmor -o /usr/share/keyrings/microsoft-prod.gpg \
    && curl -fsSL https://packages.microsoft.com/config/debian/12/prod.list > /etc/apt/sources.list.d/mssql-release.list \
    && apt-get update \
    && ACCEPT_EULA=Y apt-get install -y --no-install-recommends msodbcsql18 \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /app
COPY pyproject.toml uv.lock README.md ./
RUN pip install --no-cache-dir uv==0.12.3 \
    && uv sync --locked --no-install-project --extra mssql --extra databricks

COPY . .
RUN uv sync --locked --extra mssql --extra databricks

ENTRYPOINT ["uv", "run", "data-diff"]
