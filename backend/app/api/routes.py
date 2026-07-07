"""API routes for BinlogViz.

Provides REST API endpoints for:
- MySQL connection testing and binlog file listing
- Binlog parsing (file mode and repl mode)
- Result retrieval with filtering and pagination
- Statistics and transaction analysis
- SQL export
- MySQL 8.0 feature information
"""

import os
import json
import uuid
import asyncio
from datetime import datetime
from pathlib import Path
from typing import Dict, List, Optional

from fastapi import APIRouter, UploadFile, File, HTTPException, WebSocket, WebSocketDisconnect
from fastapi.responses import FileResponse, JSONResponse, PlainTextResponse
from pydantic import BaseModel

import pymysql

from ..models.schemas import (
    ParseRequest, ParseTaskStatus, ParseResult, ParseStats,
    ConnectionTestRequest, ConnectionTestResult, BinlogFileInfo,
    DmlStat, TransactionInfo,
)
from ..core.config import settings
from ..core.binlog_parser import BinlogParser
from ..core.mysql8_features import (
    check_mysql_version,
    get_mysql8_features_list,
    get_recommended_mysql8_binlog_config,
)

router = APIRouter()

# Task storage (in-memory, for production use a database)
_tasks: Dict[str, BinlogParser] = {}


@router.get("/health")
async def health_check():
    """Health check endpoint."""
    return {"status": "ok", "version": settings.APP_VERSION, "timestamp": datetime.now().isoformat()}


@router.get("/info")
async def app_info():
    """Get application information."""
    return {
        "name": settings.APP_NAME,
        "version": settings.APP_VERSION,
        "features": [
            "MySQL 5.7/8.0 binlog parsing",
            "Original SQL generation (INSERT/UPDATE/DELETE)",
            "Rollback SQL generation (flashback)",
            "DML statistics analysis",
            "Big/Long transaction detection",
            "MySQL 8.0 JSON partial update detection",
            "MySQL 8.0 invisible column support",
            "File mode (offline) and repl mode (live streaming)",
            "GTID transaction tracking",
            "Multi-database/table filtering",
            "Real-time parsing progress (WebSocket)",
            "SQL export (file per table)",
        ],
    }


@router.post("/connection/test", response_model=ConnectionTestResult)
async def test_connection(req: ConnectionTestRequest):
    """Test MySQL connection and retrieve binlog status."""
    try:
        conn = pymysql.connect(
            host=req.host,
            port=req.port,
            user=req.user,
            password=req.password,
            charset=req.charset,
            connect_timeout=10,
        )
    except pymysql.Error as e:
        return ConnectionTestResult(
            success=False,
            message=f"Connection failed: {e}",
        )

    try:
        with conn.cursor() as cur:
            # Get server version
            cur.execute("SELECT VERSION()")
            version = cur.fetchone()[0]
            is_mysql8, _ = check_mysql_version(version)

            # Check binlog status
            cur.execute("SHOW VARIABLES LIKE 'log_bin'")
            log_bin = cur.fetchone()
            binlog_enabled = log_bin[1].lower() == "ON" if log_bin else False

            cur.execute("SHOW VARIABLES LIKE 'binlog_format'")
            binlog_format = cur.fetchone()
            binlog_format = binlog_format[1] if binlog_format else "UNKNOWN"

            cur.execute("SHOW VARIABLES LIKE 'binlog_row_image'")
            binlog_row_image = cur.fetchone()
            binlog_row_image = binlog_row_image[1] if binlog_row_image else "UNKNOWN"

            # GTID mode
            cur.execute("SHOW VARIABLES LIKE 'gtid_mode'")
            gtid_mode = cur.fetchone()
            gtid_mode = gtid_mode[1] if gtid_mode else "OFF"

            # List binlog files
            cur.execute("SHOW BINARY LOGS")
            binlog_files = []
            for row in cur.fetchall():
                binlog_files.append({
                    "file_name": row[0],
                    "file_size": row[1] if len(row) > 1 else 0,
                })

            return ConnectionTestResult(
                success=True,
                message="Connection successful",
                server_version=version,
                binlog_enabled=binlog_enabled,
                binlog_format=binlog_format,
                binlog_row_image=binlog_row_image,
                binlog_files=[f["file_name"] for f in binlog_files],
                gtid_mode=gtid_mode,
                mysql_version=version,
                is_mysql8=is_mysql8,
            )
    except pymysql.Error as e:
        return ConnectionTestResult(
            success=False,
            message=f"Query failed: {e}",
        )
    finally:
        conn.close()


@router.post("/parse")
async def start_parse(req: ParseRequest):
    """Start a binlog parsing task."""
    task_id = str(uuid.uuid4())[:8]

    # Convert request to dict
    params = req.model_dump()

    # Handle file upload path
    if req.mode == "file" and not req.local_binlog_file:
        # Check uploads directory
        upload_dir = settings.UPLOAD_DIR
        binlog_files = sorted(upload_dir.glob("mysql-bin.*"))
        if binlog_files:
            params["local_binlog_file"] = str(binlog_files[0])
        else:
            raise HTTPException(
                status_code=400,
                detail="No binlog file specified. Please upload a file or specify local_binlog_file."
            )

    # Create parser
    parser = BinlogParser(task_id, params)
    _tasks[task_id] = parser

    # Start parsing
    parser.parse()

    return {
        "task_id": task_id,
        "status": "started",
        "message": f"Parsing started with mode={req.mode}, work_type={req.work_type}",
    }


@router.get("/parse/{task_id}/status")
async def get_parse_status(task_id: str):
    """Get parsing task status."""
    if task_id not in _tasks:
        raise HTTPException(status_code=404, detail="Task not found")

    parser = _tasks[task_id]
    p = parser.progress
    return {
        "task_id": task_id,
        "status": p.status,
        "progress": p.progress,
        "current_file": p.current_file,
        "current_pos": p.current_pos,
        "events_processed": p.events_processed,
        "sql_generated": p.sql_generated,
        "error": p.error,
        "started_at": p.started_at,
        "completed_at": p.completed_at,
    }


@router.get("/parse/{task_id}/results")
async def get_parse_results(
    task_id: str,
    page: int = 1,
    page_size: int = 50,
    database: Optional[str] = None,
    table: Optional[str] = None,
    sql_type: Optional[str] = None,
    search: Optional[str] = None,
    mysql8_only: bool = False,
):
    """Get parsed results with filtering and pagination."""
    if task_id not in _tasks:
        raise HTTPException(status_code=404, detail="Task not found")

    parser = _tasks[task_id]
    if parser.progress.status not in ("completed", "failed"):
        # Return partial results while running
        pass

    filters = {}
    if database:
        filters["database"] = database
    if table:
        filters["table"] = table
    if sql_type:
        filters["sql_type"] = sql_type
    if search:
        filters["search"] = search
    if mysql8_only:
        filters["mysql8_only"] = True

    result = parser.get_results(page=page, page_size=page_size, filters=filters)

    return {
        "task_id": task_id,
        "status": parser.progress.status,
        "events": result["events"],
        "total": result["total"],
        "page": result["page"],
        "page_size": result["page_size"],
        "total_pages": result["total_pages"],
    }


@router.get("/parse/{task_id}/stats")
async def get_parse_stats(task_id: str):
    """Get parsing statistics."""
    if task_id not in _tasks:
        raise HTTPException(status_code=404, detail="Task not found")

    parser = _tasks[task_id]
    stats = parser.get_stats()

    return {
        "task_id": task_id,
        "status": parser.progress.status,
        "stats": stats,
    }


@router.get("/parse/{task_id}/export")
async def export_parse_results(
    task_id: str,
    sql_type: str = "original",
    file_per_table: bool = False,
):
    """Export parsed SQL to a downloadable file."""
    if task_id not in _tasks:
        raise HTTPException(status_code=404, detail="Task not found")

    parser = _tasks[task_id]
    sql_content = parser.export_sql(sql_type=sql_type, file_per_table=file_per_table)

    # Write to output file
    filename = f"{task_id}_{sql_type}.sql"
    output_path = settings.OUTPUT_DIR / filename
    output_path.write_text(sql_content, encoding="utf-8")

    return FileResponse(
        path=str(output_path),
        media_type="application/sql",
        filename=filename,
    )


@router.post("/parse/{task_id}/stop")
async def stop_parse(task_id: str):
    """Stop a running parsing task."""
    if task_id not in _tasks:
        raise HTTPException(status_code=404, detail="Task not found")

    parser = _tasks[task_id]
    parser.stop()
    return {"task_id": task_id, "status": "stopping"}


@router.delete("/parse/{task_id}")
async def delete_parse_task(task_id: str):
    """Delete a parsing task."""
    if task_id in _tasks:
        parser = _tasks[task_id]
        if parser.is_running():
            parser.stop()
        del _tasks[task_id]
    return {"task_id": task_id, "status": "deleted"}


@router.get("/tasks")
async def list_tasks():
    """List all parsing tasks."""
    result = []
    for task_id, parser in _tasks.items():
        p = parser.progress
        result.append({
            "task_id": task_id,
            "status": p.status,
            "progress": p.progress,
            "events_processed": p.events_processed,
            "sql_generated": p.sql_generated,
            "started_at": p.started_at,
            "completed_at": p.completed_at,
            "error": p.error,
        })
    return {"tasks": result}


@router.post("/upload")
async def upload_binlog(file: UploadFile = File(...)):
    """Upload a binlog file for offline parsing."""
    if not file.filename:
        raise HTTPException(status_code=400, detail="No file provided")

    # Save to uploads directory
    file_path = settings.UPLOAD_DIR / file.filename
    with open(file_path, "wb") as f:
        content = await file.read()
        f.write(content)

    file_size = os.path.getsize(file_path)

    return {
        "filename": file.filename,
        "path": str(file_path),
        "size": file_size,
        "size_human": _human_size(file_size),
        "message": f"File uploaded: {file.filename}",
    }


@router.get("/mysql8/features")
async def mysql8_features():
    """Get MySQL 8.0 feature information."""
    return {
        "features": get_mysql8_features_list(),
        "recommended_config": get_recommended_mysql8_binlog_config(),
    }


@router.get("/databases")
async def get_databases(task_id: str):
    """Get list of databases from parsed results."""
    if task_id not in _tasks:
        raise HTTPException(status_code=404, detail="Task not found")

    parser = _tasks[task_id]
    databases = set()
    for e in parser.events:
        if e.get("database"):
            databases.add(e["database"])
    return {"databases": sorted(list(databases))}


@router.get("/tables")
async def get_tables(task_id: str, database: Optional[str] = None):
    """Get list of tables from parsed results."""
    if task_id not in _tasks:
        raise HTTPException(status_code=404, detail="Task not found")

    parser = _tasks[task_id]
    tables = set()
    for e in parser.events:
        if database and e.get("database") != database:
            continue
        if e.get("table"):
            tables.add(f"{e.get('database', '')}.{e['table']}")
    return {"tables": sorted(list(tables))}


def _human_size(size: int) -> str:
    """Convert bytes to human-readable size."""
    for unit in ["B", "KB", "MB", "GB", "TB"]:
        if size < 1024:
            return f"{size:.1f} {unit}"
        size /= 1024
    return f"{size:.1f} PB"


# ==================== Demo Mode ====================

@router.post("/demo")
async def create_demo_task():
    """Create a demo task with sample binlog data for UI testing.

    This allows users to explore the full UI without a real MySQL connection.
    """
    import random
    from datetime import datetime, timedelta

    task_id = "demo_" + str(uuid.uuid4())[:6]

    # Create parser with demo data
    parser = BinlogParser(task_id, {
        "mode": "file",
        "work_type": "2sql",
        "big_trx_row_limit": 500,
        "long_trx_seconds": 300,
    })

    # Generate sample events
    databases = ["ecommerce", "analytics", "user_center", "order_service"]
    tables_per_db = {
        "ecommerce": ["products", "orders", "order_items", "customers", "payments"],
        "analytics": ["page_views", "click_events", "user_sessions", "metrics_daily"],
        "user_center": ["users", "user_profiles", "user_settings", "login_logs"],
        "order_service": ["orders", "refunds", "shipments", "coupons"],
    }
    sql_types_list = ["INSERT", "UPDATE", "DELETE"]

    sample_events = []
    base_time = datetime.now() - timedelta(hours=2)

    for i in range(1, 201):
        db = random.choice(databases)
        table = random.choice(tables_per_db[db])
        sql_type = random.choice(sql_types_list)
        event_time = base_time + timedelta(minutes=i * random.uniform(0.5, 3))
        time_str = event_time.strftime("%Y-%m-%d %H:%M:%S")

        # Generate row data based on table
        row_data = _generate_sample_row(db, table)
        before_data = None
        after_data = row_data

        if sql_type == "UPDATE":
            before_data = _generate_sample_row(db, table)
            after_data = _generate_sample_row(db, table)
            # Ensure some fields changed
            for key in list(after_data.keys())[:2]:
                before_data[key] = before_data.get(key, "") if key != "id" else before_data[key]

        elif sql_type == "DELETE":
            before_data = row_data
            after_data = None

        # Build SQL
        col_types = {k: "varchar" for k in row_data.keys()}
        pk_cols = ["id"] if "id" in row_data else []
        opts = {"do_not_add_prefix_db": False, "full_columns": False, "ignore_primary_key_for_insert": False, "use_unique_key": False}

        from ..core.sql_builder import (
            build_insert_sql, build_delete_sql, build_update_sql, build_rollback_sql
        )

        original_sql = ""
        rollback_sql = ""
        if sql_type == "INSERT":
            original_sql = build_insert_sql(db, table, row_data, col_types, pk_cols, opts)
            rollback_sql = build_rollback_sql(db, table, "INSERT", None, row_data, col_types, pk_cols, [], opts)
        elif sql_type == "UPDATE":
            original_sql = build_update_sql(db, table, before_data, after_data, col_types, pk_cols, [], opts)
            rollback_sql = build_rollback_sql(db, table, "UPDATE", before_data, after_data, col_types, pk_cols, [], opts)
        elif sql_type == "DELETE":
            original_sql = build_delete_sql(db, table, row_data, col_types, pk_cols, [], opts)
            rollback_sql = build_rollback_sql(db, table, "DELETE", row_data, None, col_types, pk_cols, [], opts)

        # Detect MySQL 8.0 features (randomly for demo)
        is_m8 = random.random() < 0.15
        m8_info = None
        if is_m8:
            m8_features = [
                "JSON partial update on column 'metadata': modified keys = ['status', 'updated_at']",
                "Invisible column detected: internal_flag",
                "JSON partial update on column 'config': modified keys = ['theme', 'lang']",
                "Descending index optimization detected on column 'created_at'",
            ]
            m8_info = random.choice(m8_features)

        changed_cols = None
        if sql_type == "UPDATE" and before_data and after_data:
            changed_cols = [k for k in after_data if before_data.get(k) != after_data.get(k)]

        event = {
            "id": i,
            "timestamp": time_str,
            "database": db,
            "table": table,
            "sql_type": sql_type,
            "original_sql": original_sql,
            "rollback_sql": rollback_sql,
            "binlog_file": f"mysql-bin.{random.randint(1, 999):06d}",
            "start_pos": random.randint(1000, 999999),
            "stop_pos": random.randint(1000, 999999),
            "gtid": f"3e11fa47-71ca-11e1-9e33-c80aa9429562:{i}" if random.random() < 0.7 else None,
            "row_data": after_data,
            "row_data_before": before_data,
            "columns_changed": changed_cols,
            "is_mysql8_feature": is_m8,
            "mysql8_feature_info": m8_info,
            "extra_info": "",
        }
        sample_events.append(event)
        parser.stats_analyzer.add_dml(db, table, sql_type)

    # Add some big transactions
    for i in range(3):
        gtid = f"3e11fa47-71ca-11e1-9e33-c80aa9429562:{900+i}"
        parser.stats_analyzer.start_transaction(gtid, datetime.now() - timedelta(minutes=30+i*10))
        parser.stats_analyzer.end_transaction(
            gtid,
            datetime.now() - timedelta(minutes=30+i*10),
            datetime.now() - timedelta(minutes=20+i*10),
            sql_count=random.randint(500, 2000),
            tables=["ecommerce.orders", "ecommerce.order_items"],
        )
        # Manually set row count for big transactions
        trx = parser.stats_analyzer.transactions[gtid]
        trx.row_count = random.randint(500, 3000)

    # Add a long transaction
    gtid_long = f"3e11fa47-71ca-11e1-9e33-c80aa9429562:999"
    parser.stats_analyzer.start_transaction(gtid_long, datetime.now() - timedelta(minutes=45))
    parser.stats_analyzer.end_transaction(
        gtid_long,
        datetime.now() - timedelta(minutes=45),
        datetime.now() - timedelta(minutes=5),
        sql_count=50,
        tables=["analytics.metrics_daily"],
    )
    trx = parser.stats_analyzer.transactions[gtid_long]
    trx.row_count = 50

    # Set events
    parser.events = sample_events
    parser.progress.status = "completed"
    parser.progress.progress = 100.0
    parser.progress.started_at = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    parser.progress.completed_at = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    parser.progress.events_processed = len(sample_events)
    parser.progress.sql_generated = len(sample_events)
    parser.progress.total_events = len(sample_events)
    parser.progress.total_sql = len(sample_events)

    _tasks[task_id] = parser

    return {
        "task_id": task_id,
        "status": "completed",
        "message": "Demo task created with 200 sample events",
        "events_count": len(sample_events),
    }


def _generate_sample_row(db: str, table: str) -> dict:
    """Generate sample row data for a given table."""
    import random

    base = {"id": random.randint(1, 100000)}

    if table in ("users", "customers"):
        base.update({
            "username": f"user_{random.randint(1, 9999)}",
            "email": f"user{random.randint(1,9999)}@example.com",
            "status": random.choice(["active", "inactive", "pending"]),
            "created_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        })
    elif table in ("orders",):
        base.update({
            "order_no": f"ORD{random.randint(100000, 999999)}",
            "customer_id": random.randint(1, 10000),
            "total_amount": round(random.uniform(10.0, 9999.99), 2),
            "status": random.choice(["pending", "paid", "shipped", "delivered", "cancelled"]),
            "created_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        })
    elif table in ("products",):
        base.update({
            "name": f"Product-{random.randint(1, 999)}",
            "price": round(random.uniform(1.0, 999.99), 2),
            "stock": random.randint(0, 1000),
            "category": random.choice(["electronics", "books", "clothing", "food"]),
            "metadata": '{"color": "red", "weight": 1.5}',
        })
    elif table in ("page_views", "click_events"):
        base.update({
            "user_id": random.randint(1, 50000),
            "page_url": f"/page/{random.randint(1, 100)}",
            "session_id": f"sess_{random.randint(1, 99999)}",
            "duration_ms": random.randint(100, 30000),
            "created_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        })
    else:
        base.update({
            "name": f"record_{random.randint(1, 9999)}",
            "value": random.choice(["A", "B", "C", "D"]),
            "data": '{"key": "value"}',
            "updated_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        })

    return base
