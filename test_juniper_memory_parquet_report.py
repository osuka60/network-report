import numpy as np
import argparse
import calendar
import sys
from pathlib import Path

import pandas as pd
from openpyxl import load_workbook

from config_loader import ConfigLoader
from processors.resource_processor import process_resource_data
from processors.threshold_processor import apply_thresholds
from generators.excel_generator import (
    generate_excel_report,
    OUTPUT_COLUMNS,
)


BASE_DIR = Path(__file__).resolve().parent

SITE_ID = "site_a"
VENDOR = "juniper"
RESOURCE = "memory"

ARCHIVE_BASE_DIR = (
    BASE_DIR / "data_archive_test" / "processed" / SITE_ID
)

OUTPUT_DIR = (
    BASE_DIR / "reports" / "test_juniper_memory_parquet"
)

GROUP_COLUMNS = ["hostname", "metric"]


def section(title):
    print()
    print("=" * 70)
    print(title)
    print("=" * 70)


def fail(message):
    raise RuntimeError(message)


def parse_arguments():
    parser = argparse.ArgumentParser(
        description="Offline test Juniper Memory Parquet to Excel."
    )

    parser.add_argument(
        "--bulan",
        type=int,
        default=11,
        help="Bulan archive (1-12). Default: 11",
    )

    parser.add_argument(
        "--tahun",
        type=int,
        default=2026,
        help="Tahun archive. Default: 2026",
    )

    args = parser.parse_args()

    if args.bulan < 1 or args.bulan > 12:
        parser.error("--bulan harus antara 1 sampai 12.")

    if args.tahun < 2000:
        parser.error("--tahun tidak valid.")

    return args


def load_project_config():
    section("1. LOAD PROJECT CONFIGURATION")

    loader = ConfigLoader(base_dir=BASE_DIR)
    config = loader.load_all()

    if SITE_ID not in config["sites"]:
        fail(f"Site tidak ditemukan: {SITE_ID}")

    site = config["sites"][SITE_ID]

    if not site.get("name"):
        fail("Nama site tidak tersedia.")

    print("Site       :", site["name"])
    print("Site ID    :", SITE_ID)
    print("Vendor     :", VENDOR)
    print("Resource   :", RESOURCE)

    return config, site


def read_monthly_parquet(year, month):
    section("2. READ MONTHLY PROCESSED PARQUET")

    month_dir = (
        ARCHIVE_BASE_DIR
        / str(year)
        / f"{month:02d}"
        / RESOURCE
    )

    if not month_dir.exists():
        fail(f"Folder archive tidak ditemukan: {month_dir}")

    total_days = calendar.monthrange(year, month)[1]

    expected_files = [
        month_dir / f"{day:02d}_mem.parquet"
        for day in range(1, total_days + 1)
    ]

    available_files = [
        path for path in expected_files if path.exists()
    ]

    missing_files = [
        path.name for path in expected_files if not path.exists()
    ]

    if not available_files:
        fail("Tidak ditemukan file Parquet untuk bulan tersebut.")

    print("Archive directory :", month_dir)
    print("Periode            :", f"{year}-{month:02d}")
    print("Jumlah hari        :", total_days)
    print("File ditemukan     :", len(available_files))
    print("File tidak ada     :", len(missing_files))

    if missing_files:
        print("\nPERINGATAN: File harian tidak ditemukan:")

        for filename in missing_files:
            print("-", filename)

    frames = []

    required_columns = {
        "timestamp",
        "hostname",
        "vendor",
        "resource",
        "metric",
        "value",
    }

    for index, parquet_path in enumerate(available_files, start=1):
        print(
            f"\n[{index}/{len(available_files)}] "
            f"Reading {parquet_path.name}"
        )

        daily_df = pd.read_parquet(parquet_path)

        if daily_df.empty:
            print("  WARNING: File kosong, dilewati.")
            continue

        missing_columns = required_columns - set(daily_df.columns)

        if missing_columns:
            fail(
                f"Kolom tidak lengkap pada {parquet_path.name}: "
                f"{sorted(missing_columns)}"
            )

        daily_df["_archive_file"] = parquet_path.name

        print("  Rows:", len(daily_df))
        frames.append(daily_df)

    if not frames:
        fail("Seluruh file Parquet kosong.")

    df = pd.concat(frames, ignore_index=True)

    if df.empty:
        fail("Data gabungan Parquet kosong.")

    vendors = set(
        df["vendor"].dropna().astype(str).str.lower().unique()
    )

    resources = set(
        df["resource"].dropna().astype(str).str.lower().unique()
    )

    if vendors != {VENDOR}:
        fail(f"Vendor tidak sesuai: {vendors}")

    if resources != {RESOURCE}:
        fail(f"Resource tidak sesuai: {resources}")

    if df["hostname"].isna().any():
        fail("Terdapat hostname kosong.")

    if df["metric"].isna().any():
        fail("Terdapat metric kosong.")

    timestamps = pd.to_datetime(
        df["timestamp"],
        utc=True,
        errors="coerce",
    )

    if timestamps.isna().any():
        fail("Terdapat timestamp tidak valid.")

    df["timestamp"] = timestamps

    print("\n" + "-" * 70)
    print("MONTHLY PARQUET SUMMARY")
    print("-" * 70)

    print("Total rows       :", len(df))
    print("Total files read :", len(frames))
    print("Total hostnames  :", df["hostname"].nunique())
    print("Metrics          :", sorted(df["metric"].unique()))

    print("Start UTC        :", timestamps.min())
    print("Stop UTC         :", timestamps.max())

    print("\nRows per archive file:")
    print(
        df["_archive_file"]
        .value_counts()
        .sort_index()
        .to_string()
    )

    print("\nRows per metric:")
    print(df["metric"].value_counts().to_string())

    return df, missing_files


def resolve_devices(config, df):
    section("3. RESOLVE DEVICES")

    configured_devices = config["site_configs"][SITE_ID]["devices"]

    parquet_hostnames = set(
        df["hostname"].astype(str).unique()
    )

    devices = [
        device
        for device in configured_devices
        if (
            str(device.get("hostname")) in parquet_hostnames
            and str(device.get("vendor", "")).lower() == VENDOR
        )
    ]

    matched_hostnames = {
        str(device["hostname"]) for device in devices
    }

    missing_devices = parquet_hostnames - matched_hostnames

    if missing_devices:
        fail(
            "Hostname Parquet tidak ditemukan pada konfigurasi "
            f"site/vendor: {sorted(missing_devices)}"
        )

    if not devices:
        fail("Tidak ada perangkat Juniper yang cocok.")

    print("Configured devices matched:", len(devices))

    for device in devices:
        print(f"- {device['hostname']} | {device['vendor']}")

    return devices


def process_memory(df):
    section("4. PROCESS MONTHLY MEMORY STATISTICS")

    processed = process_resource_data(
        df=df,
        value_column="value",
        p95_value=None,
        group_columns=GROUP_COLUMNS,
        timestamp_column="timestamp",
        p95_method="pandas",
    )

    if processed.empty:
        fail("Resource Processor menghasilkan DataFrame kosong.")

    processed["resource"] = RESOURCE
    processed["metric"] = processed["metric"].astype(str)

    print("Processed rows:", len(processed))

    print("\nHasil statistik bulanan:")
    print(
        processed[
            [
                "hostname",
                "metric",
                "max",
                "mean",
                "p95",
                "last",
                "sample_count",
            ]
        ].to_string(index=False)
    )

    return processed


def apply_memory_threshold(processed, thresholds):
    section("5. APPLY MONTHLY MEMORY THRESHOLD")

    memory_config = thresholds["global"]["memory"]

    print("Metric for status:", memory_config["metric_for_status"])
    print("Warning          :", memory_config["warning"])
    print("Critical         :", memory_config["critical"])

    result = apply_thresholds(
        df=processed,
        thresholds=thresholds,
    )

    print("\nStatus per hostname/metric:")
    print(
        result[
            [
                "hostname",
                "resource",
                "metric",
                "p95",
                "max",
                "status",
            ]
        ].to_string(index=False)
    )

    print("\nStatus summary:")
    print(result["status"].value_counts().to_string())

    return result


def validate_excel_dataframe(df):
    section("6. VALIDATE EXCEL DATAFRAME")

    missing = set(OUTPUT_COLUMNS) - set(df.columns)

    if missing:
        fail(f"Kolom untuk Excel belum lengkap: {sorted(missing)}")

    result = df[OUTPUT_COLUMNS].copy()

    if result.empty:
        fail("Tidak ada data untuk diekspor.")

    if result["status"].isna().any():
        fail("Terdapat status kosong.")

    if result["p95"].isna().any():
        fail("Terdapat nilai P95 kosong.")

    print("Columns:", list(result.columns))
    print("Rows   :", len(result))
    print("Validation: PASSED")

    return result


def export_excel(
    df,
    site,
    devices,
    reporting_config,
    thresholds,
    period,
):
    section("7. EXPORT MONTHLY EXCEL")

    output_path = generate_excel_report(
        df=df,
        site=site,
        devices=devices,
        period=period,
        reporting_config=reporting_config,
        threshold_config=thresholds,
        output_dir=OUTPUT_DIR,
        resources=("MEMORY",),
    )

    if not output_path.exists():
        fail("File Excel tidak berhasil dibuat.")

    if output_path.stat().st_size == 0:
        fail("File Excel berukuran 0 byte.")

    print("Excel generated successfully:")
    print(output_path)
    print("File size:", output_path.stat().st_size, "bytes")

    return output_path


def verify_excel(output_path):
    section("8. VERIFY EXCEL OUTPUT")

    workbook = load_workbook(
        output_path,
        read_only=False,
        data_only=False,
    )

    expected_sheets = [
        "02 - Device Overview",
        "03 - Resource Details",
    ]

    actual_sheets = workbook.sheetnames

    print("Sheets:", actual_sheets)

    if actual_sheets != expected_sheets:
        fail(
            f"Sheet tidak sesuai. "
            f"Expected={expected_sheets}, Actual={actual_sheets}"
        )

    details = workbook["03 - Resource Details"]

    if details.max_row < 5:
        fail("Sheet Resource Details tidak berisi data.")

    overview = workbook["02 - Device Overview"]

    if overview.max_row < 4:
        fail("Sheet Device Overview tidak berisi data.")

    workbook.close()

    print("Workbook readable       : YES")
    print("Device Overview         : PASSED")
    print("Resource Details        : PASSED")
    print("Excel verification      : PASSED")



def validate_monthly_statistics(source_df, processed_df):
    section("4A. CROSS-VALIDATE MONTHLY STATISTICS")

    # --------------------------------------------------
    # 1. Siapkan data sumber
    # --------------------------------------------------
    df = source_df.copy()

    df["timestamp"] = pd.to_datetime(
        df["timestamp"],
        utc=True,
        errors="coerce",
    )

    df["value"] = pd.to_numeric(
        df["value"],
        errors="coerce",
    )

    df = df.dropna(
        subset=["timestamp", "hostname", "metric", "value"]
    )

    if df.empty:
        fail("Tidak ada sampel valid untuk validasi.")

    # --------------------------------------------------
    # 2. Hitung ulang statistik secara independen
    # --------------------------------------------------
    grouped = df.groupby(
        ["hostname", "metric"],
        sort=True,
    )

    expected = grouped["value"].agg(
        max="max",
        mean="mean",
        sample_count="count",
    ).reset_index()

    expected_p95 = (
        grouped["value"]
        .quantile(0.95, interpolation="linear")
        .rename("p95")
        .reset_index()
    )

    expected = expected.merge(
        expected_p95,
        on=["hostname", "metric"],
        how="left",
    )

    # LAST = value pada timestamp paling akhir
    last_values = (
        df.sort_values(
            ["hostname", "metric", "timestamp"],
            kind="mergesort",
        )
        .groupby(
            ["hostname", "metric"],
            sort=True,
        )
        .tail(1)[
            ["hostname", "metric", "value"]
        ]
        .rename(columns={"value": "last"})
    )

    expected = expected.merge(
        last_values,
        on=["hostname", "metric"],
        how="left",
    )

    # --------------------------------------------------
    # 3. Bandingkan dengan Resource Processor
    # --------------------------------------------------
    actual = processed_df[
        [
            "hostname",
            "metric",
            "max",
            "mean",
            "p95",
            "last",
            "sample_count",
        ]
    ].copy()

    actual["hostname"] = actual["hostname"].astype(str)
    expected["hostname"] = expected["hostname"].astype(str)

    comparison = expected.merge(
        actual,
        on=["hostname", "metric"],
        how="outer",
        suffixes=("_expected", "_actual"),
        indicator=True,
    )

    if not (comparison["_merge"] == "both").all():
        print(comparison[
            ["hostname", "metric", "_merge"]
        ].to_string(index=False))

        fail("Kombinasi hostname/metric tidak sama.")

    numeric_columns = [
        "max",
        "mean",
        "p95",
        "last",
    ]

    failed_checks = []

    for column in numeric_columns:
        expected_col = f"{column}_expected"
        actual_col = f"{column}_actual"

        valid = np.isclose(
            comparison[expected_col].astype(float),
            comparison[actual_col].astype(float),
            rtol=1e-9,
            atol=1e-9,
            equal_nan=True,
        )

        comparison[f"{column}_match"] = valid

        if not valid.all():
            failed_checks.append(column)

    count_match = (
        comparison["sample_count_expected"].astype(int)
        == comparison["sample_count_actual"].astype(int)
    )

    comparison["sample_count_match"] = count_match

    if not count_match.all():
        failed_checks.append("sample_count")

    # --------------------------------------------------
    # 4. Tampilkan hasil perbandingan
    # --------------------------------------------------
    display_columns = [
        "hostname",
        "metric",
        "sample_count_expected",
        "sample_count_actual",
        "max_match",
        "mean_match",
        "p95_match",
        "last_match",
        "sample_count_match",
    ]

    print("\nHASIL VALIDASI PER HOSTNAME / METRIC")
    print(
        comparison[display_columns].to_string(index=False)
    )

    # --------------------------------------------------
    # 5. Validasi jumlah sampel dari setiap file harian
    # --------------------------------------------------
    print("\nVALIDASI SAMPLE COUNT HARIAN")

    daily_counts = (
        df.groupby(
            ["_archive_file", "hostname", "metric"]
        )
        .size()
        .rename("daily_count")
        .reset_index()
    )

    monthly_counts = (
        daily_counts.groupby(
            ["hostname", "metric"]
        )["daily_count"]
        .sum()
        .reset_index(name="sum_daily_count")
    )

    monthly_counts = monthly_counts.merge(
        expected[
            ["hostname", "metric", "sample_count"]
        ],
        on=["hostname", "metric"],
        how="left",
    )

    monthly_counts["count_match"] = (
        monthly_counts["sum_daily_count"]
        == monthly_counts["sample_count"]
    )

    print(
        monthly_counts.to_string(index=False)
    )

    if not monthly_counts["count_match"].all():
        failed_checks.append("daily_sample_count")

    # --------------------------------------------------
    # 6. Kesimpulan
    # --------------------------------------------------
    print("\nVALIDATION SUMMARY")

    if failed_checks:
        print("FAILED CHECKS:", sorted(set(failed_checks)))
        fail("Validasi silang statistik bulanan gagal.")

    print("MAX           : PASSED")
    print("MEAN          : PASSED")
    print("P95           : PASSED")
    print("LAST          : PASSED")
    print("SAMPLE_COUNT  : PASSED")
    print("DAILY COUNTS  : PASSED")
    print("OVERALL       : PASSED")

    return comparison



def main():
    args = parse_arguments()

    year = args.tahun
    month = args.bulan

    total_days = calendar.monthrange(year, month)[1]

    period = {
        "label": f"{year}-{month:02d}",
    }

    section("JUNIPER MONTHLY MEMORY PARQUET TO EXCEL TEST")

    print("Mode       : OFFLINE")
    print("InfluxDB   : NOT USED")
    print("Collector  : NOT USED")
    print("Site       :", SITE_ID)
    print("Period     :", period["label"])

    config, site = load_project_config()

    parquet_df, missing_files = read_monthly_parquet(
        year=year,
        month=month,
    )

    devices = resolve_devices(
        config=config,
        df=parquet_df,
    )

    processed = process_memory(parquet_df)
    
    # Validasi silang statistik bulanan
    validate_monthly_statistics(
        source_df=parquet_df,
        processed_df=processed,
    )
    
    thresholded = apply_memory_threshold(
        processed=processed,
        thresholds=config["thresholds"],
    )

    excel_df = validate_excel_dataframe(thresholded)

    output_path = export_excel(
        df=excel_df,
        site=site,
        devices=devices,
        reporting_config=config["reporting"],
        thresholds=config["thresholds"],
        period=period,
    )

    verify_excel(output_path)

    section("MONTHLY TEST COMPLETED SUCCESSFULLY")

    print("Period        :", period["label"])
    print("Input files   :", parquet_df["_archive_file"].nunique())
    print("Missing files :", len(missing_files))
    print("Input rows    :", len(parquet_df))
    print("Processed rows:", len(processed))
    print("Excel output  :", output_path)


if __name__ == "__main__":
    try:
        main()

    except Exception as exc:
        print()
        print("=" * 70)
        print("TEST FAILED")
        print("=" * 70)
        print(f"{type(exc).__name__}: {exc}")
        sys.exit(1)
