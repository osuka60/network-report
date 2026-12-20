from openpyxl.chart import BarChart, Reference
from openpyxl.chart.label import DataLabelList
from openpyxl.chart.series import DataPoint

from openpyxl.worksheet.table import Table, TableStyleInfo

from openpyxl.styles import (
    Font,
    PatternFill,
    Alignment,
    Border,
    Side,
)
from openpyxl.utils import get_column_letter

from pathlib import Path
from datetime import datetime

import pandas as pd
from openpyxl import Workbook


OUTPUT_COLUMNS = [
    "hostname",
    "resource",
    "metric",
    "max",
    "mean",
    "p95",
    "last",
    "sample_count",
    "status",
]


def add_methodology_sheet(
    workbook,
    site,
    period,
    reporting_config,
    threshold_config,
):
    """
    Membuat sheet 04 - Methodology.
    Semua nilai konfigurasi dibaca secara dinamis.
    """

    # Index 3 menjaga posisi sheet keempat.
    # Sheet lain nantinya dapat ditambahkan pada index 0-2.
    ws = workbook.create_sheet(
        title="04 - Methodology",
        index=3,
    )

    navy = "17365D"
    light_blue = "D9EAF7"
    white = "FFFFFF"
    grey = "666666"

    thin_border = Border(
        bottom=Side(style="thin", color="D9E1F2")
    )

    ws.sheet_view.showGridLines = False

    # Judul laporan
    ws.merge_cells("A1:D1")
    ws["A1"] = "NETWORK RESOURCE UTILIZATION REPORT"
    ws["A1"].font = Font(
        name="Arial",
        size=16,
        bold=True,
        color=white,
    )
    ws["A1"].fill = PatternFill(
        "solid",
        fgColor=navy,
    )
    ws["A1"].alignment = Alignment(
        horizontal="left",
        vertical="center",
    )
    ws.row_dimensions[1].height = 32

    ws.merge_cells("A2:D2")
    ws["A2"] = "04 - METHODOLOGY"
    ws["A2"].font = Font(
        name="Arial",
        size=12,
        bold=True,
        color=navy,
    )

    # Metadata laporan
    metadata = [
        ("Site", site["name"]),
        ("Site ID", site["id"]),
        ("Reporting Period", period["label"]),
        ("Timezone", reporting_config["timezone"]),
    ]

    if period.get("start"):
        metadata.append(("Period Start", period["start"]))

    if period.get("stop"):
        metadata.append(("Period Stop (Exclusive)", period["stop"]))

    row = 4

    ws.cell(row, 1, "REPORT INFORMATION")
    ws.merge_cells(start_row=row, start_column=1, end_row=row, end_column=4)

    row += 1

    for label, value in metadata:
        ws.cell(row, 1, label)
        ws.cell(row, 2, value)
        ws.merge_cells(
            start_row=row,
            start_column=2,
            end_row=row,
            end_column=4,
        )
        row += 1

    # Data source
    row += 1
    ws.cell(row, 1, "DATA SOURCE")
    ws.merge_cells(start_row=row, start_column=1, end_row=row, end_column=4)

    row += 1

    data_sources = [
        ("Monitoring Source", "LibreNMS"),
        ("Time-Series Database", "InfluxDB"),
    ]

    for label, value in data_sources:
        ws.cell(row, 1, label)
        ws.cell(row, 2, value)
        ws.merge_cells(
            start_row=row,
            start_column=2,
            end_row=row,
            end_column=4,
        )
        row += 1

    # Aggregation methodology
    aggregation = reporting_config["aggregation"]

    row += 1
    ws.cell(row, 1, "AGGREGATION AND STATISTICS")
    ws.merge_cells(start_row=row, start_column=1, end_row=row, end_column=4)

    row += 1

    aggregation_rows = [
        ("Aggregation Window", aggregation["window"]),
        ("Aggregation Function", aggregation["function"]),
        ("MAX", "Maximum value of all 5-minute aggregates"),
        ("MEAN", "Average value of all 5-minute aggregates"),
        (
            "P95",
            "95th percentile of all 5-minute aggregates",
        ),
        (
            "LAST",
            "Last available 5-minute aggregate in the reporting period",
        ),
        (
            "SAMPLE_COUNT",
            "Number of valid 5-minute aggregate buckets",
        ),
    ]

    for label, description in aggregation_rows:
        ws.cell(row, 1, label)
        ws.cell(row, 2, description)
        ws.merge_cells(
            start_row=row,
            start_column=2,
            end_row=row,
            end_column=4,
        )
        row += 1

    # Calculation methodology
    row += 1
    ws.cell(row, 1, "RESOURCE CALCULATION")
    ws.merge_cells(start_row=row, start_column=1, end_row=row, end_column=4)

    row += 1

    calculation_rows = [
        (
            "CPU",
            "Utilization percentage directly reported by the collector",
        ),
        (
            "Memory",
            "used / (used + free) * 100",
        ),
        (
            "Storage",
            "used / (used + free) * 100",
        ),
    ]

    for resource, formula in calculation_rows:
        ws.cell(row, 1, resource)
        ws.cell(row, 2, formula)
        ws.merge_cells(
            start_row=row,
            start_column=2,
            end_row=row,
            end_column=4,
        )
        row += 1

    # Threshold configuration
    row += 1
    ws.cell(row, 1, "STATUS THRESHOLDS")
    ws.merge_cells(start_row=row, start_column=1, end_row=row, end_column=4)

    row += 1

    headers = [
        "Resource",
        "Metric",
        "Warning",
        "Critical",
    ]

    for col, header in enumerate(headers, start=1):
        cell = ws.cell(row, col, header)
        cell.font = Font(bold=True, color=white)
        cell.fill = PatternFill("solid", fgColor=navy)
        cell.alignment = Alignment(horizontal="center")

    row += 1

    for resource in ("cpu", "memory", "storage"):
        config = threshold_config["global"][resource]

        values = [
            resource.upper(),
            config["metric_for_status"].upper(),
            config["warning"] / 100,
            config["critical"] / 100,
        ]

        for col, value in enumerate(values, start=1):
            cell = ws.cell(row, col, value)

            if col in (3, 4):
                cell.number_format = "0%"

        row += 1

    # Status definitions
    row += 1
    ws.cell(row, 1, "STATUS DEFINITIONS")
    ws.merge_cells(start_row=row, start_column=1, end_row=row, end_column=4)

    row += 1

    status_rows = [
        ("Normal", "P95 is below Warning threshold"),
        ("Warning", "P95 is equal to or above Warning and below Critical"),
        ("Critical", "P95 is equal to or above Critical threshold"),
    ]

    for status, description in status_rows:
        ws.cell(row, 1, status)
        ws.cell(row, 2, description)
        ws.merge_cells(
            start_row=row,
            start_column=2,
            end_row=row,
            end_column=4,
        )
        row += 1

    # Additional notes
    row += 1
    ws.cell(row, 1, "NOTES")
    ws.merge_cells(start_row=row, start_column=1, end_row=row, end_column=4)

    row += 1

    notes = [
        "All statistics are calculated from valid 5-minute aggregates.",
        "Missing data is preserved and is never treated as zero.",
        "MAX is displayed as additional information and does not determine status.",
        "Status is determined by the configured metric, currently P95.",
        "LAST represents the last available aggregate, not real-time utilization.",
        "Percentage values are rounded only for report display.",
        "The reporting period uses an exclusive stop boundary.",
    ]

    for note in notes:
        ws.cell(row, 1, "- " + note)
        ws.merge_cells(
            start_row=row,
            start_column=1,
            end_row=row,
            end_column=4,
        )
        row += 1

    # General formatting
    section_rows = {
        4,
    }

    for cells in ws.iter_rows():
        for cell in cells:
            cell.font = Font(
                name="Arial",
                size=10,
                bold=cell.font.bold,
                color=cell.font.color.rgb if cell.font.color and cell.font.color.type == "rgb" else "000000",
            )
            cell.alignment = Alignment(
                vertical="center",
                wrap_text=True,
            )
            cell.border = thin_border

    # Style section headings
    for r in range(1, ws.max_row + 1):
        cell = ws.cell(r, 1)

        if cell.value in {
            "REPORT INFORMATION",
            "DATA SOURCE",
            "AGGREGATION AND STATISTICS",
            "RESOURCE CALCULATION",
            "STATUS THRESHOLDS",
            "STATUS DEFINITIONS",
            "NOTES",
        }:
            for col in range(1, 5):
                section_cell = ws.cell(r, col)
                section_cell.fill = PatternFill(
                    "solid",
                    fgColor=light_blue,
                )
                section_cell.font = Font(
                    name="Arial",
                    size=10,
                    bold=True,
                    color=navy,
                )

    # Column widths
    ws.column_dimensions["A"].width = 25
    ws.column_dimensions["B"].width = 30
    ws.column_dimensions["C"].width = 16
    ws.column_dimensions["D"].width = 16

    ws.freeze_panes = "A4"

    ws.sheet_properties.pageSetUpPr.fitToPage = True
    ws.page_setup.orientation = "landscape"
    ws.page_setup.fitToWidth = 1
    ws.page_setup.fitToHeight = 0

    ws.sheet_properties.pageSetUpPr.autoPageBreaks = False

    return ws


def add_resource_details_sheet(
    workbook,
    df,
    devices,
    threshold_config,
    resources=("CPU", "MEMORY"),
    sheet_title="03 - Resource Details",
    sheet_index=0,
):

    """
    Membuat sheet 03 - Resource Details.

    Generator hanya menyajikan hasil processor.
    Tidak menghitung ulang statistik atau status.
    """

    ws = workbook.create_sheet(
        title=sheet_title,
        index=sheet_index,
    )

    navy = "17365D"
    white = "FFFFFF"

    status_colors = {
        "Normal": "C6EFCE",
        "Warning": "FFEB9C",
        "Critical": "FFC7CE",
    }

    ws.sheet_view.showGridLines = False

    # Judul
    ws.merge_cells("A1:J1")
    ws["A1"] = "RESOURCE UTILIZATION DETAILS"
    ws["A1"].font = Font(
        name="Arial",
        size=16,
        bold=True,
        color=white,
    )
    ws["A1"].fill = PatternFill("solid", fgColor=navy)
    ws["A1"].alignment = Alignment(vertical="center")

    ws.row_dimensions[1].height = 32

    # Mapping hostname ke vendor
    vendor_mapping = {
        device["hostname"]: device["vendor"].upper()
        for device in devices
    }

    headers = [
        "Hostname",
        "Vendor",
        "Metric/Filesystem",
        "MAX",
        "MEAN",
        "P95",
        "LAST",
        "Samples",
        "Status",
        "Remarks",
    ]

    resource_titles = {
        "CPU": "CPU Details",
        "MEMORY": "Memory Details",
        "STORAGE": "Storage Details",
    }
    
    resources = tuple(
        str(resource).upper()
        for resource in resources
    )
    
    allowed_resources = set(resource_titles)
    
    if not resources:
        raise ValueError("Resources tidak boleh kosong.")
    
    invalid_resources = set(resources) - allowed_resources
    
    if invalid_resources:
        raise ValueError(
            f"Resource tidak didukung: {sorted(invalid_resources)}"
        )
    
    if len(resources) != len(set(resources)):
        raise ValueError("Resource tidak boleh duplikat.")
    
    resources = [
        (resource, resource_titles[resource])
        for resource in resources
    ]

    current_row = 3

    for resource, section_title in resources:

        # Judul bagian
        ws.merge_cells(
            start_row=current_row,
            start_column=1,
            end_row=current_row,
            end_column=10,
        )

        title_cell = ws.cell(
            current_row,
            1,
            section_title,
        )

        title_cell.font = Font(
            name="Arial",
            size=12,
            bold=True,
            color=navy,
        )

        title_cell.fill = PatternFill(
            "solid",
            fgColor="D9EAF7",
        )

        current_row += 1

        # Header tabel
        header_row = current_row

        for col, header in enumerate(headers, start=1):
            cell = ws.cell(header_row, col, header)
            cell.font = Font(bold=True, color=white)
            cell.fill = PatternFill("solid", fgColor=navy)
            cell.alignment = Alignment(
                horizontal="center",
                vertical="center",
            )

        current_row += 1

        resource_df = df[
            df["resource"].astype(str).str.upper() == resource
        ].copy()

        resource_df = resource_df.sort_values(
            ["hostname", "metric"],
            kind="stable",
        )

        first_data_row = current_row

        for _, record in resource_df.iterrows():

            hostname = str(record["hostname"])
            metric = str(record["metric"])

            status = record["status"]

            if pd.isna(status):
                raise ValueError(
                    f"Status kosong: {hostname} / {resource} / {metric}"
                )

            status = str(status)

            if status not in status_colors:
                raise ValueError(
                    f"Status tidak dikenal: {status}"
                )

            p95 = record["p95"]
            max_value = record["max"]

            # Remarks hanya untuk Warning dan Critical
            remarks = ""

            if status in ("Warning", "Critical"):

                config = threshold_config["global"][resource.lower()]

                warning = config["warning"]
                critical = config["critical"]

                threshold_value = (
                    critical if status == "Critical"
                    else warning
                )

                threshold_name = status

                if pd.notna(p95):
                    remarks = (
                        f"P95 {resource.title()} '{metric}' "
                        f"reaches {p95:.0f}%, meeting or exceeding "
                        f"{threshold_name} threshold "
                        f"{threshold_value:.0f}%. "
                    )

                if pd.notna(max_value):
                    remarks += (
                        f"MAX is {max_value:.0f}%. "
                    )

                if resource == "STORAGE":
                    remarks += "Evaluate filesystem capacity."
                elif resource == "MEMORY":
                    remarks += "Evaluate memory utilization."
                else:
                    remarks += "Evaluate CPU utilization."

            values = [
                hostname,
                vendor_mapping.get(hostname, "UNKNOWN"),
                metric,
                record["max"],
                record["mean"],
                record["p95"],
                record["last"],
                record["sample_count"],
                status,
                remarks,
            ]

            for col, value in enumerate(values, start=1):
                if pd.isna(value):
                    value = None

                cell = ws.cell(
                    current_row,
                    col,
                    value,
                )

                cell.font = Font(
                    name="Arial",
                    size=10,
                )

                cell.alignment = Alignment(
                    vertical="center",
                    wrap_text=(col == 10),
                    horizontal="right" if 4 <= col <= 8 else "left",
                )

                if col in (4, 5, 6, 7):
                    cell.number_format = '0"%"'

                elif col == 8:
                    cell.number_format = "0"

                elif col == 9:
                    cell.fill = PatternFill(
                        "solid",
                        fgColor=status_colors[status],
                    )
                    cell.font = Font(
                        name="Arial",
                        size=10,
                        bold=True,
                    )

            current_row += 1

        last_data_row = current_row - 1

        # Excel Table hanya dibuat jika ada data
        if last_data_row >= first_data_row:

            table_name = f"{resource.title()}Details"

            table = Table(
                displayName=table_name,
                ref=(
                    f"A{header_row}:J{last_data_row}"
                ),
            )

            style = TableStyleInfo(
                name="TableStyleMedium2",
                showFirstColumn=False,
                showLastColumn=False,
                showRowStripes=True,
                showColumnStripes=False,
            )

            table.tableStyleInfo = style

            ws.add_table(table)

        else:
            ws.cell(
                current_row,
                1,
                "No metrics available for this resource.",
            )

            ws.merge_cells(
                start_row=current_row,
                start_column=1,
                end_row=current_row,
                end_column=10,
            )

            current_row += 1

        current_row += 2

    # Lebar kolom
    column_widths = {
        "A": 19,
        "B": 15,
        "C": 25,
        "D": 12,
        "E": 12,
        "F": 12,
        "G": 12,
        "H": 12,
        "I": 14,
        "J": 65,
    }

    for column, width in column_widths.items():
        ws.column_dimensions[column].width = width

    ws.freeze_panes = "D4"

    # Pengaturan cetak
    ws.sheet_properties.pageSetUpPr.fitToPage = True
    ws.page_setup.orientation = "landscape"
    ws.page_setup.fitToWidth = 1
    ws.page_setup.fitToHeight = 0

    ws.print_title_rows = "1:1"

    return ws


def add_executive_summary_sheet(
    workbook,
    df,
    site,
    devices,
    period,
    reporting_config,
    threshold_config,
):
    """
    Membuat sheet 01 - Executive Summary.

    Menggunakan hasil Resource Processor dan Threshold Processor.
    Tidak menghitung ulang statistik atau status.
    """

    from openpyxl.chart.shapes import GraphicalProperties

    ws = workbook.create_sheet(
        title="01 - Executive Summary",
        index=0,
    )

    navy = "17365D"
    white = "FFFFFF"
    grey = "666666"

    status_colors = {
        "Normal": "70AD47",
        "Warning": "FFC000",
        "Critical": "C00000",
    }

    status_fills = {
        "Normal": "C6EFCE",
        "Warning": "FFEB9C",
        "Critical": "FFC7CE",
    }

    ws.sheet_view.showGridLines = False

    # ========================================================
    # TITLE AND REPORT INFORMATION
    # ========================================================

    ws.merge_cells("A1:U1")
    ws["A1"] = "NETWORK RESOURCE UTILIZATION REPORT"
    ws["A1"].font = Font(
        name="Arial",
        size=18,
        bold=True,
        color=white,
    )
    ws["A1"].fill = PatternFill("solid", fgColor=navy)
    ws["A1"].alignment = Alignment(vertical="center")

    ws.row_dimensions[1].height = 35

    ws.merge_cells("A2:U2")
    ws["A2"] = (
        f"{site['name']} | Reporting Period: {period['label']}"
    )
    ws["A2"].font = Font(
        name="Arial",
        size=11,
        color=grey,
    )

    # ========================================================
    # KPI CARDS
    # ========================================================

    total_metrics = len(df)

    status_counts = (
        df["status"]
        .value_counts()
        .to_dict()
    )

    kpis = [
        ("ACTIVE DEVICES", len(devices), navy),
        ("TOTAL METRICS", total_metrics, navy),
        ("NORMAL", status_counts.get("Normal", 0), "70AD47"),
        ("WARNING", status_counts.get("Warning", 0), "FFC000"),
        ("CRITICAL", status_counts.get("Critical", 0), "C00000"),
    ]

    kpi_columns = [
        ("A", "D"),
        ("E", "H"),
        ("I", "L"),
        ("M", "P"),
        ("Q", "T"),
    ]

    for (label, value, color), (start, end) in zip(
        kpis,
        kpi_columns,
    ):
        ws.merge_cells(f"{start}4:{end}4")
        ws.merge_cells(f"{start}5:{end}6")

        label_cell = ws[f"{start}4"]
        label_cell.value = label
        label_cell.font = Font(
            name="Arial",
            size=10,
            bold=True,
            color=white,
        )
        label_cell.fill = PatternFill("solid", fgColor=color)
        label_cell.alignment = Alignment(horizontal="center")

        value_cell = ws[f"{start}5"]
        value_cell.value = value
        value_cell.font = Font(
            name="Arial",
            size=22,
            bold=True,
            color=color,
        )
        value_cell.alignment = Alignment(
            horizontal="center",
            vertical="center",
        )

        for row in range(4, 7):
            for col in range(
                ws[f"{start}4"].column,
                ws[f"{end}4"].column + 1,
            ):
                ws.cell(row, col).border = Border(
                    bottom=Side(style="thin", color="D9E1F2")
                )

    ws.row_dimensions[5].height = 28
    ws.row_dimensions[6].height = 20

    # ========================================================
    # METRIC STATUS DISTRIBUTION
    # ========================================================

    ws.merge_cells("A9:D9")
    ws["A9"] = "METRIC STATUS DISTRIBUTION"
    ws["A9"].font = Font(
        name="Arial",
        size=12,
        bold=True,
        color=navy,
    )

    distribution_headers = [
        "Resource",
        "Normal",
        "Warning",
        "Critical",
    ]

    for col, header in enumerate(
        distribution_headers,
        start=1,
    ):
        cell = ws.cell(10, col, header)
        cell.font = Font(bold=True, color=white)
        cell.fill = PatternFill("solid", fgColor=navy)
        cell.alignment = Alignment(horizontal="center")

    for row, resource in enumerate(
        ("CPU", "MEMORY", "STORAGE"),
        start=11,
    ):
        resource_df = df[
            df["resource"].astype(str).str.upper() == resource
        ]

        ws.cell(row, 1, resource)

        for col, status in enumerate(
            ("Normal", "Warning", "Critical"),
            start=2,
        ):
            count = int(
                (resource_df["status"] == status).sum()
            )
            cell = ws.cell(row, col, count)
            cell.alignment = Alignment(horizontal="center")

    # ========================================================
    # TOP 5 RESOURCE CHARTS
    # ========================================================


    # ========================================================
    # TOP 5 RESOURCE CHARTS
    # ========================================================

    from openpyxl.chart.shapes import GraphicalProperties

    excel_config = reporting_config["excel"]

    top_n = int(
        excel_config.get("charts", {}).get(
            "top_n_per_resource",
            5,
        )
    )

    chart_positions = {
        "CPU": "A16",
        "MEMORY": "H16",
        "STORAGE": "O16",
    }

    helper_start_col = 27

    for resource_index, resource in enumerate(
        ("CPU", "MEMORY", "STORAGE")
    ):

        # ----------------------------------------------------
        # FILTER AND SORT DATA
        # ----------------------------------------------------

        resource_df = df[
            df["resource"].astype(str).str.upper() == resource
        ].copy()

        resource_df["p95"] = pd.to_numeric(
            resource_df["p95"],
            errors="coerce",
        )

        resource_df = resource_df.dropna(
            subset=["p95"]
        )

        resource_df = resource_df.sort_values(
            ["p95", "hostname", "metric"],
            ascending=[False, True, True],
            kind="stable",
        ).head(top_n)

        warning = threshold_config["global"][
            resource.lower()
        ]["warning"]

        critical = threshold_config["global"][
            resource.lower()
        ]["critical"]

        # ----------------------------------------------------
        # CREATE HORIZONTAL BAR CHART
        # ----------------------------------------------------

        chart = BarChart()

        chart.type = "bar"
        chart.grouping = "clustered"
        chart.overlap = 100

        chart.style = 10

        chart.title = (
            f"Top {top_n} {resource} Utilization"
        )

        # Horizontal bar chart axis configuration
        chart.x_axis.title = "Device / Metric"
        chart.y_axis.title = "P95 Utilization (%)"

        chart.x_axis.axPos = "l"
        chart.y_axis.axPos = "b"

        # Category order
        chart.x_axis.scaling.orientation = "maxMin"

        # Percentage scale
        chart.y_axis.scaling.min = 0
        chart.y_axis.scaling.max = 100
        chart.y_axis.majorUnit = 20

        # Chart dimensions
        chart.height = 8
        chart.width = 12

        chart.gapWidth = 65

        chart.legend = None

        # Gridlines
        chart.x_axis.majorGridlines = None
        chart.y_axis.majorGridlines = None

        # ----------------------------------------------------
        # PREPARE CHART DATA
        # ----------------------------------------------------

        data_col = helper_start_col + resource_index * 3
        category_col = data_col
        value_col = data_col + 1

        if resource_df.empty:

            ws.cell(
                1,
                category_col,
                "Metric",
            )

            ws.cell(
                1,
                value_col,
                "P95",
            )

            ws.cell(
                2,
                category_col,
                "No Data",
            )

            ws.cell(
                2,
                value_col,
                0,
            )

            chart_data = Reference(
                ws,
                min_col=value_col,
                min_row=1,
                max_row=2,
            )

            categories = Reference(
                ws,
                min_col=category_col,
                min_row=2,
                max_row=2,
            )

            chart.add_data(
                chart_data,
                titles_from_data=True,
            )

            chart.set_categories(categories)

        else:

            ws.cell(
                1,
                category_col,
                "Metric",
            )

            ws.cell(
                1,
                value_col,
                "P95",
            )

            for idx, (_, record) in enumerate(
                resource_df.iterrows(),
                start=2,
            ):

                label = (
                    f"{record['hostname']} | "
                    f"{record['metric']}"
                )

                ws.cell(
                    idx,
                    category_col,
                    label,
                )

                ws.cell(
                    idx,
                    value_col,
                    float(record["p95"]),
                )

            data = Reference(
                ws,
                min_col=value_col,
                min_row=1,
                max_row=len(resource_df) + 1,
            )

            categories = Reference(
                ws,
                min_col=category_col,
                min_row=2,
                max_row=len(resource_df) + 1,
            )

            chart.add_data(
                data,
                titles_from_data=True,
            )

            chart.set_categories(categories)

            # ------------------------------------------------
            # BAR COLORS BASED ON STATUS
            # ------------------------------------------------

            series = chart.series[0]

            series.graphicalProperties.line.noFill = True

            points = []

            for idx, (_, record) in enumerate(
                resource_df.iterrows()
            ):

                color = status_colors.get(
                    str(record["status"]),
                    "A5A5A5",
                )

                points.append(
                    DataPoint(
                        idx=idx,
                        spPr=GraphicalProperties(
                            solidFill=color,
                        ),
                    )
                )

            series.data_points = points

            # ------------------------------------------------
            # DATA LABELS
            # ------------------------------------------------

            chart.dataLabels = DataLabelList()

            chart.dataLabels.showVal = True
            chart.dataLabels.dLblPos = "outEnd"

        # ----------------------------------------------------
        # DISPLAY CHART
        # ----------------------------------------------------

        chart.visible_cells_only = False

        ws.add_chart(
            chart,
            chart_positions[resource],
        )

        # ----------------------------------------------------
        # THRESHOLD INFORMATION
        # ----------------------------------------------------

        position = chart_positions[resource]
        chart_cell = ws[position]

        threshold_cell = ws.cell(
            chart_cell.row + 17,
            chart_cell.column,
        )

        threshold_cell.value = (
            f"Warning: {warning}% | "
            f"Critical: {critical}%"
        )

        threshold_cell.font = Font(
            name="Arial",
            size=9,
            italic=True,
            color=grey,
        )

        # ----------------------------------------------------
        # HIDE HELPER COLUMNS
        # ----------------------------------------------------

        ws.column_dimensions[
            get_column_letter(category_col)
        ].hidden = True

        ws.column_dimensions[
            get_column_letter(value_col)
        ].hidden = True


    # ========================================================
    # KEY FINDINGS
    # ========================================================

    findings_row = 35

    ws.merge_cells(
        start_row=findings_row,
        start_column=1,
        end_row=findings_row,
        end_column=10,
    )

    ws.cell(
        findings_row,
        1,
        "KEY FINDINGS",
    ).font = Font(
        name="Arial",
        size=12,
        bold=True,
        color=navy,
    )

    findings = df[
        df["status"].isin(["Warning", "Critical"])
    ].copy()

    findings["_priority"] = findings["status"].map({
        "Critical": 2,
        "Warning": 1,
    })

    findings = findings.sort_values(
        ["_priority", "p95", "hostname", "metric"],
        ascending=[False, False, True, True],
        kind="stable",
    )

    current_row = findings_row + 1

    if findings.empty:
        ws.merge_cells(
            start_row=current_row,
            start_column=1,
            end_row=current_row,
            end_column=10,
        )
        ws.cell(
            current_row,
            1,
            "No Warning or Critical metrics found.",
        )
    else:
        for _, record in findings.iterrows():
            resource = str(record["resource"]).upper()
            metric = str(record["metric"])
            hostname = str(record["hostname"])
            status = str(record["status"])
            p95 = record["p95"]
            max_value = record["max"]

            config = threshold_config["global"][
                resource.lower()
            ]

            threshold = (
                config["critical"]
                if status == "Critical"
                else config["warning"]
            )

            text = (
                f"[{status}] {hostname} | "
                f"{resource} | {metric}: "
                f"P95 {p95:.0f}% "
                f"(threshold {threshold:.0f}%), "
                f"MAX {max_value:.0f}%."
            )

            ws.merge_cells(
                start_row=current_row,
                start_column=1,
                end_row=current_row,
                end_column=10,
            )

            cell = ws.cell(current_row, 1, text)
            cell.font = Font(
                name="Arial",
                size=10,
            )
            cell.fill = PatternFill(
                "solid",
                fgColor=status_fills[status],
            )
            cell.alignment = Alignment(
                vertical="center",
                wrap_text=True,
            )

            current_row += 1

    # ========================================================
    # FORMATTING
    # ========================================================

    for col in range(1, 22):
        ws.column_dimensions[
            get_column_letter(col)
        ].width = 13

    ws.column_dimensions["A"].width = 22
    ws.column_dimensions["J"].width = 18
    ws.column_dimensions["S"].width = 18

    ws.freeze_panes = "A4"

    ws.sheet_properties.pageSetUpPr.fitToPage = True
    ws.page_setup.orientation = "landscape"
    ws.page_setup.fitToWidth = 1
    ws.page_setup.fitToHeight = 1

    ws.sheet_properties.pageSetUpPr.autoPageBreaks = False

    return ws


def validate_report_inputs(
    df,
    site,
    devices,
    period,
    reporting_config,
    threshold_config,
    output_dir,
):
    """
    Validasi input sebelum workbook dibuat.
    Generator tidak melakukan perhitungan statistik
    maupun penentuan status.
    """

    if not isinstance(df, pd.DataFrame):
        raise TypeError("df harus berupa pandas DataFrame")

    if not isinstance(site, dict):
        raise TypeError("site harus berupa dictionary")

    if not isinstance(devices, list):
        raise TypeError("devices harus berupa list")

    if not isinstance(period, dict):
        raise TypeError("period harus berupa dictionary")

    if not isinstance(reporting_config, dict):
        raise TypeError("reporting_config harus berupa dictionary")

    if not isinstance(threshold_config, dict):
        raise TypeError("threshold_config harus berupa dictionary")

    required_columns = set(OUTPUT_COLUMNS)

    missing_columns = required_columns - set(df.columns)

    if missing_columns:
        raise ValueError(
            f"Kolom DataFrame belum lengkap: {sorted(missing_columns)}"
        )

    if not site.get("id") or not site.get("name"):
        raise ValueError("Metadata site harus memiliki id dan name")

    for device in devices:
        if not isinstance(device, dict):
            raise TypeError("Setiap device harus berupa dictionary")

        if not device.get("hostname"):
            raise ValueError("Device harus memiliki hostname")

        if not device.get("vendor"):
            raise ValueError("Device harus memiliki vendor")

    if not period.get("label"):
        raise ValueError("Period harus memiliki label")

    if "excel" not in reporting_config:
        raise ValueError("Konfigurasi excel tidak ditemukan")

    if "global" not in threshold_config:
        raise ValueError("Konfigurasi global threshold tidak ditemukan")

    output_dir = Path(output_dir)

    return output_dir


def add_device_overview_sheet(
    workbook,
    df,
    devices,
    resources=("CPU", "MEMORY"),
):
    """
    Membuat sheet Device Overview.

    Resource yang ditampilkan mengikuti parameter resources.
    Status dan statistik diambil dari hasil processor.
    Tidak menghitung ulang statistik atau threshold.
    """

    resources = tuple(
        str(resource).upper()
        for resource in resources
    )

    allowed_resources = {"CPU", "MEMORY", "STORAGE"}

    if not resources:
        raise ValueError("Resources tidak boleh kosong.")

    invalid_resources = set(resources) - allowed_resources

    if invalid_resources:
        raise ValueError(
            f"Resource tidak didukung: {sorted(invalid_resources)}"
        )

    if len(resources) != len(set(resources)):
        raise ValueError("Resource tidak boleh duplikat.")

    ws = workbook.create_sheet(
        title="02 - Device Overview",
        index=0,
    )

    navy = "17365D"
    white = "FFFFFF"

    status_colors = {
        "Normal": "C6EFCE",
        "Warning": "FFEB9C",
        "Critical": "FFC7CE",
        "Partial Data": "D9EAF7",
        "No Data": "D9D9D9",
    }

    status_priority = {
        "Normal": 1,
        "Warning": 2,
        "Critical": 3,
    }

    # Susunan kolom:
    # Hostname, Vendor,
    # tiga kolom untuk setiap resource,
    # Overall Status.

    resource_columns = {}
    headers = [
        "Hostname",
        "Vendor",
    ]

    column = 3

    for resource in resources:
        resource_columns[resource] = {
            "status": column,
            "metric": column + 1,
            "p95": column + 2,
        }

        headers.extend([
            f"{resource} Status",
            f"{resource} Worst Metric",
            f"{resource} Worst P95",
        ])

        column += 3

    overall_column = column
    headers.append("Overall Status")

    last_column = overall_column
    last_column_letter = ws.cell(
        row=1,
        column=last_column,
    ).column_letter

    ws.sheet_view.showGridLines = False

    # Judul
    ws.merge_cells(f"A1:{last_column_letter}1")

    ws["A1"] = "NETWORK RESOURCE UTILIZATION REPORT"
    ws["A1"].font = Font(
        name="Arial",
        size=16,
        bold=True,
        color=white,
    )
    ws["A1"].fill = PatternFill(
        "solid",
        fgColor=navy,
    )
    ws["A1"].alignment = Alignment(
        vertical="center",
    )
    ws.row_dimensions[1].height = 32

    ws.merge_cells(f"A2:{last_column_letter}2")

    ws["A2"] = "02 - DEVICE OVERVIEW"
    ws["A2"].font = Font(
        name="Arial",
        size=12,
        bold=True,
        color=navy,
    )

    # Header
    header_row = 4

    for col, header in enumerate(headers, start=1):
        cell = ws.cell(
            header_row,
            col,
            header,
        )

        cell.font = Font(
            name="Arial",
            size=10,
            bold=True,
            color=white,
        )
        cell.fill = PatternFill(
            "solid",
            fgColor=navy,
        )
        cell.alignment = Alignment(
            horizontal="center",
            vertical="center",
            wrap_text=True,
        )

    ws.row_dimensions[header_row].height = 35

    vendor_mapping = {
        device["hostname"]: device["vendor"].upper()
        for device in devices
    }

    current_row = header_row + 1

    for device in devices:

        hostname = device["hostname"]
        vendor = vendor_mapping[hostname]

        device_df = df[
            df["hostname"].astype(str) == str(hostname)
        ]

        print("\nDEBUG DEVICE OVERVIEW:")
        print("Device hostname :", repr(hostname))
        print("Matched rows    :", len(device_df))

        if not device_df.empty:
            print(
                device_df[
                    ["hostname", "resource", "metric", "p95", "status"]
                ].to_string(index=False)
            )

        resource_results = {}
        observed_statuses = []
        missing_resources = []

        for resource in resources:

            resource_df = device_df[
                device_df["resource"].astype(str).str.upper()
                == resource
            ].copy()

            if resource_df.empty:
                resource_results[resource] = {
                    "status": "No Data",
                    "metric": "No Data",
                    "p95": None,
                }

                missing_resources.append(resource)
                continue

            resource_df["_priority"] = (
                resource_df["status"]
                .map(status_priority)
                .fillna(0)
            )

            resource_df["_p95"] = pd.to_numeric(
                resource_df["p95"],
                errors="coerce",
            ).fillna(float("-inf"))

            resource_df["_max"] = pd.to_numeric(
                resource_df["max"],
                errors="coerce",
            ).fillna(float("-inf"))

            resource_df["_metric_sort"] = (
                resource_df["metric"].astype(str)
            )

            resource_df = resource_df.sort_values(
                by=[
                    "_p95",
                    "_priority",
                    "_max",
                    "_metric_sort",
                ],
                ascending=[
                    False,
                    False,
                    False,
                    True,
                ],
            )

            worst = resource_df.iloc[0]

            status = str(worst["status"])
            metric = str(worst["metric"])
            p95 = worst["p95"]

            resource_results[resource] = {
                "status": status,
                "metric": metric,
                "p95": p95,
            }

            observed_statuses.append(status)

        # Overall Status hanya mempertimbangkan resource terpilih.
        if not observed_statuses:
            overall_status = "No Data"

        else:
            worst_status = max(
                observed_statuses,
                key=lambda value: status_priority.get(
                    value,
                    0,
                ),
            )

            if (
                missing_resources
                and worst_status == "Normal"
            ):
                overall_status = "Partial Data"
            else:
                overall_status = worst_status

        values = [
            hostname,
            vendor,
        ]

        for resource in resources:
            result = resource_results[resource]

            values.extend([
                result["status"],
                result["metric"],
                result["p95"],
            ])

        values.append(overall_status)

        # Tulis baris ke worksheet.
        for col, value in enumerate(values, start=1):

            if pd.isna(value):
                value = None

            cell = ws.cell(
                current_row,
                col,
                value,
            )

            cell.font = Font(
                name="Arial",
                size=10,
            )

            cell.alignment = Alignment(
                vertical="center",
                horizontal="right" if (
                    col in [
                        resource_columns[resource]["p95"]
                        for resource in resources
                    ]
                ) else "left",
            )

            # Format P95.
            if col in [
                resource_columns[resource]["p95"]
                for resource in resources
            ]:
                cell.number_format = '0"%"'

            # Warna status resource dan Overall Status.
            status_columns = [
                resource_columns[resource]["status"]
                for resource in resources
            ]

            status_columns.append(overall_column)

            if col in status_columns:
                if value in status_colors:
                    cell.fill = PatternFill(
                        "solid",
                        fgColor=status_colors[value],
                    )

                    cell.font = Font(
                        name="Arial",
                        size=10,
                        bold=True,
                    )

        current_row += 1

    # Excel Table
    if current_row > header_row + 1:

        table = Table(
            displayName="DeviceOverview",
            ref=(
                f"A{header_row}:"
                f"{last_column_letter}{current_row - 1}"
            ),
        )

        table.tableStyleInfo = TableStyleInfo(
            name="TableStyleMedium2",
            showFirstColumn=False,
            showLastColumn=False,
            showRowStripes=True,
            showColumnStripes=False,
        )

        ws.add_table(table)

    # ========================================================
    # LEBAR KOLOM
    # ========================================================

    ws.column_dimensions["A"].width = 20
    ws.column_dimensions["B"].width = 14

    for resource in resources:
        columns = resource_columns[resource]

        ws.column_dimensions[
            get_column_letter(columns["status"])
        ].width = 16

        ws.column_dimensions[
            get_column_letter(columns["metric"])
        ].width = 22

        ws.column_dimensions[
            get_column_letter(columns["p95"])
        ].width = 16

    ws.column_dimensions[
        get_column_letter(overall_column)
    ].width = 18

    ws.freeze_panes = "C5"

    ws.sheet_properties.pageSetUpPr.fitToPage = True
    ws.page_setup.orientation = "landscape"
    ws.page_setup.fitToWidth = 1
    ws.page_setup.fitToHeight = 0

    return ws


def generate_excel_report(
    df,
    site,
    devices,
    period,
    reporting_config,
    threshold_config,
    output_dir,
    resources=("CPU", "MEMORY"),
):

    """
    Entry point utama Excel Report Generator.

    Input:
        df                  : DataFrame hasil processor
        site                : Metadata site
        devices             : Daftar perangkat aktif
        period              : Metadata periode laporan
        reporting_config    : Konfigurasi reporting.json
        threshold_config    : Konfigurasi thresholds.json
        output_dir          : Direktori output

    Output:
        Path file Excel yang dihasilkan
    """

    output_dir = validate_report_inputs(
        df=df,
        site=site,
        devices=devices,
        period=period,
        reporting_config=reporting_config,
        threshold_config=threshold_config,
        output_dir=output_dir,
    )

    output_dir.mkdir(parents=True, exist_ok=True)

    excel_config = reporting_config["excel"]

    filename_pattern = excel_config["filename_pattern"]

    filename = filename_pattern.format(
        site=site["name"],
        period=period["label"],
    )

    output_path = output_dir / filename

    workbook = Workbook()

    # Sheet akan ditambahkan secara bertahap
    workbook.remove(workbook.active)

    # Device Overview
    add_device_overview_sheet(
        workbook=workbook,
        df=df,
        devices=devices,
        resources=("CPU", "MEMORY"),
    )
    
    # CPU Details
    add_resource_details_sheet(
        workbook=workbook,
        df=df,
        devices=devices,
        threshold_config=threshold_config,
        resources=("CPU",),
        sheet_title="03 - CPU Details",
        sheet_index=1,
    )
    
    # Memory Details
    add_resource_details_sheet(
        workbook=workbook,
        df=df,
        devices=devices,
        threshold_config=threshold_config,
        resources=("MEMORY",),
        sheet_title="04 - Memory Details",
        sheet_index=2,
    )

    workbook.save(output_path)

    return output_path

