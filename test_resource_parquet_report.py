"""
Combined CPU and Memory Parquet Report.

Input:
    data_archive/processed/site_a/YYYY/MM/cpu/DD_cpu.parquet
    data_archive/processed/site_a/YYYY/MM/memory/DD_mem.parquet

Output:
    reports/test_resource_parquet/

The existing CPU and Memory report modules are reused for their
archive readers, processors, threshold processors, and validations.
"""

import argparse
import calendar
import sys
from pathlib import Path

import pandas as pd
from openpyxl import load_workbook

import test_cpu_parquet_report as cpu_report
import test_memory_parquet_report as memory_report

from config_loader import ConfigLoader
from generators.excel_generator import (
    OUTPUT_COLUMNS,
    generate_excel_report,
)


BASE_DIR = Path(__file__).resolve().parent
SITE_ID = "site_a"
OUTPUT_DIR = BASE_DIR / "reports" / "test_resource_parquet"

EXPECTED_SHEETS = [
    "02 - Device Overview",
    "03 - CPU Details",
    "04 - Memory Details",
]


def section(title):
    print()
    print("=" * 70)
    print(title)
    print("=" * 70)


def fail(message):
    raise RuntimeError(message)


def parse_arguments():
    parser = argparse.ArgumentParser(
        description="Combined CPU and Memory Parquet to Excel Report."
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
    print("Resources  : CPU, MEMORY")

    return config, site, loader


def read_monthly_memory_archive(year, month):
    """
    Membaca Processed Memory Parquet tanpa mewajibkan semua vendor hadir.

    Validasi struktur archive, tipe data, resource, dan identitas tetap
    mengikuti aturan test_memory_parquet_report.py. Vendor yang seluruh
    perangkatnya offline boleh tidak muncul pada periode tersebut.
    """
    section("7. READ MONTHLY PROCESSED MEMORY ARCHIVE")

    archive_dir = (
        memory_report.ARCHIVE_ROOT
        / str(year)
        / f"{month:02d}"
        / memory_report.RESOURCE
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
            for column in memory_report.REQUIRED_ARCHIVE_COLUMNS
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
        fail("Ditemukan timestamp Memory tidak valid.")

    if df["value"].isna().any():
        fail("Ditemukan value Memory kosong atau bukan numerik.")

    if (df["hostname"] == "").any():
        fail("Ditemukan hostname Memory kosong.")

    if (df["metric"] == "").any():
        fail("Ditemukan metric Memory kosong.")

    actual_vendors = set(df["vendor"].unique())
    unknown_vendors = actual_vendors - set(memory_report.EXPECTED_VENDORS)
    if unknown_vendors:
        fail(
            "Vendor Memory tidak dikenal: "
            f"{sorted(unknown_vendors)}"
        )

    if set(df["resource"].unique()) != {memory_report.RESOURCE}:
        fail(
            "Resource archive Memory tidak sesuai. "
            f"Ditemukan: {sorted(df['resource'].unique())}"
        )

    print(f"\nTotal calendar days : {total_days}")
    print(f"Available files     : {len(daily_frames)}")
    print(f"Missing files       : {len(missing_files)}")
    print(f"Total rows          : {len(df):,}")
    print(f"Unique hostnames    : {df['hostname'].nunique()}")
    print(f"Vendors present     : {sorted(actual_vendors)}")

    if missing_files:
        print(f"Missing daily files : {len(missing_files)}")

    return df


def validate_memory_vendor_metrics(df):
    """
    Validasi metric Memory untuk vendor yang benar-benar memiliki data.

    Vendor yang seluruh perangkatnya tidak memiliki sampel pada periode
    tersebut dilewati. Untuk vendor yang memiliki data, pasangan metric
    tetap harus sesuai dengan konfigurasi ekspektasi Memory.
    """
    section("3. VALIDATE MEMORY VENDOR AND METRIC")

    vendor_counts = df.groupby("hostname")["vendor"].nunique()
    duplicate_hostnames = vendor_counts[vendor_counts > 1]

    if not duplicate_hostnames.empty:
        fail(
            "Hostname Memory digunakan oleh lebih dari satu vendor:\n"
            f"{duplicate_hostnames.to_string()}"
        )

    actual_vendors = set(df["vendor"].astype(str).str.lower().unique())
    expected_metrics = memory_report.EXPECTED_METRICS

    unknown_vendors = actual_vendors - set(expected_metrics)
    if unknown_vendors:
        fail(
            f"Vendor Memory tidak dikenal: {sorted(unknown_vendors)}"
        )

    for vendor in sorted(actual_vendors):
        vendor_df = df[df["vendor"].astype(str).str.lower() == vendor]
        actual = set(vendor_df["metric"].astype(str).unique())
        expected = expected_metrics[vendor]

        if actual != expected:
            fail(
                f"Metric Memory tidak sesuai untuk {vendor}. "
                f"Expected={sorted(expected)}, Actual={sorted(actual)}"
            )

        print(
            f"{vendor:<12} "
            f"hostnames={vendor_df['hostname'].nunique():>2} "
            f"metrics={sorted(actual)}"
        )

    missing_vendors = set(expected_metrics) - actual_vendors
    if missing_vendors:
        print(
            "\nWARNING: Vendor berikut tidak memiliki data Memory "
            "pada periode ini (dapat terjadi jika seluruh perangkat "
            "vendor tersebut offline):"
        )
        for vendor in sorted(missing_vendors):
            print("-", vendor)

    print("Memory vendor/metric validation: PASSED")


def merge_device_lists(cpu_devices, memory_devices):
    """
    Gabungkan konfigurasi device dari kedua resource berdasarkan hostname.
    Simpan satu entri per hostname dan pastikan vendor konsisten.
    """
    section("6. MERGE DEVICE CONFIGURATION")

    device_map = {}

    for device in list(cpu_devices) + list(memory_devices):
        hostname = str(device.get("hostname", "")).strip()
        vendor = str(device.get("vendor", "")).strip().lower()

        if not hostname or not vendor:
            fail(f"Konfigurasi device tidak lengkap: {device}")

        if hostname in device_map:
            existing_vendor = (
                str(device_map[hostname].get("vendor", "")).strip().lower()
            )
            if existing_vendor != vendor:
                fail(
                    f"Vendor CPU/Memory tidak konsisten untuk {hostname}: "
                    f"{existing_vendor} vs {vendor}"
                )
            continue

        device_map[hostname] = device

    if not device_map:
        fail("Tidak ada perangkat yang dapat dimasukkan ke laporan.")

    devices = [
        device_map[hostname]
        for hostname in sorted(device_map)
    ]

    print("CPU devices    :", len(cpu_devices))
    print("Memory devices :", len(memory_devices))
    print("Combined       :", len(devices))
    print("Device merge   : PASSED")

    return devices


def validate_combined_report_dataframe(df):
    section("9. VALIDATE COMBINED REPORT DATAFRAME")

    missing_columns = [
        column for column in OUTPUT_COLUMNS if column not in df.columns
    ]
    if missing_columns:
        fail(
            "Kolom output report tidak lengkap: "
            f"{missing_columns}"
        )

    result = df[OUTPUT_COLUMNS].copy()

    if result.empty:
        fail("DataFrame gabungan CPU dan Memory kosong.")

    if result["status"].isna().any():
        fail("Terdapat status kosong pada hasil gabungan.")

    if result["p95"].isna().any():
        fail("Terdapat nilai P95 kosong pada hasil gabungan.")

    duplicate_mask = result.duplicated(
        ["hostname", "resource", "metric"],
        keep=False,
    )
    if duplicate_mask.any():
        duplicates = result.loc[
            duplicate_mask,
            ["hostname", "resource", "metric"],
        ]
        fail(
            "Ditemukan group hostname/resource/metric duplikat:\n"
            f"{duplicates.to_string(index=False)}"
        )

    resources = set(result["resource"].astype(str).str.upper())
    if resources != {"CPU", "MEMORY"}:
        fail(
            "Resource hasil gabungan tidak sesuai. "
            f"Ditemukan: {sorted(resources)}"
        )

    print("Required columns : PASSED")
    print("Non-empty data   : PASSED")
    print("Status/P95       : PASSED")
    print("Duplicate groups : NONE")
    print("Resources        : CPU, MEMORY")
    print("Report rows      :", len(result))

    return result


def export_excel(
    df,
    devices,
    site,
    reporting_config,
    thresholds,
    period,
):
    section("10. GENERATE COMBINED EXCEL REPORT")

    output_path = generate_excel_report(
        df=df,
        site=site,
        devices=devices,
        period=period,
        reporting_config=reporting_config,
        threshold_config=thresholds,
        output_dir=OUTPUT_DIR,
        resources=("CPU", "MEMORY"),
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

    print("Excel output :", output_path)
    print("File size    :", f"{output_path.stat().st_size:,} bytes")

    return output_path


def verify_excel(output_path, expected_cpu_rows, expected_memory_rows):
    section("11. VERIFY COMBINED EXCEL OUTPUT")

    workbook = load_workbook(
        output_path,
        read_only=False,
        data_only=True,
    )

    try:
        actual_sheets = workbook.sheetnames
        print("Sheets:", actual_sheets)

        if actual_sheets != EXPECTED_SHEETS:
            fail(
                "Urutan atau nama worksheet tidak sesuai. "
                f"Expected={EXPECTED_SHEETS}, Actual={actual_sheets}"
            )

        overview = workbook["02 - Device Overview"]
        cpu_details = workbook["03 - CPU Details"]
        memory_details = workbook["04 - Memory Details"]

        if overview.max_row < 4:
            fail("Device Overview tidak memiliki data yang cukup.")

        if expected_cpu_rows > 0 and cpu_details.max_row < 5:
            fail("CPU Details tidak memiliki data yang cukup.")

        if expected_memory_rows > 0 and memory_details.max_row < 5:
            fail("Memory Details tidak memiliki data yang cukup.")

        # Pastikan section detail yang benar tampil pada masing-masing sheet.
        cpu_values = {
            str(cell.value)
            for row in cpu_details.iter_rows(
                min_row=1,
                max_row=min(cpu_details.max_row, 5),
                values_only=True,
            )
            for cell in row
            if cell.value is not None
        }
        memory_values = {
            str(cell.value)
            for row in memory_details.iter_rows(
                min_row=1,
                max_row=min(memory_details.max_row, 5),
                values_only=True,
            )
            for cell in row
            if cell.value is not None
        }

        if "CPU Details" not in cpu_values:
            fail("Judul CPU Details tidak ditemukan pada sheet CPU.")

        if "Memory Details" not in memory_values:
            fail("Judul Memory Details tidak ditemukan pada sheet Memory.")

    finally:
        workbook.close()

    print("Workbook readable : YES")
    print("Device Overview   : PASSED")
    print("CPU Details       : PASSED")
    print("Memory Details    : PASSED")
    print("Excel verification: PASSED")


def main():
    args = parse_arguments()
    year = args.tahun
    month = args.bulan
    period = {"label": f"{year}-{month:02d}"}

    section("NETWORK RESOURCE REPORT - CPU AND MEMORY")
    print("Mode       : OFFLINE")
    print("InfluxDB   : NOT USED")
    print("Collector  : NOT USED")
    print("Site       :", SITE_ID)
    print("Period     :", period["label"])

    config, site, loader = load_project_config()
    reporting_config = config["reporting"]
    thresholds = config["thresholds"]

    # --------------------------------------------------------
    # CPU: read, resolve, process, threshold.
    # --------------------------------------------------------
    section("2. READ MONTHLY CPU ARCHIVE")

    cpu_source_df, cpu_missing_files = cpu_report.read_monthly_parquet(
        year=year,
        month=month,
        reporting_config=reporting_config,
    )

    cpu_devices = cpu_report.resolve_devices(
        config=config,
        df=cpu_source_df,
    )

    cpu_processed = cpu_report.process_cpu(cpu_source_df)

    cpu_thresholded = cpu_report.apply_cpu_threshold(
        processed=cpu_processed,
        thresholds=thresholds,
    )

    cpu_report_df = cpu_report.validate_excel_dataframe(
        cpu_thresholded
    )

    # --------------------------------------------------------
    # MEMORY: read, resolve, process, independently validate,
    # and threshold.
    # --------------------------------------------------------
    section("7. READ MONTHLY MEMORY ARCHIVE")

    memory_source_df = read_monthly_memory_archive(
        year=year,
        month=month,
    )

    validate_memory_vendor_metrics(memory_source_df)

    memory_devices = memory_report.resolve_devices(
        df=memory_source_df,
        loader=loader,
    )

    memory_processed = memory_report.process_memory(
        memory_source_df
    )

    memory_report.validate_monthly_statistics(
        source_df=memory_source_df,
        processed_df=memory_processed,
    )

    memory_thresholded = memory_report.apply_memory_threshold(
        processed_df=memory_processed,
        thresholds=thresholds,
    )

    memory_report.validate_report_dataframe(memory_thresholded)

    # Keep only the agreed output columns for concatenation.
    memory_report_df = memory_thresholded[OUTPUT_COLUMNS].copy()

    # --------------------------------------------------------
    # Combine resource data and device configuration.
    # --------------------------------------------------------
    section("8. COMBINE CPU AND MEMORY")

    combined_df = pd.concat(
        [
            cpu_report_df[OUTPUT_COLUMNS],
            memory_report_df[OUTPUT_COLUMNS],
        ],
        ignore_index=True,
    )

    combined_df = validate_combined_report_dataframe(combined_df)

    devices = merge_device_lists(
        cpu_devices=cpu_devices,
        memory_devices=memory_devices,
    )

    print("\nCombined resource summary:")
    print(
        combined_df.groupby(["resource", "status"])
        .size()
        .unstack(fill_value=0)
        .to_string()
    )

    # --------------------------------------------------------
    # One workbook for both resources.
    # --------------------------------------------------------
    output_path = export_excel(
        df=combined_df,
        devices=devices,
        site=site,
        reporting_config=reporting_config,
        thresholds=thresholds,
        period=period,
    )

    verify_excel(
        output_path=output_path,
        expected_cpu_rows=len(cpu_report_df),
        expected_memory_rows=len(memory_report_df),
    )

    section("NETWORK RESOURCE REPORT COMPLETED SUCCESSFULLY")
    print("Period              :", period["label"])
    print("CPU input rows      :", len(cpu_source_df))
    print("Memory input rows   :", len(memory_source_df))
    print("CPU processed groups:", len(cpu_report_df))
    print("Memory groups       :", len(memory_report_df))
    print("CPU missing files   :", len(cpu_missing_files))
    print("Combined devices    :", len(devices))
    print("Combined report rows:", len(combined_df))
    print("Excel output        :", output_path)


if __name__ == "__main__":
    try:
        main()
    except Exception as exc:
        print()
        print("=" * 70)
        print("REPORT FAILED")
        print("=" * 70)
        print(f"{type(exc).__name__}: {exc}")
        sys.exit(1)
