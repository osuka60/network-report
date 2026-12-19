import sys
from pathlib import Path
from collections.abc import Mapping

PROJECT_DIR = Path(__file__).resolve().parent.parent

if str(PROJECT_DIR) not in sys.path:
    sys.path.insert(0, str(PROJECT_DIR))

import pandas as pd


OUTPUT_COLUMNS = [
    "hostname",
    "resource",
    "metric",
    "max",
    "mean",
    "p95",
    "last",
    "sample_count",
]


VALUE_COLUMNS = {
    "cpu": "cpu_usage",
    "memory": "memory_usage",
    "storage": "storage_usage",
}


def validate_dataframe(
    df,
    value_column,
    group_columns=None,
    timestamp_column="timestamp",
):
    if not isinstance(df, pd.DataFrame):
        raise TypeError("Input harus berupa pandas DataFrame.")

    if df.empty:
        raise ValueError("DataFrame tidak memiliki data.")

    required = [value_column, timestamp_column]

    if group_columns:
        required.extend(group_columns)

    missing = [col for col in required if col not in df.columns]

    if missing:
        raise ValueError(f"Kolom tidak ditemukan: {missing}")


def calculate_statistics(
    series,
    p95_value,
    p95_method="flux",
):
    values = pd.to_numeric(
        series,
        errors="coerce"
    ).dropna()

    if values.empty:
        raise ValueError(
            "Tidak ada nilai valid untuk dihitung."
        )

    if p95_method == "pandas":
        p95_value = float(
            values.quantile(0.95)
        )

    elif p95_method == "flux":
        if p95_value is None:
            raise ValueError(
                "P95 wajib berasal dari hasil query Flux."
            )

    else:
        raise ValueError(
            f"Metode P95 tidak dikenal: {p95_method}"
        )

    return {
        "max": float(values.max()),
        "mean": float(values.mean()),
        "p95": float(p95_value),
        "last": float(values.iloc[-1]),
        "sample_count": int(len(values)),
    }

def _resolve_p95(p95_value, group_key, group_columns, group_count):
    """
    Mengambil P95 sesuai identitas grup.

    Scalar:
        Digunakan jika hanya ada satu grup.

    Dictionary:
        Key mengikuti nilai group_columns.
    """

    if isinstance(p95_value, Mapping):

        if len(group_columns or []) == 1:
            # Pandas dapat menghasilkan tuple untuk satu kolom groupby.
            key = (
                group_key[0]
                if isinstance(group_key, tuple)
                else group_key
            )

        elif isinstance(group_key, tuple):
            key = group_key

        else:
            key = group_key

        if key not in p95_value:
            raise ValueError(
                f"P95 tidak ditemukan untuk grup: {key}. "
                f"Key P95 tersedia: {list(p95_value.keys())}"
            )

        return p95_value[key]

    if group_count != 1:
        raise ValueError(
            "P95 scalar hanya dapat digunakan untuk satu grup. "
            "Gunakan dictionary untuk beberapa grup."
        )

    if p95_value is None:
        return None
    
    return p95_value

def process_resource_data(
    df,
    value_column,
    p95_value,
    group_columns=None,
    timestamp_column="timestamp",
    p95_method="flux",
):
    """
    Menghitung statistik dari data agregasi 5 menit.

    MAX, MEAN, LAST:
        Dihitung dari DataFrame.

    P95:
        Menggunakan hasil query Flux estimate_tdigest.
    """

    validate_dataframe(
        df=df,
        value_column=value_column,
        group_columns=group_columns,
        timestamp_column=timestamp_column,
    )

    data = df.copy()

    data[timestamp_column] = pd.to_datetime(
        data[timestamp_column],
        utc=True,
        errors="coerce",
    )

    data[value_column] = pd.to_numeric(
        data[value_column],
        errors="coerce",
    )

    data = data.dropna(
        subset=[timestamp_column, value_column]
    )

    if data.empty:
        raise ValueError("Tidak ada data valid setelah pembersihan.")

    data = data.sort_values(
        timestamp_column
    ).reset_index(drop=True)

    if group_columns:
        grouped = list(
            data.groupby(
                group_columns,
                dropna=False,
                sort=False,
            )
        )
    else:
        grouped = [(None, data)]

    results = []

    for group_key, group in grouped:
        if p95_method == "pandas":
            resolved_p95 = None
        else:
            resolved_p95 = _resolve_p95(
                p95_value=p95_value,
                group_key=group_key,
                group_columns=group_columns,
                group_count=len(grouped),
            )

        stats = calculate_statistics(
            group[value_column],
            p95_value=resolved_p95,
            p95_method=p95_method,
        )

        row = {}

        if group_columns:
            if len(group_columns) == 1:
                row[group_columns[0]] = group.iloc[0][group_columns[0]]
            else:
                if not isinstance(group_key, tuple):
                    group_key = (group_key,)

                row.update(
                    dict(zip(group_columns, group_key))
                )

        row.update(stats)
        results.append(row)

    return pd.DataFrame(results)


def _normalize_metric(metric):
    """
    Menyamakan label metric untuk laporan.
    """

    aliases = {
        "fpc": "FPC",
        "re": "RE",
        "dp": "DP",
        "data_plane": "DP",
        "management": "Management",
    }

    metric_text = str(metric)

    return aliases.get(
        metric_text.lower(),
        metric_text,
    )


def process_collector_results(
    collector_results,
    timestamp_column="timestamp",
):
    """
    Mengubah hasil CollectorAdapter menjadi satu DataFrame
    dengan struktur output standar.

    CPU/Memory:
        Metric berasal dari item Adapter.
        P95 berupa scalar per item.

    Storage:
        Metric berasal dari kolom partition.
        P95 berupa dictionary berdasarkan partition.
    """

    if not isinstance(collector_results, list):
        raise TypeError(
            "collector_results harus berupa list."
        )

    if not collector_results:
        raise ValueError(
            "Tidak ada hasil collector untuk diproses."
        )

    output = []

    for item in collector_results:
        resource = str(item.get("resource", "")).lower()
        hostname = item.get("hostname")
        df = item.get("data")
        p95_value = item.get("p95")
        p95_method = item.get("p95_method", "flux")

        if resource not in VALUE_COLUMNS:
            raise ValueError(
                f"Resource tidak dikenal: {resource}"
            )

        if not hostname:
            raise ValueError(
                "Hostname tidak ditemukan pada hasil collector."
            )

        value_column = VALUE_COLUMNS[resource]

        if resource == "storage":
            group_columns = ["partition"]
        else:
            group_columns = None

        statistics = process_resource_data(
            df=df,
            value_column=value_column,
            p95_value=p95_value,
            group_columns=group_columns,
            timestamp_column=timestamp_column,
            p95_method=p95_method,
        )

        for _, row in statistics.iterrows():
            if resource == "storage":
                metric = row["partition"]
            else:
                metric = _normalize_metric(
                    item.get("metric")
                )

            output.append({
                "hostname": hostname,
                "resource": resource.upper(),
                "metric": metric,
                "max": row["max"],
                "mean": row["mean"],
                "p95": row["p95"],
                "last": row["last"],
                "sample_count": row["sample_count"],
            })

    result = pd.DataFrame(
        output,
        columns=OUTPUT_COLUMNS,
    )

    return result


def round_statistics(df, digits=0):
    result = df.copy()

    stat_columns = [
        "max",
        "mean",
        "p95",
        "last",
    ]

    for column in stat_columns:
        if column in result.columns:
            result[column] = result[column].round(digits)

    return result
