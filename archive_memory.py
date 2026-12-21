
import argparse
import calendar
import uuid
from datetime import date, datetime, timezone
from zoneinfo import ZoneInfo

import pandas as pd

from config_loader import ConfigLoader
from collectors.influx_collector import (
    INFLUX_BUCKET,
    collect_juniper_memory_raw,
    collect_juniper_memory,
    collect_f5_memory_raw,
    collect_f5_memory,
    collect_paloalto_memory_raw,
    collect_paloalto_memory,
)
from utils.time_utils import get_daily_period, format_utc

from archive.archive_writer import ArchiveWriter
from archive.archive_manifest import ArchiveManifest


# ============================================================
# GLOBAL CONFIGURATION
# ============================================================

SITE = "site_a"
ARCHIVE_ROOT = "data_archive"
TIMEZONE_NAME = "Asia/Jakarta"
LOCAL_TZ = ZoneInfo(TIMEZONE_NAME)

RESOURCE = "memory"

VENDORS = ("juniper", "f5", "paloalto")

TRANSFORM_VERSIONS = {
    "juniper": "juniper-memory-v1",
    "f5": "f5-memory-v1",
    "paloalto": "paloalto-memory-v1",
}

JUNIPER_DEFAULT_ROLES = ("fpc", "re")
JUNIPER_VALID_ROLES = {"fpc", "re"}

F5_METRIC_MAPPING = {
    "other": "Other",
    "tmm": "TMM",
}

PALOALTO_METRIC_MAPPING = {
    "dp": "DP",
    "mp": "Management",
}


# ============================================================
# CLI
# ============================================================

def parse_args():
    parser = argparse.ArgumentParser(
        description="Collect and archive Memory for Juniper, F5, and Palo Alto."
    )

    parser.add_argument(
        "--bulan",
        type=int,
        required=True,
        help="Bulan collection, 1-12.",
    )

    parser.add_argument(
        "--tahun",
        type=int,
        required=True,
        help="Tahun collection.",
    )

    args = parser.parse_args()

    if not 1 <= args.bulan <= 12:
        parser.error("--bulan harus berada antara 1 dan 12.")

    if args.tahun < 1:
        parser.error("--tahun harus lebih besar dari 0.")

    return args


# ============================================================
# CONFIGURATION
# ============================================================

def load_devices():
    config_loader = ConfigLoader()
    loaded_config = config_loader.load_all()

    all_devices = config_loader.get_site_devices(SITE)

    devices_by_vendor = {
        vendor: [
            device
            for device in all_devices
            if device["vendor"].lower() == vendor
        ]
        for vendor in VENDORS
    }

    for vendor, devices in devices_by_vendor.items():
        if not devices:
            raise ValueError(
                f"Tidak ditemukan perangkat {vendor} pada site {SITE}."
            )

    custom_metrics = (
        loaded_config["site_configs"][SITE]["custom_metrics"]
    )

    custom_juniper_memory = {
        item["hostname"]: item
        for item in custom_metrics
        if item["vendor"].lower() == "juniper"
        and item["resource"].lower() == "memory"
    }

    return devices_by_vendor, custom_juniper_memory


def get_juniper_roles(hostname, custom_juniper_memory):
    custom_config = custom_juniper_memory.get(hostname)

    if custom_config:
        roles = tuple(
            role.lower()
            for role in custom_config["metrics"].keys()
        )
    else:
        roles = JUNIPER_DEFAULT_ROLES

    invalid_roles = set(roles) - JUNIPER_VALID_ROLES

    if invalid_roles:
        raise ValueError(
            f"Role Juniper Memory tidak valid untuk {hostname}: "
            f"{sorted(invalid_roles)}"
        )

    if not roles:
        raise ValueError(
            f"Tidak ada role Memory yang dikonfigurasi untuk {hostname}."
        )

    return roles


# ============================================================
# DATA PREPARATION
# ============================================================

def prepare_raw(
    df,
    vendor,
    hostname,
    run_id,
    collected_at,
):
    if not isinstance(df, pd.DataFrame):
        raise TypeError(
            f"Raw collector {vendor}/{hostname} tidak menghasilkan DataFrame."
        )

    if df.empty:
        raise ValueError(
            f"Raw data kosong untuk {vendor}/{hostname}."
        )

    required_columns = [
        "timestamp",
        "hostname",
        "measurement",
        "field",
        "value",
        "tags_json",
    ]

    missing = [
        column
        for column in required_columns
        if column not in df.columns
    ]

    if missing:
        raise ValueError(
            f"Kolom Raw tidak lengkap untuk {vendor}/{hostname}: {missing}"
        )

    result = df.copy()

    result["timestamp"] = pd.to_datetime(
        result["timestamp"],
        utc=True,
        errors="raise",
    )

    result["value"] = pd.to_numeric(
        result["value"],
        errors="raise",
    )

    result["site"] = SITE
    result["vendor"] = vendor
    result["resource"] = RESOURCE
    result["source_bucket"] = INFLUX_BUCKET
    result["collection_run_id"] = run_id
    result["collected_at"] = collected_at

    return result[
        [
            "timestamp",
            "site",
            "hostname",
            "vendor",
            "resource",
            "measurement",
            "field",
            "value",
            "tags_json",
            "source_bucket",
            "collection_run_id",
            "collected_at",
        ]
    ]


def prepare_processed(
    df,
    vendor,
    hostname,
    metric,
    run_id,
):
    if not isinstance(df, pd.DataFrame):
        raise TypeError(
            f"Processed collector {vendor}/{hostname}/{metric} "
            "tidak menghasilkan DataFrame."
        )

    if df.empty:
        raise ValueError(
            f"Processed data kosong: {vendor}/{hostname}/{metric}."
        )

    required_columns = [
        "timestamp",
        "hostname",
        "memory_usage",
    ]

    missing = [
        column
        for column in required_columns
        if column not in df.columns
    ]

    if missing:
        raise ValueError(
            f"Kolom Processed tidak lengkap "
            f"untuk {vendor}/{hostname}/{metric}: {missing}"
        )

    result = df.copy()

    result = result.rename(
        columns={"memory_usage": "value"}
    )

    result["timestamp"] = pd.to_datetime(
        result["timestamp"],
        utc=True,
        errors="raise",
    )

    result["value"] = pd.to_numeric(
        result["value"],
        errors="raise",
    )

    result["site"] = SITE
    result["vendor"] = vendor
    result["resource"] = RESOURCE
    result["metric"] = metric
    result["partition"] = None
    result["collection_run_id"] = run_id
    result["transform_version"] = TRANSFORM_VERSIONS[vendor]

    return result[
        [
            "timestamp",
            "site",
            "hostname",
            "vendor",
            "resource",
            "metric",
            "value",
            "partition",
            "collection_run_id",
            "transform_version",
        ]
    ]


# ============================================================
# JUNIPER COLLECTOR
# ============================================================

def collect_juniper_device(
    device,
    start,
    stop,
    run_id,
    collected_at,
    custom_juniper_memory,
):
    hostname = device["hostname"]

    roles = get_juniper_roles(
        hostname,
        custom_juniper_memory,
    )

    raw_frames = []
    processed_frames = []

    for role in roles:
        raw_df = collect_juniper_memory_raw(
            hostname=hostname,
            start=start,
            stop=stop,
            role=role,
        )

        raw_frames.append(
            prepare_raw(
                raw_df,
                "juniper",
                hostname,
                run_id,
                collected_at,
            )
        )

        processed_df, _ = collect_juniper_memory(
            hostname=hostname,
            start=start,
            stop=stop,
            role=role,
        )

        processed_frames.append(
            prepare_processed(
                processed_df,
                "juniper",
                hostname,
                role.upper(),
                run_id,
            )
        )

    return raw_frames, processed_frames


# ============================================================
# F5 COLLECTOR
# ============================================================

def collect_f5_device(
    device,
    start,
    stop,
    run_id,
    collected_at,
):
    hostname = device["hostname"]

    raw_df = collect_f5_memory_raw(
        hostname=hostname,
        start=start,
        stop=stop,
    )

    raw_frames = [
        prepare_raw(
            raw_df,
            "f5",
            hostname,
            run_id,
            collected_at,
        )
    ]

    metric_results = collect_f5_memory(
        hostname=hostname,
        start=start,
        stop=stop,
    )

    processed_frames = []

    for metric_key, metric_name in F5_METRIC_MAPPING.items():
        processed_df = metric_results[metric_key]

        # F5 mempertahankan perilaku collector sebelumnya:
        # salah satu metric boleh kosong selama metric lainnya tersedia.
        if processed_df.empty:
            print(
                f"    {hostname} | {metric_name}: "
                "tidak ada data lengkap, metric dilewati."
            )
            continue

        processed_frames.append(
            prepare_processed(
                processed_df,
                "f5",
                hostname,
                metric_name,
                run_id,
            )
        )

    if not processed_frames:
        raise ValueError(
            f"F5 {hostname}: Other dan TMM sama-sama kosong."
        )

    return raw_frames, processed_frames


# ============================================================
# PALO ALTO COLLECTOR
# ============================================================

def collect_paloalto_device(
    device,
    start,
    stop,
    run_id,
    collected_at,
):
    hostname = device["hostname"]

    raw_df = collect_paloalto_memory_raw(
        hostname=hostname,
        start=start,
        stop=stop,
    )

    raw_frames = [
        prepare_raw(
            raw_df,
            "paloalto",
            hostname,
            run_id,
            collected_at,
        )
    ]

    processed_frames = []

    for role, metric_name in PALOALTO_METRIC_MAPPING.items():
        processed_df, _ = collect_paloalto_memory(
            hostname=hostname,
            start=start,
            stop=stop,
            role=role,
        )

        processed_frames.append(
            prepare_processed(
                processed_df,
                "paloalto",
                hostname,
                metric_name,
                run_id,
            )
        )

    return raw_frames, processed_frames


# ============================================================
# DEVICE COLLECTION DISPATCHER
# ============================================================

COLLECTORS = {
    "juniper": collect_juniper_device,
    "f5": collect_f5_device,
    "paloalto": collect_paloalto_device,
}


def collect_all_devices(
    devices_by_vendor,
    custom_juniper_memory,
    start,
    stop,
    run_id,
    collected_at,
):
    raw_frames = []
    processed_frames = []
    device_status = {}

    for vendor in VENDORS:
        devices = devices_by_vendor[vendor]

        print()
        print("=" * 65)
        print(f"COLLECTING {vendor.upper()} MEMORY")
        print("=" * 65)

        for device in devices:
            hostname = device["hostname"]
            device_key = f"{vendor}:{hostname}"

            print(f"\nCollecting {vendor.upper()} | {hostname}")

            status = {
                "vendor": vendor,
                "status": "failed",
                "raw": "failed",
                "processed": "failed",
            }

            try:
                collector = COLLECTORS[vendor]

                if vendor == "juniper":
                    device_raw, device_processed = collector(
                        device,
                        start,
                        stop,
                        run_id,
                        collected_at,
                        custom_juniper_memory,
                    )
                else:
                    device_raw, device_processed = collector(
                        device,
                        start,
                        stop,
                        run_id,
                        collected_at,
                    )

                if not device_raw:
                    raise ValueError("Tidak ada Raw DataFrame.")

                if not device_processed:
                    raise ValueError("Tidak ada Processed DataFrame.")

                # Staging per device:
                # data baru dimasukkan ke hasil gabungan jika seluruh
                # proses device tersebut berhasil.
                raw_frames.extend(device_raw)
                processed_frames.extend(device_processed)

                status.update(
                    {
                        "status": "complete",
                        "raw": "complete",
                        "processed": "complete",
                    }
                )

                print(
                    f"  SUCCESS | Raw rows: "
                    f"{sum(len(df) for df in device_raw)} | "
                    f"Processed rows: "
                    f"{sum(len(df) for df in device_processed)}"
                )

            except Exception as exc:
                status["error"] = repr(exc)

                print(f"  FAILED: {repr(exc)}")

            device_status[device_key] = status

    return raw_frames, processed_frames, device_status


# ============================================================
# DAILY ARCHIVE
# ============================================================

def archive_daily(
    current_date,
    devices_by_vendor,
    custom_juniper_memory,
    writer,
    manifest,
):
    run_id = str(uuid.uuid4())
    collected_at = datetime.now(timezone.utc)

    started_at = collected_at.isoformat()

    start_dt, stop_dt = get_daily_period(current_date)

    start = format_utc(start_dt)
    stop = format_utc(stop_dt)

    print()
    print("#" * 75)
    print(f"MEMORY COLLECTION DATE : {current_date}")
    print(f"TIMEZONE               : {TIMEZONE_NAME}")
    print(f"START                  : {start}")
    print(f"STOP                   : {stop}")
    print(f"COLLECTION RUN ID      : {run_id}")
    print("#" * 75)

    raw_frames, processed_frames, device_status = collect_all_devices(
        devices_by_vendor=devices_by_vendor,
        custom_juniper_memory=custom_juniper_memory,
        start=start,
        stop=stop,
        run_id=run_id,
        collected_at=collected_at,
    )

    total_devices = len(device_status)

    failed_devices = [
        hostname
        for hostname, status in device_status.items()
        if status["status"] != "complete"
    ]

    successful_devices = total_devices - len(failed_devices)

    archive_results = {}

    # --------------------------------------------------------
    # Do not commit partial daily collection.
    # --------------------------------------------------------

    if failed_devices:
        print()
        print("DAILY ARCHIVE SKIPPED")
        print(f"Successful devices : {successful_devices}")
        print(f"Failed devices     : {len(failed_devices)}")

        for hostname in failed_devices:
            print(
                f"  FAILED: {hostname} | "
                f"{device_status[hostname].get('error', 'Unknown error')}"
            )

        daily_status = "failed"

    else:
        if not raw_frames or not processed_frames:
            raise ValueError(
                f"{current_date}: Raw atau Processed data kosong."
            )

        raw_combined = pd.concat(
            raw_frames,
            ignore_index=True,
        )

        processed_combined = pd.concat(
            processed_frames,
            ignore_index=True,
        )

        # ----------------------------------------------------
        # Final consistency checks
        # ----------------------------------------------------

        expected_vendors = set(VENDORS)

        raw_vendors = set(raw_combined["vendor"].unique())
        processed_vendors = set(processed_combined["vendor"].unique())

        if raw_vendors != expected_vendors:
            raise ValueError(
                f"Raw vendor tidak lengkap: {raw_vendors}"
            )

        if processed_vendors != expected_vendors:
            raise ValueError(
                f"Processed vendor tidak lengkap: {processed_vendors}"
            )

        print()
        print("=" * 65)
        print("COMBINED MEMORY DATA")
        print("=" * 65)

        print(f"Raw rows       : {len(raw_combined)}")
        print(f"Processed rows : {len(processed_combined)}")

        print("\nRaw vendor distribution:")
        print(raw_combined["vendor"].value_counts().to_string())

        print("\nProcessed vendor/metric distribution:")
        print(
            processed_combined
            .groupby(["vendor", "metric"])
            .size()
            .to_string()
        )

        # ----------------------------------------------------
        # Write one shared Raw and Processed archive.
        # ----------------------------------------------------

        print()
        print("WRITING RAW ARCHIVE...")

        raw_result = writer.write_raw(
            df=raw_combined,
            site=SITE,
            resource=RESOURCE,
        )

        print("WRITING PROCESSED ARCHIVE...")

        processed_result = writer.write_processed(
            df=processed_combined,
            site=SITE,
            resource=RESOURCE,
        )

        archive_results = {
            "raw": raw_result,
            "processed": processed_result,
        }

        daily_status = "complete"

        print()
        print("DAILY ARCHIVE COMPLETED")
        print(f"Raw rows       : {len(raw_combined)}")
        print(f"Processed rows : {len(processed_combined)}")

    # --------------------------------------------------------
    # Record one manifest run for all vendors.
    # --------------------------------------------------------

    completed_at = datetime.now(timezone.utc).isoformat()

    manifest.record_run(
        site=SITE,
        period_date=current_date.isoformat(),
        run_id=run_id,
        started_at=started_at,
        completed_at=completed_at,
        status=daily_status,
        resources={
            "memory": {
                "status": daily_status,
                "devices": device_status,
            }
        },
        archive_results=archive_results,
    )

    print()
    print("=" * 65)
    print(f"DAILY SUMMARY: {current_date}")
    print("=" * 65)
    print(f"Total devices   : {total_devices}")
    print(f"Success         : {successful_devices}")
    print(f"Failed          : {len(failed_devices)}")
    print(f"Daily status    : {daily_status}")

    return {
        "date": current_date.isoformat(),
        "status": daily_status,
        "total_devices": total_devices,
        "success": successful_devices,
        "failed": len(failed_devices),
    }


# ============================================================
# MAIN
# ============================================================

def main():
    args = parse_args()

    year = args.tahun
    month = args.bulan

    start_date = date(year, month, 1)

    last_day = calendar.monthrange(year, month)[1]
    end_date = date(year, month, last_day)

    print("=" * 75)
    print("NETWORK RESOURCE REPORT - MEMORY ARCHIVE")
    print("=" * 75)
    print(f"Site       : {SITE}")
    print(f"Vendors    : {', '.join(VENDORS)}")
    print(f"Period     : {start_date} s.d. {end_date}")
    print(f"Timezone   : {TIMEZONE_NAME}")
    print(f"Archive    : {ARCHIVE_ROOT}")
    print("=" * 75)

    devices_by_vendor, custom_juniper_memory = load_devices()

    print("\nDEVICE INVENTORY")

    for vendor in VENDORS:
        devices = devices_by_vendor[vendor]
        print(f"{vendor.upper():10}: {len(devices)} devices")

    writer = ArchiveWriter(
        root=ARCHIVE_ROOT,
        timezone=TIMEZONE_NAME,
    )

    manifest = ArchiveManifest(
        root=ARCHIVE_ROOT,
        timezone_name=TIMEZONE_NAME,
    )

    daily_results = []

    current_date = start_date

    while current_date <= end_date:
        result = archive_daily(
            current_date=current_date,
            devices_by_vendor=devices_by_vendor,
            custom_juniper_memory=custom_juniper_memory,
            writer=writer,
            manifest=manifest,
        )

        daily_results.append(result)

        current_date += pd.Timedelta(days=1).to_pytimedelta()

    # --------------------------------------------------------
    # Monthly summary
    # --------------------------------------------------------

    summary_df = pd.DataFrame(daily_results)

    print()
    print("#" * 75)
    print("MONTHLY MEMORY ARCHIVE SUMMARY")
    print("#" * 75)

    print(summary_df.to_string(index=False))

    complete_days = int(
        (summary_df["status"] == "complete").sum()
    )

    failed_days = int(
        (summary_df["status"] == "failed").sum()
    )

    print()
    print(f"Total days    : {len(summary_df)}")
    print(f"Complete days : {complete_days}")
    print(f"Failed days   : {failed_days}")

    print()
    print("MEMORY ARCHIVE PROCESS FINISHED.")


if __name__ == "__main__":
    main()
