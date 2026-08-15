import math
from typing import Any, ClassVar, Dict, Sequence, Type
import logging

import attrs

from data_diff.abcs.database_types import (
    Date,
    Integer,
    Float,
    Decimal,
    Timestamp,
    Text,
    TemporalType,
    NumericType,
    DbPath,
    ColType,
    UnknownColType,
    Boolean,
    Binary,
)
from data_diff.databases.base import (
    HASH_HEXDIGITS,
    CHECKSUM_HEXDIGITS,
    CHECKSUM_OFFSET,
    BaseDialect,
    ThreadedDatabase,
    import_helper,
    parse_table_name,
)
from data_diff.schema import RawColumnInfo


@import_helper(text="You can install it using 'pip install databricks-sql-connector'")
def import_databricks():
    import databricks.sql

    return databricks


@attrs.define(frozen=False)
class Dialect(BaseDialect):
    name = "Databricks"
    ROUNDS_ON_PREC_LOSS = True
    TYPE_CLASSES = {
        # Numbers
        "INT": Integer,
        "SMALLINT": Integer,
        "TINYINT": Integer,
        "BIGINT": Integer,
        "FLOAT": Float,
        "DOUBLE": Float,
        "DECIMAL": Decimal,
        # Timestamps
        "TIMESTAMP": Timestamp,
        "TIMESTAMP_NTZ": Timestamp,
        "DATE": Date,
        # Text
        "STRING": Text,
        "VARCHAR": Text,
        # Boolean
        "BOOLEAN": Boolean,
        "BINARY": Binary,
    }

    def type_repr(self, t) -> str:
        try:
            return {str: "STRING"}[t]
        except KeyError:
            return super().type_repr(t)

    def quote(self, s: str) -> str:
        return f"`{s}`"

    def to_string(self, s: str) -> str:
        return f"cast({s} as string)"

    def normalize_binary(self, value: str, _coltype: Binary) -> str:
        return f"hex(cast({value} as binary))"

    def _convert_db_precision_to_digits(self, p: int) -> int:
        # Subtracting 2 due to wierd precision issues
        return max(super()._convert_db_precision_to_digits(p) - 2, 0)

    def set_timezone_to_utc(self) -> str:
        return "SET TIME ZONE 'UTC'"

    def parse_table_name(self, name: str) -> DbPath:
        path = parse_table_name(name)
        return tuple(i for i in path if i is not None)

    def md5_as_int(self, s: str) -> str:
        # SQL Server hashes NVARCHAR as UTF-16LE. Encode the Databricks value
        # the same way so checksums match for both ASCII and Unicode text.
        digest = f"sha2(encode(cast({s} as string), 'UTF-16LE'), 256)"
        return f"cast(conv(substr({digest}, {1+HASH_HEXDIGITS-CHECKSUM_HEXDIGITS}), 16, 10) as decimal(38, 0)) - {CHECKSUM_OFFSET}"

    def md5_as_hex(self, s: str) -> str:
        return f"sha2(encode(cast({s} as string), 'UTF-16LE'), 256)"

    def normalize_timestamp(self, value: str, coltype: TemporalType) -> str:
        """Databricks timestamp contains no more than 6 digits in precision"""
        try:
            is_date = coltype.is_date
        except:
            is_date = False
        if isinstance(coltype, Date) or is_date:
            return f"date_format({value}, 'yyyy-MM-dd')"
        if coltype.rounds:
            # cast to timestamp due to unix_micros() requiring timestamp
            timestamp = f"cast(round(unix_micros(cast({value} as timestamp)) / 1000000, {coltype.precision}) * 1000000 as bigint)"
            return f"date_format(timestamp_micros({timestamp}), 'yyyy-MM-dd HH:mm:ss.SSSSSS')"

        precision_format = "S" * coltype.precision + "0" * (6 - coltype.precision)
        return f"date_format({value}, 'yyyy-MM-dd HH:mm:ss.{precision_format}')"

    def normalize_number(self, value: str, coltype: NumericType) -> str:
        value = f"cast({value} as decimal(38, {coltype.precision}))"
        if coltype.precision > 0:
            value = f"format_number({value}, {coltype.precision})"
        return f"replace({self.to_string(value)}, ',', '')"

    def normalize_boolean(self, value: str, _coltype: Boolean) -> str:
        return self.to_string(f"cast ({value} as int)")


@attrs.define(frozen=False, init=False, kw_only=True)
class Databricks(ThreadedDatabase):
    DIALECT_CLASS: ClassVar[Type[BaseDialect]] = Dialect
    CONNECT_URI_HELP = "databricks://:<access_token>@<server_hostname>/<http_path>"
    CONNECT_URI_PARAMS = ["catalog", "schema"]

    catalog: str
    _args: Dict[str, Any]

    def __init__(self, *, thread_count, **kw) -> None:
        super().__init__(thread_count=thread_count)
        logging.getLogger("databricks.sql").setLevel(logging.WARNING)

        self._args = kw
        self.default_schema = kw.get("schema", "default")
        self.catalog = kw.get("catalog", "hive_metastore")

    def create_connection(self):
        databricks = import_databricks()

        try:
            args = {
                "server_hostname": self._args["server_hostname"],
                "http_path": self._args["http_path"],
                "catalog": self.catalog,
                "schema": self.default_schema,
                "session_configuration": {"spark.sql.session.timeZone": "UTC"},
            }
            if self._args.get("access_token"):
                args["access_token"] = self._args["access_token"]
            # Preserve connector-supported authentication and performance
            # options from a URI/config dictionary without passing arbitrary
            # URI parameters through to the driver.
            for key in (
                "auth_type",
                "credentials_provider",
                "use_cloud_fetch",
                "enable_telemetry",
                "user_agent_entry",
                "_socket_timeout",
            ):
                if key in self._args:
                    args[key] = self._args[key]
            if "session_configuration" in self._args:
                args["session_configuration"].update(self._args["session_configuration"])
            return databricks.sql.connect(**args)
        except databricks.sql.exc.Error as e:
            raise ConnectionError(*e.args) from e

    def query_table_schema(self, path: DbPath) -> Dict[str, RawColumnInfo]:
        catalog, schema, table = self._normalize_table_path(path)
        # Unity Catalog exposes richer metadata (including full decimal types)
        # through information_schema. Keep cursor.columns as a fallback for
        # legacy workspaces and hive_metastore.
        if catalog != "hive_metastore":
            literal = lambda value: "'" + str(value).replace("'", "''") + "'"
            query = (
                "SELECT column_name, full_data_type, data_type, datetime_precision, "
                "numeric_precision, numeric_scale "
                f"FROM {self.dialect.quote(catalog)}.information_schema.columns "
                f"WHERE table_schema = {literal(schema)} AND table_name = {literal(table)} "
                "ORDER BY ordinal_position"
            )
            try:
                rows = self.query(query)
                if rows:
                    return {
                        r[0]: RawColumnInfo(
                            column_name=r[0],
                            data_type=r[1] or r[2],
                            datetime_precision=r[3],
                            numeric_precision=r[4],
                            numeric_scale=r[5],
                        )
                        for r in rows
                    }
            except Exception:
                logging.getLogger(__name__).debug("information_schema lookup failed; using cursor metadata", exc_info=True)

        conn = self.create_connection()
        with conn.cursor() as cursor:
            cursor.columns(catalog_name=catalog, schema_name=schema, table_name=table)
            try:
                rows = cursor.fetchall()
            finally:
                conn.close()
            if not rows:
                raise RuntimeError(f"{self.name}: Table '{'.'.join(path)}' does not exist, or has no columns")

            d = {
                r.COLUMN_NAME: RawColumnInfo(
                    column_name=r.COLUMN_NAME,
                    data_type=getattr(r, "TYPE_NAME", "").upper(),
                    numeric_precision=getattr(r, "COLUMN_SIZE", None),
                    numeric_scale=getattr(r, "DECIMAL_DIGITS", None),
                )
                for r in rows
            }
            assert len(d) == len(rows)
            return d

    # def select_table_schema(self, path: DbPath) -> str:
    #     """Provide SQL for selecting the table schema as (name, type, date_prec, num_prec)"""
    #     database, schema, name = self._normalize_table_path(path)
    #     info_schema_path = ["information_schema", "columns"]
    #     if database:
    #         info_schema_path.insert(0, database)

    #     return (
    #         "SELECT column_name, data_type, datetime_precision, numeric_precision, numeric_scale "
    #         f"FROM {'.'.join(info_schema_path)} "
    #         f"WHERE table_name = '{name}' AND table_schema = '{schema}'"
    #     )

    def _process_table_schema(
        self, path: DbPath, raw_schema: Dict[str, RawColumnInfo], filter_columns: Sequence[str], where: str = None
    ):
        accept = None if filter_columns is None else {i.lower() for i in filter_columns}
        col_infos = [row for name, row in raw_schema.items() if accept is None or name.lower() in accept]

        resulted_rows = []
        for info in col_infos:
            raw_data_type = info.data_type
            row_type = info.data_type.split("(")[0].strip().upper()
            info = attrs.evolve(info, data_type=row_type)
            type_cls = self.dialect.TYPE_CLASSES.get(row_type, UnknownColType)

            if issubclass(type_cls, Integer):
                info = attrs.evolve(info, numeric_scale=0)

            elif issubclass(type_cls, Float):
                numeric_precision = math.ceil((info.numeric_precision or 53) / math.log(2, 10))
                info = attrs.evolve(info, numeric_precision=numeric_precision)

            elif issubclass(type_cls, Decimal):
                items = raw_data_type[raw_data_type.find("(") + 1 :].rstrip(")").split(",")
                if len(items) == 2 and all(item.strip().isdigit() for item in items):
                    numeric_precision, numeric_scale = map(lambda item: int(item.strip()), items)
                else:
                    numeric_precision = info.numeric_precision or 38
                    numeric_scale = info.numeric_scale or 0
                info = attrs.evolve(
                    info,
                    numeric_precision=numeric_precision,
                    numeric_scale=numeric_scale,
                )

            elif issubclass(type_cls, Timestamp):
                info = attrs.evolve(
                    info,
                    datetime_precision=info.datetime_precision or info.numeric_precision or 6,
                    numeric_precision=None,
                )

            else:
                info = attrs.evolve(info, numeric_precision=None)

            resulted_rows.append(info)

        col_dict: Dict[str, ColType] = {info.column_name: self.dialect.parse_type(path, info) for info in resulted_rows}

        self._refine_coltypes(path, col_dict, where)
        return col_dict

    @property
    def is_autocommit(self) -> bool:
        return True

    def _normalize_table_path(self, path: DbPath) -> DbPath:
        if len(path) == 1:
            return self.catalog, self.default_schema, path[0]
        elif len(path) == 2:
            return self.catalog, path[0], path[1]
        elif len(path) == 3:
            return path

        raise ValueError(
            f"{self.name}: Bad table path for {self}: '{'.'.join(path)}'. Expected format: table, schema.table, or catalog.schema.table"
        )
