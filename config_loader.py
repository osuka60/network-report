import json
import math
from pathlib import Path


class ConfigLoader:
    def __init__(self, base_dir=None):
        self.base_dir = Path(
            base_dir or Path(__file__).resolve().parent
        ).resolve()

        self.config_dir = self.base_dir / "config"

        self.config = {}
        self.vendors = {}
        self.sites = {}
        self.site_configs = {}
        self.active_devices = []

    def _load_json(self, path):
        """Membaca satu file JSON dan memastikan file tersedia."""
        path = Path(path)

        if not path.exists():
            raise FileNotFoundError(
                f"File konfigurasi tidak ditemukan: {path}"
            )

        try:
            with path.open("r", encoding="utf-8") as f:
                return json.load(f)

        except json.JSONDecodeError as e:
            raise ValueError(
                f"JSON tidak valid: {path} "
                f"(baris {e.lineno}, kolom {e.colno}): {e.msg}"
            ) from e

    def _resolve_config_path(self, relative_path):
        """Mengubah referensi file konfigurasi menjadi path absolut."""
        path = (self.config_dir / relative_path).resolve()

        if not path.is_relative_to(self.config_dir.resolve()):
            raise ValueError(
                f"Referensi konfigurasi keluar dari direktori config: "
                f"{relative_path}"
            )

        return path

    def _validate_global_config(self):
        required_files = {
            "reporting": "reporting.json",
            "sites": "sites.json",
            "vendors": "vendors.json",
            "thresholds": "thresholds.json"
        }

        for key, filename in required_files.items():
            self.config[key] = self._load_json(
                self.config_dir / filename
            )

        # Validasi konfigurasi dasar
        reporting = self.config["reporting"]

        for key in ("timezone", "aggregation", "statistics"):
            if key not in reporting:
                raise ValueError(
                    f"Konfigurasi reporting tidak memiliki: {key}"
                )

        if reporting["aggregation"].get("window") != "5m":
            raise ValueError(
                "Aggregation window harus menggunakan 5m"
            )

        if reporting["aggregation"].get("function") != "mean":
            raise ValueError(
                "Aggregation function harus menggunakan mean"
            )

        # Validasi global threshold
        thresholds = self.config["thresholds"]

        global_thresholds = thresholds.get("global")

        if not isinstance(global_thresholds, dict):
            raise ValueError(
                "Konfigurasi thresholds.global harus berupa object"
            )

        for resource in ("cpu", "memory", "storage"):

            config = global_thresholds.get(resource)

            if not isinstance(config, dict):
                raise ValueError(
                    f"Konfigurasi threshold {resource.upper()} "
                    f"tidak tersedia atau tidak valid"
                )

            metric = config.get("metric_for_status")

            if not isinstance(metric, str) or not metric.strip():
                raise ValueError(
                    f"metric_for_status {resource.upper()} "
                    f"harus berupa string yang tidak kosong"
                )

            warning = config.get("warning")
            critical = config.get("critical")

            for name, value in (
                ("warning", warning),
                ("critical", critical)
            ):
                if (
                    isinstance(value, bool)
                    or not isinstance(value, (int, float))
                    or not math.isfinite(value)
                    or not 0 <= value <= 100
                ):
                    raise ValueError(
                        f"Threshold {name} {resource.upper()} "
                        f"harus berupa angka antara 0–100"
                    )

            if warning >= critical:
                raise ValueError(
                    f"Threshold Warning harus lebih kecil "
                    f"dari Critical untuk {resource.upper()}"
                )


    def _load_vendors(self):
        vendor_registry = self.config["vendors"].get(
            "vendors", {}
        )

        if not vendor_registry:
            raise ValueError("Daftar vendor kosong")

        for vendor, settings in vendor_registry.items():

            if not settings.get("enabled", False):
                continue

            config_file = settings.get("config_file")

            if not config_file:
                raise ValueError(
                    f"Referensi config_file tidak tersedia: {vendor}"
                )

            path = self._resolve_config_path(config_file)
            data = self._load_json(path)

            if data.get("vendor") != vendor:
                raise ValueError(
                    f"Nama vendor tidak konsisten: {vendor}"
                )

            measurement = data.get("measurement", {})

            for resource in ("cpu", "memory", "storage"):
                if resource not in data:
                    raise ValueError(
                        f"Konfigurasi {resource} tidak tersedia: {vendor}"
                    )

                if resource not in measurement:
                    raise ValueError(
                        f"Measurement {resource} tidak tersedia: {vendor}"
                    )

            self.vendors[vendor] = data

    def _load_sites(self):
        site_registry = self.config["sites"].get("sites", [])

        if not site_registry:
            raise ValueError("Daftar site kosong")

        for site in site_registry:

            site_id = site.get("id")
            site_name = site.get("name")
            config_directory = site.get("config_directory")

            if not site_id or not config_directory:
                raise ValueError(
                    f"Identitas atau direktori site tidak lengkap: {site}"
                )

            if site_id in self.sites:
                raise ValueError(
                    f"ID site duplikat: {site_id}"
                )

            directory = self._resolve_config_path(
                config_directory
            )

            devices_path = directory / "devices.json"
            metrics_path = directory / "custom_metrics.json"

            devices_data = self._load_json(devices_path)
            metrics_data = self._load_json(metrics_path)

            if devices_data.get("site") != site_id:
                raise ValueError(
                    f"Identitas site tidak konsisten pada {devices_path}"
                )

            if metrics_data.get("site") != site_id:
                raise ValueError(
                    f"Identitas site tidak konsisten pada {metrics_path}"
                )

            devices = devices_data.get("devices")
            metrics = metrics_data.get("metrics")

            if not isinstance(devices, list):
                raise ValueError(
                    f"devices harus berupa list: {devices_path}"
                )

            if not isinstance(metrics, list):
                raise ValueError(
                    f"metrics harus berupa list: {metrics_path}"
                )

            self.sites[site_id] = site

            self.site_configs[site_id] = {
                "devices": devices,
                "custom_metrics": metrics
            }

            # Site disabled tetap dibaca untuk validasi,
            # tetapi perangkatnya tidak dimasukkan ke proses aktif.
            if not site.get("enabled", False):
                continue

            for device in devices:

                hostname = device.get("hostname")
                vendor = device.get("vendor")

                if not hostname or not vendor:
                    raise ValueError(
                        f"Hostname/vendor tidak lengkap "
                        f"pada site {site_id}: {device}"
                    )

                if vendor not in self.vendors:
                    raise ValueError(
                        f"Vendor {vendor} belum aktif atau "
                        f"belum terdaftar untuk perangkat {hostname}"
                    )

                if not isinstance(device.get("enabled"), bool):
                    raise ValueError(
                        f"Status enabled perangkat harus boolean: "
                        f"{hostname}"
                    )

                if not device["enabled"]:
                    continue

                active_device = dict(device)

                active_device["site_id"] = site_id
                active_device["site_name"] = site_name

                self.active_devices.append(active_device)

    def load_all(self):
        """Memuat dan memvalidasi seluruh konfigurasi."""
        if not self.config_dir.exists():
            raise FileNotFoundError(
                f"Direktori config tidak ditemukan: {self.config_dir}"
            )

        self._validate_global_config()
        self._load_vendors()
        self._load_sites()

        return {
            "reporting": self.config["reporting"],
            "thresholds": self.config["thresholds"],
            "vendors": self.vendors,
            "sites": self.sites,
            "site_configs": self.site_configs,
            "active_devices": self.active_devices
        }

    def get_vendor(self, vendor):
        return self.vendors.get(vendor)

    def get_site_devices(self, site_id):
        site = self.sites.get(site_id)

        if not site or not site.get("enabled", False):
            return []

        return [
            device
            for device in self.active_devices
            if device["site_id"] == site_id
        ]


if __name__ == "__main__":
    loader = ConfigLoader()
    config = loader.load_all()

    print("=" * 50)
    print("CONFIG LOADER BERHASIL")
    print("=" * 50)

    print("Vendor aktif :", ", ".join(config["vendors"].keys()))

    print("\nStatus Site:")
    for site_id, site in config["sites"].items():
        status = "ENABLED" if site.get("enabled") else "DISABLED"
        print(f"- {site['name']}: {status}")

    print("\nPerangkat aktif:")
    for device in config["active_devices"]:
        print(
            f"- {device['hostname']} | "
            f"{device['vendor']} | "
            f"{device['site_name']}"
        )

    print("\nTotal perangkat aktif:", len(config["active_devices"]))
