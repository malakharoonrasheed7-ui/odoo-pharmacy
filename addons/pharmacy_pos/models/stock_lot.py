from odoo import _, api, fields, models
from odoo.exceptions import UserError


class StockLot(models.Model):
    """Extend stock lots with pharmacy expiry lifecycle tracking and blocking."""

    _name = "stock.lot"
    _inherit = ["stock.lot", "pos.load.mixin"]

    @api.model
    def _load_pos_data_dependencies(self):
        return ["product.product"]

    @api.model
    def _load_pos_data_domain(self, data):
        product_ids = data["product.product"].ids if data.get("product.product") else []
        config = data.get("pos.config")
        company_ids = (config.company_id.id, False) if config else (self.env.company.id, False)
        return [
            ("product_id", "in", product_ids),
            ("company_id", "in", company_ids),
        ]

    @api.model
    def _load_pos_data_fields(self, config):
        return [
            "id",
            "name",
            "product_id",
            "expiration_date",
            "expiry_status",
            "days_to_expire",
            "is_expired_blocked",
            "write_date",
        ]

    @api.model
    def _load_pos_data_read(self, records, config):
        if not config:
            raise ValueError("config must be provided to read PoS data.")
        if self.env.user.has_group("point_of_sale.group_pos_user"):
            self.env["pos.session"].check_access("read")
            fields_list = self._load_pos_data_fields(config)
            if fields_list and "write_date" not in fields_list:
                fields_list.append("write_date")
            return records.sudo().read(fields_list, load=False) or []
        return super()._load_pos_data_read(records, config)

    expiry_status = fields.Selection(
        selection=[
            ("valid", "Valid"),
            ("near_expiry", "Near Expiry (<= 90 Days)"),
            ("critical_expiry", "Critical Expiry (<= 30 Days)"),
            ("expired", "Expired"),
        ],
        string="Expiry Status",
        compute="_compute_expiry_status",
        store=True,
        index=True,
    )
    days_to_expire = fields.Integer(
        string="Days Until Expiry",
        compute="_compute_expiry_status",
        store=True,
    )
    is_expired_blocked = fields.Boolean(
        string="Expired & Blocked",
        compute="_compute_expiry_status",
        store=True,
        default=False,
    )

    @api.depends("expiration_date", "use_date")
    def _compute_expiry_status(self):
        """Compute expiry status, remaining days, and sale block flag."""
        now = fields.Datetime.now()
        today = now.date()
        for lot in self:
            expiry_dt = lot.expiration_date or lot.use_date
            if not expiry_dt:
                lot.expiry_status = "valid"
                lot.days_to_expire = 9999
                lot.is_expired_blocked = False
                continue

            days = (expiry_dt.date() - today).days
            if expiry_dt <= now and days > 0:
                days = 0

            lot.days_to_expire = days
            if days <= 0:
                lot.expiry_status = "expired"
                lot.is_expired_blocked = True
            elif days <= 30:
                lot.expiry_status = "critical_expiry"
                lot.is_expired_blocked = False
            elif days <= 90:
                lot.expiry_status = "near_expiry"
                lot.is_expired_blocked = False
            else:
                lot.expiry_status = "valid"
                lot.is_expired_blocked = False

    @api.model
    def _cron_update_pharmacy_expiry_status(self):
        """Recompute pharmacy expiry statuses daily for all active lots with stock."""
        quants = self.env["stock.quant"].search([
            ("lot_id", "!=", False),
            ("quantity", ">", 0),
            ("location_id.usage", "in", ("internal", "transit")),
        ])
        lots = quants.mapped("lot_id")
        if lots:
            lots._compute_expiry_status()
        return True


class StockMoveLine(models.Model):
    """Block validation of non-scrap stock moves containing expired lots."""

    _inherit = "stock.move.line"

    def _check_pharmacy_expired_lots(self):
        """Raise UserError if any non-scrap transfer or delivery uses an expired lot."""
        for line in self:
            if not line.lot_id or line.state == "cancel":
                continue
            # Allow scrapping expired stock or inventory write-offs/customer returns
            if (
                line.move_id.is_scrap
                or line.is_inventory
                or line.location_dest_id.usage == "inventory"
                or line.location_id.usage == "customer"
            ):
                continue
            if line.lot_id.expiry_status == "expired":
                raise UserError(
                    _(
                        "Cannot validate movement for expired batch/lot '%(lot)s' "
                        "of product '%(product)s'. Please move expired stock to Scrap instead.",
                        lot=line.lot_id.name,
                        product=line.product_id.display_name,
                    )
                )

    def _action_done(self):
        self._check_pharmacy_expired_lots()
        return super()._action_done()


class StockPicking(models.Model):
    """Block picking validation early when expired lots are assigned."""

    _inherit = "stock.picking"

    def button_validate(self):
        self.move_line_ids._check_pharmacy_expired_lots()
        return super().button_validate()


class PosOrder(models.Model):
    """Block POS order payment validation when an order line uses an expired lot."""

    _inherit = "pos.order"

    def _check_pharmacy_expired_lots(self):
        """Raise UserError if any positive POS order line references an expired lot."""
        StockLot = self.env["stock.lot"]
        for order in self:
            for line in order.lines:
                if line.qty <= 0 or not line.pack_lot_ids:
                    continue
                for pack_lot in line.pack_lot_ids:
                    if not pack_lot.lot_name:
                        continue
                    lot = StockLot.search(
                        [
                            ("product_id", "=", line.product_id.id),
                            ("name", "=", pack_lot.lot_name),
                            ("company_id", "in", (order.company_id.id, False)),
                        ],
                        limit=1,
                    )
                    if lot and lot.expiry_status == "expired":
                        raise UserError(
                            _(
                                "Cannot sell expired batch/lot '%(lot)s' "
                                "for product '%(product)s' in Point of Sale.",
                                lot=lot.name,
                                product=line.product_id.display_name,
                            )
                        )

    def action_pos_order_paid(self):
        self._check_pharmacy_expired_lots()
        return super().action_pos_order_paid()


class PosPackOperationLot(models.Model):
    """Enforce expired lot blocking directly on POS pack lot lines."""

    _inherit = "pos.pack.operation.lot"

    @api.constrains("lot_name", "pos_order_line_id")
    def _check_pharmacy_expired_pos_lot(self):
        StockLot = self.env["stock.lot"]
        for pack_lot in self:
            line = pack_lot.pos_order_line_id
            if not line or line.qty <= 0 or not pack_lot.lot_name:
                continue
            lot = StockLot.search(
                [
                    ("product_id", "=", line.product_id.id),
                    ("name", "=", pack_lot.lot_name),
                    ("company_id", "in", (line.order_id.company_id.id, False)),
                ],
                limit=1,
            )
            if lot and lot.expiry_status == "expired":
                raise UserError(
                    _(
                        "Cannot assign expired batch/lot '%(lot)s' "
                        "to POS order line for '%(product)s'.",
                        lot=lot.name,
                        product=line.product_id.display_name,
                    )
                )
