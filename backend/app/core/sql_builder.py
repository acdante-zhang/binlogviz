"""SQL builder - generates original SQL and rollback SQL from binlog events.

This module mirrors the functionality of my2sql's SQL generation, supporting:
- Original SQL (INSERT/UPDATE/DELETE)
- Rollback SQL (reverse operations for flashback)
- Various options: full columns, ignore primary key, add extra info, etc.
- MySQL 8.0 specific data type handling (JSON partial updates, etc.)
"""

import json
import datetime
from typing import Any, Dict, List, Optional, Tuple
from decimal import Decimal


def _escape_value(value: Any) -> str:
    """Escape a Python value for SQL."""
    if value is None:
        return "NULL"
    if isinstance(value, bool):
        return "1" if value else "0"
    if isinstance(value, (int, float, Decimal)):
        return str(value)
    if isinstance(value, bytes):
        # Handle binary data: convert to hex string for readability
        try:
            text = value.decode("utf-8")
            return f"'{text}'"
        except (UnicodeDecodeError, Exception):
            return f"0x{value.hex()}"
    if isinstance(value, (dict, list)):
        return f"'{json.dumps(value, ensure_ascii=False, default=str)}'"
    if isinstance(value, (datetime.datetime, datetime.date, datetime.time)):
        return f"'{value}'"
    if isinstance(value, datetime.timedelta):
        return f"'{value}'"
    # String
    s = str(value)
    s = s.replace("\\", "\\\\").replace("'", "\\'")
    return f"'{s}'"


def _format_column_name(name: str) -> str:
    """Format a column name with backticks."""
    return f"`{name}`"


def _format_table_name(database: str, table: str, do_not_add_prefix_db: bool = False) -> str:
    """Format a table reference."""
    if do_not_add_prefix_db or not database:
        return _format_column_name(table)
    return f"{_format_column_name(database)}.{_format_column_name(table)}"


def _is_json_column(column_type: str) -> bool:
    """Check if a column is JSON type."""
    return column_type and column_type.lower() == "json"


def _is_invisible_column(column: Any) -> bool:
    """Check if a column is invisible (MySQL 8.0 feature)."""
    # pymysqlreplication may expose this in column metadata
    if hasattr(column, "is_invisible"):
        return column.is_invisible
    return False


def build_insert_sql(
    database: str,
    table: str,
    row_data: Dict[str, Any],
    column_types: Dict[str, str],
    primary_key_cols: List[str],
    options: dict,
) -> str:
    """Generate INSERT SQL.

    Args:
        database: Database name
        table: Table name
        row_data: Column values for the inserted row
        column_types: Column name -> type mapping
        primary_key_cols: List of primary key column names
        options: SQL generation options

    Returns:
        INSERT SQL statement
    """
    do_not_add_prefix_db = options.get("do_not_add_prefix_db", False)
    ignore_pk = options.get("ignore_primary_key_for_insert", False)
    full_columns = options.get("full_columns", False)

    cols = list(row_data.keys())

    # Remove primary key columns if requested
    if ignore_pk and primary_key_cols:
        cols = [c for c in cols if c not in primary_key_cols]

    if not cols:
        cols = list(row_data.keys())

    col_names = ", ".join(_format_column_name(c) for c in cols)
    col_values = ", ".join(_escape_value(row_data[c]) for c in cols)
    table_ref = _format_table_name(database, table, do_not_add_prefix_db)

    return f"INSERT INTO {table_ref} ({col_names}) VALUES ({col_values});"


def build_delete_sql(
    database: str,
    table: str,
    row_data: Dict[str, Any],
    column_types: Dict[str, str],
    primary_key_cols: List[str],
    unique_key_cols: List[List[str]],
    options: dict,
) -> str:
    """Generate DELETE SQL."""
    do_not_add_prefix_db = options.get("do_not_add_prefix_db", False)
    full_columns = options.get("full_columns", False)
    use_unique_key = options.get("use_unique_key", False)

    table_ref = _format_table_name(database, table, do_not_add_prefix_db)

    where_cols = _build_where_columns(
        row_data, primary_key_cols, unique_key_cols, use_unique_key, full_columns
    )
    where_clause = " AND ".join(
        f"{_format_column_name(c)} = {_escape_value(row_data[c])}" for c in where_cols
    )

    return f"DELETE FROM {table_ref} WHERE {where_clause};"


def build_update_sql(
    database: str,
    table: str,
    before_data: Dict[str, Any],
    after_data: Dict[str, Any],
    column_types: Dict[str, str],
    primary_key_cols: List[str],
    unique_key_cols: List[List[str]],
    options: dict,
) -> str:
    """Generate UPDATE SQL."""
    do_not_add_prefix_db = options.get("do_not_add_prefix_db", False)
    full_columns = options.get("full_columns", False)
    use_unique_key = options.get("use_unique_key", False)

    table_ref = _format_table_name(database, table, do_not_add_prefix_db)

    # Determine SET columns
    if full_columns:
        set_cols = list(after_data.keys())
    else:
        set_cols = [k for k in after_data if before_data.get(k) != after_data[k]]
        if not set_cols:
            set_cols = list(after_data.keys())

    set_clause = ", ".join(
        f"{_format_column_name(c)} = {_escape_value(after_data[c])}" for c in set_cols
    )

    # WHERE clause uses before values
    where_cols = _build_where_columns(
        before_data, primary_key_cols, unique_key_cols, use_unique_key, full_columns
    )
    where_clause = " AND ".join(
        f"{_format_column_name(c)} = {_escape_value(before_data[c])}" for c in where_cols
    )

    return f"UPDATE {table_ref} SET {set_clause} WHERE {where_clause};"


def build_rollback_sql(
    database: str,
    table: str,
    sql_type: str,
    before_data: Optional[Dict[str, Any]],
    after_data: Optional[Dict[str, Any]],
    column_types: Dict[str, str],
    primary_key_cols: List[str],
    unique_key_cols: List[List[str]],
    options: dict,
) -> str:
    """Generate rollback SQL (reverse operation).

    - INSERT -> DELETE
    - DELETE -> INSERT
    - UPDATE -> reverse UPDATE
    """
    do_not_add_prefix_db = options.get("do_not_add_prefix_db", False)
    table_ref = _format_table_name(database, table, do_not_add_prefix_db)

    if sql_type == "INSERT":
        # Rollback of INSERT is DELETE
        row_data = after_data or {}
        where_cols = _build_where_columns(
            row_data, primary_key_cols, unique_key_cols,
            options.get("use_unique_key", False), options.get("full_columns", False)
        )
        where_clause = " AND ".join(
            f"{_format_column_name(c)} = {_escape_value(row_data[c])}" for c in where_cols
        )
        return f"DELETE FROM {table_ref} WHERE {where_clause};"

    elif sql_type == "DELETE":
        # Rollback of DELETE is INSERT
        row_data = before_data or {}
        return build_insert_sql(
            database, table, row_data, column_types, primary_key_cols, options
        )

    elif sql_type == "UPDATE":
        # Rollback of UPDATE is reverse UPDATE
        before = before_data or {}
        after = after_data or {}

        if full := options.get("full_columns", False):
            set_cols = list(before.keys())
        else:
            set_cols = [k for k in before if before.get(k) != after.get(k)]
            if not set_cols:
                set_cols = list(before.keys())

        set_clause = ", ".join(
            f"{_format_column_name(c)} = {_escape_value(before[c])}" for c in set_cols
        )

        where_cols = _build_where_columns(
            after, primary_key_cols, unique_key_cols,
            options.get("use_unique_key", False), options.get("full_columns", False)
        )
        where_clause = " AND ".join(
            f"{_format_column_name(c)} = {_escape_value(after[c])}" for c in where_cols
        )

        return f"UPDATE {table_ref} SET {set_clause} WHERE {where_clause};"

    return ""


def _build_where_columns(
    row_data: Dict[str, Any],
    primary_key_cols: List[str],
    unique_key_cols: List[List[str]],
    use_unique_key: bool,
    full_columns: bool,
) -> List[str]:
    """Determine which columns to use for WHERE clause."""
    if full_columns:
        return list(row_data.keys())

    # Try primary key first
    if primary_key_cols:
        pk_in_row = [c for c in primary_key_cols if c in row_data]
        if pk_in_row:
            return pk_in_row

    # Try unique key
    if use_unique_key and unique_key_cols:
        for uk in unique_key_cols:
            uk_in_row = [c for c in uk if c in row_data]
            if uk_in_row == uk:
                return uk_in_row

    # Fallback: use all columns
    return list(row_data.keys())


def build_extra_info_comment(
    database: str,
    table: str,
    timestamp: Optional[str],
    binlog_file: Optional[str],
    start_pos: Optional[int],
    stop_pos: Optional[int],
    gtid: Optional[str] = None,
) -> str:
    """Build extra info comment line (like my2sql's -add-extraInfo)."""
    parts = []
    if timestamp:
        parts.append(f"datetime={timestamp}")
    if database:
        parts.append(f"database={database}")
    if table:
        parts.append(f"table={table}")
    if binlog_file:
        parts.append(f"binlog={binlog_file}")
    if start_pos is not None:
        parts.append(f"startpos={start_pos}")
    if stop_pos is not None:
        parts.append(f"stoppos={stop_pos}")
    if gtid:
        parts.append(f"gtid={gtid}")
    return f"# {' '.join(parts)}" if parts else ""


def detect_mysql8_features(
    column_types: Dict[str, str],
    before_data: Optional[Dict[str, Any]],
    after_data: Optional[Dict[str, Any]],
) -> Tuple[bool, Optional[str]]:
    """Detect MySQL 8.0 specific features in the event.

    Returns:
        (is_mysql8_feature, feature_description)
    """
    # Check for JSON partial updates (MySQL 8.0+)
    # In binlog, JSON partial updates are recorded differently
    if after_data and before_data:
        for col, col_type in column_types.items():
            if _is_json_column(col_type):
                before_val = before_data.get(col)
                after_val = after_data.get(col)
                if before_val is not None and after_val is not None:
                    # If JSON values changed but are both dicts, it might be a partial update
                    if isinstance(before_val, (dict, str)) and isinstance(after_val, (dict, str)):
                        try:
                            b = json.loads(before_val) if isinstance(before_val, str) else before_val
                            a = json.loads(after_val) if isinstance(after_val, str) else after_val
                            if isinstance(b, dict) and isinstance(a, dict):
                                # Check if it's a partial update (some keys same, some different)
                                common_keys = set(b.keys()) & set(a.keys())
                                changed_keys = [k for k in common_keys if b[k] != a[k]]
                                if changed_keys and len(changed_keys) < len(common_keys):
                                    return True, f"JSON partial update on column '{col}': modified keys = {changed_keys}"
                        except (json.JSONDecodeError, Exception):
                            pass

    # Check for invisible columns
    for col, col_type in column_types.items():
        if hasattr(col, "is_invisible") and col.is_invisible:
            return True, f"Invisible column detected: {col}"

    return False, None


def get_changed_columns(
    before_data: Optional[Dict[str, Any]],
    after_data: Optional[Dict[str, Any]],
) -> List[str]:
    """Get list of columns that changed in an UPDATE."""
    if not before_data or not after_data:
        return []
    return [k for k in after_data if before_data.get(k) != after_data.get(k)]
