from datetime import datetime, time

from odoo import _, api, fields, models
from odoo.exceptions import UserError


class PharmacyQuickScanWizard(models.TransientModel):
    """Quick Scan New Medicine wizard supporting 1D EAN/UPC and 2D GS1 DataMatrix."""

    _name = "pharmacy.quick.scan.wizard"
    _inherit = ["pharmacy.barcode.mixin"]
    _description = "Quick Scan New Medicine Wizard"

    scan_input = fields.Char(
        string="Scan Barcode / GS1 DataMatrix",
        help="Place cursor here and scan medicine box with USB/Bluetooth scanner.",
    )
    barcode = fields.Char(string="GTIN / Barcode")
    existing_product_id = fields.Many2one(
        comodel_name="product.template",
        string="Existing Medicine Match",
        readonly=True,
    )
    is_duplicate = fields.Boolean(string="Duplicate Found", readonly=True)
    lookup_source = fields.Char(string="Lookup Status", readonly=True)

    name = fields.Char(string="Medicine / Brand Name")
    generic_salt = fields.Char(string="Generic / Salt Formula")
    strength = fields.Char(string="Strength / Potency")
    medicine_form = fields.Selection(
        selection=[
            ("tablet", "Tablet"),
            ("capsule", "Capsule"),
            ("syrup", "Syrup"),
            ("injection", "Injection"),
            ("drops", "Drops"),
            ("ointment", "Cream / Ointment"),
            ("inhaler", "Inhaler"),
            ("other", "Other"),
        ],
        string="Dosage Form",
    )
    pack_size = fields.Char(string="Pack Size")
    manufacturer_name = fields.Char(string="Manufacturer Name")
    manufacturer_id = fields.Many2one(
        comodel_name="res.partner",
        string="Manufacturer / Brand Company",
    )
    prescription_required = fields.Boolean(string="Prescription Required (Rx)")
    rack_location = fields.Char(string="Shelf / Rack Location")
    list_price = fields.Float(string="Sale Price", default=0.0)
    standard_price = fields.Float(string="Cost Price", default=0.0)

    lot_name = fields.Char(string="Scanned Batch / Lot (AI 10)")
    expiration_date = fields.Date(string="Scanned Expiry Date (AI 17)")
    serial_number = fields.Char(string="Scanned Serial Number (AI 21)")
    create_initial_stock = fields.Boolean(
        string="Create Initial Lot & Opening Stock",
        default=True,
    )
    opening_qty = fields.Float(string="Opening Quantity", default=1.0)

    def _populate_from_scan(self, raw_scan):
        """Parse raw scan, check duplicates, and query public APIs for metadata."""
        parsed = self._parse_pharmacy_barcode(raw_scan)
        if not parsed or not parsed.get("barcode"):
            self.lookup_source = _("Invalid or empty barcode.")
            return

        self.barcode = parsed["barcode"]
        self.lot_name = parsed.get("lot_name") or False
        self.expiration_date = parsed.get("expiration_date") or False
        self.serial_number = parsed.get("serial_number") or False

        existing = self._find_existing_medicine(parsed["barcode_candidates"])
        if existing:
            self.existing_product_id = existing.id
            self.is_duplicate = True
            self.lookup_source = _(
                "Duplicate detected: '%s' already uses barcode '%s'.",
                existing.display_name,
                existing.barcode,
            )
            return

        self.existing_product_id = False
        self.is_duplicate = False

        pk_gs1 = parsed.get("pk_gs1_data")
        if pk_gs1:
            self.name = pk_gs1.get("name") or self.name
            self.generic_salt = pk_gs1.get("generic_salt") or self.generic_salt
            self.strength = pk_gs1.get("strength") or self.strength
            self.medicine_form = pk_gs1.get("medicine_form") or self.medicine_form
            self.pack_size = pk_gs1.get("pack_size") or self.pack_size
            if pk_gs1.get("list_price"):
                self.list_price = pk_gs1["list_price"]
            self.prescription_required = bool(pk_gs1.get("prescription_required"))
            if pk_gs1.get("manufacturer_name"):
                self.manufacturer_name = pk_gs1["manufacturer_name"]
                partner = self._resolve_manufacturer_partner(pk_gs1["manufacturer_name"])
                if partner:
                    self.manufacturer_id = partner.id
            self.lookup_source = _("Decoded directly from Pakistani GS1 (240) Barcode!")
            return

        lookup = self._lookup_medicine_metadata(parsed["barcode_candidates"])
        if lookup.get("found"):
            self.lookup_source = _("Matched via %s", lookup.get("source"))
            self.name = lookup.get("name") or self.name
            self.generic_salt = lookup.get("generic_salt") or self.generic_salt
            self.strength = lookup.get("strength") or self.strength
            self.medicine_form = lookup.get("medicine_form") or self.medicine_form
            self.pack_size = lookup.get("pack_size") or self.pack_size
            self.prescription_required = bool(lookup.get("prescription_required"))
            if lookup.get("manufacturer_name"):
                self.manufacturer_name = lookup["manufacturer_name"]
                partner = self._resolve_manufacturer_partner(lookup["manufacturer_name"])
                if partner:
                    self.manufacturer_id = partner.id
        else:
            self.lookup_source = lookup.get("source")

    @api.onchange("scan_input")
    def _onchange_scan_input(self):
        if self.scan_input and self.scan_input.strip():
            self.scan_input = self.scan_input.strip()
            self._populate_from_scan(self.scan_input)

    @api.onchange("name")
    def _onchange_name_pk_salt(self):
        if self.name:
            parsed = self._parse_medicine_string(self.name)
            if parsed.get("generic_salt") and not self.generic_salt:
                self.generic_salt = parsed["generic_salt"]
            if parsed.get("strength") and not self.strength:
                self.strength = parsed["strength"]
            if parsed.get("medicine_form") and not self.medicine_form:
                self.medicine_form = parsed["medicine_form"]
            if parsed.get("pack_size") and not self.pack_size:
                self.pack_size = parsed["pack_size"]
            if parsed.get("prescription_required"):
                self.prescription_required = True
            if parsed.get("manufacturer_name") and not self.manufacturer_id:
                partner = self._resolve_manufacturer_partner(parsed["manufacturer_name"])
                if partner:
                    self.manufacturer_id = partner.id
            if parsed.get("pk_salt_matched"):
                self.lookup_source = _(
                    "Enriched from PK Salt Dictionary (%s)",
                    parsed["generic_salt"],
                )

    def action_parse_and_lookup(self):
        """Explicitly parse scan_input and trigger pharmaceutical API lookup."""
        self.ensure_one()
        raw_code = self.scan_input or self.barcode
        if not raw_code:
            raise UserError(_("Please scan or enter a barcode first."))
        self._populate_from_scan(raw_code)
        return {
            "type": "ir.actions.act_window",
            "res_model": self._name,
            "res_id": self.id,
            "view_mode": "form",
            "target": "new",
        }

    def action_create_medicine(self):
        """Create medicine product.template and optional initial GS1 stock.lot + quant."""
        self.ensure_one()
        raw_code = self.scan_input or self.barcode
        if not self.barcode and raw_code:
            self._populate_from_scan(raw_code)

        if not self.barcode:
            raise UserError(_("Please scan or enter a barcode before creating the medicine."))

        parsed = self._parse_pharmacy_barcode(self.scan_input or self.barcode)
        existing = self._find_existing_medicine(parsed.get("barcode_candidates") or [self.barcode])
        if existing:
            raise UserError(
                _(
                    "Medicine '%(product)s' already exists with barcode '%(barcode)s'.",
                    product=existing.display_name,
                    barcode=existing.barcode,
                )
            )

        if not self.name:
            raise UserError(_("Please provide the Medicine / Brand Name."))

        manufacturer = self.manufacturer_id
        if not manufacturer and self.manufacturer_name:
            manufacturer = self._resolve_manufacturer_partner(self.manufacturer_name)

        product_tmpl = self.env["product.template"].create({
            "name": self.name.strip(),
            "barcode": self.barcode.strip(),
            "is_storable": True,
            "tracking": "lot",
            "use_expiration_date": True,
            "available_in_pos": True,
            "sale_ok": True,
            "purchase_ok": True,
            "list_price": self.list_price,
            "standard_price": self.standard_price,
            "generic_salt": self.generic_salt,
            "strength": self.strength,
            "medicine_form": self.medicine_form,
            "pack_size": self.pack_size,
            "manufacturer_id": manufacturer.id if manufacturer else False,
            "prescription_required": self.prescription_required,
            "rack_location": self.rack_location,
            "scanned_lot_name": self.lot_name,
            "scanned_expiry_date": self.expiration_date,
            "scanned_opening_qty": self.opening_qty if self.create_initial_stock else 0.0,
        })

        if self.create_initial_stock and self.lot_name:
            product_tmpl.action_create_initial_lot_from_scan()

        return {
            "type": "ir.actions.act_window",
            "res_model": "product.template",
            "res_id": product_tmpl.id,
            "view_mode": "form",
            "target": "current",
        }
