"""MySQL 8.0 specific feature detection and handling.

MySQL 8.0 introduced several features that affect binlog parsing:
1. JSON partial updates (binlog_row_value_options=PARTIAL_JSON)
2. Invisible columns
3. Descending indexes
4. Enhanced GTID
5. Roles and dynamic privileges
6. Common table expressions (CTE)
7. Window functions
8. Lateral derived tables
9. Binary log transaction compression
10. Replica heartbeat
11. Variable binlog event size
12. XA transaction improvements

This module provides utilities to detect and handle these features.
"""

import json
from typing import Any, Dict, List, Optional, Tuple


# MySQL 8.0 binlog event types that are new or changed
MYSQL8_EVENT_TYPES = {
    "PARTIAL_UPDATE_ROWS_EVENT": "MySQL 8.0 partial update event (JSON partial updates)",
    "TRANSACTION_PAYLOAD_EVENT": "MySQL 8.0 transaction compression payload",
    "HEARTBEAT_LOG_EVENT_V2": "MySQL 8.0 heartbeat event V2",
}

# MySQL 8.0 specific data type changes
MYSQL8_TYPE_CHANGES = {
    "JSON": "JSON type with partial update support (MySQL 8.0.3+)",
    "ENUM": "Enhanced ENUM with 16383 elements (was 65535 in 5.7)",
    "SET": "Enhanced SET with 64 elements",
    "GEOMETRY": "Enhanced spatial data types",
}


def check_mysql_version(version_string: str) -> Tuple[bool, str]:
    """Check if MySQL version is 8.0+.

    Returns:
        (is_mysql8, version_string)
    """
    try:
        # Parse version like "8.0.35-log" or "5.7.43-log"
        parts = version_string.split(".")
        major = int(parts[0])
        minor = int(parts[1]) if len(parts) > 1 else 0
        if major >= 8:
            return True, version_string
        return False, version_string
    except (ValueError, IndexError):
        return False, version_string


def get_mysql8_features_list() -> List[Dict[str, str]]:
    """Get a list of MySQL 8.0 features relevant to binlog parsing."""
    return [
        {
            "feature": "JSON Partial Updates",
            "description": "MySQL 8.0 records JSON partial updates in binlog when binlog_row_value_options=PARTIAL_JSON, "
                         "reducing binlog size for JSON column updates. Only changed portions of JSON documents are logged.",
            "binlog_impact": "Reduces binlog size, but requires special parsing to reconstruct full JSON values.",
            "config_param": "binlog_row_value_options=PARTIAL_JSON",
        },
        {
            "feature": "Invisible Columns",
            "description": "MySQL 8.0 supports invisible columns (INVISIBLE keyword). These columns are stored in binlog "
                         "but hidden from SELECT * queries.",
            "binlog_impact": "Invisible columns appear in ROW events and must be handled in SQL reconstruction.",
            "config_param": "CREATE TABLE t (id INT, secret VARCHAR(100) INVISIBLE);",
        },
        {
            "feature": "Descending Indexes",
            "description": "MySQL 8.0 supports descending indexes (DESC keyword in index definition). "
                         "Affects row order in binlog for indexed scans.",
            "binlog_impact": "May affect row ordering in binlog for certain operations.",
            "config_param": "CREATE INDEX idx ON t(col DESC);",
        },
        {
            "feature": "Binary Log Transaction Compression",
            "description": "MySQL 8.0.20+ supports transaction payload compression in binlog. "
                         "Multiple events are packed into a TRANSACTION_PAYLOAD_EVENT.",
            "binlog_impact": "Requires decompression before parsing individual events.",
            "config_param": "binlog_transaction_compression=ON",
        },
        {
            "feature": "Enhanced GTID",
            "description": "MySQL 8.0 improves GTID with gtid_purged, automatic skip, and better replication filtering.",
            "binlog_impact": "GTID events provide better transaction tracking and filtering.",
            "config_param": "gtid_mode=ON, enforce_gtid_consistency=ON",
        },
        {
            "feature": "Roles and Dynamic Privileges",
            "description": "MySQL 8.0 introduces roles and dynamic privileges, affecting REPLICATION SLAVE/CLIENT grants.",
            "binlog_impact": "User privileges for binlog access may be managed through roles.",
            "config_param": "CREATE ROLE, GRANT ... TO role",
        },
        {
            "feature": "Common Table Expressions (CTE)",
            "description": "MySQL 8.0 supports WITH clause (CTE) for recursive and non-recursive queries. "
                         "CTEs are resolved before execution, so binlog records the actual row operations.",
            "binlog_impact": "CTE logic is transparent in binlog - only resulting DML operations are recorded.",
            "config_param": "WITH cte AS (SELECT ...) INSERT INTO ... SELECT * FROM cte;",
        },
        {
            "feature": "Window Functions",
            "description": "MySQL 8.0 supports window functions (OVER clause). Like CTEs, these are resolved "
                         "before execution and binlog records only the resulting row operations.",
            "binlog_impact": "Window function logic is transparent in binlog.",
            "config_param": "SELECT ROW_NUMBER() OVER (PARTITION BY ... ORDER BY ...) FROM ...;",
        },
        {
            "feature": "Lateral Derived Tables",
            "description": "MySQL 8.0.14+ supports LATERAL derived tables, allowing subqueries to reference "
                         "columns from preceding tables.",
            "binlog_impact": "Transparent in binlog - only resulting DML operations are recorded.",
            "config_param": "SELECT ... FROM t1, LATERAL (SELECT ... FROM t2 WHERE t2.id = t1.id) AS lt;",
        },
        {
            "feature": "CHECK Constraints",
            "description": "MySQL 8.0.16+ supports table-level CHECK constraints. Constraint violations "
                         "prevent DML from executing, so failed operations never appear in binlog.",
            "binlog_impact": "Only constraint-passing operations are logged.",
            "config_param": "CREATE TABLE t (id INT, age INT CHECK (age >= 0));",
        },
        {
            "feature": "Functional Indexes",
            "description": "MySQL 8.0.13+ supports functional key parts (indexes on expressions).",
            "binlog_impact": "May affect index usage in UPDATE/DELETE WHERE clauses.",
            "config_param": "CREATE INDEX idx ON t((UPPER(name)));",
        },
        {
            "feature": "SET PERSIST",
            "description": "MySQL 8.0 supports SET PERSIST to save configuration changes to mysqld-auto.cnf. "
                         "Affects binlog-related settings like binlog_format, binlog_row_image, etc.",
            "binlog_impact": "Configuration changes may persist across restarts, affecting binlog behavior.",
            "config_param": "SET PERSIST binlog_row_image = FULL;",
        },
    ]


def analyze_json_partial_update(
    before_json: Optional[Any],
    after_json: Optional[Any],
) -> Optional[Dict[str, Any]]:
    """Analyze a JSON partial update and return details about what changed.

    This handles MySQL 8.0's JSON partial update feature where only
    modified portions of JSON documents are logged in binlog.

    Returns:
        Dictionary with change details, or None if not a partial update.
    """
    if before_json is None or after_json is None:
        return None

    # Normalize to dict
    try:
        if isinstance(before_json, str):
            before_json = json.loads(before_json)
        if isinstance(after_json, str):
            after_json = json.loads(after_json)
    except (json.JSONDecodeError, TypeError):
        return None

    if not isinstance(before_json, dict) or not isinstance(after_json, dict):
        return None

    added_keys = set(after_json.keys()) - set(before_json.keys())
    removed_keys = set(before_json.keys()) - set(after_json.keys())
    common_keys = set(before_json.keys()) & set(after_json.keys())
    changed_keys = {k for k in common_keys if before_json[k] != after_json[k]}

    if not added_keys and not removed_keys and not changed_keys:
        return None  # No changes

    return {
        "type": "partial_update",
        "added": {k: after_json[k] for k in added_keys},
        "removed": {k: before_json[k] for k in removed_keys},
        "modified": {
            k: {"before": before_json[k], "after": after_json[k]}
            for k in changed_keys
        },
        "unchanged_count": len(common_keys) - len(changed_keys),
    }


def get_recommended_mysql8_binlog_config() -> List[Dict[str, str]]:
    """Get recommended MySQL 8.0 binlog configuration for optimal parsing."""
    return [
        {
            "parameter": "binlog_format",
            "recommended_value": "ROW",
            "reason": "Required for row-level binlog parsing and rollback SQL generation",
        },
        {
            "parameter": "binlog_row_image",
            "recommended_value": "FULL",
            "reason": "Records full before/after images for all columns, required for rollback",
        },
        {
            "parameter": "binlog_row_value_options",
            "recommended_value": "PARTIAL_JSON",
            "reason": "MySQL 8.0 feature: reduces binlog size for JSON updates by logging only changed portions",
        },
        {
            "parameter": "binlog_transaction_compression",
            "recommended_value": "ON",
            "reason": "MySQL 8.0.20+: compresses transaction payloads to reduce binlog size",
        },
        {
            "parameter": "gtid_mode",
            "recommended_value": "ON",
            "reason": "Enables GTID for better transaction tracking and replication filtering",
        },
        {
            "parameter": "enforce_gtid_consistency",
            "recommended_value": "ON",
            "reason": "Required when gtid_mode=ON, prevents non-transaction-safe statements",
        },
        {
            "parameter": "server_id",
            "recommended_value": "unique value",
            "reason": "Must be unique across replication topology for proper binlog streaming",
        },
        {
            "parameter": "default_authentication_plugin",
            "recommended_value": "mysql_native_password",
            "reason": "MySQL 8.0 default is caching_sha2_password, but binlog tools may require mysql_native_password",
        },
    ]
