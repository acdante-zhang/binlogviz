"""Pydantic models for API request/response schemas."""

from enum import Enum
from typing import Optional, List, Dict, Any
from datetime import datetime
from pydantic import BaseModel, Field


class WorkMode(str, Enum):
    """Binlog parsing mode."""
    REPL = "repl"  # Pretend to be a slave, pull from MySQL
    FILE = "file"  # Parse local binlog files


class WorkType(str, Enum):
    """Type of work to perform."""
    SQL_2 = "2sql"        # Generate original SQL
    ROLLBACK = "rollback"  # Generate rollback SQL
    STATS = "stats"       # DML statistics only


class SqlType(str, Enum):
    """SQL operation types."""
    INSERT = "insert"
    UPDATE = "update"
    DELETE = "delete"


class MySQLConfig(BaseModel):
    """MySQL connection configuration."""
    host: str = Field(default="127.0.0.1", description="MySQL host")
    port: int = Field(default=3306, description="MySQL port")
    user: str = Field(default="root", description="MySQL username")
    password: str = Field(default="", description="MySQL password")
    charset: str = Field(default="utf8mb4", description="Connection charset")


class ParseRequest(BaseModel):
    """Request model for binlog parsing."""
    # Connection
    mysql_config: Optional[MySQLConfig] = None

    # Mode
    mode: WorkMode = WorkMode.FILE
    work_type: WorkType = WorkType.SQL_2

    # File mode specific
    local_binlog_file: Optional[str] = Field(default=None, description="Local binlog file path (for file mode)")

    # Repl mode specific
    start_file: Optional[str] = Field(default=None, description="Start binlog file name")
    start_pos: Optional[int] = Field(default=None, description="Start position")
    stop_file: Optional[str] = Field(default=None, description="Stop binlog file name")
    stop_pos: Optional[int] = Field(default=None, description="Stop position")

    # Time range
    start_datetime: Optional[str] = Field(default=None, description="Start datetime (YYYY-MM-DD HH:MM:SS)")
    stop_datetime: Optional[str] = Field(default=None, description="Stop datetime (YYYY-MM-DD HH:MM:SS)")

    # Filters
    databases: Optional[str] = Field(default=None, description="Database filter (comma-separated)")
    tables: Optional[str] = Field(default=None, description="Table filter (comma-separated)")
    sql_types: Optional[List[SqlType]] = Field(default=None, description="SQL type filter")
    only_schemas: Optional[List[str]] = None
    only_tables: Optional[List[str]] = None

    # SQL generation options
    add_extra_info: bool = Field(default=False, description="Add database/table/datetime info as comments")
    do_not_add_prefix_db: bool = Field(default=False, description="Do not prefix table name with database name")
    full_columns: bool = Field(default=False, description="Include all columns in SQL")
    ignore_primary_key_for_insert: bool = Field(default=False, description="Remove primary key from INSERT")
    use_unique_key: bool = Field(default=False, description="Use unique key as WHERE condition")
    file_per_table: bool = Field(default=False, description="Generate separate file per table")

    # Stats options
    big_trx_row_limit: int = Field(default=500, description="Big transaction row threshold")
    long_trx_seconds: int = Field(default=300, description="Long transaction duration threshold (seconds)")

    # MySQL 8.0 options
    mysql8_features: bool = Field(default=True, description="Enable MySQL 8.0 feature support")
    parse_json_partial_update: bool = Field(default=True, description="Parse JSON partial updates (MySQL 8.0)")
    track_invisible_columns: bool = Field(default=True, description="Track invisible columns (MySQL 8.0)")

    # Output
    output_to_screen: bool = Field(default=False, description="Output to screen instead of file")
    threads: int = Field(default=8, description="Number of threads")
    timezone: str = Field(default="Asia/Shanghai", description="Timezone for datetime fields")

    # Extra
    extra_info: bool = Field(default=False, description="Alias for add_extra_info")
    li: bool = Field(default=False, description="List binlog files and exit")


class ParseTaskStatus(BaseModel):
    """Status of a parsing task."""
    task_id: str
    status: str  # pending, running, completed, failed
    progress: float = 0.0  # 0-100
    current_file: Optional[str] = None
    current_pos: Optional[int] = None
    events_processed: int = 0
    sql_generated: int = 0
    error: Optional[str] = None
    started_at: Optional[str] = None
    completed_at: Optional[str] = None


class BinlogEvent(BaseModel):
    """A single binlog event."""
    id: int
    timestamp: Optional[str] = None
    database: Optional[str] = None
    table: Optional[str] = None
    sql_type: Optional[str] = None  # INSERT, UPDATE, DELETE
    original_sql: Optional[str] = None
    rollback_sql: Optional[str] = None
    binlog_file: Optional[str] = None
    start_pos: Optional[int] = None
    stop_pos: Optional[int] = None
    gtid: Optional[str] = None
    row_data: Optional[Dict[str, Any]] = None
    row_data_before: Optional[Dict[str, Any]] = None  # For UPDATE
    columns_changed: Optional[List[str]] = None
    transaction_id: Optional[str] = None
    is_mysql8_feature: bool = False
    mysql8_feature_info: Optional[str] = None


class DmlStat(BaseModel):
    """DML statistics for a table."""
    database: str
    table: str
    insert_count: int = 0
    update_count: int = 0
    delete_count: int = 0
    total: int = 0


class TransactionInfo(BaseModel):
    """Transaction information."""
    transaction_id: str
    gtid: Optional[str] = None
    start_time: Optional[str] = None
    end_time: Optional[str] = None
    duration_seconds: float = 0
    row_count: int = 0
    sql_count: int = 0
    database: Optional[str] = None
    tables: List[str] = []
    is_big: bool = False
    is_long: bool = False
    sql_samples: List[str] = []


class ParseStats(BaseModel):
    """Overall parsing statistics."""
    total_events: int = 0
    total_sql: int = 0
    insert_count: int = 0
    update_count: int = 0
    delete_count: int = 0
    dml_stats: List[DmlStat] = []
    big_transactions: List[TransactionInfo] = []
    long_transactions: List[TransactionInfo] = []
    total_transactions: int = 0
    binlog_files: List[str] = []
    time_range: Optional[str] = None
    position_range: Optional[str] = None


class ParseResult(BaseModel):
    """Result of a parsing task."""
    task_id: str
    status: str
    events: List[BinlogEvent] = []
    stats: Optional[ParseStats] = None
    total_events: int = 0
    total_pages: int = 0
    current_page: int = 1
    page_size: int = 50


class ConnectionTestRequest(BaseModel):
    """Request to test MySQL connection."""
    host: str = "127.0.0.1"
    port: int = 3306
    user: str = "root"
    password: str = ""
    charset: str = "utf8mb4"


class ConnectionTestResult(BaseModel):
    """Result of connection test."""
    success: bool
    message: str
    server_version: Optional[str] = None
    binlog_enabled: Optional[bool] = None
    binlog_format: Optional[str] = None
    binlog_row_image: Optional[str] = None
    binlog_files: List[str] = []
    gtid_mode: Optional[str] = None
    mysql_version: Optional[str] = None
    is_mysql8: Optional[bool] = None


class BinlogFileInfo(BaseModel):
    """Information about a binlog file."""
    file_name: str
    file_size: int = 0
    start_datetime: Optional[str] = None
    end_datetime: Optional[str] = None
    start_pos: int = 4
    stop_pos: int = 0
