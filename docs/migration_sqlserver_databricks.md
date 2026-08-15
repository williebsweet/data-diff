# SQL Server → Databricks migration verification

This is an end-to-end example for a migration where SQL Server is reachable
only through a VPN and the target is a Unity Catalog table in Databricks. The
verification should run against a stable source and target snapshot; a diff
cannot distinguish a migration error from a row that changed while it was being
read.

## 1. Install the tool

Use Python 3.12 and the committed lockfile:

```bash
uv sync --locked --extra mssql --extra databricks
uv run data-diff --version
```

The SQL Server extra provides `pyodbc`; the Databricks extra includes the SQL
connector and PyArrow/CloudFetch support. The `Dockerfile` installs Microsoft
ODBC Driver 18 as well.

## 2. Make the VPN path explicit

Start the verification process on a host that is already connected to the VPN,
or run the container with the network mode and DNS configuration required by
your VPN client. Test the route before starting a long diff:

```bash
nc -vz "$SQLSERVER_HOST" 1433
```

The VPN is a network path, not a substitute for TLS. ODBC Driver 18 encrypts
connections by default. Keep certificate validation enabled (`trust_server_certificate=no`)
and install the issuing CA on the host/container. If the VPN exposes a private
hostname whose certificate cannot be validated, use
`trust_server_certificate=yes` only as an approved, documented exception.

## 3. Set credentials without putting them in shell history

```bash
export SQLSERVER_USER='migration_reader'
export SQLSERVER_PASSWORD='...'
export SQLSERVER_HOST='sql.internal.example'
export DATABRICKS_HOST='dbc-1234567890123456.cloud.databricks.com'
export DATABRICKS_TOKEN='...'
export DATABRICKS_HTTP_PATH='/sql/1.0/warehouses/0123-456789-abcdef'
```

The Databricks connector also supports OAuth through a connection dictionary;
use that instead of a long-lived personal access token where your workspace
policy requires it.

## 4. Pin the comparison scope

Choose a stable watermark on the source (for example, an ingestion batch ID or
`updated_at` value) and use the same logical snapshot on the target. If the
target is Delta, a table version or timestamp can be used for repeatable
verification with a Databricks view/query. Do not compare a moving source table
while the migration is still writing it.

For a first pass, use a TOML run configuration so the exact endpoints and
comparison policy are reviewable:

```toml
[database.sqlserver]
driver = "mssql"
host = "${SQLSERVER_HOST}"
port = 1433
user = "${SQLSERVER_USER}"
password = "${SQLSERVER_PASSWORD}"
database = "source_db"
schema = "dbo"
driver_name = "ODBC Driver 18 for SQL Server"
encrypt = "yes"
trust_server_certificate = "no"

[database.databricks]
driver = "databricks"
server_hostname = "${DATABRICKS_HOST}"
http_path = "${DATABRICKS_HTTP_PATH}"
access_token = "${DATABRICKS_TOKEN}"
catalog = "main"
schema = "bronze"
use_cloud_fetch = true
enable_telemetry = 0

[run.orders]
1 = { database = "sqlserver", table = "dbo.orders", threads = 2 }
2 = { database = "databricks", table = "orders", threads = 2 }
key_columns = ["order_id"]
all_columns = true
strict_schema = true
fail_on_diff = true
no_tracking = true
min_age = "10min"
```

`min_age` is a safety margin for replication lag. Set it to zero only when the
watermark/snapshot is already guaranteed to be complete. The default key is
`id`; always provide the real stable key for migration tables.

## 5. Run and preserve the result

```bash
uv run data-diff --conf migration.toml --run orders --stats \
  2>&1 | tee "verification-orders-$(date -u +%Y%m%dT%H%M%SZ).log"
echo "exit status: ${PIPESTATUS[0]}"
```

For machine processing, add `--json`. A run with `--fail-on-diff` exits with
status 1 when any row is added, removed, or changed, so it can gate the
integration pipeline. Keep the log, row counts, table versions/watermarks, and
the exact `uv.lock` revision as the audit record.

If a run reports differences, rerun the same snapshot with `--bisection-threshold`
adjusted as needed and inspect the emitted keys. Do not “fix” a mismatch by
removing columns: explicitly document every excluded operational column and
compare it separately when it matters.

## 6. Performance without weakening confidence

- Start with two threads per endpoint over a VPN; increase gradually while
  watching SQL Server CPU/IO, VPN throughput, and the Databricks warehouse queue.
- Keep the Databricks warehouse warm for repeated checks and enable CloudFetch
  (included in the extra) for large result sets.
- Cluster or otherwise optimize the target on the key/range columns used by
  the migration. Data skipping helps the bisection queries, but it is not a
  correctness feature.
- Prefer a source-side indexed key and a target-side clustered/Z-ordered key.
  Avoid `--where` predicates that are not identical on both sides.
- Use `--algorithm hashdiff` for cross-database checks. `joindiff` is intended
  for tables in the same database.

## Confidence checklist

Before accepting the migration, verify that:

1. Both tables were read from a stable snapshot or the same completed
   watermark.
2. The key is non-null and unique on both sides.
3. `--all-columns --strict-schema` passed, or every intentional exclusion is
   recorded and separately tested.
4. The command completed with exit status 0 and tracking was disabled unless
   explicitly approved.
5. A second run at the same snapshot is also clean.
6. Counts, checksums, logs, table versions, and the lockfile are retained with
   the migration evidence.
