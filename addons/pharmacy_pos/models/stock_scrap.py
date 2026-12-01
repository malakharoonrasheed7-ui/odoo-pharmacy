from odoo import fields, models


class StockMove(models.Model):
    """Extend scrap moves (Odoo 20 replacement for stock.scrap) with pharmacy loss category."""

    _inherit = "stock.move"

    pharmacy_loss_reason = fields.Selection(
        selection=[
            ("expired", "Expired Medicine"),
            ("damaged", "Damaged / Broken Packaging"),
            ("theft", "Theft / Missing Stock"),
            ("recall", "Manufacturer Recall"),
            ("other", "Other"),
        ],
        string="Pharmacy Loss Category",
        required=False,
    )
