# Pharmacy Management & POS (`pharmacy_pos`)

**Version:** `1.0.0` (Odoo 20.0 runtime compatible) | **License:** `LGPL-3`

## Summary

`pharmacy_pos` extends Odoo Inventory, Product Catalog, Point of Sale, and Reporting for retail and clinical pharmacy operations:

- **Medicine Master Data (`models/product_template.py`):** Adds `generic_salt`, `strength`, `medicine_form`, `pack_size`, `manufacturer_id`, `prescription_required`, and `rack_location` with dedicated form tabs and search filters.
- **Smart 1D & 2D GS1 Barcode Auto-Entry (`models/pharmacy_barcode_mixin.py`, `wizards/pharmacy_quick_scan_wizard.py`, `data/pk_salt_mapping.py`):** Decodes 1D EAN/UPC, 2D GS1 DataMatrix (`01`, `17`, `10`, `21`), and Pakistani DRAP AI `(240)` payloads (extracting brand, form, pack size, and `Rs` price), enforces duplicate checks, queries public APIs with offline fallback, and enriches Pakistani brand names with generic salt, Rx flag, and manufacturer.
- **Expiry Lifecycle & Enforcement (`models/stock_lot.py`, `models/stock_scrap.py`, `data/ir_cron_data.xml`):** Tracks `expiry_status` (`valid`, `near_expiry`, `critical_expiry`, `expired`), runs a daily `ir.cron` update, blocks expired batches from deliveries, internal transfers, and POS sales while allowing scrap moves with `pharmacy_loss_reason`.
- **POS Counter Controls & Thermal Receipts (`static/src/js/pos_pharmacy.js`, `static/src/xml/pos_receipt.xml`, `receipt/pos_order_receipt.xml`):** Rx verification prompt, FEFO auto-selection on 1D scans, GS1 DataMatrix scanning at checkout, expired lot blocking, `<= 30 days` critical expiry warnings, shelf/salt metadata on product cards & orderlines, and `Batch No.` / `Exp. Date` printing on thermal receipts.
- **Financial Wastage & Daily Closing Reports (`wizards/pharmacy_loss_report_wizard.py`, `reports/`, `models/pos_session.py`):** QWeb PDF Expiry & Wastage Financial Loss Report and enhanced POS Session Z-Report with payment channel buckets (`Cash`, `JazzCash / Online`, `Card`, `Customer Account / Udhar`) and Rx dispensing summary.

## Menu Locations

- **Inventory -> Products -> Quick Scan New Medicine**
- **Inventory -> Reporting -> Near Expiry Medicines (90 Days)**
- **Inventory -> Reporting -> Expired Medicines (Blocked)**
- **Inventory -> Reporting -> Expiry & Wastage Loss Report**
- **Point of Sale -> Reporting -> Expiry & Wastage Loss Report**
- **Point of Sale -> Reporting -> Daily POS Sales & Payment Summary**
