import base64
import csv
import io
from datetime import datetime

import xlsxwriter

from odoo import _, fields, models


EXPORT_COLUMNS = [
    ("name", "Product Name"),
    ("composition", "Composition / Description"),
    ("registration_number", "Registration Number"),
    ("manufacturer", "Manufacturer"),
    ("manufacturer_license", "Manufacturer License"),
    ("category", "Category"),
    ("pack_size", "Pack Size"),
    ("price", "Price (PKR)"),
    ("effective_from", "Effective From"),
]


class PharmacyDrapExportWizard(models.TransientModel):
    """Download the local DRAP catalog in CSV or Excel format."""

    _name = "pharmacy.drap.export.wizard"
    _description = "Export DRAP Medicine Catalog"

    export_format = fields.Selection(
        selection=[("csv", "CSV"), ("xlsx", "Excel Workbook")],
        required=True,
        default="xlsx",
    )
    file_data = fields.Binary(readonly=True)
    file_name = fields.Char(readonly=True)

    def action_export(self):
        self.ensure_one()
        records = self.env["pharmacy.drap.catalog"].with_context(active_test=False).search(
            [], order="name, registration_number, pack_size"
        )
        if not records:
            return {
                "type": "ir.actions.client",
                "tag": "display_notification",
                "params": {
                    "title": _("DRAP Catalog"),
                    "message": _("There are no catalog records to export."),
                    "type": "warning",
                    "sticky": False,
                },
            }

        rows = [
            [
                getattr(record, field_name)
                for field_name, _label in EXPORT_COLUMNS
            ]
            for record in records
        ]
        headers = [label for _field_name, label in EXPORT_COLUMNS]
        if self.export_format == "csv":
            output = io.StringIO(newline="")
            writer = csv.writer(output)
            writer.writerow(headers)
            for row in rows:
                writer.writerow(
                    value.isoformat() if hasattr(value, "isoformat") else value or ""
                    for value in row
                )
            content = output.getvalue().encode("utf-8-sig")
            file_name = "drap_medicine_catalog.csv"
        else:
            output = io.BytesIO()
            workbook = xlsxwriter.Workbook(output, {"in_memory": True})
            worksheet = workbook.add_worksheet("DRAP Catalog")
            header_format = workbook.add_format(
                {"bold": True, "bg_color": "#D9EAD3", "border": 1}
            )
            date_format = workbook.add_format({"num_format": "dd mmm yyyy"})
            worksheet.freeze_panes(1, 0)
            worksheet.autofilter(0, 0, len(rows), len(headers) - 1)
            for column, header in enumerate(headers):
                worksheet.write(0, column, header, header_format)
            for row_number, row in enumerate(rows, start=1):
                for column, value in enumerate(row):
                    if hasattr(value, "year") and hasattr(value, "month"):
                        worksheet.write_datetime(
                            row_number,
                            column,
                            datetime.combine(value, datetime.min.time()),
                            date_format,
                        )
                    else:
                        worksheet.write(row_number, column, value or "")
            worksheet.set_column(0, 0, 38)
            worksheet.set_column(1, 1, 56)
            worksheet.set_column(2, 4, 28)
            worksheet.set_column(5, 6, 24)
            worksheet.set_column(7, 8, 20)
            workbook.close()
            content = output.getvalue()
            file_name = "drap_medicine_catalog.xlsx"

        self.write(
            {
                "file_data": base64.b64encode(content).decode("ascii"),
                "file_name": file_name,
            }
        )
        return {
            "type": "ir.actions.act_url",
            "url": (
                f"/web/content?model={self._name}&id={self.id}"
                f"&field=file_data&filename_field=file_name&download=true"
            ),
            "target": "self",
        }
