from datetime import datetime, time

from odoo import _, api, fields, models
from odoo.exceptions import UserError


class ProductTemplate(models.Model):
    """Extend product template with pharmacy-specific clinical and barcode scan fields."""

    _name = "product.template"
    _inherit = ["product.template", "pharmacy.barcode.mixin"]

    generic_salt = fields.Char(
        string="Generic / Salt Formula",
        index=True,
        tracking=True,
    )
    strength = fields.Char(
        string="Strength / Potency",
        help="e.g., 500mg, 250mg/5ml",
    )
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
    pack_size = fields.Char(
        string="Pack Size",
        help="e.g., 1 Strip = 10 Tablets",
    )
    manufacturer_id = fields.Many2one(
        comodel_name="res.partner",
        string="Manufacturer / Brand Company",
    )
    prescription_required = fields.Boolean(
        string="Prescription Required (Rx)",
        default=False,
    )
    rack_location = fields.Char(
        string="Shelf / Rack Location",
        index=True,
    )
    drap_catalog_id = fields.Many2one(
        comodel_name="pharmacy.drap.catalog",
        string="DRAP Catalog Record",
        ondelete="set null",
        copy=False,
    )
    drap_registration_number = fields.Char(
        string="DRAP Registration Number",
        index=True,
        copy=False,
    )
    drap_composition = fields.Text(
        string="DRAP Composition / Description",
        copy=False,
    )
    drap_manufacturer_license = fields.Char(
        string="DRAP Manufacturer License",
        copy=False,
    )
    drap_category = fields.Char(string="DRAP Category", copy=False)
    drap_price_effective_from = fields.Date(
        string="DRAP Price Effective From",
        copy=False,
    )
    scan_barcode_input = fields.Char(
        string="Scan Barcode / GS1 DataMatrix",
        help="Scan a 1D EAN/UPC barcode or 2D GS1 DataMatrix to auto-fill medicine details.",
    )
    scanned_lot_name = fields.Char(
        string="Scanned Batch / Lot (AI 10)",
    )
    scanned_expiry_date = fields.Date(
        string="Scanned Expiry Date (AI 17)",
    )
    scanned_opening_qty = fields.Float(
        string="Opening Stock Qty",
        default=0.0,
    )
    scan_lookup_note = fields.Char(
        string="Barcode Lookup Status",
        readonly=True,
    )

    def _apply_scanned_barcode_data(self, raw_scan):
        """Parse scanned 1D/GS1 code, check duplicates, and auto-fill medicine fields."""
        parsed = self._parse_pharmacy_barcode(raw_scan)
        if not parsed or not parsed.get("barcode"):
            return {"parsed": parsed, "duplicate": self.env["product.template"]}

        exclude_id = self._origin.id if self._origin else (self.id if isinstance(self.id, int) else False)
        existing = self._find_existing_medicine(
            parsed["barcode_candidates"],
            exclude_tmpl_id=exclude_id,
        )
        if existing:
            return {"parsed": parsed, "duplicate": existing}

        if parsed.get("lot_name"):
            self.scanned_lot_name = parsed["lot_name"]
        if parsed.get("expiration_date"):
            self.scanned_expiry_date = parsed["expiration_date"]

        pk_gs1 = parsed.get("pk_gs1_data")
        if pk_gs1:
            self.barcode = parsed["barcode"]
            self.is_storable = True
            self.tracking = "lot"
            self.use_expiration_date = True
            self.available_in_pos = True
            self.sale_ok = True
            self.purchase_ok = True
            if pk_gs1.get("name"):
                self.name = pk_gs1["name"]
            if pk_gs1.get("generic_salt"):
                self.generic_salt = pk_gs1["generic_salt"]
            if pk_gs1.get("strength"):
                self.strength = pk_gs1["strength"]
            if pk_gs1.get("medicine_form"):
                self.medicine_form = pk_gs1["medicine_form"]
            if pk_gs1.get("pack_size"):
                self.pack_size = pk_gs1["pack_size"]
            if pk_gs1.get("list_price"):
                self.list_price = pk_gs1["list_price"]
            self.prescription_required = bool(pk_gs1.get("prescription_required"))
            if pk_gs1.get("manufacturer_name"):
                partner = self._resolve_manufacturer_partner(pk_gs1["manufacturer_name"])
                if partner:
                    self.manufacturer_id = partner.id
            self.scan_lookup_note = _("Decoded directly from Pakistani GS1 (240) Barcode!")
            return {"parsed": parsed, "duplicate": self.env["product.template"], "lookup": {"found": True, "source": self.scan_lookup_note}}

        lookup = self._lookup_medicine_metadata(parsed["barcode_candidates"])
        self.barcode = parsed["barcode"]
        self.is_storable = True
        self.tracking = "lot"
        self.use_expiration_date = True
        self.available_in_pos = True
        self.sale_ok = True
        self.purchase_ok = True

        if lookup.get("found"):
            if not self.name and lookup.get("name"):
                self.name = lookup["name"]
            if not self.generic_salt and lookup.get("generic_salt"):
                self.generic_salt = lookup["generic_salt"]
            if not self.strength and lookup.get("strength"):
                self.strength = lookup["strength"]
            if not self.medicine_form and lookup.get("medicine_form"):
                self.medicine_form = lookup["medicine_form"]
            if not self.pack_size and lookup.get("pack_size"):
                self.pack_size = lookup["pack_size"]
            if lookup.get("prescription_required"):
                self.prescription_required = True
            if not self.manufacturer_id and lookup.get("manufacturer_name"):
                partner = self._resolve_manufacturer_partner(lookup["manufacturer_name"])
                if partner:
                    self.manufacturer_id = partner.id
            self.scan_lookup_note = _("Matched via %s", lookup.get("source"))
        elif self.name:
            # Enrich from PK salt dictionary if user already typed a brand name
            local_parsed = self._parse_medicine_string(self.name)
            if local_parsed.get("generic_salt") and not self.generic_salt:
                self.generic_salt = local_parsed["generic_salt"]
            if local_parsed.get("strength") and not self.strength:
                self.strength = local_parsed["strength"]
            if local_parsed.get("medicine_form") and not self.medicine_form:
                self.medicine_form = local_parsed["medicine_form"]
            if local_parsed.get("pack_size") and not self.pack_size:
                self.pack_size = local_parsed["pack_size"]
            if local_parsed.get("prescription_required"):
                self.prescription_required = True
            if local_parsed.get("pk_salt_matched"):
                self.scan_lookup_note = _(
                    "Barcode parsed; enriched from PK Salt Dictionary (%s).",
                    local_parsed["generic_salt"],
                )
            else:
                self.scan_lookup_note = lookup.get("source")
        else:
            self.scan_lookup_note = lookup.get("source")

        return {"parsed": parsed, "duplicate": self.env["product.template"], "lookup": lookup}

    @api.onchange("scan_barcode_input")
    def _onchange_scan_barcode_input(self):
        if not self.scan_barcode_input:
            return
        cleaned_scan = self.scan_barcode_input.strip()
        if not cleaned_scan:
            return
        self.scan_barcode_input = cleaned_scan
        res = self._apply_scanned_barcode_data(cleaned_scan)
        duplicate = res.get("duplicate")
        if duplicate:
            self.scan_lookup_note = _(
                "Duplicate barcode! Already assigned to '%s' (%s).",
                duplicate.display_name,
                duplicate.barcode,
            )
            return {
                "warning": {
                    "title": _("Duplicate Medicine Barcode"),
                    "message": _(
                        "Barcode '%(barcode)s' already belongs to existing medicine '%(product)s'.",
                        barcode=res["parsed"].get("barcode"),
                        product=duplicate.display_name,
                    ),
                }
            }

    def action_scan_and_autofill_medicine(self):
        """Parse scan_barcode_input, validate duplicates, and auto-populate fields."""
        for template in self:
            raw_code = template.scan_barcode_input or template.barcode
            if not raw_code:
                raise UserError(
                    _(
                        "Nothing has been scanned yet. Click 'Scan with Camera' next to the scan field, "
                        "or focus that field and scan with a handheld reader."
                    )
                )
            res = template._apply_scanned_barcode_data(raw_code)
            duplicate = res.get("duplicate")
            if duplicate:
                raise UserError(
                    _(
                        "Barcode '%(barcode)s' already exists on medicine '%(product)s'. Duplicate products are not allowed.",
                        barcode=res["parsed"].get("barcode"),
                        product=duplicate.display_name,
                    )
                )
        return True

    def action_create_initial_lot_from_scan(self):
        """Create initial stock.lot and optional opening stock from scanned GS1 batch/expiry."""
        self.ensure_one()
        if not self.scanned_lot_name:
            raise UserError(_("No Batch / Lot Number was extracted from the scanned barcode."))
        variant = self.product_variant_id or self.product_variant_ids[:1]
        if not variant:
            raise UserError(_("Please save the medicine product before creating a lot."))

        lot_vals = {
            "name": self.scanned_lot_name.strip(),
            "product_id": variant.id,
            "company_id": self.company_id.id or self.env.company.id,
        }
        if self.scanned_expiry_date:
            exp_dt = datetime.combine(self.scanned_expiry_date, time(23, 59, 59))
            lot_vals["expiration_date"] = exp_dt

        StockLot = self.env["stock.lot"]
        lot = StockLot.search(
            [
                ("name", "=", lot_vals["name"]),
                ("product_id", "=", variant.id),
                ("company_id", "in", (lot_vals["company_id"], False)),
            ],
            limit=1,
        )
        if not lot:
            lot = StockLot.create(lot_vals)
        elif self.scanned_expiry_date and not lot.expiration_date:
            lot.expiration_date = lot_vals["expiration_date"]

        if self.scanned_opening_qty > 0:
            stock_loc = self.env.ref("stock.stock_location_stock", raise_if_not_found=False)
            if not stock_loc:
                stock_loc = self.env["stock.location"].search(
                    [("usage", "=", "internal"), ("company_id", "in", (lot_vals["company_id"], False))],
                    limit=1,
                )
            if stock_loc:
                self.env["stock.quant"]._update_available_quantity(
                    variant,
                    stock_loc,
                    self.scanned_opening_qty,
                    lot_id=lot,
                )

        return {
            "type": "ir.actions.act_window",
            "res_model": "stock.lot",
            "res_id": lot.id,
            "view_mode": "form",
            "target": "current",
        }

    @api.model
    def _load_pos_data_fields(self, config_id):
        fields_list = super()._load_pos_data_fields(config_id)
        pharmacy_fields = [
            "generic_salt",
            "strength",
            "medicine_form",
            "pack_size",
            "prescription_required",
            "rack_location",
        ]
        for field_name in pharmacy_fields:
            if field_name not in fields_list:
                fields_list.append(field_name)
        return fields_list


class ProductProduct(models.Model):
    """Expose pharmacy clinical fields on product.product POS payload."""

    _inherit = "product.product"

    @api.model
    def _load_pos_data_fields(self, config):
        fields_list = super()._load_pos_data_fields(config)
        pharmacy_fields = [
            "generic_salt",
            "strength",
            "medicine_form",
            "pack_size",
            "prescription_required",
            "rack_location",
        ]
        for field_name in pharmacy_fields:
            if field_name not in fields_list:
                fields_list.append(field_name)
        return fields_list
