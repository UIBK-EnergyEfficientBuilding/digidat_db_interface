from collections.abc import Callable
from typing import Any, Literal, cast
from zoneinfo import ZoneInfo

import pandas as pd

from .common import DIGIdatColumnMapper, resample_measurements_mean
from .connection import DatabaseSession
from .dataloader import (
    get_env_conditions_by_location_id,
    get_measurements_by_site_id,
    get_schedule_by_site_id,
    load_metadata_for_deviceNr,
    load_metadata_for_locationID,
    load_metadata_for_siteID,
)


def mean_of_multiple_devices(
    measurement_dfs: pd.DataFrame | list[pd.DataFrame],
    resample_str: str = "5min",
    mean_mode: str = "strict",
    allow_single_entries: bool = True,
    max_error: float = 0.1,
) -> pd.DataFrame:
    """Compute an averaged time series from one or more sensor device DataFrames.

    This function resamples each device's measurements to a common frequency,
    filters out outlier sensors based on relative error criteria (using the
    median as reference), and computes the mean measurement across devices
    for each timestamp.

    Args:
        measurement_dfs (pd.DataFrame or List[pd.DataFrame]): A single DataFrame
        or list of DataFrames, each indexed by datetime, containing the following
        columns:
            - 'DeviceNr': Identifier of the sensor device.
            - 'SiteID': Identifier of the measurement site.
            - One or more measurement columns with identical names across DataFrames.
        resample_str (str): Pandas offset alias for resampling (e.g., '5T', '10min').
        mean_mode (str): Determines filtering mode:
            - 'strict': Include all sensor values when averaging.
            - 'strong': Exclude sensors whose overall relative error (vs. median)
            exceeds `max_error`.
            - 'weak': Exclude sensor measurements within each 1-day window if
            their relative error (vs. median) exceeds `max_error` in that day.
        allow_single_entries (bool): If False, drop timestamps where fewer than
        two sensor measurements contribute to the average.
        max_error (float): Maximum allowed relative error (decimal) for filtering
        modes
            'strong' and 'weak'.

    Returns:
        pd.DataFrame: A DataFrame indexed by datetime with:
            - One averaged column per measurement, named '<measurement>_avg'.
            - 'SiteID' column indicating the site for each timestamp.
        Returns an empty DataFrame if no valid data is available or if input
        conditions are not met.

    Raises:
        ValueError: If `mean_mode` is not one of 'strict', 'strong', or 'weak'.
    """

    DEVICE_COL = "DeviceNr"
    SITE_COL = "SiteID"
    REQUIRED_CATEGORY_COLS = [DEVICE_COL, SITE_COL]

    try:
        # Normalize single DataFrame input to a list
        df_list = (
            measurement_dfs if isinstance(measurement_dfs, list) else [measurement_dfs]
        )

        # Validate mean_mode argument
        if mean_mode not in ("strict", "strong", "weak"):
            raise ValueError("mean_mode must be one of 'strict', 'strong', or 'weak'")

        # Resample each device DataFrame independently
        resampled_dfs = []
        for df in df_list:
            # Skip invalid or empty DataFrames
            if not isinstance(df, pd.DataFrame) or df.empty:
                continue

            # Ensure required columns exist
            if not all(col in df.columns for col in REQUIRED_CATEGORY_COLS):
                continue

            # Resample measurements, preserving category columns
            resampled = resample_measurements_mean(
                df, resample_str, REQUIRED_CATEGORY_COLS, mode="first"
            )

            resampled_dfs.append(resampled)

        # Return empty if no valid data processed
        if not resampled_dfs:
            return pd.DataFrame()

        # If only one device and single entries not allowed, no averaging possible
        if len(resampled_dfs) == 1 and not allow_single_entries:
            return pd.DataFrame()

        # Identify measurement columns (excluding category columns)
        base_df = resampled_dfs[0]
        measurement_cols = [
            col for col in base_df.columns if col not in REQUIRED_CATEGORY_COLS
        ]
        avg_cols: list[str] = [f"{col}_avg" for col in measurement_cols]

        for df in resampled_dfs:
            df[measurement_cols] = df[measurement_cols].apply(
                pd.to_numeric, errors="coerce"
            )

        # Build rounding_map: ints to 0 decimals, floats and others to 2 decimals
        rounding_map = {
            f"{col}_avg": 0 if pd.api.types.is_integer_dtype(dtype) else 2
            for col, dtype in base_df[measurement_cols].dtypes.items()
        }

        # Pass-through for single device in 'weak' mode
        if len(resampled_dfs) == 1 and mean_mode == "weak":
            single = resampled_dfs[0]
            result = single[measurement_cols].copy()
            result.columns = avg_cols
            result[SITE_COL] = single[SITE_COL]
            return result

        # Prepare data for multi-device averaging
        site_series_list = []
        measurement_frames = []
        for df in resampled_dfs:
            site_series_list.append(df[SITE_COL])
            meas = df[measurement_cols].copy()
            meas.columns = avg_cols
            measurement_frames.append(meas)

        # Consolidate site IDs, dropping duplicates
        site_df = pd.concat(site_series_list)
        site_df = site_df[~site_df.index.duplicated(keep="first")]

        # Combine all measurement frames side-by-side
        combined_meas_df = pd.concat(measurement_frames, axis=1).sort_index()

        # Group measurements by original timestamp (columns level 0)
        grouped_by_device = combined_meas_df.T.groupby(level=0, sort=False)
        timestamp_groups = [grp.T for _, grp in grouped_by_device]

        averaged_series_list = []
        for group in timestamp_groups:
            # Apply filtering based on selected mode
            match mean_mode:
                case "strict":
                    # No filtering, include all values
                    filtered = group

                case "strong":
                    # Compute overall mean per timestamp
                    overall_median = group.median(axis=1)
                    # Relative error per device column
                    rel_error = (
                        group.sub(overall_median, axis=0)
                        .abs()
                        .div(overall_median, axis=0)
                    )
                    # Average relative error per device
                    avg_rel_error_per_device = rel_error.mean()
                    # Keep devices within error threshold
                    valid_devices = avg_rel_error_per_device[
                        avg_rel_error_per_device <= max_error
                    ].index
                    filtered = group[valid_devices]

                case "weak":
                    # Compute overall mean per timestamp
                    overall_median = group.median(axis=1)
                    # Relative error per device column
                    rel_error = (
                        group.sub(overall_median, axis=0)
                        .abs()
                        .div(overall_median, axis=0)
                    )
                    # Compute 1-hour window mean relative error
                    hourly_mean_rel = rel_error.groupby(
                        pd.Grouper(freq="1D")
                    ).transform("median")
                    # Mask out values exceeding threshold
                    filtered = group.where(hourly_mean_rel <= max_error)

            # Optionally remove timestamps with fewer than two values
            if not allow_single_entries:
                filtered = filtered.dropna(thresh=2)

            # Compute mean across devices for this timestamp
            averaged = filtered.mean(axis=1)
            averaged_series_list.append(averaged)

        # Concatenate site IDs with averaged measurement series
        result_df: pd.DataFrame = pd.concat([site_df] + averaged_series_list, axis=1)
        result_df.columns = [SITE_COL] + avg_cols

        # Apply rounding rules to averaged columns
        for col, dec in rounding_map.items():
            if col in result_df.columns:
                result_df[col] = result_df[col].round(dec)

        return result_df

    except ValueError as err:
        raise ValueError(
            f"mean_of_multiple_devices: invalid mean_mode {mean_mode!r}"
        ) from err
    except Exception as e:
        print(f"Error in 'mean_of_multiple_devices': {e}")
        return pd.DataFrame()


def filter_holidays_from_measurements(
    measurement_dfs: pd.DataFrame | list[pd.DataFrame],
    filter_mode: Literal["all", "holidays"] = "all",
    filter_weekends: bool = True,
    db_path: str | None = None,
) -> pd.DataFrame | list[pd.DataFrame]:
    """
    Filter measurement DataFrames by LocationEvents (e.g. holidays) and
    optionally weekends.

    Args:
        measurement_dfs (Union[pd.DataFrame, List[pd.DataFrame]]):
            A single DataFrame or list of DataFrames containing measurements.
            Each must include a key column ('DeviceNr' or 'SiteID') and have a
            DateTimeIndex.
        filter_mode (str):
            'all' to remove all events; 'holidays' to remove only events whose
            Description contains 'holiday' (case insensitive). Default is 'all'.
        filter_weekends (bool):
            If True, also drop any measurements on Saturdays or Sundays.
            Default is True.

    Returns:
        Union[pd.DataFrame, List[pd.DataFrame]]:
            The filtered DataFrame (if a single was passed in) or list of
            filtered DataFrames.
    """

    CATEGORY_COLUMNS = ["DeviceNr", "SiteID"]

    # Normalize to list
    if isinstance(measurement_dfs, pd.DataFrame):
        meas_dfs = [measurement_dfs]
    else:
        meas_dfs = measurement_dfs

    # Find the common key column
    for key in CATEGORY_COLUMNS:
        if all(key in df.columns for df in meas_dfs):
            break
    else:
        raise ValueError(
            f"No common key column found; expected one of {CATEGORY_COLUMNS}"
        )

    # Gather all unique key values across all measurement DataFrames
    unique_ids: set[str] = set()
    for df in meas_dfs:
        unique_ids.update(df[key].unique())
    unique_id_list: list[Any] = list(unique_ids)
    placeholders = ",".join("?" for _ in unique_id_list)

    # Build SQL to fetch all matching LocationEvents
    match key:
        case "DeviceNr":
            events_sql = f"""
                SELECT d.DeviceNr AS {key}, 
                    e.LocationID, e.StartTS, e.EndTS, e.Description
                FROM LocationEvents e
                    JOIN Locations l ON e.LocationID = l.LocationID
                    JOIN Sites s     ON l.LocationID = s.LocationID
                    JOIN Devices d   ON s.SiteID     = d.SiteID
                WHERE d.DeviceNr IN ({placeholders});
            """
        case "SiteID":
            events_sql = f"""
                SELECT s.SiteID AS {key}, 
                    e.LocationID, e.StartTS, e.EndTS, e.Description
                FROM LocationEvents e
                    JOIN Locations l ON e.LocationID = l.LocationID
                    JOIN Sites s     ON l.LocationID = s.LocationID
                WHERE s.SiteID IN ({placeholders});
            """
        case _:
            raise ValueError("Something went wrong with the category key!")

    # Execute query and build DataFrame
    with DatabaseSession(db_path, read_only=True) as (conn, _):
        all_events_df = pd.read_sql_query(
            sql=events_sql,
            con=conn,
            params=unique_id_list,
            parse_dates=["StartTS", "EndTS"],
        )
    all_events_df["StartTS"] = all_events_df["StartTS"].dt.tz_localize("Europe/Vienna")
    all_events_df["EndTS"] = all_events_df["EndTS"].dt.tz_localize("Europe/Vienna")

    # Filter to holidays only if requested
    if filter_mode.lower() == "holidays":
        all_events_df = all_events_df[
            all_events_df["Description"].str.contains("holiday", case=False, na=False)
        ]
    elif filter_mode.lower() != "all":
        raise ValueError("filter_mode must be 'all' or 'holidays'")

    # Now filter each measurement DataFrame
    filtered = []
    for meas in meas_dfs:
        if not isinstance(meas.index, pd.DatetimeIndex):
            raise ValueError("Input DataFrame must have a DatetimeIndex!")

        # optionally drop weekends first
        if filter_weekends:
            meas = meas[meas.index.weekday < 5]

        # for each event, drop matching rows
        for _, ev in all_events_df.iterrows():
            mask = (
                (meas[key] == ev[key])
                & (meas.index >= ev["StartTS"])
                & (meas.index <= ev["EndTS"])
            )
            if mask.any():
                meas = meas.loc[~mask]

        filtered.append(meas)

    # Return same type as input
    return filtered[0] if len(filtered) == 1 else filtered


def aggregate_to_lectures(
    measurement_df: pd.DataFrame,
    agg_mode: str | list[str],
    include_breaks: bool = False,
    add_metadata: bool = True,
    alt_schedule_df: pd.DataFrame | None = None,
    db_path: str | None = None,
) -> pd.DataFrame:
    """
    Aggregate a time indexed measurement DataFrame into lecture blocks.

    This assigns each timestamp to its lecture interval (optionally excluding breaks),
    then computes summary statistics per block and carries forward metadata.

    Args:
        measurement_df (pd.DataFrame): Must have a DatetimeIndex and a "SiteID" column.
        agg_mode (str or list of str): Which stats to compute on numeric columns.
            Supported modes: "mean", "min", "max". Can supply one or more.
        include_breaks (bool): If False, any schedule row whose Description
            contains "break" (case-insensitive) is ignored.
        add_metadata (bool): If False, drops "Description", "OccupantCount", and
            "OccupantGroup" after matching.
        alt_schedule_df (pd.DataFrame, optional): If provided, used instead of
            get_schedule_by_site_id(). Must include "SiteID", "StartTime",
            "EndTime", and "Weekday".

    Returns:
        pd.DataFrame: Indexed by BlockStartTime, with one row per SiteID×lecture block.
        Numeric columns are aggregated per agg_mode plus 25th/75th percentiles;
        metadata columns are carried forward.

    Raises:
        TypeError: If measurement_df.index is not a DatetimeIndex, or
            if alt_schedule_df is not a DataFrame.
        ValueError: If "SiteID" is missing, or agg_mode contains unsupported values.
    """

    SITE_COL = "SiteID"
    DEVICE_COL = "DeviceNr"

    if not isinstance(measurement_df.index, pd.DatetimeIndex):
        raise TypeError("measurement_df must use a pandas.DatetimeIndex.")

    # Check if measurement_df has the column SiteID
    if SITE_COL not in measurement_df.columns:
        raise ValueError(f"measurement_df must contain a '{SITE_COL}' column.")

    # normalize & validate agg_mode
    modes = [agg_mode] if isinstance(agg_mode, str) else list(agg_mode)
    if not modes or not all(isinstance(m, str) for m in modes):
        raise ValueError("agg_mode must be a non-empty string or list of strings.")

    modes = [m.lower() for m in modes]

    validated_modes = []
    for m in modes:
        if m in ("mean", "min", "max"):
            validated_modes.append(m)
        elif m.startswith("percentile_"):
            # get the part after "percentile_"
            suffix = m.split("_", 1)[1]
            # ensure it's all digits
            if suffix.isdigit():
                p = int(suffix)
                if 0 <= p <= 100:
                    validated_modes.append(m)
                else:
                    raise ValueError(f"Percentile must be between 0 and 100: {m}")
            else:
                raise ValueError(f"Unsupported aggregation mode: {m}")
        else:
            raise ValueError(f"Unsupported aggregation mode: {m}")

    modes = validated_modes

    # pick columns to aggregate
    agg_columns = [c for c in measurement_df.columns if c not in (SITE_COL, DEVICE_COL)]

    # prepare measurement DataFrame
    tz = ZoneInfo("Europe/Vienna")
    meas_df = measurement_df.copy()
    meas_df["StartTime"] = None
    meas_df["EndTime"] = None
    meas_df["Weekday"] = -1

    # Create a lightweight comparison series
    meas_index = meas_df.index.tz_convert(tz)  # type: ignore
    meas_comp_time = meas_index.time
    meas_comp_weekday = meas_index.weekday
    meas_site_id = meas_df[SITE_COL]

    # Load the SiteSchedule for all SiteIDs accordingly
    if alt_schedule_df is None:
        schedule_dfs = get_schedule_by_site_id(meas_site_id.unique().tolist(), db_path)
    else:
        schedule_dfs = alt_schedule_df

    # Check for type of SiteSchedule
    if isinstance(schedule_dfs, pd.DataFrame):
        schedule_dfs = [schedule_dfs]

    if SITE_COL not in schedule_dfs[0].columns:
        raise TypeError("schedule_dfs must have the column '{SITE_COL}'.")

    schedule_summary = pd.concat(schedule_dfs, ignore_index=True)

    if not include_breaks:
        schedule_summary = schedule_summary[
            ~schedule_summary["Description"]
            .astype(str)
            .str.contains("break", case=False)
        ]

    if not add_metadata:
        schedule_summary = schedule_summary.drop(
            ["Description", "OccupantCount", "OccupantGroup"], errors="ignore"
        )

    # Here i want to join each schedule row to the measurement_df (conditional join),
    #   where the time part of the datetimeindex of the measuerement_df is in interval
    #   [StartTime, Endtime) of the schedule_df and also where the day of the week of
    #   the datetimeindex of the measurement_df (0 is Monday) is equal to the number
    #   in the column Weekday of the schedule_df
    for row in schedule_summary.itertuples():
        start_time = row.StartTime
        end_time = row.EndTime
        weekday = row.Weekday
        site_id = row.SiteID
        mask = (
            (meas_comp_time >= start_time)
            & (meas_comp_time < end_time)
            & (meas_comp_weekday == weekday)
            & (meas_site_id == site_id)
        )
        meas_df.loc[mask, ["StartTime", "EndTime", "Weekday"]] = [
            start_time,
            end_time,
            weekday,
        ]

    meas_df["Weekday"] = meas_df["Weekday"].astype(int)

    # Now we join the measurements with the site schedule
    join_columns = [SITE_COL, "StartTime", "EndTime", "Weekday"]
    meas_df = meas_df.join(
        schedule_summary.set_index(join_columns), on=join_columns, how="left"
    )

    # After the for loop we filter all rows from measurement_df
    # that have no value in the "StartTime" column
    meas_df = meas_df[meas_df["StartTime"].notna()]
    if meas_df.empty:
        return pd.DataFrame()
    # Then we add a new row (datetime with tz) to measurement_df, by constructing
    # the date using the date and tz of the datetime index and the time from the
    # column StartTime (calling the new column BlockStartTime)
    meas_df["BlockStartTime"] = meas_df.apply(
        lambda row: pd.Timestamp(row.name.date()).replace(
            tzinfo=tz, hour=row["StartTime"].hour, minute=row["StartTime"].minute
        ),
        axis=1,
    )
    meas_df["BlockEndTime"] = meas_df.apply(
        lambda row: pd.Timestamp(row.name.date()).replace(
            tzinfo=tz, hour=row["EndTime"].hour, minute=row["EndTime"].minute
        ),
        axis=1,
    )

    func_map: dict[str, Callable[[Any], Any]] = {}

    # Then we aggregate over the rows that have the same BlockStartTime using
    # the methode given in input agg_mode (mean, min, max, percentile), we use
    # "first" on all rows that are not aggregatable numbers
    func_map = {
        "mean": lambda x: x.mean(),
        "min": lambda x: x.min(),
        "max": lambda x: x.max(),
    }

    # for each percentile_<N> in modes, create a quantile lambda
    for m in modes:
        if m.startswith("percentile_"):
            p = int(m.split("_", 1)[1])  # the integer N
            q = p / 100
            # capture q in the default argument so each lambda uses the right value
            func_map[m] = cast(Callable[[Any], Any], lambda x, q=q: x.quantile(q))

    # meta cols: everything except numeric, block identifiers
    meta_cols = [
        c
        for c in meas_df.columns
        if c not in agg_columns and c not in {"BlockStartTime", SITE_COL}
    ]

    # build named aggregation dict
    named_aggs: dict[str, tuple[str, Callable | str]] = {}

    # for each numeric column & each mode, assign a new name "col_mode"
    for col in agg_columns:
        for mode in modes:
            new_col = f"{col}_{mode}"
            named_aggs[new_col] = (col, func_map[mode])

    # for metadata columns, just take the first value
    for col in meta_cols:
        named_aggs[col] = (col, "first")

    # Perform aggregation per site and block
    grouped = meas_df.groupby([SITE_COL, "BlockStartTime"]).agg(**named_aggs)

    grouped = grouped.reset_index()

    for col in agg_columns:
        for mode in modes:
            colname = f"{col}_{mode}"
            if colname in grouped.columns:
                grouped[colname] = grouped[colname].round(2)

    # Last step is to set the BlockStartTime as a new Datetime Index
    result = grouped.set_index("BlockStartTime").sort_index()

    # Clean up helper columns
    drop_cols = ["StartTime", "EndTime", "Weekday"]
    result = result.drop(columns=[c for c in drop_cols if c in result.columns])

    # Last step is returning the dataframe in its new form
    return result


def add_metadata_to_measurement_df(
    measurement_df: pd.DataFrame,
    by_source: str = "Site",  # "Site", "Location", or "Device"
    select: str | list[str] = "all",
    db_path: str | None = None,
) -> pd.DataFrame:
    """
    Add metadata to a measurement DataFrame based on SiteID, LocationID,
    or DeviceNr.

    Args:
        measurement_df (pd.DataFrame): DataFrame with a datetime index
            and columns like SiteID or DeviceNr.
        by_source (str): Which metadata to join — "Site", "Location", or "Device".
        select (Union[str, List[str]]): "all" to include all metadata columns, or
            a list of specific ones.

    Returns:
        pd.DataFrame: Measurement DataFrame enriched with the selected metadata.
    """

    by_source = by_source.lower()

    if by_source == "site":
        if "SiteID" not in measurement_df.columns:
            raise ValueError(
                "Measurement DataFrame must contain a 'SiteID' column "
                "for 'by_source=Site'"
            )
        ids = measurement_df["SiteID"].dropna().unique().tolist()
        meta_df = load_metadata_for_siteID(ids, db_path)

        key = "SiteID"

    elif by_source == "location":
        if "SiteID" not in measurement_df.columns:
            raise ValueError(
                "Measurement DataFrame must contain a 'SiteID' column "
                "for 'by_source=Location'"
            )
        ids = measurement_df["SiteID"].dropna().unique().tolist()
        meta_df = load_metadata_for_locationID(ids, db_path)

        key = "SiteID"  # match on SiteID even though metadata is from Locations

    elif by_source == "device":
        if "DeviceNr" not in measurement_df.columns:
            raise ValueError(
                "Measurement DataFrame must contain a 'DeviceNr' column "
                "for 'by_source=Device'"
            )
        ids = measurement_df["DeviceNr"].dropna().unique().tolist()
        meta_df = load_metadata_for_deviceNr(ids, db_path)

        key = "DeviceNr"

    else:
        raise ValueError(
            f"Invalid by_source: {by_source}. Use 'Site', 'Location', or 'Device'."
        )

    # If only selected columns are needed
    if isinstance(select, str):
        if select.lower() == "all":
            wanted_cols: list[str] | None = None
        else:
            wanted_cols = [select]
    elif isinstance(select, list):
        wanted_cols = select
    else:
        raise TypeError(
            "`select` must be 'all', a string column name, or a list of column names."
        )

    if wanted_cols is not None:
        # Validate existence early for clearer errors
        missing = [c for c in wanted_cols if c not in meta_df.columns and c != key]
        if missing:
            raise ValueError(f"Unknown metadata columns requested: {missing}")
        columns_to_keep = [key] + [c for c in wanted_cols if c != key]
        # Use direct column selection (not isin) to avoid pulling unintended columns
        meta_df = meta_df.loc[:, [c for c in columns_to_keep if c in meta_df.columns]]

    # Merge metadata into measurement_df
    merged_df = measurement_df.join(
        meta_df.set_index(key), on=key, how="left", rsuffix=f"_{key}"
    )

    return merged_df


def add_outside_data(
    measurement_df: pd.DataFrame,
    mode: str,
    columns: str | list[str],
    timespan: str = "each_timestep",
    span_mode: str = "mean",
    db_path: str | None = None,
) -> pd.DataFrame:
    """
    Join outdoor-weather / air-quality data to an in-room measurement DataFrame.

    The function looks up *outside* data for every LocationID that is present
    in measurement_df.
    Three data sources are supported:

    * digidat_data: Digidat outdoor sensors only
    * envcon_data: EnvCon (official Geosphere) data only
    * digidat_filled_gaps: Digidat first, EnvCon fills NaNs

    Mapping between the *abstract* variable names used in columns and the
    concrete column names in the two databases is defined inside the function.

    Args:
        measurement_df (pd.DataFrame):
            Datetime-indexed table that contains a column "LocationID".
        mode (str):
            "digidat_data", "envcon_data" or "digidat_filled_gaps".
        columns (str | list[str]):
            Variables to attach (e.g. "temperature", "pm2p5").  May also
            be given as the raw Digidat / EnvCon column names.
        timespan (str, optional):
            * "each_timestep": keep the original index and just align /
              resample the outside data.
            * "HH:MM_HH:MM": aggregate every day inside that window.
        span_mode (str, optional):
            Aggregation function for the daily window: "mean", "min" or "max".
        db_path (str | None, optional):
            Path to the SQLite DBs. None ⇒ the helpers internal default.

    Returns:
        pd.DataFrame: measurement_df plus the requested variables, each
        suffixed with "_outside".

    Raises:
        ValueError, TypeError: On invalid inputs.
    """

    LOCATION_COL = "LocationID"

    MODE_1 = "digidat_data"
    MODE_2 = "envcon_data"
    MODE_3 = "digidat_filled_gaps"

    TIMESPAN_1 = "each_timestep"

    valid_modes = {MODE_1, MODE_2, MODE_3}

    if mode not in valid_modes:
        raise ValueError(f"mode must be one of {valid_modes!r}, got {mode!r}")

    # Check if the measurement_df has the correct format and content
    if LOCATION_COL not in measurement_df.columns:
        raise ValueError(f"{LOCATION_COL!r} missing in measurement_df")

    if not isinstance(measurement_df.index, pd.DatetimeIndex):
        raise TypeError("measurement_df index must be a DatetimeIndex")

    # Get the frequency of the measurement_df
    try:
        freq = pd.infer_freq(measurement_df.index)
    except Exception:
        freq = "5min"

    if freq is None:
        delta = measurement_df.index.to_series().diff().median()
        freq = f"{int(delta.total_seconds())}s"

    meas_df = measurement_df.copy()

    # Normalize the columns input, if only str is given
    if isinstance(columns, str):
        columns = [columns]

    # Create the mapping object to ensure operability across different data sources
    database_mapper = DIGIdatColumnMapper()

    columns_digidat = database_mapper.translate(columns, "digidat")
    columns_envcon = database_mapper.translate(columns, "envcon")

    # create a collection of outside measurements
    unique_location_ids = measurement_df[LOCATION_COL].unique()

    agg_df_collection: list[pd.DataFrame] = []

    for location_id in unique_location_ids:

        filtered_index = measurement_df.index[
            measurement_df[LOCATION_COL] == location_id
        ]
        earliest_ts = filtered_index.min() - pd.Timedelta(days=1)
        latest_ts = filtered_index.max() + pd.Timedelta(days=1)
        digidat_meas_outside = pd.DataFrame()
        envcon_meas_outside = pd.DataFrame()

        if mode in {MODE_1, MODE_3}:

            if columns_digidat is None:
                raise ValueError(
                    "Could not find correct digidat column names "
                    "for the given input {columns}!"
                )
            if isinstance(columns_digidat, str):
                columns_digidat = [columns_digidat]
            if not isinstance(columns_digidat, list):
                raise ValueError(
                    "Could not find correct digidat column names "
                    "for the given input {columns}!"
                )

            columns_digidat2: list[str] = [c for c in columns_digidat if c is not None]

            # Load all SiteID for the LocationID, that are outside
            query = """
                SELECT SiteID
                FROM Sites
                WHERE LocationID = ?
                AND SiteClassification = 'outside'
            """

            with DatabaseSession(db_path, read_only=True) as (_, cursor):
                cursor.execute(query, (location_id,))
                results = cursor.fetchall()

            site_ids = [row[0] for row in results]

            out_meas_collection = []
            for site_id in site_ids:
                raw_dfs = get_measurements_by_site_id(
                    site_id, earliest_ts, latest_ts, columns_digidat2, "5min", db_path
                )
                for df in raw_dfs:
                    df["SiteID"] = site_id
                raw_df_agg = mean_of_multiple_devices(raw_dfs).drop(
                    columns=["SiteID", "DeviceNr"], errors="ignore"
                )
                out_meas_collection.append(raw_df_agg)

            if out_meas_collection:
                digidat_meas_outside = (
                    pd.concat(out_meas_collection, axis=1).T.groupby(level=0).mean().T
                )
                if not digidat_meas_outside.empty:
                    digidat_meas_outside.columns = [
                        str(database_mapper.translate(col, "output") or col)
                        for col in digidat_meas_outside.columns
                    ]
                else:
                    for col in columns_digidat2:
                        digidat_meas_outside[col] = None

        if mode in {MODE_2, MODE_3}:

            if columns_envcon is None:
                raise ValueError(
                    "Could not find correct envcon column names "
                    "for the given input {columns}!"
                )
            elif isinstance(columns_envcon, str):
                columns_envcon = [columns_envcon]

            columns_envcon2: list[str] = [
                str(c) for c in columns_envcon if c is not None
            ]

            envcon_meas_outside = get_env_conditions_by_location_id(
                location_id, earliest_ts, latest_ts, columns_envcon2, "5min", db_path
            )
            # envcon_meas_outside = envcon_meas_outside.interpolate("time", axis=0)
            envcon_meas_outside = envcon_meas_outside.ffill()

            if not envcon_meas_outside.empty:
                envcon_meas_outside.columns = [
                    str(database_mapper.translate(col, "output") or col)
                    for col in envcon_meas_outside.columns
                ]
            else:
                for col in columns_envcon2:
                    envcon_meas_outside[col] = None

        if mode == MODE_3:
            meas_outside_df = digidat_meas_outside.combine_first(envcon_meas_outside)

        elif mode == MODE_1:
            meas_outside_df = digidat_meas_outside

        elif mode == MODE_2:
            meas_outside_df = envcon_meas_outside

        else:
            raise KeyError("Something went wrong with the mode during operation")

        if meas_outside_df.empty:
            continue

        meas_outside_df = meas_outside_df.drop(columns=LOCATION_COL, errors="ignore")

        if timespan == TIMESPAN_1:
            agg_df = meas_outside_df.resample(freq, origin="epoch").agg(span_mode)

            tol = pd.to_timedelta(freq)
            agg_df = agg_df.reindex(filtered_index, method="nearest", tolerance=tol)
        else:
            start_time, end_time = timespan.split("_")

            meas_outside_df = meas_outside_df.tz_convert(filtered_index.tz)

            daily = (
                meas_outside_df.between_time(start_time, end_time)
                .resample("D", origin="epoch")
                .agg(span_mode)
            )

            agg_df = daily.reindex(filtered_index.normalize()).set_index(filtered_index)

        for col in agg_df.columns:
            agg_df[col] = agg_df[col].round(2)

        agg_df_collection.append(agg_df)

    agg_dfs = pd.concat(agg_df_collection)

    meas_df = meas_df.join(agg_dfs, rsuffix="_outside")

    return meas_df
