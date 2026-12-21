import argparse
import calendar
import uuid
from datetime import date, datetime, timezone
from zoneinfo import ZoneInfo

import pandas as pd

from config_loader import ConfigLoader
from collectors.influx_collector import (
    INFLUX_BUCKET,
    collect_paloalto_cpu_raw,
    collect_f5_cpu_raw,
    collect_juniper_cpu_raw,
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

RESOURCE = "cpu"

VENDORS = ("paloalto", "f5", "juniper")

TRANSFORM_VERSIONS = {
    "paloalto": "paloalto-cpu-v2",
    "f5": "f5-cpu-v2",
    "juniper": "juniper-cpu-v2",
}

# ============================================================
# CLI
# ============================================================

def parse_args():
    parser = argparse.ArgumentParser(
        description="Collect and archive CPU for Palo Alto, F5, and Juniper."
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

    parser.add_argument(
        "--tanggal",
        type=int,
        default=None,
        help="Tanggal collection (opsional, 1-31).",
    )

    return parser.parse_args()

# ============================================================
# DEVICE CONFIGURATION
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

    custom_juniper_cpu = {
        item["hostname"]: item
        for item in custom_metrics
        if item["vendor"].lower() == "juniper"
        and item["resource"].lower() == "cpu"
    }

    return (
        devices_by_vendor,
        custom_juniper_cpu,
        loaded_config,
    )

JUNIPER_DEFAULT_ROLES = ("fpc", "re")
JUNIPER_VALID_ROLES = {"fpc", "re"}


def get_juniper_roles(hostname, custom_juniper_cpu):
    custom_config = custom_juniper_cpu.get(hostname)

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
            f"Role Juniper CPU tidak valid untuk {hostname}: "
            f"{sorted(invalid_roles)}"
        )

    if not roles:
        raise ValueError(
            f"Tidak ada role CPU yang dikonfigurasi untuk {hostname}."
        )

    return roles


# ============================================================
# RAW DATA PREPARATION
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
            f"Raw collector {vendor}/{hostname} "
            "tidak menghasilkan DataFrame."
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

    missing_columns = [
        column
        for column in required_columns
        if column not in df.columns
    ]

    if missing_columns:
        raise ValueError(
            f"Kolom Raw tidak lengkap untuk {vendor}/{hostname}: "
            f"{missing_columns}"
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

    columns = [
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

    return result[columns].reset_index(drop=True)

def filter_processed_period(aggregated, start, stop):
    """
    Memastikan timestamp Processed berada dalam periode
    collection [start, stop), menggunakan UTC.
    """

    start_utc = pd.to_datetime(start, utc=True)
    stop_utc = pd.to_datetime(stop, utc=True)

    return aggregated[
        (aggregated.index >= start_utc)
        & (aggregated.index < stop_utc)
    ]


# ============================================================
# PALO ALTO CPU TRANSFORMATION
# ============================================================

def transform_paloalto_cpu(
    raw_df,
    hostname,
    run_id,
    vendor_config,
    aggregation_config,
    start,
    stop,
):
    if raw_df.empty:
        raise ValueError(
            f"Raw Palo Alto CPU kosong: {hostname}"
        )

    cpu_config = vendor_config["cpu"]
    metrics_config = cpu_config["metrics"]

    window = aggregation_config["window"]

    processed_frames = []

    for metric_name, metric_config in metrics_config.items():

        index_config = metric_config["index"]

        if index_config["type"] != "exact":
            raise ValueError(
                f"Index type belum didukung: {index_config['type']}"
            )

        index_value = str(index_config["value"])
        calculation = metric_config["calculation"]

        if calculation != "mean":
            raise ValueError(
                f"Calculation belum didukung: {calculation}"
            )

        role_raw = raw_df[
            raw_df["tags_json"].str.contains(
                f'"{cpu_config["index_tag"]}": "{index_value}"',
                regex=False,
                na=False,
            )
        ].copy()

        if role_raw.empty:
            raise ValueError(
                f"Data CPU {metric_name} tidak ditemukan "
                f"untuk {hostname}."
            )

        series = (
            role_raw
            .groupby("timestamp")["value"]
            .mean()
            .sort_index()
        )

        aggregated = (
            series
            .resample(
                window.replace("m", "min"),
                closed="left",
                label="left",
            )
            .mean()
            .dropna()
        )
        aggregated = filter_processed_period(
            aggregated,
            start,
            stop,
        )

        if aggregated.empty:
            raise ValueError(
                f"Hasil agregasi CPU {metric_name} kosong "
                f"untuk {hostname}."
            )

        metric_label = (
            "Management"
            if metric_name == "management"
            else "DP"
            if metric_name == "data_plane"
            else metric_name.upper()
        )

        processed_frames.append(
            pd.DataFrame({
                "timestamp": aggregated.index,
                "site": SITE,
                "hostname": hostname,
                "vendor": "paloalto",
                "resource": RESOURCE,
                "metric": metric_label,
                "value": aggregated.values,
                "partition": None,
                "collection_run_id": run_id,
                "transform_version": TRANSFORM_VERSIONS["paloalto"],
            })
        )

    return pd.concat(
        processed_frames,
        ignore_index=True,
    )


# ============================================================
# F5 CPU TRANSFORMATION
# ============================================================

def transform_f5_cpu(
    raw_df,
    hostname,
    run_id,
    vendor_config,
    aggregation_config,
    start,
    stop,
):
    if raw_df.empty:
        raise ValueError(
            f"Raw F5 CPU kosong: {hostname}"
        )

    cpu_config = vendor_config["cpu"]
    metrics_config = cpu_config["metrics"]

    index_tag = cpu_config["index_tag"]
    window = aggregation_config["window"]

    processed_frames = []

    for metric_name, metric_config in metrics_config.items():

        index_config = metric_config["index"]

        if index_config["type"] != "regex":
            raise ValueError(
                f"Index type belum didukung: {index_config['type']}"
            )

        pattern = index_config["value"]
        calculation = metric_config["calculation"]

        if calculation != "mean_across_indexes":
            raise ValueError(
                f"Calculation belum didukung: {calculation}"
            )

        index_values = (
            raw_df["tags_json"]
            .str.extract(
                rf'"{index_tag}":\s*"([^"]+)"',
                expand=False,
            )
        )

        mask = index_values.str.match(pattern, na=False)

        metric_raw = raw_df[mask].copy()

        if metric_raw.empty:
            raise ValueError(
                f"Data CPU {metric_name} tidak ditemukan "
                f"untuk {hostname}."
            )

        series = (
            metric_raw
            .groupby("timestamp")["value"]
            .mean()
            .sort_index()
        )

        pandas_window = (
            window[:-1] + "min"
            if window.endswith("m")
            else window
        )

        aggregated = (
            series
            .resample(
                pandas_window,
                closed="left",
                label="left",
            )
            .mean()
            .dropna()
        )
        aggregated = filter_processed_period(
            aggregated,
            start,
            stop,
        )

        if aggregated.empty:
            raise ValueError(
                f"Hasil agregasi CPU {metric_name} kosong "
                f"untuk {hostname}."
            )

        processed_frames.append(
            pd.DataFrame({
                "timestamp": aggregated.index,
                "site": SITE,
                "hostname": hostname,
                "vendor": "f5",
                "resource": RESOURCE,
                "metric": metric_name.title(),
                "value": aggregated.values,
                "partition": None,
                "collection_run_id": run_id,
                "transform_version": TRANSFORM_VERSIONS["f5"],
            })
        )

    return pd.concat(
        processed_frames,
        ignore_index=True,
    )



def transform_juniper_cpu(
    raw_df,
    hostname,
    run_id,
    vendor_config,
    aggregation_config,
    start,
    stop,
    custom_metric=None,
):
    processed_columns = [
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

    if raw_df.empty:
        return pd.DataFrame(columns=processed_columns)

    cpu_config = vendor_config["cpu"]
    global_metrics = cpu_config["metrics"]

    index_tag = cpu_config["index_tag"]
    window = aggregation_config["window"]

    if custom_metric:
        selected_metrics = custom_metric.get("metrics", {})
    else:
        selected_metrics = global_metrics

    if not selected_metrics:
        raise ValueError(
            f"Konfigurasi metric Juniper CPU kosong: {hostname}"
        )

    processed_frames = []

    for metric_name, custom_config in selected_metrics.items():

        if metric_name not in global_metrics:
            raise ValueError(
                f"Metric Juniper CPU tidak dikenal: {metric_name}"
            )

        metric_config = {
            **global_metrics[metric_name],
            **custom_config,
        }

        index_config = metric_config["index"]

        if index_config["type"] != "regex":
            raise ValueError(
                f"Index type belum didukung: {index_config['type']}"
            )

        pattern = index_config["value"]
        calculation = metric_config["calculation"]

        if calculation != "mean_across_indexes":
            raise ValueError(
                f"Calculation belum didukung: {calculation}"
            )

        index_values = (
            raw_df["tags_json"]
            .str.extract(
                rf'"{index_tag}":\s*"([^"]+)"',
                expand=False,
            )
        )

        mask = index_values.str.match(pattern, na=False)
        metric_raw = raw_df[mask].copy()

        # Metric tidak tersedia bukan error.
        if metric_raw.empty:
            continue

        series = (
            metric_raw
            .groupby("timestamp")["value"]
            .mean()
            .sort_index()
        )

        pandas_window = (
            window[:-1] + "min"
            if window.endswith("m")
            else window
        )

        aggregated = (
            series
            .resample(
                pandas_window,
                closed="left",
                label="left",
            )
            .mean()
            .dropna()
        )
        aggregated = filter_processed_period(
            aggregated,
            start,
            stop,
        )

        if aggregated.empty:
            continue

        processed_frames.append(
            pd.DataFrame({
                "timestamp": aggregated.index,
                "site": SITE,
                "hostname": hostname,
                "vendor": "juniper",
                "resource": RESOURCE,
                "metric": metric_name.upper(),
                "value": aggregated.values,
                "partition": None,
                "collection_run_id": run_id,
                "transform_version": TRANSFORM_VERSIONS["juniper"],
            })
        )

    if not processed_frames:
        return pd.DataFrame(columns=processed_columns)

    return pd.concat(
        processed_frames,
        ignore_index=True,
    )


def collect_juniper_device(
    device,
    start,
    stop,
    run_id,
    collected_at,
    custom_juniper_cpu,
    vendor_config,
    aggregation_config,
):
    hostname = device["hostname"]

    roles = get_juniper_roles(
        hostname,
        custom_juniper_cpu,
    )

    raw_frames = []
    available_roles = []

    for role in roles:
        raw_df = collect_juniper_cpu_raw(
            hostname=hostname,
            start=start,
            stop=stop,
            role=role,
        )

        # Query berhasil tetapi tidak ada data.
        if raw_df.empty:
            print(
                f"  NO DATA | {hostname} | "
                f"CPU {role.upper()}"
            )
            continue

        prepared_df = prepare_raw(
            raw_df,
            "juniper",
            hostname,
            run_id,
            collected_at,
        )

        raw_frames.append(prepared_df)
        available_roles.append(role)

    # Tidak ada data pada seluruh role.
    if not raw_frames:
        return [], [], "no_data"

    combined_raw = pd.concat(
        raw_frames,
        ignore_index=True,
    )

    processed_df = transform_juniper_cpu(
        raw_df=combined_raw,
        hostname=hostname,
        run_id=run_id,
        vendor_config=vendor_config,
        aggregation_config=aggregation_config,
        start=start,
        stop=stop,
        custom_metric=custom_juniper_cpu.get(hostname),
    )

    if processed_df.empty:
        raise ValueError(
            f"Juniper CPU {hostname}: "
            "Raw tersedia tetapi Processed kosong."
        )

    if len(available_roles) == len(roles):
        data_status = "complete"
    else:
        data_status = "partial"

    return raw_frames, [processed_df], data_status



def collect_f5_device(
    device,
    start,
    stop,
    run_id,
    collected_at,
    vendor_config,
    aggregation_config,
):
    hostname = device["hostname"]

    raw_df = collect_f5_cpu_raw(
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

    processed_df = transform_f5_cpu(
        raw_df=raw_frames[0],
        hostname=hostname,
        run_id=run_id,
        vendor_config=vendor_config,
        aggregation_config=aggregation_config,
        start=start,
        stop=stop,
    )	

    if processed_df.empty:
        raise ValueError(
            f"F5 CPU {hostname}: Processed data kosong."
        )

    return raw_frames, [processed_df]


def collect_paloalto_device(
    device,
    start,
    stop,
    run_id,
    collected_at,
    vendor_config,
    aggregation_config,
):
    hostname = device["hostname"]

    raw_df = collect_paloalto_cpu_raw(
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

    processed_df = transform_paloalto_cpu(
        raw_df=raw_frames[0],
        hostname=hostname,
        run_id=run_id,
        vendor_config=vendor_config,
        aggregation_config=aggregation_config,
        start=start,
        stop=stop,
    )

    if processed_df.empty:
        raise ValueError(
            f"Palo Alto CPU {hostname}: Processed data kosong."
        )

    processed_frames = [
        processed_df[
            processed_df["metric"] == metric
        ].copy()
        for metric in ("Management", "DP")
    ]

    processed_frames = [
        df for df in processed_frames if not df.empty
    ]

    if not processed_frames:
        raise ValueError(
            f"Palo Alto CPU {hostname}: tidak ada metric Processed."
        )

    return raw_frames, processed_frames


COLLECTORS = {
    "juniper": collect_juniper_device,
    "f5": collect_f5_device,
    "paloalto": collect_paloalto_device,
}


def collect_all_devices(
    devices_by_vendor,
    custom_juniper_cpu,
    vendor_configs,
    aggregation_config,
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
        print(f"COLLECTING {vendor.upper()} CPU")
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
                    (
                        device_raw,
                        device_processed,
                        data_status,
                    ) = collector(
                        device,
                        start,
                        stop,
                        run_id,
                        collected_at,
                        custom_juniper_cpu,
                        vendor_configs[vendor],
                        aggregation_config,
                    )

                    if data_status == "no_data":
                        status.update({
                            "status": "no_data",
                            "raw": "no_data",
                            "processed": "no_data",
                        })

                        print("  NO DATA | CPU FPC dan RE tidak tersedia")

                        device_status[device_key] = status
                        continue

                    if data_status not in ("complete", "partial"):
                        raise ValueError(
                            f"Status Juniper CPU tidak valid: {data_status}"
                        )

                else:
                    device_raw, device_processed = collector(
                        device,
                        start,
                        stop,
                        run_id,
                        collected_at,
                        vendor_configs[vendor],
                        aggregation_config,
                    )

                    data_status = "complete"

                if not device_raw:
                    raise ValueError("Tidak ada Raw DataFrame.")

                if not device_processed:
                    raise ValueError("Tidak ada Processed DataFrame.")

                raw_frames.extend(device_raw)
                processed_frames.extend(device_processed)

                status.update({
                    "status": data_status,
                    "raw": "complete",
                    "processed": "complete",
                })

                print(
                    f"  {data_status.upper()} | "
                    f"Raw rows: "
                    f"{sum(len(df) for df in device_raw)} | "
                    f"Processed rows: "
                    f"{sum(len(df) for df in device_processed)}"
                )

            except Exception as exc:
                status["error"] = repr(exc)
                print(f"  FAILED: {repr(exc)}")

            device_status[device_key] = status

    return raw_frames, processed_frames, device_status



def archive_daily(
    current_date,
    devices_by_vendor,
    custom_juniper_cpu,
    vendor_configs,
    aggregation_config,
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
    print(f"CPU COLLECTION DATE : {current_date}")
    print(f"TIMEZONE            : {TIMEZONE_NAME}")
    print(f"START               : {start}")
    print(f"STOP                : {stop}")
    print(f"COLLECTION RUN ID   : {run_id}")
    print("#" * 75)

    raw_frames, processed_frames, device_status = collect_all_devices(
        devices_by_vendor=devices_by_vendor,
        custom_juniper_cpu=custom_juniper_cpu,
        vendor_configs=vendor_configs,
        aggregation_config=aggregation_config,
        start=start,
        stop=stop,
        run_id=run_id,
        collected_at=collected_at,
    )


    total_devices = len(device_status)

    failed_devices = [
        hostname
        for hostname, status in device_status.items()
        if status["status"] == "failed"
    ]

    partial_devices = [
        hostname
        for hostname, status in device_status.items()
        if status["status"] == "partial"
    ]

    no_data_devices = [
        hostname
        for hostname, status in device_status.items()
        if status["status"] == "no_data"
    ]

    successful_devices = total_devices - len(failed_devices)

    archive_results = {}

    # --------------------------------------------------------
    # Failed device: do not commit daily archive.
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

    # --------------------------------------------------------
    # No data from all devices.
    # --------------------------------------------------------

    elif not raw_frames and not processed_frames:
        daily_status = "partial"

        print()
        print("DAILY ARCHIVE HAS NO DATA")
        print("No Raw or Processed data available.")
        print("No Parquet files will be created.")

    else:
        if not raw_frames or not processed_frames:
            raise ValueError(
                f"{current_date}: Raw dan Processed tidak konsisten."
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
        # Final consistency checks.
        # ----------------------------------------------------

        raw_vendors = set(raw_combined["vendor"].unique())
        processed_vendors = set(processed_combined["vendor"].unique())

        if raw_vendors != processed_vendors:
            raise ValueError(
                f"Vendor Raw dan Processed tidak konsisten: "
                f"Raw={raw_vendors}, Processed={processed_vendors}"
            )

        print()
        print("=" * 65)
        print("COMBINED CPU DATA")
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
        # Write Raw and Processed archive.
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

        daily_status = (
            "partial"
            if partial_devices or no_data_devices
            else "complete"
        )

        print()
        print("DAILY ARCHIVE COMPLETED")
        print(f"Raw rows       : {len(raw_combined)}")
        print(f"Processed rows : {len(processed_combined)}")
        print(f"Daily status   : {daily_status}")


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
            "cpu": {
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


def main():
    args = parse_args()

    year = args.tahun
    month = args.bulan
    selected_day = args.tanggal

    last_day = calendar.monthrange(year, month)[1]

    if selected_day is not None:
        if selected_day < 1 or selected_day > last_day:
            raise ValueError(
                f"Tanggal {selected_day} tidak valid "
                f"untuk {month}/{year}."
            )

        start_date = date(year, month, selected_day)
        end_date = start_date
        period_label = f"{start_date} (single day)"

    else:
        start_date = date(year, month, 1)
        end_date = date(year, month, last_day)
        period_label = f"{start_date} s.d. {end_date}"

    print("=" * 75)
    print("NETWORK RESOURCE REPORT - CPU ARCHIVE")
    print("=" * 75)
    print(f"Site       : {SITE}")
    print(f"Vendors    : {', '.join(VENDORS)}")
    print(f"Period     : {period_label}")
    print(f"Timezone   : {TIMEZONE_NAME}")
    print(f"Archive    : {ARCHIVE_ROOT}")
    print("=" * 75)

    devices_by_vendor, custom_juniper_cpu, loaded_config = load_devices()

    vendor_configs = {
        vendor: loaded_config["vendors"][vendor]
        for vendor in VENDORS
    }

    aggregation_config = (
        loaded_config["reporting"]["aggregation"]
    )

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
            custom_juniper_cpu=custom_juniper_cpu,
            vendor_configs=vendor_configs,
            aggregation_config=aggregation_config,
            writer=writer,
            manifest=manifest,
        )

        daily_results.append(result)

        current_date += pd.Timedelta(days=1).to_pytimedelta()

    # --------------------------------------------------------
    # Summary
    # --------------------------------------------------------

    summary_df = pd.DataFrame(daily_results)

    print()
    print("#" * 75)

    if selected_day is not None:
        print("DAILY CPU ARCHIVE SUMMARY")
    else:
        print("MONTHLY CPU ARCHIVE SUMMARY")

    print("#" * 75)

    print(summary_df.to_string(index=False))

    complete_days = int(
        (summary_df["status"] == "complete").sum()
    )

    partial_days = int(
        (summary_df["status"] == "partial").sum()
    )

    failed_days = int(
        (summary_df["status"] == "failed").sum()
    )

    print()
    print(f"Total days    : {len(summary_df)}")
    print(f"Complete days : {complete_days}")
    print(f"Partial days  : {partial_days}")
    print(f"Failed days   : {failed_days}")

    print()
    print("CPU ARCHIVE PROCESS FINISHED.")


if __name__ == "__main__":
    main()
