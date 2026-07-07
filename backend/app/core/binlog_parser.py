"""Core binlog parser using pymysqlreplication.

This module provides the core binlog parsing functionality, mirroring my2sql's
capabilities:
- File mode: parse local binlog files
- Repl mode: connect to MySQL as replication slave
- Generate original SQL, rollback SQL
- DML statistics and transaction analysis
- MySQL 8.0 feature detection
"""

import os
import json
import time
import uuid
import asyncio
import threading
from datetime import datetime, timedelta
from typing import Any, Callable, Dict, List, Optional, Tuple
from pathlib import Path
from collections import defaultdict

import pymysql
from pymysqlreplication import BinLogStreamReader
from pymysqlreplication.row_event import (
    WriteRowsEvent,
    UpdateRowsEvent,
    DeleteRowsEvent,
)
from pymysqlreplication.event import (
    RotateEvent,
    FormatDescriptionEvent,
    XidEvent,
    QueryEvent,
    GtidEvent,
    BeginLoadQueryEvent,
)

from .sql_builder import (
    build_insert_sql,
    build_delete_sql,
    build_update_sql,
    build_rollback_sql,
    build_extra_info_comment,
    detect_mysql8_features,
    get_changed_columns,
    _escape_value,
)
from .stats_analyzer import StatsAnalyzer


class ParseProgress:
    """Track parsing progress."""

    def __init__(self):
        self.status: str = "pending"
        self.progress: float = 0.0
        self.current_file: Optional[str] = None
        self.current_pos: Optional[int] = None
        self.events_processed: int = 0
        self.sql_generated: int = 0
        self.error: Optional[str] = None
        self.started_at: Optional[str] = None
        self.completed_at: Optional[str] = None
        self.total_events: int = 0
        self.total_sql: int = 0

    def to_dict(self) -> dict:
        return {
            "status": self.status,
            "progress": self.progress,
            "current_file": self.current_file,
            "current_pos": self.current_pos,
            "events_processed": self.events_processed,
            "sql_generated": self.sql_generated,
            "error": self.error,
            "started_at": self.started_at,
            "completed_at": self.completed_at,
        }


class BinlogParser:
    """Core binlog parser.

    Supports both file mode (offline parsing) and repl mode (connect to MySQL).
    Generates original SQL, rollback SQL, and DML statistics.
    """

    def __init__(self, task_id: str, request_params: dict):
        self.task_id = task_id
        self.params = request_params
        self.progress = ParseProgress()
        self.events: List[dict] = []
        self.stats_analyzer = StatsAnalyzer(
            big_trx_row_limit=request_params.get("big_trx_row_limit", 500),
            long_trx_seconds=request_params.get("long_trx_seconds", 300),
        )
        self._stop_flag = threading.Event()
        self._thread: Optional[threading.Thread] = None
        self._callback: Optional[Callable] = None

        # Parse filter parameters
        self.databases_filter = self._parse_csv(request_params.get("databases"))
        self.tables_filter = self._parse_csv(request_params.get("tables"))
        sql_types = request_params.get("sql_types", [])
        if isinstance(sql_types, list):
            self.sql_types_filter = set(sql_types)
        elif isinstance(sql_types, str):
            self.sql_types_filter = set(self._parse_csv(sql_types))
        else:
            self.sql_types_filter = set()

        # Time range
        self.start_datetime = self._parse_datetime(request_params.get("start_datetime"))
        self.stop_datetime = self._parse_datetime(request_params.get("stop_datetime"))

        # SQL generation options
        self.sql_options = {
            "do_not_add_prefix_db": request_params.get("do_not_add_prefix_db", False),
            "full_columns": request_params.get("full_columns", False),
            "ignore_primary_key_for_insert": request_params.get("ignore_primary_key_for_insert", False),
            "use_unique_key": request_params.get("use_unique_key", False),
            "add_extra_info": request_params.get("add_extra_info", False),
        }

        self.work_type = request_params.get("work_type", "2sql")
        self.mode = request_params.get("mode", "file")
        self.timezone = request_params.get("timezone", "Asia/Shanghai")
        self.mysql8_features = request_params.get("mysql8_features", True)

    def _parse_csv(self, val) -> List[str]:
        if not val:
            return []
        if isinstance(val, list):
            return val
        return [v.strip() for v in str(val).split(",") if v.strip()]

    def _parse_datetime(self, dt_str: Optional[str]) -> Optional[datetime]:
        if not dt_str:
            return None
        for fmt in ["%Y-%m-%d %H:%M:%S", "%Y-%m-%d", "%Y/%m/%d %H:%M:%S"]:
            try:
                return datetime.strptime(dt_str.strip(), fmt)
            except ValueError:
                continue
        return None

    def _should_process_event(self, schema: str, table: str, event_time: datetime) -> bool:
        """Check if event should be processed based on filters."""
        # Database filter
        if self.databases_filter and schema not in self.databases_filter:
            return False
        # Table filter
        if self.tables_filter and table not in self.tables_filter:
            return False
        # Time filter
        if self.start_datetime and event_time < self.start_datetime:
            return False
        if self.stop_datetime and event_time > self.stop_datetime:
            return False
        return True

    def _should_process_sql_type(self, sql_type: str) -> bool:
        """Check if SQL type should be processed."""
        if not self.sql_types_filter:
            return True
        return sql_type.lower() in self.sql_types_filter

    def _get_column_types(self, event) -> Dict[str, str]:
        """Extract column type information from event."""
        col_types = {}
        try:
            for col in event.columns:
                col_name = col.name if hasattr(col, "name") else str(col)
                col_type = ""
                if hasattr(col, "type"):
                    col_type = str(col.type)
                    # Try to get more specific type
                    if hasattr(col, "type_code"):
                        type_name = str(col.type_code)
                        if "JSON" in type_name.upper():
                            col_type = "json"
                        elif "BLOB" in type_name.upper() or "TEXT" in type_name.upper():
                            col_type = "blob"
                col_types[col_name] = col_type
        except Exception:
            pass
        return col_types

    def _get_primary_key_cols(self, event) -> List[str]:
        """Extract primary key column names from event."""
        pk_cols = []
        try:
            for col in event.columns:
                if hasattr(col, "is_primary") and col.is_primary:
                    pk_cols.append(col.name)
            # Fallback: use primary_key from table info
            if not pk_cols and hasattr(event, "primary_key"):
                pk_cols = list(event.primary_key)
        except Exception:
            pass
        return pk_cols

    def _get_unique_key_cols(self, event) -> List[List[str]]:
        """Extract unique key column groups from event metadata."""
        # pymysqlreplication doesn't directly expose unique keys
        # This would require querying table schema
        return []

    def _extract_row_data(self, row) -> Dict[str, Any]:
        """Extract row data as a dictionary, converting values to JSON-serializable types."""
        data = {}
        if isinstance(row, dict):
            # Some versions return dict directly
            return {k: self._serialize_value(v) for k, v in row.items()}

        try:
            for col in row:
                if hasattr(col, "name"):
                    data[col.name] = self._serialize_value(col.value)
                elif isinstance(col, (tuple, list)) and len(col) >= 2:
                    data[col[0]] = self._serialize_value(col[1])
        except Exception:
            pass
        return data

    def _serialize_value(self, value: Any) -> Any:
        """Convert a value to a JSON-serializable type."""
        if value is None:
            return None
        if isinstance(value, (str, int, float, bool)):
            return value
        if isinstance(value, bytes):
            try:
                return value.decode("utf-8")
            except (UnicodeDecodeError, Exception):
                return value.hex()
        if isinstance(value, (dict, list)):
            return value
        if isinstance(value, datetime.datetime):
            return value.strftime("%Y-%m-%d %H:%M:%S")
        if isinstance(value, datetime.date):
            return value.strftime("%Y-%m-%d")
        if isinstance(value, datetime.time):
            return value.strftime("%H:%M:%S")
        if isinstance(value, datetime.timedelta):
            return str(value)
        from decimal import Decimal
        if isinstance(value, Decimal):
            return str(value)
        # Fallback
        try:
            return str(value)
        except Exception:
            return None

    def _process_write_rows(self, event, binlog_file: str, gtid: Optional[str]) -> List[dict]:
        """Process WriteRowsEvent (INSERT)."""
        if not self._should_process_sql_type("insert"):
            return []

        schema = event.schema
        table = event.table
        event_time = datetime.fromtimestamp(event.timestamp)
        col_types = self._get_column_types(event)
        pk_cols = self._get_primary_key_cols(event)
        uk_cols = self._get_unique_key_cols(event)

        results = []
        for row in event.rows:
            row_data = self._extract_row_data(row.get("values", row) if isinstance(row, dict) else row)

            if not self._should_process_event(schema, table, event_time):
                continue

            is_m8, m8_info = (False, None)
            if self.mysql8_features:
                is_m8, m8_info = detect_mysql8_features(col_types, None, row_data)

            original_sql = ""
            rollback_sql = ""
            if self.work_type == "2sql":
                original_sql = build_insert_sql(
                    schema, table, row_data, col_types, pk_cols, self.sql_options
                )
            elif self.work_type == "rollback":
                rollback_sql = build_rollback_sql(
                    schema, table, "INSERT", None, row_data,
                    col_types, pk_cols, uk_cols, self.sql_options
                )

            extra_info = ""
            if self.sql_options.get("add_extra_info"):
                extra_info = build_extra_info_comment(
                    schema, table, event_time.strftime("%Y-%m-%d %H:%M:%S"),
                    binlog_file, event.log_pos, event.log_pos + 1, gtid
                )

            entry = {
                "id": len(self.events) + 1,
                "timestamp": event_time.strftime("%Y-%m-%d %H:%M:%S"),
                "database": schema,
                "table": table,
                "sql_type": "INSERT",
                "original_sql": original_sql,
                "rollback_sql": rollback_sql,
                "binlog_file": binlog_file,
                "start_pos": event.log_pos if hasattr(event, "log_pos") else None,
                "stop_pos": (event.log_pos + 1) if hasattr(event, "log_pos") else None,
                "gtid": gtid,
                "row_data": row_data,
                "row_data_before": None,
                "columns_changed": None,
                "is_mysql8_feature": is_m8,
                "mysql8_feature_info": m8_info,
                "extra_info": extra_info,
            }
            results.append(entry)
            self.stats_analyzer.add_dml(schema, table, "INSERT")

        return results

    def _process_update_rows(self, event, binlog_file: str, gtid: Optional[str]) -> List[dict]:
        """Process UpdateRowsEvent (UPDATE)."""
        if not self._should_process_sql_type("update"):
            return []

        schema = event.schema
        table = event.table
        event_time = datetime.fromtimestamp(event.timestamp)
        col_types = self._get_column_types(event)
        pk_cols = self._get_primary_key_cols(event)
        uk_cols = self._get_unique_key_cols(event)

        results = []
        for row in event.rows:
            before_data = {}
            after_data = {}
            if isinstance(row, dict):
                before_data = self._extract_row_data(row.get("before_values", {}))
                after_data = self._extract_row_data(row.get("after_values", {}))
            else:
                before_data = self._extract_row_data(row)

            if not self._should_process_event(schema, table, event_time):
                continue

            changed_cols = get_changed_columns(before_data, after_data)
            is_m8, m8_info = (False, None)
            if self.mysql8_features:
                is_m8, m8_info = detect_mysql8_features(col_types, before_data, after_data)

            original_sql = ""
            rollback_sql = ""
            if self.work_type == "2sql":
                original_sql = build_update_sql(
                    schema, table, before_data, after_data,
                    col_types, pk_cols, uk_cols, self.sql_options
                )
            elif self.work_type == "rollback":
                rollback_sql = build_rollback_sql(
                    schema, table, "UPDATE", before_data, after_data,
                    col_types, pk_cols, uk_cols, self.sql_options
                )

            extra_info = ""
            if self.sql_options.get("add_extra_info"):
                extra_info = build_extra_info_comment(
                    schema, table, event_time.strftime("%Y-%m-%d %H:%M:%S"),
                    binlog_file, event.log_pos, event.log_pos + 1, gtid
                )

            entry = {
                "id": len(self.events) + 1,
                "timestamp": event_time.strftime("%Y-%m-%d %H:%M:%S"),
                "database": schema,
                "table": table,
                "sql_type": "UPDATE",
                "original_sql": original_sql,
                "rollback_sql": rollback_sql,
                "binlog_file": binlog_file,
                "start_pos": event.log_pos if hasattr(event, "log_pos") else None,
                "stop_pos": (event.log_pos + 1) if hasattr(event, "log_pos") else None,
                "gtid": gtid,
                "row_data": after_data,
                "row_data_before": before_data,
                "columns_changed": changed_cols,
                "is_mysql8_feature": is_m8,
                "mysql8_feature_info": m8_info,
                "extra_info": extra_info,
            }
            results.append(entry)
            self.stats_analyzer.add_dml(schema, table, "UPDATE")

        return results

    def _process_delete_rows(self, event, binlog_file: str, gtid: Optional[str]) -> List[dict]:
        """Process DeleteRowsEvent (DELETE)."""
        if not self._should_process_sql_type("delete"):
            return []

        schema = event.schema
        table = event.table
        event_time = datetime.fromtimestamp(event.timestamp)
        col_types = self._get_column_types(event)
        pk_cols = self._get_primary_key_cols(event)
        uk_cols = self._get_unique_key_cols(event)

        results = []
        for row in event.rows:
            row_data = self._extract_row_data(row.get("values", row) if isinstance(row, dict) else row)

            if not self._should_process_event(schema, table, event_time):
                continue

            original_sql = ""
            rollback_sql = ""
            if self.work_type == "2sql":
                original_sql = build_delete_sql(
                    schema, table, row_data, col_types, pk_cols, uk_cols, self.sql_options
                )
            elif self.work_type == "rollback":
                rollback_sql = build_rollback_sql(
                    schema, table, "DELETE", row_data, None,
                    col_types, pk_cols, uk_cols, self.sql_options
                )

            extra_info = ""
            if self.sql_options.get("add_extra_info"):
                extra_info = build_extra_info_comment(
                    schema, table, event_time.strftime("%Y-%m-%d %H:%M:%S"),
                    binlog_file, event.log_pos, event.log_pos + 1, gtid
                )

            entry = {
                "id": len(self.events) + 1,
                "timestamp": event_time.strftime("%Y-%m-%d %H:%M:%S"),
                "database": schema,
                "table": table,
                "sql_type": "DELETE",
                "original_sql": original_sql,
                "rollback_sql": rollback_sql,
                "binlog_file": binlog_file,
                "start_pos": event.log_pos if hasattr(event, "log_pos") else None,
                "stop_pos": (event.log_pos + 1) if hasattr(event, "log_pos") else None,
                "gtid": gtid,
                "row_data": None,
                "row_data_before": row_data,
                "columns_changed": None,
                "is_mysql8_feature": False,
                "mysql8_feature_info": None,
                "extra_info": extra_info,
            }
            results.append(entry)
            self.stats_analyzer.add_dml(schema, table, "DELETE")

        return results

    def _parse_file_mode(self):
        """Parse binlog in file mode (offline)."""
        local_file = self.params.get("local_binlog_file")
        if not local_file:
            # Check for uploaded files
            upload_dir = Path(self.params.get("upload_dir", ""))
            if upload_dir.exists():
                binlog_files = sorted(upload_dir.glob("mysql-bin.*"))
                if binlog_files:
                    local_file = str(binlog_files[0])

        if not local_file:
            raise ValueError("No binlog file specified. Use local_binlog_file or upload a file.")

        # pymysqlreplication file mode
        mysql_settings = None
        if self.params.get("mysql_config"):
            mc = self.params["mysql_config"]
            mysql_settings = {
                "host": mc.get("host", "127.0.0.1"),
                "port": mc.get("port", 3306),
                "user": mc.get("user", "root"),
                "passwd": mc.get("password", ""),
                "charset": mc.get("charset", "utf8mb4"),
            }

        # For file mode, we need log_pos and log_file
        start_pos = self.params.get("start_pos", 4)
        start_file = self.params.get("start_file") or os.path.basename(local_file)

        # Only_schemas and only_tables filters
        only_schemas = self.databases_filter if self.databases_filter else None
        only_tables = self.tables_filter if self.tables_filter else None

        stream = BinLogStreamReader(
            connection_settings=mysql_settings,
            log_file=start_file,
            log_pos=start_pos,
            auto_describe_row_events=True,
            only_events=[WriteRowsEvent, UpdateRowsEvent, DeleteRowsEvent, RotateEvent, XidEvent, GtidEvent],
            only_schemas=only_schemas,
            only_tables=only_tables,
            resume_stream=True,
        )

        # If local file is provided, read it
        if local_file and os.path.exists(local_file):
            # For file mode, pymysqlreplication needs the server to have the file
            # If no MySQL connection, we need to parse the file directly
            if not mysql_settings:
                # Try to read file directly using the library's file reader
                stream = BinLogStreamReader(
                    log_file=start_file,
                    log_pos=start_pos,
                    auto_describe_row_events=True,
                    only_events=[WriteRowsEvent, UpdateRowsEvent, DeleteRowsEvent, RotateEvent, XidEvent, GtidEvent],
                    only_schemas=only_schemas,
                    only_tables=only_tables,
                    resume_stream=True,
                )

        self._process_stream(stream, local_file)

    def _parse_repl_mode(self):
        """Parse binlog in repl mode (connect to MySQL as slave)."""
        mc = self.params.get("mysql_config") or {}
        mysql_settings = {
            "host": mc.get("host", "127.0.0.1"),
            "port": mc.get("port", 3306),
            "user": mc.get("user", "root"),
            "passwd": mc.get("password", ""),
            "charset": mc.get("charset", "utf8mb4"),
        }

        start_file = self.params.get("start_file")
        if not start_file:
            # Get current binlog file
            conn = pymysql.connect(**mysql_settings)
            try:
                with conn.cursor() as cur:
                    cur.execute("SHOW MASTER STATUS")
                    result = cur.fetchone()
                    if result:
                        start_file = result[0]
                        if not self.params.get("start_pos"):
                            self.params["start_pos"] = result[1]
            finally:
                conn.close()

        if not start_file:
            raise ValueError("Could not determine start binlog file")

        start_pos = self.params.get("start_pos", 4)
        stop_file = self.params.get("stop_file")
        stop_pos = self.params.get("stop_pos")

        only_schemas = self.databases_filter if self.databases_filter else None
        only_tables = self.tables_filter if self.tables_filter else None

        stream = BinLogStreamReader(
            connection_settings=mysql_settings,
            log_file=start_file,
            log_pos=start_pos,
            auto_describe_row_events=True,
            only_events=[WriteRowsEvent, UpdateRowsEvent, DeleteRowsEvent, RotateEvent, XidEvent, GtidEvent],
            only_schemas=only_schemas,
            only_tables=only_tables,
            resume_stream=True,
            server_id=self.params.get("server_id", 999),
        )

        self._process_stream(stream, start_file, stop_file, stop_pos)

    def _process_stream(self, stream, current_file: str, stop_file: str = None, stop_pos: int = None):
        """Process events from a BinLogStreamReader."""
        self.progress.status = "running"
        self.progress.started_at = datetime.now().strftime("%Y-%m-%d %H:%M:%S")

        current_binlog_file = current_file
        current_gtid = None
        current_trx_id = None
        trx_start_time = None
        trx_sql_count = 0
        trx_tables = set()

        try:
            for event in stream:
                if self._stop_flag.is_set():
                    break

                self.progress.current_file = current_binlog_file

                # Handle different event types
                if isinstance(event, RotateEvent):
                    current_binlog_file = event.next_binlog
                    self.progress.current_file = current_binlog_file
                    continue

                if isinstance(event, GtidEvent):
                    current_gtid = str(event.gtid)
                    self.stats_analyzer.start_transaction(current_gtid, datetime.now())
                    trx_start_time = datetime.now()
                    trx_sql_count = 0
                    trx_tables = set()
                    continue

                # Row events
                event_results = []

                if isinstance(event, WriteRowsEvent):
                    event_results = self._process_write_rows(event, current_binlog_file, current_gtid)
                elif isinstance(event, UpdateRowsEvent):
                    event_results = self._process_update_rows(event, current_binlog_file, current_gtid)
                elif isinstance(event, DeleteRowsEvent):
                    event_results = self._process_delete_rows(event, current_binlog_file, current_gtid)
                elif isinstance(event, XidEvent):
                    # Transaction commit
                    if trx_start_time:
                        duration = (datetime.now() - trx_start_time).total_seconds()
                        self.stats_analyzer.end_transaction(
                            current_gtid, trx_start_time, datetime.now(),
                            trx_sql_count, list(trx_tables)
                        )
                    trx_start_time = None
                    current_trx_id = None
                    continue

                if event_results:
                    for r in event_results:
                        self.events.append(r)
                        self.progress.events_processed += 1
                        if r.get("original_sql") or r.get("rollback_sql"):
                            self.progress.sql_generated += 1
                        trx_sql_count += 1
                        if r.get("database") and r.get("table"):
                            trx_tables.add(f"{r['database']}.{r['table']}")

                    if self._callback:
                        try:
                            self._callback(event_results)
                        except Exception:
                            pass

                self.progress.current_pos = getattr(event, "log_pos", None)
                self.progress.events_processed += 1

                # Check stop conditions
                if stop_file and stop_pos and current_binlog_file == stop_file:
                    if hasattr(event, "log_pos") and event.log_pos >= stop_pos:
                        break

                # Update progress (estimate)
                if self.progress.events_processed % 100 == 0:
                    self.progress.progress = min(99.0, self.progress.events_processed / 10.0)

        except Exception as e:
            self.progress.status = "failed"
            self.progress.error = str(e)
            raise
        finally:
            stream.close()

        self.progress.status = "completed"
        self.progress.progress = 100.0
        self.progress.completed_at = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        self.progress.total_events = len(self.events)
        self.progress.total_sql = sum(1 for e in self.events if e.get("original_sql") or e.get("rollback_sql"))

    def parse(self):
        """Run the parsing in a background thread."""
        def _run():
            try:
                if self.mode == "file":
                    self._parse_file_mode()
                else:
                    self._parse_repl_mode()
            except Exception as e:
                self.progress.status = "failed"
                self.progress.error = str(e)
                self.progress.completed_at = datetime.now().strftime("%Y-%m-%d %H:%M:%S")

        self._thread = threading.Thread(target=_run, daemon=True)
        self._thread.start()

    def stop(self):
        """Stop parsing."""
        self._stop_flag.set()

    def is_running(self) -> bool:
        """Check if parsing is running."""
        return self._thread is not None and self._thread.is_alive()

    def get_results(self, page: int = 1, page_size: int = 50,
                    filters: Optional[dict] = None) -> dict:
        """Get paginated results with optional filtering."""
        results = self.events

        # Apply filters
        if filters:
            if filters.get("database"):
                results = [e for e in results if e.get("database") == filters["database"]]
            if filters.get("table"):
                results = [e for e in results if e.get("table") == filters["table"]]
            if filters.get("sql_type"):
                results = [e for e in results if e.get("sql_type") == filters["sql_type"]]
            if filters.get("search"):
                search = filters["search"].lower()
                results = [e for e in results if
                           (e.get("original_sql") and search in e["original_sql"].lower()) or
                           (e.get("rollback_sql") and search in e["rollback_sql"].lower())]
            if filters.get("mysql8_only"):
                results = [e for e in results if e.get("is_mysql8_feature")]

        total = len(results)
        start = (page - 1) * page_size
        end = start + page_size
        page_results = results[start:end]

        return {
            "events": page_results,
            "total": total,
            "page": page,
            "page_size": page_size,
            "total_pages": (total + page_size - 1) // page_size if page_size > 0 else 0,
        }

    def get_stats(self) -> dict:
        """Get parsing statistics."""
        return self.stats_analyzer.get_stats()

    def export_sql(self, sql_type: str = "original", file_per_table: bool = False) -> str:
        """Export generated SQL to a string.

        Args:
            sql_type: "original" or "rollback"
            file_per_table: If True, return SQL grouped by table

        Returns:
            SQL content string
        """
        if file_per_table:
            # Group by database.table
            grouped = defaultdict(list)
            for e in self.events:
                key = f"{e.get('database', '')}.{e.get('table', '')}"
                sql = e.get("original_sql") if sql_type == "original" else e.get("rollback_sql")
                if sql:
                    if e.get("extra_info"):
                        grouped[key].append(e["extra_info"])
                    grouped[key].append(sql)
            result = ""
            for table, sqls in grouped.items():
                result += f"\n-- ==================== {table} ====================\n"
                result += "\n".join(sqls) + "\n"
            return result
        else:
            lines = []
            for e in self.events:
                sql = e.get("original_sql") if sql_type == "original" else e.get("rollback_sql")
                if sql:
                    if e.get("extra_info"):
                        lines.append(e["extra_info"])
                    lines.append(sql)
            return "\n".join(lines)
