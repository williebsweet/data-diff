from typing import Any, ClassVar, Dict, Optional, Type

import attrs

from data_diff.databases.base import (
    CHECKSUM_HEXDIGITS,
    CHECKSUM_OFFSET,
    QueryError,
    ThreadedDatabase,
    import_helper,
    ConnectError,
    BaseDialect,
)
from data_diff.abcs.database_types import (
    JSON,
    NumericType,
    Timestamp,
    TimestampTZ,
    DbPath,
    Float,
    Decimal,
    Integer,
    TemporalType,
    Native_UUID,
    Text,
    Boolean,
    Binary,
    Date,
    Time,
)


@import_helper("mssql")
def import_mssql():
    import pyodbc

    return pyodbc


@attrs.define(frozen=False)
class Dialect(BaseDialect):
    name = "MsSQL"
    ROUNDS_ON_PREC_LOSS = True
    SUPPORTS_PRIMARY_KEY: ClassVar[bool] = True
    SUPPORTS_INDEXES = True
    TYPE_CLASSES = {
        # Timestamps
        "datetimeoffset": TimestampTZ,
        "datetime": Timestamp,
        "datetime2": Timestamp,
        "smalldatetime": Timestamp,
        "date": Date,
        "time": Time,
        # Numbers
        "float": Float,
        "real": Float,
        "decimal": Decimal,
        "money": Decimal,
        "smallmoney": Decimal,
        # int
        "int": Integer,
        "bigint": Integer,
        "tinyint": Integer,
        "smallint": Integer,
        # Text
        "varchar": Text,
        "char": Text,
        "text": Text,
        "ntext": Text,
        "nvarchar": Text,
        "nchar": Text,
        "binary": Binary,
        "varbinary": Binary,
        "image": Binary,
        "rowversion": Binary,
        "xml": Text,
        # UUID
        "uniqueidentifier": Native_UUID,
        # Bool
        "bit": Boolean,
        # JSON
        "json": JSON,
    }

    def quote(self, s: str) -> str:
        return f"[{s}]"

    def set_timezone_to_utc(self) -> str:
        raise NotImplementedError("MsSQL does not support a session timezone setting.")

    def current_timestamp(self) -> str:
        # Keep replication-age filters independent of the SQL Server host's
        # local timezone. SYSUTCDATETIME returns UTC with 100ns precision.
        return "SYSUTCDATETIME()"

    def current_database(self) -> str:
        return "DB_NAME()"

    def current_schema(self) -> str:
        return """default_schema_name
        FROM sys.database_principals
        WHERE name = CURRENT_USER"""

    def to_string(self, s: str) -> str:
        return f"CONVERT(NVARCHAR(MAX), {s})"

    def normalize_binary(self, value: str, _coltype: Binary) -> str:
        # Style 2 is an unprefixed hexadecimal encoding, stable across ODBC
        # drivers and safe to compare with Databricks' hex(binary) output.
        return f"CONVERT(VARCHAR(MAX), {value}, 2)"

    def type_repr(self, t) -> str:
        try:
            return {bool: "bit", str: "text"}[t]
        except KeyError:
            return super().type_repr(t)

    def random(self) -> str:
        return "rand()"

    def is_distinct_from(self, a: str, b: str) -> str:
        # IS (NOT) DISTINCT FROM is available only since SQLServer 2022.
        # See: https://stackoverflow.com/a/18684859/857383
        return f"(({a}<>{b} OR {a} IS NULL OR {b} IS NULL) AND NOT({a} IS NULL AND {b} IS NULL))"

    def limit_select(
        self,
        select_query: str,
        offset: Optional[int] = None,
        limit: Optional[int] = None,
        has_order_by: Optional[bool] = None,
    ) -> str:
        if offset:
            raise NotImplementedError("No support for OFFSET in query")
        result = ""
        if not has_order_by:
            result += "ORDER BY 1"

        result += f" OFFSET 0 ROWS FETCH NEXT {limit} ROWS ONLY"

        # mssql requires that subquery columns are all aliased, so
        # don't wrap in an outer select
        return f"{select_query} {result}"

    def constant_values(self, rows) -> str:
        values = ", ".join("(%s)" % ", ".join(self._constant_value(v) for v in row) for row in rows)
        return f"VALUES {values}"

    def normalize_timestamp(self, value: str, coltype: TemporalType) -> str:
        if isinstance(coltype, Date):
            return f"FORMAT({value}, 'yyyy-MM-dd')"
        if isinstance(coltype, Time):
            if coltype.precision > 0:
                return (
                    f"FORMAT({value}, 'HH:mm:ss') + '.' + "
                    f"SUBSTRING(FORMAT({value}, 'fffffff'), 1, {coltype.precision})"
                )
            return f"FORMAT({value}, 'HH:mm:ss')"
        if isinstance(coltype, TimestampTZ):
            # Databricks TIMESTAMP is an instant represented in UTC. Remove
            # the SQL Server datetimeoffset's original wall-clock offset first.
            value = f"SWITCHOFFSET({value}, '+00:00')"
        if coltype.precision > 0:
            formatted_value = (
                f"FORMAT({value}, 'yyyy-MM-dd HH:mm:ss') + '.' + "
                f"SUBSTRING(FORMAT({value}, 'fffffff'), 1, {coltype.precision})"
            )
        else:
            formatted_value = f"FORMAT({value}, 'yyyy-MM-dd HH:mm:ss')"

        return formatted_value

    def normalize_number(self, value: str, coltype: NumericType) -> str:
        if coltype.precision == 0:
            return f"CAST(FLOOR({value}) AS VARCHAR)"

        # Use an explicit culture and remove grouping separators to match
        # Databricks' format_number(...)+replace normalization.
        return f"REPLACE(FORMAT({value}, 'N{coltype.precision}', 'en-US'), ',', '')"

    def md5_as_int(self, s: str) -> str:
        # SHA2-256 is supported by current SQL Server versions. Hash the
        # UTF-16LE bytes explicitly to match Databricks' encode(..., UTF-16LE).
        encoded = f"CONVERT(VARBINARY(MAX), CONVERT(NVARCHAR(MAX), {s}))"
        return f"convert(bigint, convert(varbinary, '0x' + RIGHT(CONVERT(NVARCHAR(64), HashBytes('SHA2_256', {encoded}), 2), {CHECKSUM_HEXDIGITS}), 1)) - {CHECKSUM_OFFSET}"

    def md5_as_hex(self, s: str) -> str:
        encoded = f"CONVERT(VARBINARY(MAX), CONVERT(NVARCHAR(MAX), {s}))"
        return f"HashBytes('SHA2_256', {encoded})"


@attrs.define(frozen=False, init=False, kw_only=True)
class MsSQL(ThreadedDatabase):
    DIALECT_CLASS: ClassVar[Type[BaseDialect]] = Dialect
    CONNECT_URI_HELP = "mssql://<user>:<password>@<host>/<database>/<schema>"
    CONNECT_URI_PARAMS = ["database", "schema"]

    default_database: str
    _args: Dict[str, Any]
    _mssql: Any
    _command_timeout: Optional[int]

    def __init__(self, host, port, user, password, *, database, thread_count, **kw) -> None:
        super().__init__(thread_count=thread_count)

        driver = kw.pop("odbc_driver", kw.pop("driver_name", "{ODBC Driver 18 for SQL Server}"))
        encrypt = kw.pop("encrypt", "yes")
        trust_server_certificate = kw.pop("trust_server_certificate", "no")
        default_schema = kw.pop("schema", None)
        connection_timeout = kw.pop("connection_timeout", 30)
        command_timeout = kw.pop("command_timeout", None)
        args = dict(server=host, port=port, database=database, user=user, password=password, **kw)
        self._args = {k: v for k, v in args.items() if v is not None}
        self._args.update(
            driver=driver if str(driver).startswith("{") else f"{{{driver}}}",
            Encrypt=str(encrypt).lower(),
            TrustServerCertificate=str(trust_server_certificate).lower(),
            timeout=int(connection_timeout),
        )
        self._command_timeout = int(command_timeout) if command_timeout is not None else None

        try:
            self.default_database = self._args["database"]
            self.default_schema = default_schema or "dbo"
        except KeyError:
            raise ValueError("Specify a default database and schema.")

        self._mssql = None

    def create_connection(self):
        self._mssql = import_mssql()
        try:
            connection = self._mssql.connect(**self._args)
            if self._command_timeout is not None:
                connection.timeout = self._command_timeout
            return connection
        except self._mssql.Error as error:
            raise ConnectError(*error.args) from error

    def select_table_schema(self, path: DbPath) -> str:
        """Provide SQL for selecting the table schema as (name, type, date_prec, num_prec)"""
        database, schema, name = self._normalize_table_path(path)
        info_schema_path = ["information_schema", "columns"]
        if database:
            info_schema_path.insert(0, self.dialect.quote(database))

        return (
            "SELECT column_name, data_type, datetime_precision, numeric_precision, numeric_scale, collation_name "
            f"FROM {'.'.join(info_schema_path)} "
            f"WHERE table_name = '{name}' AND table_schema = '{schema}'"
        )

    def _normalize_table_path(self, path: DbPath) -> DbPath:
        if len(path) == 1:
            return self.default_database, self.default_schema, path[0]
        elif len(path) == 2:
            return self.default_database, path[0], path[1]
        elif len(path) == 3:
            return path

        raise ValueError(
            f"{self.name}: Bad table path for {self}: '{'.'.join(path)}'. Expected format: table, schema.table, or database.schema.table"
        )

    def _query_cursor(self, c, sql_code: str):
        try:
            return super()._query_cursor(c, sql_code)
        except self._mssql.DatabaseError as e:
            raise QueryError(e)
