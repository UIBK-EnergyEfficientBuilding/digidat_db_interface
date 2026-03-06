import warnings
from datetime import date, datetime, time, timedelta
from zoneinfo import ZoneInfo

import pandas as pd


def resample_measurements_mean(
    df: pd.DataFrame,
    resample_str: str,
    category_columns: list[str] | str,
    mode: str = "first",
) -> pd.DataFrame:
    """Resample a time-indexed DataFrame, averaging measurement columns and
    preserving category columns by taking either the first or last value.

    If `mode` is invalid, issues a warning and defaults to 'first'.

    Args:
        df (pd.DataFrame): Input DataFrame with a DateTimeIndex (or convertible to one).
        resample_str (str): Offset string for resampling (e.g., '5T', '1H').
        category_columns (Union[List[str], str]):
            Column names to treat as categorical—can be a list of strings or string.
        mode (str, optional): How to aggregate categorical columns; must be
            'first' or 'last'. Defaults to 'first'.

    Returns:
        pd.DataFrame: Resampled DataFrame where measurement columns are averaged
        and category columns are down-sampled by the specified mode.
    """
    # ensure category_columns is always a list of column names
    if isinstance(category_columns, str):
        cat_cols = [category_columns]
    else:
        cat_cols = list(category_columns)

    # Identify measurement columns
    measure_cols = [col for col in df.columns if col not in cat_cols]

    # Resample measurements by mean
    df_meas = df[measure_cols].resample(resample_str, origin="epoch").mean()

    # Resample categories using match-case
    match mode:
        case "last":
            df_cat = df[cat_cols].resample(resample_str, origin="epoch").last()
        case "first":
            df_cat = df[cat_cols].resample(resample_str, origin="epoch").first()
        case _:
            warnings.warn(
                f"Mode '{mode}' not recognized; defaulting to 'first'.",
                UserWarning,
                stacklevel=2,
            )
            df_cat = df[cat_cols].resample(resample_str, origin="epoch").first()

    # Combine back together
    df_resampled = pd.concat([df_meas, df_cat], axis=1)

    df_resampled[cat_cols] = df_resampled[cat_cols].ffill()

    return df_resampled


def create_artificial_schedule(
    site_ids: str | list[str],
    start_time: time = time(9, 0),
    end_time: time = time(12, 0),
    split: int = 1,
) -> pd.DataFrame:
    """
    Generate an artificial weekly schedule by dividing a time range into equal slots
    for each weekday (Monday to Friday) and repeating them for each site.

    Args:
        site_ids (Union[str, List[str]]): A single site ID or a list of site IDs.
        start_time (datetime.time): The start of the daily time range (default: 09:00).
        end_time (datetime.time): The end of the daily time range (default: 12:00).
        split (int): Number of equal time slots to divide the range into (must be >= 1).

    Returns:
        pd.DataFrame: Schedule with columns ['SiteID', 'Weekday', 'StartTime',
            'EndTime', 'Description']. Times are timezone-aware (Europe/Vienna)
            with zeroed seconds and microseconds.
    """
    if split < 1:
        raise ValueError("Parameter 'split' must be at least 1.")

    if isinstance(site_ids, str):
        site_ids = [site_ids]

    unique_site_ids = set()
    unique_site_ids.update(site_ids)

    tz = ZoneInfo("Europe/Vienna")
    base_date = date.today()

    start_dt = datetime.combine(base_date, start_time).replace(tzinfo=tz)
    end_dt = datetime.combine(base_date, end_time).replace(tzinfo=tz)

    if end_dt <= start_dt:
        raise ValueError("end_time must be after start_time.")

    total_minutes = int((end_dt - start_dt).total_seconds() // 60)
    slot_minutes = total_minutes // split

    # Step 1: Create base time slot + weekday combinations
    time_weekday_combinations = []
    for i in range(split):
        slot_start = start_dt + timedelta(minutes=i * slot_minutes)
        slot_end = slot_start + timedelta(minutes=slot_minutes)

        start_t = slot_start.time().replace(second=0, microsecond=0)
        end_t = slot_end.time().replace(second=0, microsecond=0)

        for weekday in range(5):  # Monday to Friday
            time_weekday_combinations.append((start_t, end_t, weekday))

    # Step 2: Add site IDs to each base time/weekday entry
    schedule_entries = []
    for site_id in unique_site_ids:
        for start_t, end_t, weekday in time_weekday_combinations:
            schedule_entries.append(
                {
                    "SiteID": site_id,
                    "Weekday": weekday,
                    "StartTime": start_t,
                    "EndTime": end_t,
                    "Description": "dummy-lecture",
                }
            )

    return pd.DataFrame(schedule_entries)


class DIGIdatColumnMapper:
    """Translate between *digidat*, *envcon* and *output* column names.

    The mapping is embedded in the class; no external configuration is required.
    """

    _CATEGORIES = ("digidat", "envcon", "output", "labels")

    # logical_key → {category → column_name}
    _MAPPING: dict[str, dict[str, str | None]] = {
        "temperature": {
            "digidat": "BME680_temp_celsius_corr",
            "envcon": "AirTemperature_celsius",
            "output": "AirTemperature_celsius",
            "labels": "Air Temperature [°C]",
        },
        "humidity": {
            "digidat": "BME680_rh_percent_corr",
            "envcon": "RelativeHumidity_percent",
            "output": "RelativeHumidity_percent",
            "labels": "Relative Humidity [%]",
        },
        "abs_pressure": {
            "digidat": "BME680_absPress_pa",
            "envcon": None,
            "output": "AbsolutePressure_pa",
            "labels": "Absolute Air Pressure [Pa]",
        },
        "sea_pressure": {
            "digidat": None,
            "envcon": "MeanSeaLevelPressure_Pa",
            "output": "MeanSeaLevelPressure_pa",
            "labels": "Sea Level Air Pressure [Pa]",
        },
        "b_voc_meas": {
            "digidat": "BME680_voceq_ppm",
            "envcon": None,
            "output": "BME680_voceq_ppm",
            "labels": "b-VOC [ppm]",
        },
        "b_voc_calib": {
            "digidat": "BME680_confidence",
            "envcon": None,
            "output": "BME680_confidence",
            "labels": "b-VOC calibration [-]",
        },
        "co2": {
            "digidat": "SCD30_co2_ppm",
            "envcon": None,
            "output": "CO2_ppm",
            "labels": "SCD30 CO2 [ppm]",
        },
        "co2_corr": {
            "digidat": "SCD30_co2_ppm_corr",
            "envcon": None,
            "output": "CO2_ppm",
            "labels": "SCD30 CO2 [ppm]",
        },
        "pm2p5": {
            "digidat": "SPS30_pm2p5_ugm3",
            "envcon": "Pm2p5NearestOfficial_ugm3",
            "output": "NearestPm2p5_ugm3",
            "labels": "SPS30 PM2.5 [µg/m3]",
        },
        "radiation": {
            "digidat": None,
            "envcon": "GlobalRadiation_Wm2",
            "output": "GlobalRadiation_Wm2",
            "labels": "Global Radiation [W/m2]",
        },
        "precipitation": {
            "digidat": None,
            "envcon": "OneHourPrecipitationSum_kgm2",
            "output": "OneHourPrecipitationSum_kgm2",
            "labels": "One Hour Precipitation [kg/m2]",
        },
        "windspeed": {
            "digidat": None,
            "envcon": "WindSpeed_ms",
            "output": "WindSpeed_ms",
            "labels": "Wind Speed [m/s]",
        },
    }

    def __init__(self) -> None:
        # Build reverse indices: category → column_name → logical_key
        self._index: dict[str, dict[str, str]] = {cat: {} for cat in self._CATEGORIES}
        for logical_key, cat_map in self._MAPPING.items():
            for cat, col in cat_map.items():
                if col is not None:  # skip missing
                    self._index[cat][col] = logical_key

    def translate(
        self,
        items: str | list[str],
        to_category: str,
    ) -> str | None | list[str | None]:
        """Translate *items* to *to_category*.

        Args:
            items: Logical keys or column names to translate. Accepts a single
                string or a list of strings.
            to_category: Target category: ``"digidat"``, ``"envcon"`` or
                ``"output"``.

        Returns:
            Translated column name(s). Mirrors the shape of *items*: a single
            string returns a single string; an iterable returns a list.  If a
            mapping is missing or an item is unknown, the corresponding list
            entry is ``None``.

        Raises:
            ValueError: If *to_category* is not one of the valid categories.
        """
        if to_category not in self._CATEGORIES:
            raise ValueError(f"Unknown target category: {to_category!r}")

        single_input = isinstance(items, str)
        if isinstance(items, str):
            items = [items]

        out: list[str | None] = []
        for item in items:
            # Determine the logical key for *item*
            logical_key: str | None = None
            if item in self._MAPPING:  # already a logical key
                logical_key = item
            else:
                # Try to find the logical key via reverse indices
                for cat in self._CATEGORIES:
                    logical_key = self._index[cat].get(item)
                    if logical_key is not None:
                        break

            # If we have a logical key, fetch the mapped column; otherwise None
            mapped_col = (
                self._MAPPING[logical_key][to_category]
                if logical_key is not None
                else None
            )
            out.append(mapped_col)

        return out[0] if single_input else out
