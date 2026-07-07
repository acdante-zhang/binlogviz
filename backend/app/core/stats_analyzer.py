"""Statistics analyzer for DML operations and transaction analysis.

Mirrors my2sql's stats work type:
- DML statistics per table
- Big transaction detection (rows >= threshold)
- Long transaction detection (duration >= threshold)
"""

from collections import defaultdict
from datetime import datetime
from typing import Dict, List, Optional, Any


class DmlStat:
    """DML statistics for a single table."""

    def __init__(self, database: str, table: str):
        self.database = database
        self.table = table
        self.insert_count = 0
        self.update_count = 0
        self.delete_count = 0

    @property
    def total(self) -> int:
        return self.insert_count + self.update_count + self.delete_count

    def to_dict(self) -> dict:
        return {
            "database": self.database,
            "table": self.table,
            "insert_count": self.insert_count,
            "update_count": self.update_count,
            "delete_count": self.delete_count,
            "total": self.total,
        }


class TransactionInfo:
    """Information about a single transaction."""

    def __init__(self, gtid: str, start_time: datetime):
        self.gtid = gtid
        self.start_time = start_time
        self.end_time: Optional[datetime] = None
        self.row_count = 0
        self.sql_count = 0
        self.databases: set = set()
        self.tables: set = set()
        self.sql_samples: List[str] = []

    @property
    def duration_seconds(self) -> float:
        if self.end_time and self.start_time:
            return (self.end_time - self.start_time).total_seconds()
        return 0.0

    @property
    def is_big(self, threshold: int = 500) -> bool:
        return self.row_count >= threshold

    @property
    def is_long(self, threshold: int = 300) -> bool:
        return self.duration_seconds >= threshold

    def to_dict(self, big_threshold: int, long_threshold: int) -> dict:
        return {
            "gtid": self.gtid,
            "start_time": self.start_time.strftime("%Y-%m-%d %H:%M:%S") if self.start_time else None,
            "end_time": self.end_time.strftime("%Y-%m-%d %H:%M:%S") if self.end_time else None,
            "duration_seconds": round(self.duration_seconds, 2),
            "row_count": self.row_count,
            "sql_count": self.sql_count,
            "databases": list(self.databases),
            "tables": list(self.tables),
            "is_big": self.row_count >= big_threshold,
            "is_long": self.duration_seconds >= long_threshold,
            "sql_samples": self.sql_samples[:5],  # Keep top 5 samples
        }


class StatsAnalyzer:
    """Collect and analyze DML statistics and transaction information."""

    def __init__(self, big_trx_row_limit: int = 500, long_trx_seconds: int = 300):
        self.big_trx_row_limit = big_trx_row_limit
        self.long_trx_seconds = long_trx_seconds
        self.dml_stats: Dict[str, DmlStat] = {}  # key: "db.table"
        self.transactions: Dict[str, TransactionInfo] = {}  # key: gtid
        self.current_transaction: Optional[TransactionInfo] = None
        self.total_insert = 0
        self.total_update = 0
        self.total_delete = 0
        self.binlog_files: set = set()

    def add_dml(self, database: str, table: str, sql_type: str):
        """Record a DML operation."""
        key = f"{database}.{table}"
        if key not in self.dml_stats:
            self.dml_stats[key] = DmlStat(database, table)

        stat = self.dml_stats[key]
        if sql_type == "INSERT":
            stat.insert_count += 1
            self.total_insert += 1
        elif sql_type == "UPDATE":
            stat.update_count += 1
            self.total_update += 1
        elif sql_type == "DELETE":
            stat.delete_count += 1
            self.total_delete += 1

        # Track in current transaction
        if self.current_transaction:
            self.current_transaction.row_count += 1
            self.current_transaction.databases.add(database)
            self.current_transaction.tables.add(f"{database}.{table}")

    def add_sql_sample(self, sql: str):
        """Add a SQL sample to the current transaction."""
        if self.current_transaction and len(self.current_transaction.sql_samples) < 5:
            self.current_transaction.sql_samples.append(sql)
        if self.current_transaction:
            self.current_transaction.sql_count += 1

    def start_transaction(self, gtid: str, start_time: datetime):
        """Start tracking a new transaction."""
        self.current_transaction = TransactionInfo(gtid, start_time)
        self.transactions[gtid] = self.current_transaction

    def end_transaction(self, gtid: str, start_time: datetime, end_time: datetime,
                        sql_count: int = 0, tables: List[str] = None):
        """End tracking a transaction."""
        if gtid and gtid in self.transactions:
            trx = self.transactions[gtid]
            trx.end_time = end_time
            if sql_count:
                trx.sql_count = sql_count
            if tables:
                trx.tables.update(tables)
        self.current_transaction = None

    def add_binlog_file(self, filename: str):
        """Track a binlog file that was processed."""
        self.binlog_files.add(filename)

    def get_stats(self) -> dict:
        """Get comprehensive statistics."""
        dml_list = sorted(
            [s.to_dict() for s in self.dml_stats.values()],
            key=lambda x: x["total"],
            reverse=True
        )

        big_transactions = []
        long_transactions = []
        for trx in self.transactions.values():
            if trx.row_count >= self.big_trx_row_limit:
                big_transactions.append(trx.to_dict(self.big_trx_row_limit, self.long_trx_seconds))
            if trx.duration_seconds >= self.long_trx_seconds:
                long_transactions.append(trx.to_dict(self.big_trx_row_limit, self.long_trx_seconds))

        # Sort by row count / duration
        big_transactions.sort(key=lambda x: x["row_count"], reverse=True)
        long_transactions.sort(key=lambda x: x["duration_seconds"], reverse=True)

        total_events = self.total_insert + self.total_update + self.total_delete

        return {
            "total_events": total_events,
            "total_sql": total_events,
            "insert_count": self.total_insert,
            "update_count": self.total_update,
            "delete_count": self.total_delete,
            "dml_stats": dml_list,
            "big_transactions": big_transactions,
            "long_transactions": long_transactions,
            "total_transactions": len(self.transactions),
            "binlog_files": sorted(list(self.binlog_files)),
            "time_range": None,
            "position_range": None,
        }
