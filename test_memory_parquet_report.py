
"""
Consolidated Memory Parquet Report Test.

Vendors:
- Juniper: RE, FPC
- F5: Other, TMM
- Palo Alto: DP, Management

Input:
    data_archive/processed/site_a/YYYY/MM/memory/

Output:
    reports/test_memory_parquet/
"""

import argparse
import calendar
import sys
from pathlib import Path

import numpy as np
import pandas as pd
from openpyxl import load_workbook

from config_loader import ConfigLoader
from processors.resource_processor import process_resource_data
from processors.threshold_processor import apply_thresholds
from generators.excel_generator import (
    generate_excel_report,
    OUTPUT_COLUMNS,
)


# ============================================================
# CONSTANTS
# ============================================================

BASE_DIR = Path(__file__).resolve().parent

SITE_ID = "site_a"
RESOURCE = "memory"

ARCHIVE_ROOT = BASE_DIR / "data_archive" / "processed" / SITE_ID
OUTPUT_DIR = BASE_DIR / "reports" / "test_memory_parquet"

EXPECTED_METRICS = {
    "juniper": {"RE", "FPC"},
    "f5": {"Other", "TMM"},
    "paloalto": {"DP", "Management"},
}

EXPECTED_VENDORS = set(EXPECTED_METRICS)

GROUP_COLUMNS = ["hostname", "metric"]

REQUIRED_ARCHIVE_COLUMNS = [
    "timestamp",
    "hostname",
    "vendor",
    "resource",
    "metric",
    "value",
]


# ============================================================
# LOGGING
# ============================================================

def section(title):
    print("\n" + "=" * 70)
    print(title)
    print("=" * 70)


def fail(message):
    raise RuntimeError(message)


# ============================================================
# READ MONTHLY PARQUET
# ============================================================


def read_monthly_parquet(year, month):
    section("1. READ MONTHLY PROCESSED MEMORY ARCHIVE")

    archive_dir = (
        ARCHIVE_ROOT
        / str(year)
        / f"{month:02d}"
        / RESOURCE
    )

    if not archive_dir.exists():
        fail(f"Archive directory tidak ditemukan: {archive_dir}")

    total_days = calendar.monthrange(year, month)[1]
    daily_frames = []
    missing_files = []

    for day in range(1, total_days + 1):
        file_path = archive_dir / f"{day:02d}_mem.parquet"

        if not file_path.exists():
            missing_files.append(file_path.name)
            continue

        daily_df = pd.read_parquet(file_path)

        missing_columns = [
            column
            for column in REQUIRED_ARCHIVE_COLUMNS
            if column not in daily_df.columns
        ]

        if missing_columns:
            fail(
                f"Kolom archive tidak lengkap pada {file_path.name}: "
                f"{missing_columns}"
            )

        if daily_df.empty:
            print(f"{file_path.name:<18} EMPTY - SKIPPED")
            continue

        daily_df["_archive_file"] = file_path.name
        daily_frames.append(daily_df)

        print(
            f"{file_path.name:<18} "
            f"rows={len(daily_df):>8,}"
        )

    if missing_files:
        print("\nMISSING DAILY FILES - SKIPPED")
        print(", ".join(missing_files))

    if not daily_frames:
        fail("Tidak ada data Processed Memory yang tersedia.")

    df = pd.concat(daily_frames, ignore_index=True)

    df["hostname"] = df["hostname"].astype(str).str.strip()
    df["vendor"] = df["vendor"].astype(str).str.lower().str.strip()
    df["resource"] = df["resource"].astype(str).str.lower().str.strip()
    df["metric"] = df["metric"].astype(str).str.strip()

    df["timestamp"] = pd.to_datetime(
        df["timestamp"],
        utc=True,
        errors="coerce",
    )

    df["value"] = pd.to_numeric(
        df["value"],
        errors="coerce",
    )

    if df["timestamp"].isna().any():
        fail("Ditemukan timestamp tidak valid.")

    if df["value"].isna().any():
        fail("Ditemukan value kosong atau bukan numerik.")

    if (df["hostname"] == "").any():
        fail("Ditemukan hostname kosong.")

    if (df["metric"] == "").any():
        fail("Ditemukan metric kosong.")

    if set(df["vendor"].unique()) != EXPECTED_VENDORS:
        fail(
            "Vendor archive tidak sesuai. "
            f"Ditemukan: {sorted(df['vendor'].unique())}"
        )

    if set(df["resource"].unique()) != {RESOURCE}:
        fail(
            "Resource archive tidak sesuai. "
            f"Ditemukan: {sorted(df['resource'].unique())}"
        )

    print(f"\nTotal calendar days : {total_days}")
    print(f"Available files     : {len(daily_frames)}")
    print(f"Missing files       : {len(missing_files)}")
    print(f"Total rows          : {len(df):,}")
    print(f"Unique hostnames    : {df['hostname'].nunique()}")
    print(f"Unique vendors      : {df['vendor'].nunique()}")

    return df


# ============================================================
# VALIDATE VENDOR AND METRIC
# ============================================================

def validate_vendor_metrics(df):
    section("2. VALIDATE VENDOR AND METRIC")

    # One hostname must belong to exactly one vendor.
    vendor_counts = df.groupby("hostname")["vendor"].nunique()
    duplicate_hostnames = vendor_counts[vendor_counts > 1]

    if not duplicate_hostnames.empty:
        fail(
            "Hostname digunakan oleh lebih dari satu vendor:\n"
            f"{duplicate_hostnames.to_string()}"
        )

    print("Hostname uniqueness: PASSED")

    actual = (
        df[["vendor", "metric"]]
        .drop_duplicates()
        .sort_values(["vendor", "metric"])
    )

    for vendor, expected_metrics in EXPECTED_METRICS.items():
        vendor_df = df[df["vendor"] == vendor]

        actual_metrics = set(vendor_df["metric"].unique())

        if actual_metrics != expected_metrics:
            fail(
                f"Metric tidak sesuai untuk {vendor}. "
                f"Expected={sorted(expected_metrics)}, "
                f"Actual={sorted(actual_metrics)}"
            )

        print(
            f"{vendor:<12} "
            f"hostnames={vendor_df['hostname'].nunique():>2} "
            f"metrics={sorted(actual_metrics)}"
        )

    print("\nVendor and metric validation: PASSED")

    return actual


# ============================================================
# RESOLVE DEVICES FROM CONFIG
# ============================================================

def resolve_devices(df, loader):
    section("3. RESOLVE DEVICES FROM CONFIG")

    devices = loader.get_site_devices(SITE_ID)

    if not devices:
        fail(f"Tidak ada device pada konfigurasi site {SITE_ID}.")

    archive_devices = (
        df[["hostname", "vendor"]]
        .drop_duplicates()
        .sort_values(["vendor", "hostname"])
    )

    config_devices = {}

    for device in devices:
        hostname = str(device.get("hostname", "")).strip()
        vendor = str(device.get("vendor", "")).lower().strip()

        if not hostname or not vendor:
            fail(f"Konfigurasi device tidak lengkap: {device}")

        if hostname in config_devices:
            fail(f"Hostname duplikat pada konfigurasi: {hostname}")

        config_devices[hostname] = vendor

    for row in archive_devices.itertuples(index=False):
        hostname = row.hostname
        vendor = row.vendor

        if hostname not in config_devices:
            fail(
                f"Hostname archive tidak ditemukan di konfigurasi: "
                f"{hostname} ({vendor})"
            )

        if config_devices[hostname] != vendor:
            fail(
                f"Vendor tidak cocok untuk {hostname}. "
                f"Archive={vendor}, Config={config_devices[hostname]}"
            )

    archive_hostnames = set(archive_devices["hostname"])
    matched_devices = [
        device
        for device in devices
        if str(device.get("hostname", "")).strip() in archive_hostnames
    ]

    if len(matched_devices) != len(archive_hostnames):
        fail(
            "Jumlah device hasil pencocokan tidak sesuai dengan "
            "jumlah hostname pada archive."
        )

    print(f"Configured devices : {len(devices)}")
    print(f"Archive devices    : {len(archive_hostnames)}")
    print(f"Matched devices    : {len(matched_devices)}")
    print("Device resolution  : PASSED")

    return matched_devices


# ============================================================
# PROCESS MEMORY
# ============================================================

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
        fail("Hasil processing Memory kosong.")

    processed["resource"] = RESOURCE

    print(f"Processed groups : {len(processed)}")
    print(
        processed[
            ["hostname", "resource", "metric", "max", "mean", "p95",
             "last", "sample_count"]
        ].to_string(index=False)
    )

    return processed


# ============================================================
# VALIDATE MONTHLY STATISTICS
# ============================================================

def validate_monthly_statistics(source_df, processed_df):
    section("5. VALIDATE MONTHLY STATISTICS")

    expected = (
        source_df
        .sort_values("timestamp")
        .groupby(GROUP_COLUMNS)
        .agg(
            max=("value", "max"),
            mean=("value", "mean"),
            p95=("value", lambda values: values.quantile(0.95)),
            last=("value", "last"),
            sample_count=("value", "count"),
        )
        .reset_index()
    )

    actual = processed_df[
        GROUP_COLUMNS
        + ["max", "mean", "p95", "last", "sample_count"]
    ].copy()

    comparison = expected.merge(
        actual,
        on=GROUP_COLUMNS,
        how="outer",
        suffixes=("_expected", "_actual"),
        indicator=True,
    )

    if not (comparison["_merge"] == "both").all():
        fail("Group hasil statistik tidak sama dengan data archive.")

    numeric_columns = ["max", "mean", "p95", "last"]

    for column in numeric_columns:
        if not np.allclose(
            comparison[f"{column}_expected"],
            comparison[f"{column}_actual"],
            rtol=1e-7,
            atol=1e-7,
            equal_nan=True,
        ):
            fail(f"Validasi statistik gagal pada kolom {column}.")

    if not (
        comparison["sample_count_expected"]
        == comparison["sample_count_actual"]
    ).all():
        fail("Validasi sample_count gagal.")

    print("MAX validation         : PASSED")
    print("MEAN validation        : PASSED")
    print("P95 validation         : PASSED")
    print("LAST validation        : PASSED")
    print("SAMPLE COUNT validation: PASSED")


# ============================================================
# APPLY THRESHOLD
# ============================================================

def apply_memory_threshold(processed_df, thresholds):
    section("6. APPLY MEMORY THRESHOLD")

    memory_config = thresholds["global"]["memory"]

    print("Metric for status :", memory_config["metric_for_status"])
    print("Warning threshold :", memory_config["warning"])
    print("Critical threshold:", memory_config["critical"])

    result = apply_thresholds(
        df=processed_df,
        thresholds=thresholds,
    )

    print("\nSTATUS SUMMARY")

    print(
        result["status"]
        .value_counts(dropna=False)
        .to_string()
    )

    return result


# ============================================================
# VALIDATE REPORT DATAFRAME
# ============================================================

def validate_report_dataframe(df):
    section("7. VALIDATE REPORT DATAFRAME")

    missing_columns = [
        column
        for column in OUTPUT_COLUMNS
        if column not in df.columns
    ]

    if missing_columns:
        fail(f"Kolom output report tidak lengkap: {missing_columns}")

    if df.empty:
        fail("DataFrame report kosong.")

    if df.duplicated(["hostname", "resource", "metric"]).any():
        fail("Ditemukan group hostname/resource/metric duplikat.")

    print("Required columns : PASSED")
    print("Duplicate groups : NONE")
    print(f"Report rows      : {len(df)}")


# ============================================================
# EXPORT AND VERIFY EXCEL
# ============================================================

def export_and_verify(
    df,
    devices,
    site,
    reporting_config,
    thresholds,
    year,
    month,
):
    section("8. GENERATE EXCEL REPORT")

    period = {
        "label": f"{year}-{month:02d}"
    }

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

    if not output_path:
        fail("Excel generator tidak mengembalikan output path.")

    output_path = Path(output_path)

    if not output_path.is_absolute():
        output_path = BASE_DIR / output_path

    if not output_path.exists():
        fail(f"File Excel tidak ditemukan: {output_path}")

    if output_path.stat().st_size == 0:
        fail("File Excel kosong.")

    print(f"Excel output : {output_path}")
    print(f"File size    : {output_path.stat().st_size:,} bytes")

    section("9. VERIFY EXCEL OUTPUT")

    workbook = load_workbook(
        output_path,
        data_only=True,
        read_only=True,
    )

    expected_sheets = [
        "02 - Device Overview",
        "03 - Resource Details",
    ]

    actual_sheets = workbook.sheetnames

    print("Sheets:", actual_sheets)

    for sheet in expected_sheets:
        if sheet not in actual_sheets:
            fail(f"Sheet tidak ditemukan: {sheet}")

    overview = workbook["02 - Device Overview"]
    details = workbook["03 - Resource Details"]

    if overview.max_row < 4:
        fail("Device Overview tidak memiliki data yang cukup.")

    if details.max_row < 5:
        fail("Resource Details tidak memiliki data yang cukup.")

    print("Device Overview : PASSED")
    print("Resource Details: PASSED")
    print("Workbook readable: YES")

    workbook.close()

    return output_path


# ============================================================
# MAIN
# ============================================================

def main():
    parser = argparse.ArgumentParser(
        description="Consolidated Memory Parquet Report Test"
    )

    parser.add_argument(
        "--bulan",
        type=int,
        default=11,
        help="Bulan archive (default: 11)",
    )

    parser.add_argument(
        "--tahun",
        type=int,
        default=2026,
        help="Tahun archive (default: 2026)",
    )

    args = parser.parse_args()

    year = args.tahun
    month = args.bulan

    if month < 1 or month > 12:
        fail("Bulan harus antara 1 sampai 12.")

    section("NETWORK RESOURCE REPORT - MEMORY")
    print(f"Site   : {SITE_ID}")
    print(f"Period : {year}-{month:02d}")
    print(f"Vendors: {', '.join(sorted(EXPECTED_VENDORS))}")

    # Load configuration.
    loader = ConfigLoader(base_dir=BASE_DIR)
    config = loader.load_all()

    site = config["sites"][SITE_ID]
    thresholds = config["thresholds"]
    reporting_config = config["reporting"]

    # Read archive.
    source_df = read_monthly_parquet(year, month)

    # Validate vendor and metric.
    validate_vendor_metrics(source_df)

    # Resolve device configuration.
    devices = resolve_devices(source_df, loader)

    # Process statistics.
    processed_df = process_memory(source_df)

    # Validate calculations independently.
    validate_monthly_statistics(source_df, processed_df)

    # Apply thresholds.
    report_df = apply_memory_threshold(
        processed_df,
        thresholds,
    )

    # Validate final report structure.
    validate_report_dataframe(report_df)

    # Generate and verify Excel.
    output_path = export_and_verify(
        df=report_df,
        devices=devices,
        site=site,
        reporting_config=reporting_config,
        thresholds=thresholds,
        year=year,
        month=month,
    )

    section("MEMORY REPORT TEST COMPLETED")
    print("Result : SUCCESS")
    print(f"Output : {output_path}")


if __name__ == "__main__":
    try:
        main()
    except Exception as exc:
        print(f"\nFAILED: {exc}")
        sys.exit(1)
