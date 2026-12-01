from datetime import datetime, time, timezone

from odoo import _, api, fields, models
from odoo.exceptions import UserError


class PharmacyLossReportWizard(models.TransientModel):
    """Wizard to generate Pharmacy Expiry & Wastage Financial Loss PDF reports."""

    _name = "pharmacy.loss.report.wizard"
    _description = "Pharmacy Expiry & Wastage Loss Report Wizard"

    date_from = fields.Date(
        string="From Date",
        required=True,
        default=lambda self: fields.Date.context_today(self).replace(day=1),
    )
    date_to = fields.Date(
        string="To Date",
        required=True,
        default=fields.Date.context_today,
    )
    loss_category = fields.Selection(
        selection=[
            ("all", "All Loss Categories"),
            ("expired", "Expired Medicine"),
            ("damaged", "Damaged / Broken Packaging"),
            ("theft", "Theft / Missing Stock"),
            ("recall", "Manufacturer Recall"),
            ("other", "Other"),
        ],
        string="Loss Category",
        default="all",
        required=True,
    )

    @api.constrains("date_from", "date_to")
    def _check_date_range(self):
        for wizard in self:
            if wizard.date_from and wizard.date_to and wizard.date_from > wizard.date_to:
                raise UserError(_("From Date cannot be later than To Date."))

    def _get_utc_bounds(self):
        """Convert selected date_from and date_to in user TZ to naive UTC datetimes."""
        self.ensure_one()
        user_tz = self.env.tz
        start_local = datetime.combine(self.date_from, time.min).replace(tzinfo=user_tz)
        end_local = datetime.combine(self.date_to, time.max).replace(tzinfo=user_tz)
        start_utc = start_local.astimezone(timezone.utc).replace(tzinfo=None)
        end_utc = end_local.astimezone(timezone.utc).replace(tzinfo=None)
        return start_utc, end_utc

    def _get_report_data(self):
        """Collect scrapped moves and un-scrapped expired stock valuation for PDF rendering."""
        self.ensure_one()
        start_utc, end_utc = self._get_utc_bounds()
        company = self.env.company
        currency = company.currency_id

        scrap_domain = [
            ("is_scrap", "=", True),
            ("state", "=", "done"),
            ("date", ">=", fields.Datetime.to_string(start_utc)),
            ("date", "<=", fields.Datetime.to_string(end_utc)),
            ("company_id", "in", (company.id, False)),
        ]
        if self.loss_category != "all":
            scrap_domain.append(("pharmacy_loss_reason", "=", self.loss_category))

        scrap_moves = self.env["stock.move"].search(scrap_domain, order="date desc, id desc")
        reason_labels = dict(
            self.env["stock.move"]._fields["pharmacy_loss_reason"].selection
        )

        scrapped_rows = []
        total_scrapped_qty = 0.0
        total_scrapped_loss = 0.0
        for move in scrap_moves:
            qty = move.quantity or sum(move.move_line_ids.mapped("quantity"))
            unit_cost = move.product_id.standard_price
            total_loss = currency.round(qty * unit_cost)
            lots = move.lot_ids or move.move_line_ids.mapped("lot_id")
            lot_names = ", ".join(lots.mapped("name")) if lots else "-"
            local_date = (
                fields.Datetime.context_timestamp(self, move.date).strftime("%d-%b-%Y")
                if move.date
                else "-"
            )
            reason = (
                reason_labels.get(move.pharmacy_loss_reason, _("Unspecified"))
                if move.pharmacy_loss_reason
                else _("Unspecified")
            )
            scrapped_rows.append({
                "date": local_date,
                "product_name": move.product_id.display_name,
                "generic_salt": move.product_id.generic_salt or "-",
                "lot_names": lot_names,
                "loss_reason": reason,
                "qty": qty,
                "uom": move.uom_id.name or move.product_id.uom_id.name or "",
                "unit_cost": unit_cost,
                "total_loss": total_loss,
            })
            total_scrapped_qty += qty
            total_scrapped_loss += total_loss

        expired_quants = self.env["stock.quant"].search([
            ("lot_id", "!=", False),
            ("lot_id.expiry_status", "=", "expired"),
            ("quantity", ">", 0),
            ("location_id.usage", "=", "internal"),
            ("company_id", "in", (company.id, False)),
        ])
        qty_by_lot = {}
        for quant in expired_quants:
            qty_by_lot[quant.lot_id] = qty_by_lot.get(quant.lot_id, 0.0) + quant.quantity

        unscrapped_rows = []
        total_unscrapped_qty = 0.0
        total_unscrapped_risk = 0.0
        for lot, on_hand_qty in sorted(qty_by_lot.items(), key=lambda item: (item[0].product_id.display_name, item[0].name)):
            unit_cost = lot.product_id.standard_price
            value_at_risk = currency.round(on_hand_qty * unit_cost)
            exp_dt = lot.expiration_date or lot.use_date
            unscrapped_rows.append({
                "product_name": lot.product_id.display_name,
                "lot_name": lot.name,
                "expiry_date": exp_dt.strftime("%d-%b-%Y") if exp_dt else "-",
                "qty": on_hand_qty,
                "uom": lot.product_id.uom_id.name or "",
                "unit_cost": unit_cost,
                "value_at_risk": value_at_risk,
            })
            total_unscrapped_qty += on_hand_qty
            total_unscrapped_risk += value_at_risk

        category_label = dict(self._fields["loss_category"].selection).get(
            self.loss_category, self.loss_category
        )
        return {
            "company": company,
            "currency": currency,
            "date_from": self.date_from.strftime("%d-%b-%Y"),
            "date_to": self.date_to.strftime("%d-%b-%Y"),
            "loss_category_label": category_label,
            "scrapped_rows": scrapped_rows,
            "unscrapped_rows": unscrapped_rows,
            "total_scrapped_qty": total_scrapped_qty,
            "total_scrapped_loss": currency.round(total_scrapped_loss),
            "total_unscrapped_qty": total_unscrapped_qty,
            "total_unscrapped_risk": currency.round(total_unscrapped_risk),
            "grand_total_loss": currency.round(total_scrapped_loss + total_unscrapped_risk),
        }

    def action_print_pdf_report(self):
        self.ensure_one()
        return self.env.ref("pharmacy_pos.action_report_pharmacy_loss").report_action(self)
