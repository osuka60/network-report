
import math
from collections.abc import Mapping

import pandas as pd


REQUIRED_COLUMNS = [
    "hostname",
    "resource",
    "metric",
]

SUPPORTED_RESOURCES = {
    "cpu",
    "memory",
    "storage",
}


def validate_threshold_config(thresholds):
    """
    Memvalidasi konfigurasi threshold.

    Format:
    {
        "global": {
            "cpu": {
                "metric_for_status": "p95",
                "warning": 70,
                "critical": 85
            }
        }
    }
    """

    if not isinstance(thresholds, Mapping):
        raise TypeError("Konfigurasi threshold harus berupa dictionary.")

    global_config = thresholds.get("global")

    if not isinstance(global_config, Mapping):
        raise ValueError("Konfigurasi 'global' tidak ditemukan.")

    for resource in SUPPORTED_RESOURCES:
        config = global_config.get(resource)

        if not isinstance(config, Mapping):
            raise ValueError(
                f"Konfigurasi threshold untuk {resource} tidak ditemukan."
            )

        metric = config.get("metric_for_status")

        if not isinstance(metric, str) or not metric.strip():
            raise ValueError(
                f"metric_for_status untuk {resource} tidak valid."
            )

        warning = config.get("warning")
        critical = config.get("critical")

        for name, value in (
            ("warning", warning),
            ("critical", critical),
        ):
            if (
                isinstance(value, bool)
                or not isinstance(value, (int, float))
                or not math.isfinite(value)
            ):
                raise ValueError(
                    f"Threshold {name} untuk {resource} harus berupa angka valid."
                )

            if not 0 <= value <= 100:
                raise ValueError(
                    f"Threshold {name} untuk {resource} harus antara 0 dan 100."
                )

        if warning >= critical:
            raise ValueError(
                f"Threshold warning harus lebih kecil dari critical "
                f"untuk {resource}."
            )


def determine_status(value, warning, critical):
    """
    Menentukan status berdasarkan nilai metric.
    """

    if value < warning:
        return "Normal"

    if value < critical:
        return "Warning"

    return "Critical"


def apply_thresholds(df, thresholds):
    """
    Menambahkan kolom status berdasarkan threshold masing-masing resource.

    Input:
        df          : DataFrame hasil Resource Processor
        thresholds  : Dictionary konfigurasi thresholds.json

    Output:
        DataFrame asli dengan tambahan kolom status.

    Status ditentukan berdasarkan metric_for_status.
    """

    if not isinstance(df, pd.DataFrame):
        raise TypeError("Input harus berupa pandas DataFrame.")

    if df.empty:
        raise ValueError("DataFrame tidak memiliki data.")

    missing = [
        column
        for column in REQUIRED_COLUMNS
        if column not in df.columns
    ]

    if missing:
        raise ValueError(f"Kolom tidak ditemukan: {missing}")

    validate_threshold_config(thresholds)

    result = df.copy()

    statuses = []

    for _, row in result.iterrows():
        resource = str(row["resource"]).strip().lower()

        if resource not in SUPPORTED_RESOURCES:
            raise ValueError(
                f"Resource tidak dikenal: {row['resource']}"
            )

        config = thresholds["global"][resource]

        metric_column = config["metric_for_status"]

        if metric_column not in result.columns:
            raise ValueError(
                f"Kolom penentu status '{metric_column}' tidak ditemukan."
            )

        value = pd.to_numeric(
            pd.Series([row[metric_column]]),
            errors="coerce",
        ).iloc[0]

        if pd.isna(value) or not math.isfinite(float(value)):
            raise ValueError(
                f"Nilai {metric_column} tidak valid untuk "
                f"{row['hostname']} / {row['resource']} / {row['metric']}."
            )

        statuses.append(
            determine_status(
                value=float(value),
                warning=config["warning"],
                critical=config["critical"],
            )
        )

    result["status"] = statuses

    return result
