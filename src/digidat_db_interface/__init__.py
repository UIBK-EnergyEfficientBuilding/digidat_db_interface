"""
DIGIdat Database Interface
==========================

A Python library to work with data from the DIGIdat project.

Exposes:
  - DatabaseSession for connection handling
  - Schema introspection helpers
  - Data loading and time-series utilities
"""

try:
    from ._version import version as __version__
except ImportError:
    __version__ = "0.0.0"

from .common import (
    DIGIdatColumnMapper,
    create_artificial_schedule,
    resample_measurements_mean,
)
from .connection import DatabaseSession
from .datahandler import (
    add_metadata_to_measurement_df,
    add_outside_data,
    aggregate_to_lectures,
    filter_holidays_from_measurements,
    mean_of_multiple_devices,
)
from .dataloader import (
    get_column_data,
    get_env_conditions_by_location_id,
    get_measurements_by_device_nr,
    get_measurements_by_room_id,
    get_measurements_by_sensor_name,
    get_measurements_by_site_id,
    get_schedule_by_site_id,
    load_metadata_for_deviceNr,
    load_metadata_for_locationID,
    load_metadata_for_siteID,
)
from .exceptions import (
    ConnectionError,
    DigidatError,
    QueryError,
    ValidationError,
)
from .introspection import (
    export_database_structure,
    get_table_column_names,
    get_table_names,
)


def describe() -> None:
    """Print a short description of the DIGIdat Database Interface library."""
    desc = (
        f"DIGIdat Database Interface Library\n"
        f"Version: {__version__}\n"
        "Provides connection management, schema introspection, data queries,\n"
        "and time-series resampling utilities for the DIGIdat project."
    )
    print(desc)


__all__ = [
    "__version__",
    "describe",
    "DatabaseSession",
    "DigidatError",
    "ConnectionError",
    "QueryError",
    "ValidationError",
    "get_table_names",
    "get_table_column_names",
    "export_database_structure",
    "get_measurements_by_device_nr",
    "get_measurements_by_sensor_name",
    "get_measurements_by_site_id",
    "get_measurements_by_room_id",
    "get_schedule_by_site_id",
    "load_metadata_for_siteID",
    "load_metadata_for_locationID",
    "load_metadata_for_deviceNr",
    "get_env_conditions_by_location_id",
    "get_column_data",
    "mean_of_multiple_devices",
    "filter_holidays_from_measurements",
    "aggregate_to_lectures",
    "add_metadata_to_measurement_df",
    "add_outside_data",
    "resample_measurements_mean",
    "create_artificial_schedule",
    "DIGIdatColumnMapper",
]
