"""Application configuration."""

import os
from pathlib import Path


class Settings:
    """Application settings."""

    # App
    APP_NAME: str = "BinlogViz"
    APP_VERSION: str = "1.0.0"
    DEBUG: bool = os.getenv("DEBUG", "false").lower() == "true"

    # Server
    HOST: str = os.getenv("HOST", "0.0.0.0")
    PORT: int = int(os.getenv("PORT", "8000"))

    # Paths
    # config.py is at backend/app/core/config.py
    # BASE_DIR = backend/, PROJECT_DIR = binlogviz/
    BASE_DIR: Path = Path(__file__).resolve().parent.parent.parent
    PROJECT_DIR: Path = BASE_DIR.parent
    UPLOAD_DIR: Path = Path(os.getenv("UPLOAD_DIR", str(PROJECT_DIR / "uploads")))
    OUTPUT_DIR: Path = Path(os.getenv("OUTPUT_DIR", str(PROJECT_DIR / "outputs")))
    FRONTEND_DIR: Path = PROJECT_DIR / "frontend"

    # Task management
    MAX_CONCURRENT_TASKS: int = int(os.getenv("MAX_CONCURRENT_TASKS", "4"))
    TASK_TIMEOUT: int = int(os.getenv("TASK_TIMEOUT", "3600"))  # seconds

    # Binlog parsing
    DEFAULT_THREADS: int = int(os.getenv("DEFAULT_THREADS", "8"))
    DEFAULT_BIG_TRX_LIMIT: int = int(os.getenv("DEFAULT_BIG_TRX_LIMIT", "500"))
    DEFAULT_LONG_TRX_SECONDS: int = int(os.getenv("DEFAULT_LONG_TRX_SECONDS", "300"))

    # MySQL defaults
    DEFAULT_MYSQL_HOST: str = os.getenv("MYSQL_HOST", "127.0.0.1")
    DEFAULT_MYSQL_PORT: int = int(os.getenv("MYSQL_PORT", "3306"))
    DEFAULT_MYSQL_USER: str = os.getenv("MYSQL_USER", "root")
    DEFAULT_MYSQL_PASSWORD: str = os.getenv("MYSQL_PASSWORD", "")

    @classmethod
    def ensure_dirs(cls):
        """Ensure required directories exist."""
        cls.UPLOAD_DIR.mkdir(parents=True, exist_ok=True)
        cls.OUTPUT_DIR.mkdir(parents=True, exist_ok=True)


settings = Settings()
