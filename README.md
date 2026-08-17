# data-diff

`data-diff` compares tables efficiently across different database engines. This
fork is maintained for production migrations, with SQL Server and Databricks as
first-class endpoints.

## Quick start

Install a locked environment with [uv](https://docs.astral.sh/uv/):

```bash
uv sync --extra mssql --extra databricks
```

Run a migration check using all columns and a nonzero exit code for any
difference:

```bash
uv run data-diff \
  "mssql://user:password@sql-host/source_db/dbo?encrypt=yes&trust_server_certificate=no" \
  orders \
  "databricks://:token@databricks-host/sql/1.0/warehouses/abc?catalog=main&schema=bronze" \
  orders \
  --key-columns order_id \
  --all-columns \
  --fail-on-diff \
  --no-tracking
```

For the complete SQL Server → Databricks workflow, including VPN routing,
consistent snapshots, Delta time travel, and performance tuning, see
[`docs/migration_sqlserver_databricks.md`](docs/migration_sqlserver_databricks.md).

## Modernization roadmap

- [x] Replace Poetry with `uv`, a committed lockfile, and Python 3.12+.
- [x] Add first-class Databricks SQL + PyArrow support and Unity Catalog schema discovery.
- [x] Harden SQL Server ODBC encryption, timeouts, UTC timestamps, binary/text normalization, and VPN guidance.
- [x] Add explicit all-column, strict-schema, and fail-on-diff migration controls.
- [x] Make telemetry opt-in and add focused adapter/validator tests.
- [ ] Add live SQL Server ↔ Databricks integration tests against a controlled VPN test environment.
- [ ] Add a repeatable snapshot adapter (SQL Server watermark/transaction plus Delta `VERSION AS OF`).
- [ ] Add a durable machine-readable audit artifact with independent row-count and dual-checksum evidence.
- [ ] Expand the cross-engine type matrix for XML/JSON/complex types and benchmark thread/CloudFetch settings.
- [ ] Replace the legacy `unittest-parallel` runner with `pytest-xdist` after isolating database fixtures.
- [ ] Gradually enable broader Ruff rules as the inherited lint backlog is retired.

## Development

```bash
uv sync
uv run pytest
uv run ruff check .
```

## Contributors

See [CONTRIBUTORS.md](CONTRIBUTORS.md).

## License

data-diff is licensed under the MIT License. See [LICENSE](https://github.com/datafold/data-diff/blob/main/LICENSE) for the full license text.
