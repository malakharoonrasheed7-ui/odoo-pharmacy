# Pharmacy Management & POS (`pharmacy_pos`)

**Version:** `1.0.0` (Odoo 20.0 runtime compatible) | **License:** `LGPL-3`

## Summary

`pharmacy_pos` extends Odoo Inventory, Product Catalog, Point of Sale, and Reporting for retail and clinical pharmacy operations:

- **Medicine Master Data (`models/product_template.py`):** Adds `generic_salt`, `strength`, `medicine_form`, `pack_size`, `manufacturer_id`, `prescription_required`, and `rack_location` with dedicated form tabs and search filters.
- **Smart 1D & 2D GS1 Barcode Auto-Entry (`models/pharmacy_barcode_mixin.py`, `wizards/pharmacy_quick_scan_wizard.py`, `data/pk_salt_mapping.py`):** Decodes 1D EAN/UPC, 2D GS1 DataMatrix (`01`, `17`, `10`, `21`), and Pakistani DRAP AI `(240)` payloads (extracting brand, form, pack size, and `Rs` price), enforces duplicate checks, queries public APIs with offline fallback, and enriches Pakistani brand names with generic salt, Rx flag, and manufacturer.
- **DRAP Local Medicine Catalog (`models/pharmacy_drap_catalog.py`):** Imports the paginated DRAP public price index in resumable scheduled batches, stores product name, composition, registration number, manufacturer/license, category, pack size, price, and effective date locally, and supports searching by medicine name or registration number while offline. Online search adds matching DRAP entries to the local catalog; no-match searches leave manual product entry available.
- **DRAP Catalog Export & Camera Scanning (`wizards/pharmacy_drap_export_wizard.py`, `static/src/js/pharmacy_drap_scanner.js`):** Exports the local catalog to CSV or Excel and opens Odoo's native barcode camera dialog from the product scan field.
- **Expiry Lifecycle & Enforcement (`models/stock_lot.py`, `models/stock_scrap.py`, `data/ir_cron_data.xml`):** Tracks `expiry_status` (`valid`, `near_expiry`, `critical_expiry`, `expired`), runs a daily `ir.cron` update, blocks expired batches from deliveries, internal transfers, and POS sales while allowing scrap moves with `pharmacy_loss_reason`.
- **POS Counter Controls & Thermal Receipts (`static/src/js/pos_pharmacy.js`, `static/src/xml/pos_receipt.xml`, `receipt/pos_order_receipt.xml`):** Rx verification prompt, FEFO auto-selection on 1D scans, GS1 DataMatrix scanning at checkout, expired lot blocking, `<= 30 days` critical expiry warnings, shelf/salt metadata on product cards & orderlines, and `Batch No.` / `Exp. Date` printing on thermal receipts.
- **Financial Wastage & Daily Closing Reports (`wizards/pharmacy_loss_report_wizard.py`, `reports/`, `models/pos_session.py`):** QWeb PDF Expiry & Wastage Financial Loss Report and enhanced POS Session Z-Report with payment channel buckets (`Cash`, `JazzCash / Online`, `Card`, `Customer Account / Udhar`) and Rx dispensing summary.

## Menu Locations

- **Inventory -> Products -> Quick Scan New Medicine**
- **Inventory -> Products -> DRAP Medicine Catalog**
- **Inventory -> Reporting -> DRAP Catalog Import Jobs** (Inventory Managers)
- **Inventory -> Reporting -> Near Expiry Medicines (90 Days)**
- **Inventory -> Reporting -> Expired Medicines (Blocked)**
- **Inventory -> Reporting -> Expiry & Wastage Loss Report**
- **Point of Sale -> Reporting -> Expiry & Wastage Loss Report**
- **Point of Sale -> Reporting -> Daily POS Sales & Payment Summary**

## DRAP Catalog workflow

Inventory Managers can open **DRAP Medicine Catalog** and choose **Import / Update DRAP Catalog**. The import discovers the current page count from DRAP, processes a limited number of pages per scheduled run, shows progress, and can be resumed after a failure. The catalog is separate from active products; importing does not create pharmacy products. A successful full import archives catalog entries no longer present on DRAP.

When creating a medicine, search the imported catalog by product name or registration number, or use **Search DRAP Online** if the local catalog has no match and internet access is available. Review the selected record, adjust product fields, and then create the product. If DRAP has no matching record, enter the medicine manually.

On the product form, use **Scan with Camera** beside the scan field to open Odoo's native camera scanner. **Scan & Auto-Fill Medicine** processes a code already entered in that field; it does not open the camera.

The DRAP price index does not list a GTIN/barcode field. Camera or handheld scans therefore fill the barcode and GS1 batch/expiry/serial data, but do not by themselves identify a DRAP catalog record; select the medicine by name or registration number. Camera access requires a secure browser context (HTTPS or localhost) and permission from the user. CSV and Excel exports include the local catalog records.
