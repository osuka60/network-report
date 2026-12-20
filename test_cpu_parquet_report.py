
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
RESOURCE = "cpu"

SUPPORTED_VENDORS = {
    "f5",
    "juniper",
    "paloalto",
}

ARCHIVE_BASE_DIR = (
    BASE_DIR / "data_archive" / "processed" / SITE_ID
)

OUTPUT_DIR = (
    BASE_DIR / "reports" / "test_cpu_parquet"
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
        description="Offline CPU Parquet to Excel Report."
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
    print("Resource   :", RESOURCE)
    print("Vendors    :", ", ".join(sorted(SUPPORTED_VENDORS)))

    return config, site


def read_monthly_parquet(year, month, reporting_config):
    section("2. READ MONTHLY PROCESSED CPU PARQUET")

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
        month_dir / f"{day:02d}_cpu.parquet"
        for day in range(1, total_days + 1)
    ]

    available_files = [
        path for path in expected_files if path.exists()
    ]

    missing_files = [
        path.name for path in expected_files if not path.exists()
    ]

    if not available_files:
        fail("Tidak ditemukan file Parquet CPU untuk bulan tersebut.")

    print("Archive directory :", month_dir)
    print("Periode            :", f"{year}-{month:02d}")
    print("Jumlah hari        :", total_days)
    print("File ditemukan     :", len(available_files))
    print("File tidak ada     :", len(missing_files))

    if missing_files:
        print("\nPERINGATAN: File harian tidak ditemukan:")

        for filename in missing_files:
            print("-", filename)

    required_columns = {
        "timestamp",
        "hostname",
        "vendor",
        "resource",
        "metric",
        "value",
    }

    frames = []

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

    # Normalisasi identitas vendor dan resource.
    df["vendor"] = (
        df["vendor"].astype(str).str.strip().str.lower()
    )

    df["resource"] = (
        df["resource"].astype(str).str.strip().str.lower()
    )

    vendors = set(df["vendor"].unique())
    resources = set(df["resource"].unique())

    unknown_vendors = vendors - SUPPORTED_VENDORS

    if unknown_vendors:
        fail(f"Vendor tidak dikenal: {sorted(unknown_vendors)}")

    if resources != {RESOURCE}:
        fail(f"Resource tidak sesuai: {sorted(resources)}")

    if df["hostname"].isna().any():
        fail("Terdapat hostname kosong.")

    if df["metric"].isna().any():
        fail("Terdapat metric kosong.")

    df["hostname"] = df["hostname"].astype(str)
    df["metric"] = df["metric"].astype(str)

    timestamps = pd.to_datetime(
        df["timestamp"],
        utc=True,
        errors="coerce",
    )

    if timestamps.isna().any():
        fail("Terdapat timestamp tidak valid.")

    df["timestamp"] = timestamps

    df["value"] = pd.to_numeric(
        df["value"],
        errors="coerce",
    )

    if df["value"].isna().any():
        fail("Terdapat nilai CPU yang kosong atau tidak valid.")

    # Validasi batas periode menggunakan timezone reporting.
    timezone = reporting_config["timezone"]

    period_start = pd.Timestamp(
        year=year,
        month=month,
        day=1,
        tz=timezone,
    ).tz_convert("UTC")

    if month == 12:
        next_year = year + 1
        next_month = 1
    else:
        next_year = year
        next_month = month + 1

    period_stop = pd.Timestamp(
        year=next_year,
        month=next_month,
        day=1,
        tz=timezone,
    ).tz_convert("UTC")

    invalid_period = (
        (df["timestamp"] < period_start)
        | (df["timestamp"] >= period_stop)
    )

    if invalid_period.any():
        invalid_rows = df.loc[
            invalid_period,
            ["hostname", "metric", "timestamp"],
        ]

        print("\nTimestamp di luar periode:")
        print(invalid_rows.head(20).to_string(index=False))

        fail(
            f"Terdapat {invalid_period.sum()} baris "
            "di luar periode laporan."
        )

    print("\n" + "-" * 70)
    print("MONTHLY CPU PARQUET SUMMARY")
    print("-" * 70)

    print("Total rows       :", len(df))
    print("Total files read :", len(frames))
    print("Total hostnames  :", df["hostname"].nunique())
    print("Vendors          :", sorted(vendors))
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

    print("\nRows per vendor:")
    print(df["vendor"].value_counts().to_string())

    print("\nRows per metric:")
    print(df["metric"].value_counts().to_string())

    return df, missing_files


def resolve_devices(config, df):
    section("3. RESOLVE DEVICES")

    configured_devices = [
        device
        for device in config["active_devices"]
        if device.get("site_id") == SITE_ID
    ]

    parquet_hostnames = set(
        df["hostname"].astype(str).unique()
    )

    device_map = {}

    for device in configured_devices:
        hostname = str(device["hostname"])

        if hostname in device_map:
            fail(f"Hostname duplikat pada konfigurasi: {hostname}")

        device_map[hostname] = device

    missing_devices = parquet_hostnames - set(device_map)

    if missing_devices:
        fail(
            "Hostname Parquet tidak ditemukan pada konfigurasi "
            f"site/vendor: {sorted(missing_devices)}"
        )

    devices = [
        device_map[hostname]
        for hostname in sorted(parquet_hostnames)
    ]

    # Pastikan vendor konfigurasi sesuai dengan vendor Parquet.
    parquet_vendor_map = (
        df[["hostname", "vendor"]]
        .drop_duplicates()
    )

    for row in parquet_vendor_map.itertuples(index=False):
        configured_vendor = str(
            device_map[row.hostname].get("vendor", "")
        ).lower()

        if configured_vendor != row.vendor:
            fail(
                f"Vendor tidak sesuai untuk {row.hostname}: "
                f"config={configured_vendor}, parquet={row.vendor}"
            )

    if not devices:
        fail("Tidak ada perangkat yang cocok.")

    print("Configured devices matched:", len(devices))

    print("\nDevices per vendor:")

    for vendor in sorted(SUPPORTED_VENDORS):
        vendor_devices = [
            device for device in devices
            if str(device["vendor"]).lower() == vendor
        ]

        print(f"{vendor.upper():10s}: {len(vendor_devices)}")

    return devices


def process_cpu(df):
    section("4. PROCESS MONTHLY CPU STATISTICS")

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


def apply_cpu_threshold(processed, thresholds):
    section("5. APPLY MONTHLY CPU THRESHOLD")

    cpu_config = thresholds["global"]["cpu"]

    print("Metric for status:", cpu_config["metric_for_status"])
    print("Warning          :", cpu_config["warning"])
    print("Critical         :", cpu_config["critical"])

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
    section("7. EXPORT MONTHLY CPU EXCEL")

    output_path = generate_excel_report(
        df=df,
        site=site,
        devices=devices,
        period=period,
        reporting_config=reporting_config,
        threshold_config=thresholds,
        output_dir=OUTPUT_DIR,
        resources=("CPU",),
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
        workbook.close()

        fail(
            f"Sheet tidak sesuai. "
            f"Expected={expected_sheets}, Actual={actual_sheets}"
        )

    details = workbook["03 - Resource Details"]

    if details.max_row < 5:
        workbook.close()
        fail("Sheet Resource Details tidak berisi data.")

    overview = workbook["02 - Device Overview"]

    if overview.max_row < 4:
        workbook.close()
        fail("Sheet Device Overview tidak berisi data.")

    workbook.close()

    print("Workbook readable       : YES")
    print("Device Overview         : PASSED")
    print("Resource Details        : PASSED")
    print("Excel verification      : PASSED")


def main():
    args = parse_arguments()

    year = args.tahun
    month = args.bulan

    period = {
        "label": f"{year}-{month:02d}",
    }

    section("MONTHLY CPU PARQUET TO EXCEL REPORT")

    print("Mode       : OFFLINE")
    print("InfluxDB   : NOT USED")
    print("Collector  : NOT USED")
    print("Site       :", SITE_ID)
    print("Period     :", period["label"])

    config, site = load_project_config()

    parquet_df, missing_files = read_monthly_parquet(
        year=year,
        month=month,
        reporting_config=config["reporting"],
    )

    devices = resolve_devices(
        config=config,
        df=parquet_df,
    )

    processed = process_cpu(parquet_df)

    thresholded = apply_cpu_threshold(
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

    section("MONTHLY CPU REPORT COMPLETED SUCCESSFULLY")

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
