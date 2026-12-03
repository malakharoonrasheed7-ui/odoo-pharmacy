import hashlib
import logging
import re
import time
from datetime import datetime

import requests
from lxml import html

from odoo import _, api, fields, models
from odoo.exceptions import UserError

_logger = logging.getLogger(__name__)

DRAP_PRICE_URL = "https://e.dra.gov.pk/public/price"
DRAP_SEARCH_URL = "https://e.dra.gov.pk/public/price/find"
DRAP_HEADERS = {
    "User-Agent": "Odoo Pharmacy POS/1.0 (DRAP public price catalog import)",
    "Accept-Language": "en-US,en;q=0.9",
}
PAGES_PER_CRON = 20
PAGE_DELAY_SECONDS = 0.15


def _clean_text(value):
    return re.sub(r"\s+", " ", value or "").strip()


class PharmacyDrapCatalog(models.Model):
    """Locally searchable copy of DRAP's public medicine price index."""

    _name = "pharmacy.drap.catalog"
    _description = "DRAP Medicine Price Catalog"
    _order = "name, registration_number, pack_size"
    _rec_name = "name"

    name = fields.Char(required=True, index=True)
    composition = fields.Text(string="Composition / Description")
    registration_number = fields.Char(index=True)
    manufacturer = fields.Char(index=True)
    manufacturer_license = fields.Char()
    category = fields.Char(index=True)
    pack_size = fields.Char()
    price = fields.Float(digits="Product Price")
    currency_label = fields.Char(default="PKR")
    effective_from = fields.Date()
    source_key = fields.Char(required=True, index=True, copy=False)
    source_page = fields.Integer(readonly=True)
    last_seen_import_id = fields.Many2one(
        comodel_name="pharmacy.drap.import",
        string="Last Full Import",
        ondelete="set null",
        index=True,
        readonly=True,
    )
    active = fields.Boolean(default=True, index=True)

    _source_key_unique = models.Constraint(
        "unique(source_key)",
        "This DRAP catalog entry already exists.",
    )

    @api.depends("name", "registration_number", "pack_size")
    def _compute_display_name(self):
        for record in self:
            parts = [record.name]
            if record.registration_number:
                parts.append(_("Reg. %(number)s", number=record.registration_number))
            if record.pack_size:
                parts.append(record.pack_size)
            record.display_name = " | ".join(parts)

    @api.model
    def name_search(self, name="", domain=None, operator="ilike", limit=100):
        domain = list(domain or [])
        if name:
            domain.extend(
                [
                    "|",
                    ("name", operator, name),
                    ("registration_number", operator, name),
                ]
            )
        records = self.search(domain, limit=limit)
        return [(record.id, record.display_name) for record in records]

    @api.model
    def _make_source_key(self, values):
        key_parts = (
            values.get("name"),
            values.get("composition"),
            values.get("registration_number"),
            values.get("manufacturer"),
            values.get("manufacturer_license"),
            values.get("category"),
            values.get("pack_size"),
            values.get("price"),
            values.get("effective_from"),
        )
        raw_key = "\x1f".join(str(part or "").strip().casefold() for part in key_parts)
        return hashlib.sha256(raw_key.encode("utf-8")).hexdigest()

    @api.model
    def _parse_price_page(self, page_html):
        """Parse DRAP price rows and pagination metadata from one HTML response."""
        try:
            document = html.fromstring(page_html)
        except (TypeError, ValueError) as error:
            raise ValueError(_("DRAP returned a page that could not be parsed.")) from error

        page_text = _clean_text(document.text_content())
        page_match = re.search(r"Showing page\s+\d+\s+of\s+(\d+)", page_text, re.IGNORECASE)
        last_page = int(page_match.group(1)) if page_match else 0
        if not last_page:
            pagination_pages = []
            for href in document.xpath('//a[contains(@href, "page=")]/@href'):
                match = re.search(r"[?&]page=(\d+)", href)
                if match:
                    pagination_pages.append(int(match.group(1)))
            last_page = max(pagination_pages, default=0)

        rows = []
        for row in document.xpath("//table/tbody/tr"):
            cells = row.xpath("./td")
            if len(cells) < 7:
                continue
            cell_text = [_clean_text(cell.text_content()) for cell in cells[:7]]
            if not any(cell_text) or "no data found" in cell_text[0].lower():
                continue

            name_nodes = cells[0].xpath('.//div[contains(@class, "font-medium")]')
            name = _clean_text(name_nodes[0].text_content()) if name_nodes else cell_text[0]
            description_nodes = cells[0].xpath(
                './/div[contains(@class, "text-gray-500")]'
            )
            composition = (
                _clean_text(description_nodes[0].text_content())
                if description_nodes
                else ""
            )
            manufacturer_nodes = cells[2].xpath(".//div")
            manufacturer = (
                _clean_text(manufacturer_nodes[0].text_content())
                if manufacturer_nodes
                else cell_text[2]
            )
            manufacturer_license = (
                _clean_text(manufacturer_nodes[1].text_content())
                if len(manufacturer_nodes) > 1
                else ""
            )

            price_match = re.search(r"([\d,]+(?:\.\d{1,2})?)", cell_text[5])
            price = float(price_match.group(1).replace(",", "")) if price_match else 0.0
            effective_from = False
            effective_text = cell_text[6]
            for date_format in ("%d %b, %Y", "%d %B, %Y"):
                try:
                    effective_from = datetime.strptime(effective_text, date_format).date()
                    break
                except ValueError:
                    continue

            values = {
                "name": name,
                "composition": composition,
                "registration_number": cell_text[1],
                "manufacturer": manufacturer,
                "manufacturer_license": manufacturer_license,
                "category": cell_text[3],
                "pack_size": cell_text[4],
                "price": price,
                "currency_label": "PKR",
                "effective_from": effective_from,
            }
            if not values["name"]:
                continue
            values["source_key"] = self._make_source_key(values)
            rows.append(values)
        return rows, last_page

    @api.model
    def _upsert_catalog_rows(self, rows, page_number, import_job=False):
        Catalog = self.sudo()
        unique_rows = {row["source_key"]: row for row in rows}
        existing = Catalog.search([("source_key", "in", list(unique_rows))])
        existing_by_key = {record.source_key: record for record in existing}
        create_values = []
        for source_key, row in unique_rows.items():
            values = {
                **row,
                "source_page": page_number,
                "active": True,
                "last_seen_import_id": import_job.id if import_job else False,
            }
            record = existing_by_key.get(source_key)
            if record:
                record.write(values)
            else:
                create_values.append(values)
        if create_values:
            Catalog.create(create_values)
        return len(unique_rows)

    @api.model
    def _fetch_price_page(self, page_number, session=None):
        response = (session or requests).get(
            DRAP_PRICE_URL,
            params={"page": page_number},
            headers=DRAP_HEADERS,
            timeout=(5, 20),
        )
        response.raise_for_status()
        rows, last_page = self._parse_price_page(response.text)
        if not rows:
            raise ValueError(
                _("DRAP page %(page)s contained no medicine records.", page=page_number)
            )
        if not last_page:
            raise ValueError(_("Could not read DRAP pagination information."))
        return rows, last_page

    @api.model
    def _search_online(self, query):
        """Search DRAP's public form and add its results to the local catalog."""
        query = _clean_text(query)
        if not query:
            raise UserError(_("Enter a medicine name or DRAP registration number to search."))

        session = requests.Session()
        try:
            response = session.get(DRAP_PRICE_URL, headers=DRAP_HEADERS, timeout=(5, 20))
            response.raise_for_status()
            document = html.fromstring(response.text)
            token = document.xpath(
                '//form[@name="product-search"]//input[@name="_token"]/@value'
            )
            if not token:
                raise UserError(_("DRAP's search form changed; online search is unavailable."))
            action = document.xpath('//form[@name="product-search"]/@action')
            search_url = action[0] if action else DRAP_SEARCH_URL
            response = session.post(
                search_url,
                data={"_token": token[0], "query": query},
                headers=DRAP_HEADERS,
                timeout=(5, 20),
            )
            response.raise_for_status()
        except requests.RequestException as error:
            _logger.warning("DRAP online search failed: %s", error)
            raise UserError(
                _("Could not reach the DRAP public price site. Check your internet connection.")
            ) from error

        rows, _last_page = self._parse_price_page(response.text)
        if rows:
            self._upsert_catalog_rows(rows, page_number=0)
        return self.search(
            [("source_key", "in", [row["source_key"] for row in rows]), ("active", "=", True)],
            order="name, registration_number, pack_size",
        )

    @api.model
    def action_open_catalog_import(self):
        job = self.env["pharmacy.drap.import"].search(
            [("state", "=", "running")], order="id desc", limit=1
        )
        if not job:
            job = self.env["pharmacy.drap.import"].create({"state": "running"})
        return {
            "type": "ir.actions.act_window",
            "name": _("DRAP Catalog Import"),
            "res_model": "pharmacy.drap.import",
            "res_id": job.id,
            "view_mode": "form",
            "target": "current",
        }

    @api.model
    def action_open_catalog_export(self):
        export = self.env["pharmacy.drap.export.wizard"].create({})
        return {
            "type": "ir.actions.act_window",
            "name": _("Export DRAP Catalog"),
            "res_model": export._name,
            "res_id": export.id,
            "view_mode": "form",
            "target": "new",
        }


class PharmacyDrapImport(models.Model):
    """Persistent, resumable import job for DRAP's paginated public price index."""

    _name = "pharmacy.drap.import"
    _description = "DRAP Catalog Import"
    _order = "id desc"

    name = fields.Char(
        required=True,
        default=lambda self: _("DRAP catalog import"),
    )
    state = fields.Selection(
        selection=[
            ("running", "Running"),
            ("done", "Completed"),
            ("failed", "Failed"),
        ],
        required=True,
        default="running",
        index=True,
    )
    current_page = fields.Integer(default=1, readonly=True)
    last_page = fields.Integer(readonly=True)
    pages_processed = fields.Integer(readonly=True)
    records_processed = fields.Integer(readonly=True)
    started_at = fields.Datetime(readonly=True, default=fields.Datetime.now)
    finished_at = fields.Datetime(readonly=True)
    error_message = fields.Text(readonly=True)
    progress = fields.Float(compute="_compute_progress")

    @api.depends("current_page", "last_page", "state")
    def _compute_progress(self):
        for job in self:
            if job.state == "done":
                job.progress = 100.0
            elif job.last_page:
                job.progress = min(
                    100.0,
                    (max(job.current_page - 1, 0) / job.last_page) * 100,
                )
            else:
                job.progress = 0.0

    def action_resume(self):
        self.ensure_one()
        if self.state == "done":
            raise UserError(_("This import is already complete. Start a new import to refresh it."))
        self.write(
            {
                "state": "running",
                "finished_at": False,
                "error_message": False,
            }
        )
        return True

    def action_start_new_import(self):
        return self.env["pharmacy.drap.catalog"].action_open_catalog_import()

    def _process_page_batch(self):
        self.ensure_one()
        Catalog = self.env["pharmacy.drap.catalog"]
        processed = 0
        while processed < PAGES_PER_CRON and self.state == "running":
            rows, last_page = Catalog._fetch_price_page(self.current_page)
            if self.current_page == 1 or not self.last_page:
                self.last_page = last_page
            Catalog._upsert_catalog_rows(rows, self.current_page, import_job=self)
            self.write(
                {
                    "current_page": self.current_page + 1,
                    "pages_processed": self.pages_processed + 1,
                    "records_processed": self.records_processed + len(rows),
                }
            )
            processed += 1
            if self.current_page > self.last_page:
                Catalog.sudo().search(
                    [
                        ("active", "=", True),
                        ("last_seen_import_id", "!=", self.id),
                    ]
                ).write({"active": False})
                self.write({"state": "done", "finished_at": fields.Datetime.now()})
                break
            if processed < PAGES_PER_CRON:
                time.sleep(PAGE_DELAY_SECONDS)

    @api.model
    def _cron_process_drap_imports(self):
        job = self.search([("state", "=", "running")], order="id asc", limit=1)
        if not job:
            return
        try:
            job._process_page_batch()
        except Exception as error:
            _logger.exception("DRAP catalog import failed on page %s", job.current_page)
            job.write(
                {
                    "state": "failed",
                    "finished_at": fields.Datetime.now(),
                    "error_message": str(error),
                }
            )
