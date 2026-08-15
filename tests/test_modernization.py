import types
import unittest
from unittest.mock import patch

from data_diff.abcs.database_types import Binary, Date, Decimal, TimestampTZ
from data_diff.databases.databricks import Databricks, Dialect as DatabricksDialect
from data_diff.databases.mssql import MsSQL, Dialect as MsSQLDialect
from data_diff.schema import RawColumnInfo


class TestModernizedAdapters(unittest.TestCase):
    def test_binary_normalization_is_hex_on_both_endpoints(self):
        self.assertIn("CONVERT(VARCHAR(MAX)", MsSQLDialect().normalize_binary("payload", Binary()))
        self.assertEqual("hex(cast(payload as binary))", DatabricksDialect().normalize_binary("payload", Binary()))

    def test_cross_database_hashes_use_the_same_unicode_encoding(self):
        self.assertIn("SHA2_256", MsSQLDialect().md5_as_int("value"))
        self.assertIn("UTF-16LE", DatabricksDialect().md5_as_int("value"))

    def test_sql_server_normalization_is_locale_and_offset_stable(self):
        sql = MsSQLDialect()
        self.assertIn("'en-US'", sql.normalize_number("amount", Decimal(precision=2)))
        self.assertIn("REPLACE", sql.normalize_number("amount", Decimal(precision=2)))
        self.assertEqual("FORMAT(event_date, 'yyyy-MM-dd')", sql.normalize_timestamp("event_date", Date(precision=0)))
        self.assertIn("SWITCHOFFSET", sql.normalize_timestamp("event_time", TimestampTZ(precision=6)))

    def test_sql_server_connection_defaults_to_validated_tls(self):
        db = MsSQL(
            host="sql.internal",
            port=1433,
            user="reader",
            password="secret",
            database="source",
            schema="dbo",
            thread_count=1,
        )
        try:
            self.assertEqual("yes", db._args["Encrypt"])
            self.assertEqual("no", db._args["TrustServerCertificate"])
            self.assertEqual("SYSUTCDATETIME()", db.dialect.current_timestamp())
        finally:
            db.close()

    def test_databricks_passes_schema_and_utc_session_configuration(self):
        captured = {}

        def connect(**kwargs):
            captured.update(kwargs)
            return object()

        fake = types.SimpleNamespace(sql=types.SimpleNamespace(connect=connect))
        db = Databricks(
            thread_count=1,
            server_hostname="workspace.cloud.databricks.com",
            http_path="/sql/1.0/warehouses/test",
            access_token="token",
            catalog="main",
            schema="bronze",
            enable_telemetry=0,
        )
        try:
            with patch("data_diff.databases.databricks.import_databricks", return_value=fake):
                db.create_connection()
            self.assertEqual("bronze", captured["schema"])
            self.assertEqual("UTC", captured["session_configuration"]["spark.sql.session.timeZone"])
            self.assertEqual(0, captured["enable_telemetry"])
        finally:
            db.close()

    def test_databricks_schema_parser_handles_information_schema_types(self):
        db = Databricks(
            thread_count=1,
            server_hostname="workspace.cloud.databricks.com",
            http_path="/sql/1.0/warehouses/test",
            access_token="token",
            catalog="main",
            schema="bronze",
        )
        raw = {
            "id": RawColumnInfo(column_name="id", data_type="BIGINT"),
            "amount": RawColumnInfo(column_name="amount", data_type="DECIMAL(18,2)"),
            "payload": RawColumnInfo(column_name="payload", data_type="BINARY"),
        }
        try:
            parsed = db._process_table_schema(("main", "bronze", "orders"), raw, None)
            self.assertEqual(0, parsed["id"].precision)
            self.assertEqual(2, parsed["amount"].precision)
            self.assertIsInstance(parsed["payload"], Binary)
        finally:
            db.close()
