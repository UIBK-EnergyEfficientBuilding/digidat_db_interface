from __future__ import annotations

import logging
import sqlite3
from pathlib import Path
from types import TracebackType

import toml
from platformdirs import user_config_dir

logger = logging.getLogger(__name__)

# ---------- Load configuration ----------
# 1) packaged defaults: config.toml lives next to this module (inside the package)
config_path = Path(__file__).resolve().parent / "config.toml"
try:
    _config = toml.load(str(config_path))  # text-mode path is fine for toml
except FileNotFoundError as err:
    raise FileNotFoundError(f"Configuration file not found: {config_path}") from err

# 2) user override (written by setup_db.py): takes precedence if present
_user_cfg_path = Path(user_config_dir("digidat_db_interface")) / "config.toml"
if _user_cfg_path.exists():
    try:
        _config.update(toml.load(str(_user_cfg_path)))
    except Exception as e:
        # don't crash if user config is malformed
        logging.getLogger(__name__).warning(
            "Failed to load user config at %s: %s", _user_cfg_path, e
        )

# Initialize module-level logger
logger = logging.getLogger(__name__)


class DatabaseSession:
    """
    Context manager for SQLite connections, applying PRAGMAs from configuration.

    The database file is resolved from config.toml unless an explicit path is provided.
    """

    def __init__(self, db_path: str | None = None, read_only: bool = False):
        """
        Args:
            db_path: Absolute or relative path to the `.db` file. If None,
                     uses `database.default_path` from config.toml. If the
                     configured path is relative, it is interpreted relative
                     to this module's package directory.
            read_only: Open the DB in read-only mode if True.
        """
        # Fetch default path from config
        default_rel = _config.get("database", {}).get("default_path")
        if db_path is None and not default_rel:
            raise ValueError(
                "`database.default_path` must be set in config.toml or pass db_path."
            )

        if db_path is not None:
            resolved_default = Path(db_path).expanduser().resolve()
        else:
            # If config value is absolute, use as-is;
            # else resolve relative to package dir
            cfg_path = Path(default_rel)
            if cfg_path.is_absolute():
                resolved_default = cfg_path
            else:
                package_dir = Path(__file__).resolve().parent
                resolved_default = (package_dir / cfg_path).resolve()

        self.db_path = resolved_default
        self.read_only = read_only
        self.conn: sqlite3.Connection | None = None
        self.cursor: sqlite3.Cursor | None = None

        if not self.db_path.exists():
            logger.warning("Database file does not exist at: %s", self.db_path)

    def __enter__(self) -> tuple[sqlite3.Connection, sqlite3.Cursor]:
        """
        Open the SQLite connection and apply PRAGMA settings.

        Returns:
            (conn, cursor)
        """
        mode = "ro" if self.read_only else "rwc"
        uri = f"file:{self.db_path.as_posix()}?mode={mode}"
        logger.debug("Opening SQLite DB at %s (mode=%s)", self.db_path, mode)

        # Establish connection
        self.conn = sqlite3.connect(uri, uri=True)
        self.cursor = self.conn.cursor()

        # Apply PRAGMAs from config under [pragma]
        for key, value in _config.get("pragma", {}).items():
            val = f"'{value}'" if isinstance(value, str) else value
            sql = f"PRAGMA {key} = {val};"
            try:
                self.cursor.execute(sql)
                logger.debug("Applied PRAGMA %s = %s", key, value)
            except sqlite3.DatabaseError as e:
                logger.warning("Failed to apply PRAGMA %s: %s", key, e)

        return self.conn, self.cursor

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc_val: BaseException | None,
        exc_tb: TracebackType | None,
    ) -> bool | None:
        """
        Close the database connection, suppressing any errors.
        """
        if self.conn:
            try:
                self.conn.close()
                logger.debug("Closed SQLite DB at %s", self.db_path)
            except sqlite3.Error as e:
                logger.error("Error closing SQLite DB: %s", e)

        return None
