# General imports for lib usage
import logging
import sqlite3
from pprint import pprint
from typing import Any

from .connection import DatabaseSession
from .exceptions import ConnectionError, QueryError, ValidationError

logger = logging.getLogger(__name__)


def get_table_names(alternative_db_path: str | None = None) -> list[str]:
    """Retrieve the names of all tables from an SQLite database.

    Uses DatabaseSession to open the database and queries sqlite_master.

    Args:
        alternative_db_path (Optional[str]): Path to the `.db` file.
        If None, uses default config.

    Returns:
        List[str]: A list of table names present in the database.

    Raises:
        ConnectionError: If the database can’t be opened.
        QueryError: If the table-names query fails.
    """
    try:
        with DatabaseSession(db_path=alternative_db_path) as (_conn, cursor):
            try:
                cursor.execute("SELECT name FROM sqlite_master WHERE type='table';")
                return [row[0] for row in cursor.fetchall()]
            except sqlite3.Error as exc:
                raise QueryError("Failed to fetch table names") from exc
    except sqlite3.Error as exc:
        raise ConnectionError("Could not establish database connection") from exc


def get_table_column_names(
    table_name: str, alternative_db_path: str | None = None, output: bool = False
) -> list[str]:
    """Retrieve the column names from a given table in an SQLite database.

    First fetches all table names via get_table_names, validates `table_name`, then
    opens DatabaseSession to run PRAGMA table_info.

    Args:
        table_name (str): Name of the table whose columns to retrieve.
        alternative_db_path (Optional[str]): Path to the `.db` file.
        If None, uses default config.
        output (bool): If True, prints the column names.

    Returns:
        List[str]: A list of column names in the specified table.

    Raises:
        ValidationError: If `table_name` is empty.
        ConnectionError: If the database can’t be opened.
        QueryError: If fetching table names or column info fails.
    """
    if not table_name:
        raise ValidationError("`table_name` must be a non-empty string")

    # get all tables
    try:
        tables = get_table_names(alternative_db_path)
    except (ConnectionError, QueryError):
        # propagate as-is
        raise
    # validate
    if table_name not in tables:
        logger.warning("Table %r not found; available: %s", table_name, tables)
        return []

    # fetch columns
    try:
        with DatabaseSession(db_path=alternative_db_path) as (_conn, cursor):
            try:
                cursor.execute(f"PRAGMA table_info('{table_name}');")
                cols = [col[1] for col in cursor.fetchall()]
                if output:
                    print(f"Columns in '{table_name}': {cols}")
                return cols
            except sqlite3.Error as exc:
                raise QueryError(
                    f"Failed to fetch columns for table '{table_name}'"
                ) from exc
    except sqlite3.Error as exc:
        raise ConnectionError("Could not establish database connection") from exc


def export_database_structure(
    alternative_db_path: str | None = None, output: bool = False
) -> dict[str, dict[str, Any]]:
    """Export the complete database schema from an SQLite database.

    For each table, returns its DDL and a list of column metadata dicts.

    Args:
        alternative_db_path (Optional[str]): Path to the `.db` file.
          If None, uses default config.
        output (bool): If True, pretty-prints the schema to stdout.

    Returns:
        Dict[str, Dict[str, Any]]: Mapping table names → {"ddl": str, "columns": [...]}

    Raises:
        ConnectionError: If the database cannot be opened.
        QueryError: If any query to sqlite_master or PRAGMA fails.
    """
    try:
        with DatabaseSession(db_path=alternative_db_path) as (_conn, cursor):
            schema: dict[str, dict[str, Any]] = {}
            try:
                cursor.execute(
                    "SELECT name, sql FROM sqlite_master WHERE type='table';"
                )
                for table_name, table_ddl in cursor.fetchall():
                    cursor.execute(f"PRAGMA table_info('{table_name}');")
                    cols = [
                        {
                            "cid": col[0],
                            "name": col[1],
                            "type": col[2],
                            "notnull": col[3],
                            "default_value": col[4],
                            "pk": col[5],
                        }
                        for col in cursor.fetchall()
                    ]
                    schema[table_name] = {"ddl": table_ddl, "columns": cols}
            except sqlite3.Error as exc:
                raise QueryError("Error querying database schema") from exc

            if output:
                pprint(schema, sort_dicts=True)

            return schema

    except sqlite3.Error as exc:
        raise ConnectionError("Could not establish database connection") from exc
