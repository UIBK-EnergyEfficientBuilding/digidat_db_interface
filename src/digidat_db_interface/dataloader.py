# General imports for lib usage
import datetime as dt
import sqlite3
from zoneinfo import ZoneInfo

import pandas as pd

from .common import resample_measurements_mean
from .connection import DatabaseSession
from .exceptions import QueryError, ValidationError


def get_measurements_by_device_nr(
    device_nr: int | str | list[int | str],
    from_timestamp: pd.Timestamp,
    to_timestamp: pd.Timestamp,
    column_names: str | list[str],
    resample_str: str | None = None,
    db_path: str | None = None,
) -> pd.DataFrame:
    """Retrieve measurements for one or more devices over a given time range.

    Args:
        device_nr: A single device identifier or a list of them.
        from_timestamp: Inclusive start timestamp.
        to_timestamp: Exclusive end timestamp.
        column_names: Column name or list of names to retrieve; 'Timestamp'
        added automatically.
        resample_str: Optional pandas offset alias (e.g. '1H') for resampling.
        db_path: Path to SQLite DB file; if None, uses default from config.

    Returns:
        pd.DataFrame: Indexed by 'Timestamp' with requested columns.
        Includes 'DeviceNr' if multiple.

    Raises:
        ValidationError: If timestamps are out of order or device IDs invalid.
        QueryError: If SQL execution fails.
    """
    # Validate timestamp order
    if from_timestamp > to_timestamp:
        raise ValidationError("`from_timestamp` must be before `to_timestamp`.")

    # Normalize column names
    cols = [column_names] if isinstance(column_names, str) else list(column_names)
    if "Timestamp" not in cols:
        cols.insert(0, "Timestamp")

    # Normalize and validate device IDs
    try:
        if isinstance(device_nr, (int, str)):
            device_ids = [int(device_nr)]
        else:
            device_ids = [int(d) for d in device_nr]
    except (TypeError, ValueError) as err:
        raise ValidationError(
            "Device IDs must be integers or convertible to int."
        ) from err

    # Include DeviceNr column for multiple devices
    if "DeviceNr" not in cols:
        cols.insert(1, "DeviceNr")

    # Build SQL and parameters
    placeholders = ",".join("?" for _ in device_ids)
    columns_sql = ", ".join(cols)
    fmt = "%Y-%m-%d %H:%M:%S"
    start_str = from_timestamp.astimezone(ZoneInfo("UTC")).strftime(fmt)
    end_str = to_timestamp.astimezone(ZoneInfo("UTC")).strftime(fmt)

    sql = f"""
        SELECT {columns_sql}
        FROM Measurements
        WHERE DeviceNr IN ({placeholders})
          AND Timestamp >= ?
          AND Timestamp < ?
        ORDER BY Timestamp ASC;
    """
    params = device_ids + [start_str, end_str]

    # Execute query within DatabaseSession
    try:
        with DatabaseSession(db_path, read_only=True) as (conn, _):
            raw_df = pd.read_sql_query(
                sql,
                conn,
                params=params,  # type: ignore
                parse_dates=["Timestamp"],
                index_col="Timestamp",
            )
    except sqlite3.Error as exc:
        raise QueryError(f"Failed to execute measurement query: {exc}") from exc

    raw_df = raw_df.tz_localize("UTC")

    if raw_df.empty:
        return pd.DataFrame(columns=[c for c in cols if c != "Timestamp"])

    # Optional resampling
    if resample_str:
        try:
            if len(device_ids) > 1:
                raw_df = (
                    raw_df.groupby("DeviceNr")
                    .resample(resample_str, origin="epoch")
                    .mean()
                    .reset_index(level=0)
                )
            else:
                raw_df = resample_measurements_mean(raw_df, resample_str, "DeviceNr")
        except Exception as exc:
            raise ValidationError(f"Error during resampling: {exc}") from exc

    return raw_df


def get_measurements_by_sensor_name(
    sensor_name: str,
    from_timestamp: pd.Timestamp,
    to_timestamp: pd.Timestamp,
    column_names: str | list[str],
    resample_str: str | None = None,
    db_path: str | None = None,
) -> pd.DataFrame:
    """Retrieve measurements for a given sensor across all its devices.

    Args:
        sensor_name: Name of the sensor to query.
        from_timestamp: Inclusive start of the time window.
        to_timestamp: Exclusive end of the time window.
        column_names: Column name or list of names to retrieve.
        resample_str: Optional pandas offset alias (e.g. '5min') for resampling.
        db_path: Path to SQLite DB file; if None, uses default from config.

    Returns:
        pd.DataFrame: Indexed by Timestamp with requested columns plus 'DeviceNr'.
                      If no data is found, returns an empty DataFrame with those
                      columns.

    Raises:
        ValidationError: If timestamps are out of order or sensor_name is empty.
        QueryError: If SQL execution fails.
    """
    # Validate inputs
    if not sensor_name:
        raise ValidationError("`sensor_name` must be a non-empty string.")
    if from_timestamp > to_timestamp:
        raise ValidationError("`from_timestamp` must be before `to_timestamp`.")

    # Fetch device numbers for this sensor
    try:
        with DatabaseSession(db_path, read_only=True) as (_, cur):
            cur.execute(
                "SELECT DeviceNr FROM Devices WHERE SensorName = ?", (sensor_name,)
            )
            device_nrs = [row[0] for row in cur.fetchall()]
    except sqlite3.Error as exc:
        raise QueryError(f"Failed to query Devices table: {exc}") from exc

    # If no devices found, return empty DataFrame
    if not device_nrs:
        cols = [column_names] if isinstance(column_names, str) else list(column_names)
        # ensure DeviceNr column if needed
        if len(device_nrs) != 1 and "DeviceNr" not in cols:
            cols.insert(0, "DeviceNr")
        return pd.DataFrame(columns=cols)

    # Delegate to device_nr function
    df = get_measurements_by_device_nr(
        device_nr=device_nrs,
        from_timestamp=from_timestamp,
        to_timestamp=to_timestamp,
        column_names=column_names,
        resample_str=None,
        db_path=db_path,
    )

    # Drop duplicates, keeping lowest DeviceNr's measurements
    df = df.sort_index().sort_values(by=["DeviceNr"], kind="stable")
    df = df[~df.index.duplicated(keep="first")]

    # Optional resampling
    if resample_str:
        try:
            df = resample_measurements_mean(df, resample_str, "DeviceNr")
        except Exception as exc:
            raise ValidationError(f"Error during resampling: {exc}") from exc

    return df


def get_measurements_by_site_id(
    site_id: str,
    from_timestamp: pd.Timestamp,
    to_timestamp: pd.Timestamp,
    column_names: str | list[str],
    resample_str: str | None = None,
    db_path: str | None = None,
) -> list[pd.DataFrame]:
    """Fetch and process measurements for all sensors at a given site.

    Args:
        site_id: Identifier of the site to query.
        from_timestamp: Inclusive start timestamp.
        to_timestamp: Exclusive end timestamp.
        column_names: Column name or list of names to retrieve.
        resample_str: Optional pandas offset alias (e.g. '1H') for resampling.
        db_path: Path to SQLite DB file; if None, uses default from config.

    Returns:
        List[pd.DataFrame]: One DataFrame per sensor, each indexed by Timestamp.

    Raises:
        ValidationError: If inputs are invalid.
        QueryError: If SQL execution fails.
    """
    # Validate inputs
    if not site_id:
        raise ValidationError("`site_id` must be a non-empty string.")
    if from_timestamp > to_timestamp:
        raise ValidationError("`from_timestamp` must be before `to_timestamp`.")

    # Fetch (DeviceNr, SensorName) rows for this site
    try:
        with DatabaseSession(db_path, read_only=True) as (_, cur):
            cur.execute(
                "SELECT DeviceNr, SensorName FROM Devices WHERE SiteID = ?", (site_id,)
            )
            rows = cur.fetchall()
    except sqlite3.Error as exc:
        raise QueryError(f"Failed to query Devices table: {exc}") from exc

    if not rows:
        raise ValidationError(f"No devices found for site_id '{site_id}'")

    # Group device numbers by sensor name
    device_nr_by_sensor: dict[str, list[int]] = {}
    all_device_nrs: list[int] = []
    for dev_nr, sensor_name in rows:
        device_nr_by_sensor.setdefault(sensor_name, []).append(dev_nr)
        all_device_nrs.append(dev_nr)

    # Retrieve all measurements in one go
    raw_df = get_measurements_by_device_nr(
        device_nr=all_device_nrs,  # type: ignore
        from_timestamp=from_timestamp,
        to_timestamp=to_timestamp,
        column_names=column_names,
        resample_str=None,
        db_path=db_path,
    )

    # If no data, return list with an empty frame
    if raw_df.empty:
        return [pd.DataFrame()]

    sensor_dataframes: list[pd.DataFrame] = []
    # For each sensor, filter, dedupe, and optionally resample
    for sensor_name, dev_list in device_nr_by_sensor.items():
        df_sensor = (
            raw_df[raw_df["DeviceNr"].isin(dev_list)]
            .sort_index()
            .sort_values(by=["DeviceNr"], kind="stable")
        )
        df_sensor = df_sensor[~df_sensor.index.duplicated(keep="first")]

        if resample_str:
            try:
                df_sensor = resample_measurements_mean(
                    df_sensor, resample_str, "DeviceNr"
                )
            except Exception as exc:
                raise ValidationError(f"Error during resampling: {exc}") from exc

        df_sensor.attrs["name"] = sensor_name
        df_sensor["SiteID"] = site_id
        sensor_dataframes.append(df_sensor)

    return sensor_dataframes


def get_measurements_by_room_id(
    room_id: str,
    from_timestamp: pd.Timestamp,
    to_timestamp: pd.Timestamp,
    column_names: str | list[str],
    resample_str: str | None = None,
    db_path: str | None = None,
) -> list[pd.DataFrame]:
    """Retrieve time-series measurement data for all devices in a given room.

    Args:
        room_id: Identifier of the room to query.
        from_timestamp: Inclusive start timestamp.
        to_timestamp: Exclusive end timestamp.
        column_names: Column name or list of names to retrieve.
        resample_str: Optional pandas offset alias (e.g. '1H', '15T') for resampling.
        db_path: Path to SQLite DB file; if None, uses default from config.

    Returns:
        List[pd.DataFrame]: One DataFrame per sensor, each indexed by Timestamp,
                            including 'DeviceNr' and 'SiteID' columns.

    Raises:
        ValidationError: If inputs are invalid.
        QueryError: If SQL execution fails.
    """
    # Validate inputs
    if not room_id:
        raise ValidationError("`room_id` must be a non-empty string.")
    if from_timestamp > to_timestamp:
        raise ValidationError("`from_timestamp` must be before `to_timestamp`.")

    # Fetch SiteIDs for this room
    try:
        with DatabaseSession(db_path, read_only=True) as (_, cur):
            cur.execute("SELECT SiteID FROM Sites WHERE RoomID = ?", (room_id,))
            site_rows = cur.fetchall()
    except sqlite3.Error as exc:
        raise QueryError(f"Failed to query Sites table: {exc}") from exc

    if not site_rows:
        raise ValidationError(f"No SiteID found for RoomID '{room_id}'")

    site_ids = [row[0] for row in site_rows]

    # Fetch devices belonging to these sites
    placeholders = ",".join("?" for _ in site_ids)
    try:
        with DatabaseSession(db_path, read_only=True) as (_, cur):
            cur.execute(
                f"""
                SELECT DeviceNr, SensorName, SiteID
                FROM Devices
                WHERE SiteID IN ({placeholders})
                """,
                tuple(site_ids),
            )
            device_rows = cur.fetchall()
    except sqlite3.Error as exc:
        raise QueryError(f"Failed to query Devices table: {exc}") from exc

    if not device_rows:
        raise ValidationError(f"No devices found for SiteIDs {site_ids}")

    # Organize devices by sensor and track site mapping
    device_to_site: dict[int, str] = {}
    device_nr_by_sensor: dict[str, list[int]] = {}
    all_device_nrs: list[int] = []
    for dev_nr, sensor_name, site_id in device_rows:
        device_to_site[dev_nr] = site_id
        device_nr_by_sensor.setdefault(sensor_name, []).append(dev_nr)
        all_device_nrs.append(dev_nr)

    # Load all measurements in one query
    raw_df = get_measurements_by_device_nr(
        device_nr=all_device_nrs,  # type: ignore
        from_timestamp=from_timestamp,
        to_timestamp=to_timestamp,
        column_names=column_names,
        resample_str=None,
        db_path=db_path,
    )
    if raw_df.empty:
        return []

    result: list[pd.DataFrame] = []
    # Process each sensor's data
    for sensor_name, dev_list in device_nr_by_sensor.items():
        df_sensor = (
            raw_df[raw_df["DeviceNr"].isin(dev_list)]
            .sort_index()
            .sort_values(by=["DeviceNr"], kind="stable")
        )
        df_sensor = df_sensor[~df_sensor.index.duplicated(keep="first")]

        # Insert SiteID column immediately after DeviceNr
        site_series = df_sensor["DeviceNr"].map(device_to_site)
        insert_pos = df_sensor.columns.get_loc("DeviceNr") + 1  # type: ignore
        df_sensor.insert(loc=insert_pos, column="SiteID", value=site_series)  # type: ignore

        # Optional resampling
        if resample_str:
            try:
                df_sensor = resample_measurements_mean(
                    df_sensor, resample_str, ["DeviceNr", "SiteID"]
                )
            except Exception as exc:
                raise ValidationError(f"Error during resampling: {exc}") from exc

        df_sensor.attrs["name"] = sensor_name
        result.append(df_sensor)

    return result


def get_schedule_by_site_id(
    site_ids: str | list[str], db_path: str | None = None
) -> pd.DataFrame | list[pd.DataFrame]:
    """
    Retrieve schedule rows from the SiteSchedule table for one or more SiteIDs.

    Args:
        site_ids (Union[str, List[str]]): A single SiteID (str) or a
        list of SiteIDs (List[str]).

    Returns:
        Union[pd.DataFrame, List[pd.DataFrame]]:
            - If a single SiteID is given, returns a DataFrame of
            that site's schedule.
            - If multiple SiteIDs are given, returns a list of DataFrames
            in the same order as the input list.

    Raises:
        TypeError: If `site_ids` is not a string or a list of strings.
    """
    # Normalize input to a list of strings
    if isinstance(site_ids, str):
        site_ids_list = set([site_ids])
    elif isinstance(site_ids, list) and all(isinstance(s, str) for s in site_ids):
        site_ids_list = set(site_ids)
    else:
        raise TypeError("`site_ids` must be a string or a list of strings")

    # Build SQL query with placeholders for an IN clause
    placeholders = ", ".join("?" for _ in site_ids_list)
    query = f"""
        SELECT
            SiteID,
            Weekday,
            StartTime,
            EndTime,
            Description,
            OccupantCount,
            OccupantGroup
        FROM SiteSchedule
        WHERE SiteID IN ({placeholders})
    """

    # Open a read-only database session and execute the query
    with DatabaseSession(db_path, read_only=True) as (conn, _):
        df = pd.read_sql_query(query, conn, params=tuple(site_ids_list))

    # Define the Vienna timezone
    tz = ZoneInfo("Europe/Vienna")

    # Convert StartTime and EndTime from "HH:MM" strings to time objects with tzinfo
    df["StartTime"] = df["StartTime"].map(
        lambda t: dt.datetime.strptime(str(t), "%H:%M:%S.%f").replace(tzinfo=tz).time()
    )
    df["EndTime"] = df["EndTime"].map(
        lambda t: dt.datetime.strptime(str(t), "%H:%M:%S.%f").replace(tzinfo=tz).time()
    )

    # If only one SiteID was requested, return its DataFrame directly
    if len(site_ids_list) == 1:
        return df.reset_index(drop=True)

    # Otherwise, split the results into a list of DataFrames per SiteID
    # (preserving order)
    result: list[pd.DataFrame] = []
    for sid in site_ids_list:
        site_df = df[df["SiteID"] == sid].reset_index(drop=True)
        result.append(site_df)

    return result


def load_metadata_for_siteID(
    site_ids: str | list[str], db_path: str | None = None
) -> pd.DataFrame:
    """
    Load site metadata from the Sites table for one or more site IDs.

    Args:
        site_ids (Union[str, List[str]]): A single SiteID or a list of SiteIDs.

    Returns:
        pd.DataFrame: A DataFrame containing site metadata.
    """
    if isinstance(site_ids, str):
        site_ids = [site_ids]

    placeholders = ",".join("?" for _ in site_ids)
    query = f"SELECT * FROM Sites WHERE SiteID IN ({placeholders})"

    with DatabaseSession(db_path, read_only=True) as (conn, _):
        df = pd.read_sql_query(query, conn, params=tuple(site_ids))

    return df


def load_metadata_for_locationID(
    site_ids: str | list[str], db_path: str | None = None
) -> pd.DataFrame:
    """
    Load location metadata for one or more site IDs by joining Sites and Locations.

    Args:
        site_ids (Union[str, List[str]]): A single SiteID or a list of SiteIDs.

    Returns:
        pd.DataFrame: A DataFrame containing location metadata for each site ID.
    """
    if isinstance(site_ids, str):
        site_ids = [site_ids]

    placeholders = ",".join("?" for _ in site_ids)
    query = f"""
        SELECT s.SiteID, l.*
        FROM Sites s
        JOIN Locations l ON s.LocationID = l.LocationID
        WHERE s.SiteID IN ({placeholders})
    """

    with DatabaseSession(db_path, read_only=True) as (conn, _):
        df = pd.read_sql_query(query, conn, params=tuple(site_ids))

    return df


def load_metadata_for_deviceNr(
    device_nrs: str | list[str], db_path: str | None = None
) -> pd.DataFrame:
    """
    Load device metadata for one or more DeviceNr values from the
    Devices table.

    Args:
        device_nrs (Union[str, List[str]]): A single DeviceNr or a list of
        DeviceNr values.

    Returns:
        pd.DataFrame: A DataFrame containing device metadata.
    """
    if isinstance(device_nrs, str):
        device_nrs = [device_nrs]

    placeholders = ",".join("?" for _ in device_nrs)
    query = f"""
        SELECT *
        FROM Devices
        WHERE DeviceNr IN ({placeholders})
    """

    with DatabaseSession(db_path, read_only=True) as (conn, _):
        df = pd.read_sql_query(query, conn, params=tuple(device_nrs))

    return df


def get_env_conditions_by_location_id(
    location_id: str,
    from_timestamp: pd.Timestamp,
    to_timestamp: pd.Timestamp,
    column_names: str | list[str],
    resample_str: str | None = None,
    db_path: str | None = None,
) -> pd.DataFrame:
    """Retrieve environmental conditions for a location over a given time range.

    Args:
        location_id: Location identifier (string).
        from_timestamp: Inclusive start timestamp.
        to_timestamp: Exclusive end timestamp.
        column_names: Column name or list of names to retrieve; 'Timestamp'
        added automatically.
        resample_str: Optional pandas offset alias (e.g. '1H') for resampling.
        db_path: Path to SQLite DB file; if None, uses default from config.

    Returns:
        pd.DataFrame: Indexed by 'Timestamp' with requested columns.

    Raises:
        ValidationError: If timestamps are out of order or input invalid.
        QueryError: If SQL execution fails.
    """
    if from_timestamp > to_timestamp:
        raise ValidationError("`from_timestamp` must be before `to_timestamp`.")

    # Normalize columns
    cols = [column_names] if isinstance(column_names, str) else list(column_names)
    if "Timestamp" not in cols:
        cols.insert(0, "Timestamp")

    # Always include LocationID if not present (to keep track of source if
    # reused later)
    if "LocationID" not in cols:
        cols.insert(1, "LocationID")

    columns_sql = ", ".join(cols)
    fmt = "%Y-%m-%d %H:%M:%S"
    start_str = from_timestamp.astimezone(ZoneInfo("UTC")).strftime(fmt)
    end_str = to_timestamp.astimezone(ZoneInfo("UTC")).strftime(fmt)

    sql = f"""
        SELECT {columns_sql}
        FROM EnvironmentalConditions
        WHERE LocationID = ?
          AND Timestamp >= ?
          AND Timestamp < ?
        ORDER BY Timestamp ASC;
    """
    params = [location_id, start_str, end_str]

    try:
        with DatabaseSession(db_path, read_only=True) as (conn, _):
            raw_df = pd.read_sql_query(
                sql,
                conn,
                params=params,  # type: ignore
                parse_dates=["Timestamp"],
                index_col="Timestamp",
            )
    except sqlite3.Error as exc:
        raise QueryError(
            f"Failed to execute environmental conditions query: {exc}"
        ) from exc

    if raw_df.empty:
        return pd.DataFrame(columns=[c for c in cols if c != "Timestamp"]).set_index(
            pd.DatetimeIndex([], name="Timestamp")
        )

    if resample_str:
        try:
            raw_df = resample_measurements_mean(raw_df, resample_str, "LocationID")
        except Exception as exc:
            raise ValidationError(f"Error during resampling: {exc}") from exc

    return raw_df


def get_column_data(
    table_name: str,
    column_name: str | None = None,
    db_path: str | None = None,
) -> pd.DataFrame:
    """Return the full table or the distinct values of a single column.

    Args:
        table_name (str):
            Name of the table to query.
        column_name (str, optional):
            Column whose unique values should be returned.
            If ``None`` (default), the entire table is returned.
        db_path (str, optional):
            Path to the SQLite database. If ``None``, the default path
            configured in ``dd.DatabaseSession`` is used.

    Returns:
        pandas.DataFrame:
            * Entire table when *column_name* is ``None``.
            * A one-column DataFrame containing the distinct values of
              *column_name* when it is provided.

    Raises:
        sqlite3.DatabaseError: Propagated on any database error.
    """
    if column_name is None:
        query = f'SELECT * FROM "{table_name}";'
    else:
        # DISTINCT ensures each value appears only once
        query = f'SELECT DISTINCT "{column_name}" FROM "{table_name}";'

    with DatabaseSession(db_path, read_only=True) as (conn, _):
        return pd.read_sql_query(query, conn)
