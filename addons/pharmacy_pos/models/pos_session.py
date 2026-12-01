from odoo import api, models


class PosSession(models.Model):
    """Include stock.lot in POS session data loading for expiry tracking."""

    _inherit = "pos.session"

    @api.model
    def _load_pos_data_models(self, config):
        pos_data_models = super()._load_pos_data_models(config)
        if "stock.lot" not in pos_data_models:
            pos_data_models.append("stock.lot")
        return pos_data_models


class PosOrderLine(models.Model):
    """Enrich POS lot lookup payload with pharmacy expiry status fields."""

    _inherit = "pos.order.line"

    @api.model
    def get_existing_lots(self, company_id, config_id, product_id):
        lots_data = super().get_existing_lots(company_id, config_id, product_id)
        lot_ids = [item["id"] for item in lots_data if item.get("id")]
        if not lot_ids:
            return lots_data
        lots_by_id = {
            lot.id: lot
            for lot in self.sudo().env["stock.lot"].browse(lot_ids)
        }
        for item in lots_data:
            lot = lots_by_id.get(item.get("id"))
            if lot:
                item["expiry_status"] = lot.expiry_status
                item["days_to_expire"] = lot.days_to_expire
                item["is_expired_blocked"] = lot.is_expired_blocked
            else:
                item["expiry_status"] = "valid"
                item["days_to_expire"] = 9999
                item["is_expired_blocked"] = False
        return lots_data


class PosOrderReceipt(models.AbstractModel):
    """Include batch number and formatted expiration date on POS thermal receipts."""

    _inherit = "pos.order.receipt"

    def _order_receipt_generate_line_data(self):
        line_data = super()._order_receipt_generate_line_data()
        StockLot = self.sudo().env["stock.lot"]
        for data, line in zip(line_data, self.lines):
            lot_details = []
            if line.pack_lot_ids:
                for pack_lot in line.pack_lot_ids:
                    if not pack_lot.lot_name:
                        continue
                    lot = StockLot.search(
                        [
                            ("product_id", "=", line.product_id.id),
                            ("name", "=", pack_lot.lot_name),
                            ("company_id", "in", (line.order_id.company_id.id, False)),
                        ],
                        limit=1,
                    )
                    exp_str = False
                    if lot and (lot.expiration_date or lot.use_date):
                        exp_dt = lot.expiration_date or lot.use_date
                        exp_str = exp_dt.strftime("%d-%b-%Y")
                    lot_details.append({
                        "lot_name": pack_lot.lot_name,
                        "expiration_date": exp_str,
                    })
            data["pharmacy_lot_details"] = lot_details or False
            if lot_details:
                data["lot_names"] = False
        return line_data


class ReportPointOfSaleSaleDetails(models.AbstractModel):
    """Extend POS Z-Report / daily closing details with pharmacy payment and Rx metrics."""

    _inherit = "report.point_of_sale.report_saledetails"

    @api.model
    def _classify_pharmacy_payment_method(self, payment_method):
        """Classify POS payment method into pharmacy closing summary buckets."""
        name_lower = (payment_method.name or "").lower()
        if payment_method.type == "cash" or payment_method.journal_id.type == "cash":
            return "Cash"
        if payment_method.type == "pay_later" or any(
            kw in name_lower for kw in ("account", "udhar", "credit", "pay later")
        ):
            return "Customer Account / Udhar"
        if payment_method.payment_method_type == "terminal" or any(
            kw in name_lower for kw in ("card", "visa", "master", "debit", "pos")
        ):
            return "Card"
        return "JazzCash / Online"

    @api.model
    def get_sale_details(self, date_start=False, date_stop=False, config_ids=False, session_ids=False, **kwargs):
        res = super().get_sale_details(
            date_start=date_start,
            date_stop=date_stop,
            config_ids=config_ids,
            session_ids=session_ids,
            **kwargs,
        )
        if not session_ids:
            date_start, date_stop = self._get_date_start_and_date_stop(date_start, date_stop)

        domain = self._get_domain(date_start, date_stop, config_ids, session_ids, **kwargs)
        orders = self.env["pos.order"].search(domain).filtered(lambda o: o.state != "cancel")

        currency = res.get("currency", {}).get("user_currency") or self.env.company.currency_id
        payment_by_method = {}
        bucket_totals = {
            "Cash": 0.0,
            "JazzCash / Online": 0.0,
            "Card": 0.0,
            "Customer Account / Udhar": 0.0,
        }

        for order in orders:
            for payment in order.payment_ids:
                pm = payment.payment_method_id
                category = self._classify_pharmacy_payment_method(pm)
                amount = payment.amount
                if order.currency_id and order.currency_id != currency:
                    amount = order.currency_id._convert(
                        amount,
                        currency,
                        order.company_id,
                        payment.payment_date or order.date_order,
                    )
                entry = payment_by_method.setdefault(
                    pm.id,
                    {
                        "name": pm.name,
                        "category": category,
                        "tx_count": 0,
                        "total": 0.0,
                    },
                )
                entry["tx_count"] += 1
                entry["total"] += amount
                bucket_totals[category] = bucket_totals.get(category, 0.0) + amount

        rx_lines = orders.mapped("lines").filtered(
            lambda l: l.qty > 0 and l.product_id.prescription_required
        )
        rx_orders = rx_lines.mapped("order_id")

        res["pharmacy_payment_summary"] = sorted(
            [
                {
                    **vals,
                    "total": currency.round(vals["total"]),
                }
                for vals in payment_by_method.values()
            ],
            key=lambda x: (x["category"], x["name"]),
        )
        res["pharmacy_payment_buckets"] = [
            {"category": cat, "total": currency.round(amt)}
            for cat, amt in bucket_totals.items()
        ]
        res["pharmacy_rx_summary"] = {
            "rx_order_count": len(rx_orders),
            "rx_line_count": len(rx_lines),
            "rx_qty_total": sum(rx_lines.mapped("qty")),
            "rx_revenue_total": currency.round(sum(rx_lines.mapped("price_subtotal_incl"))),
        }
        return res
