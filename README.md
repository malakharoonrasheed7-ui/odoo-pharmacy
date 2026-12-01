# Odoo Pharmacy Management & POS (`pharmacy_pos`)

A complete **Odoo 20.0** pharmacy management, batch/expiry compliance, smart barcode/GS1 DataMatrix scanning, Point of Sale (POS) counter control, and financial wastage reporting solution running in Docker (`odoo:latest` + `postgres:16`).

---

## 1. Architecture & System Overview

| Component | Details |
| :--- | :--- |
| **Odoo Module** | `pharmacy_pos` (`./addons/pharmacy_pos`) |
| **Runtime** | Odoo 20.0 (`odoo-local-web-1`, port `8069`) + PostgreSQL 16 (`odoo-local-db-1`) |
| **Database** | `odoo` |
| **Dependencies** | `base`, `product`, `stock`, `product_expiry`, `point_of_sale`, `pos_stock`, `purchase`, `account` |
| **License** | `LGPL-3` |

### High-Level Workflow

```
  [1] Medicine Entry (1D / 2D GS1 / DRAP AI 240 Scan or Form)
          │
          ▼
  [2] Stock Lot & Expiry Lifecycle (Valid / <=90d Near / <=30d Critical / Expired)
          │         ├── Daily Cron recalculates expiry status
          │         └── Expired lots blocked from transfers, deliveries & POS sales
          ▼
  [3] POS Counter Checkout (Barcode/GS1 FEFO auto-select, Rx confirmation, Receipt Batch/Exp)
          │
          ▼
  [4] Financial Closing & Wastage Reporting (Scrap Loss PDF + Z-Report Payment/Rx Summary)
```

---

## 2. How Each Feature Works

### A. Medicine Clinical & Storage Profile (`product.template`)
Located in **Inventory -> Products -> Products** (under the **Pharmacy Details** tab):
- **Clinical & Formulation Info:**
  - `generic_salt` (*Generic / Salt Formula* — indexed & tracked in chatter)
  - `strength` (*Strength / Potency*, e.g. `500mg`, `250mg/5ml`)
  - `medicine_form` (*Dosage Form*: Tablet, Capsule, Syrup, Injection, Drops, Cream / Ointment, Inhaler, Other)
  - `prescription_required` (*Prescription Required (Rx)* checkbox)
- **Packaging & Storage:**
  - `pack_size` (e.g. `1 Strip = 10 Tablets`)
  - `manufacturer_id` (*Manufacturer / Brand Company*, `res.partner`)
  - `rack_location` (*Shelf / Rack Location* — indexed for fast lookup)
- **Search & Filters:** Search or group medicines by `generic_salt`, `manufacturer_id`, `rack_location`, `medicine_form`, and `Prescription Required (Rx)` / `OTC / Non-Prescription`.

---

### B. Smart Barcode & GS1 DataMatrix Auto-Entry
Works in two places:
1. **Dedicated Wizard:** **Inventory -> Products -> Quick Scan New Medicine** (`pharmacy.quick.scan.wizard`)
2. **Product Form Bar:** Top section **Smart Barcode / GS1 Auto-Entry** on `product.template`

#### Supported Barcode Formats
- **1D Retail Barcodes:** EAN-13, UPC-A, EAN-8, GTIN-14 (e.g. `8964001788928`).
- **Standard 2D GS1 DataMatrix (Parenthesized or Raw USB HID Stream):**
  - Extracts `(01)` GTIN -> normalized barcode, `(17)` Expiry Date (`YYMMDD`, with `00` day converted to month-end), `(10)` Batch/Lot Number, and `(21)` Serial Number.
  - Handles scanners that drop FNC1 (`\x1d`) separators (e.g. `01089611015808101728082010DGH005212Z4OHPCU2T` -> GTIN `8961101580810`, Expiry `2028-08-20`, Batch `DGH005`, Serial `2Z4OHPCU2T`).
- **Pakistani DRAP GS1 AI `(240)` Embedded Payload:**
  - Example: `010896400178605410A-09517290100240loridtab1*10Rs40.00`
  - Automatically decodes:
    - Brand Name: `Lorid`
    - Dosage Form: `tablet` (`tab`)
    - Pack Size: `1*10`
    - Sale Price: `40.00` (`Rs40.00`)
    - Batch: `A-095`, Expiry: `2029-01-31`
    - Generic Salt (`Loratadine`), Manufacturer (`Ferozsons`), and `Rx` flag via `data/pk_salt_mapping.py`.

#### Multi-Source Lookup & Duplicate Guard
1. Scans immediately trigger `@api.onchange` (no extra button click needed when scanner sends Enter).
2. Duplicate check queries `product.product` and `product.template` across GTIN/EAN/UPC variants and alerts if the medicine already exists.
3. If no AI `(240)` payload is present, queries OpenFoodFacts, UPCitemdb, OpenFDA NDC, NLM RxNorm, and safe web indexers (`4s` timeout, graceful offline fallback).
4. **Built-in PK Salt Dictionary (`data/pk_salt_mapping.py`):** Typing a Pakistani brand name (e.g. `Panadol 500mg`, `Augmentin 625mg`, `Risek`, `Brufen`, `Rigix`, `Lorid`, `Flagyl`, `Azomax`, `Glucophage`, etc.) auto-fills Generic Salt, Strength, Dosage Form, Pack Size, Manufacturer, and `Rx` status.
5. Clicking **Create Medicine** creates the storable, lot-tracked, expiry-enabled POS product (`tracking='lot'`, `use_expiration_date=True`, `available_in_pos=True`) and optionally creates the initial `stock.lot` and opening `stock.quant` in one step.

---

### C. Inventory Expiry Lifecycle, Blocking & Scrap Reasons
- **Computed Fields on `stock.lot`:**
  - `days_to_expire`: Days remaining from today until `expiration_date` (or `use_date` fallback; `9999` if no expiry date).
  - `expiry_status` (color-coded badges on Lot Form & List views):
    - `valid` (Green): `> 90` days or no expiry date
    - `near_expiry` (Yellow): `31 - 90` days
    - `critical_expiry` (Orange on Form / Warning in List): `1 - 30` days
    - `expired` (Red): `<= 0` days (`is_expired_blocked = True`)
- **Daily Scheduled Action (`ir.cron`):**
  - `Pharmacy: Daily Lot Expiry Status Update` runs every **24 hours** calling `stock.lot._cron_update_pharmacy_expiry_status()` for all lots with positive stock.
- **Hard Backend Enforcement:**
  - `stock.move.line._action_done()`, `stock.picking.button_validate()`, `pos.order.action_pos_order_paid()`, and `pos.pack.operation.lot` raise a `UserError` if any user attempts to validate a delivery, internal transfer, or POS sale using an `expired` lot.
  - **Scrap Exception:** Scrap moves (`stock.move` with `is_scrap=True` or `inventory` destination) and customer returns are permitted so expired medicines can be written off cleanly.
- **Scrap Loss Categories (`stock.move`):**
  - Adds `pharmacy_loss_reason` (`Expired Medicine`, `Damaged / Broken Packaging`, `Theft / Missing Stock`, `Manufacturer Recall`, `Other`) to the Odoo 20 Scrap Form and List views (`stock.view_scrap_move_form` / `stock.view_scrap_move_list`).
- **Inventory Monitoring Menus (Inventory -> Reporting):**
  - **Near Expiry Medicines (90 Days)** (`near_expiry` & `critical_expiry` lots)
  - **Expired Medicines (Blocked)** (`expired` lots)

---

### D. Point of Sale (POS) Counter Controls & Thermal Receipts
Implemented in `static/src/js/pos_pharmacy.js`, `static/src/xml/pos_receipt.xml`, and `receipt/pos_order_receipt.xml`:
- **POS Data Loading:** Exposes product clinical fields (`generic_salt`, `strength`, `medicine_form`, `pack_size`, `prescription_required`, `rack_location`) and `stock.lot` expiry fields (`expiry_status`, `days_to_expire`, `is_expired_blocked`, `expiration_date`) to the POS frontend.
- **Prescription (Rx) Warning:** Adding any product with `prescription_required=True` opens a confirmation dialog asking the cashier to verify the doctor's prescription before adding the line.
- **Lot Selection & Expiry Enforcement:**
  - Filters `expired` lots out of `SelectLotPopup` and blocks manual/barcode entry of expired batches with an error notification.
  - Displays a non-blocking warning notification with remaining days when selecting a `critical_expiry` (`<= 30 days`) batch.
- **Seamless POS Barcode & GS1 Scanning:**
  - Patches `BarcodeReader` and `ProductScreen` so 2D GS1 DataMatrix barcodes work even with default non-GS1 POS nomenclature.
  - 2D GS1 scans auto-assign the scanned Batch `(10)` (or block if `(17)` / lot is expired).
  - 1D barcode scans on lot-tracked medicines automatically select the earliest non-expired **FEFO** batch in stock.
- **Product Card, Orderline & Thermal Receipt:**
  - POS Product Cards and Cart Orderlines subtly show `Rx`, `generic_salt`, `strength`, and `Rack: <location>`.
  - Printed thermal receipts (`point_of_sale.pos_orderline_receipt_information`) print `Batch No.: <lot_name> | Exp. Date: <DD-MMM-YYYY>` beneath each medicine line.

---

### E. Financial Loss & Daily Closing Reports
- **Expiry & Wastage Financial Loss PDF Report (`pharmacy.loss.report.wizard`):**
  - Accessible from **Point of Sale -> Reporting -> Expiry & Wastage Loss Report** and **Inventory -> Reporting -> Expiry & Wastage Loss Report**.
  - Filter by `date_from`, `date_to`, and `loss_category`.
  - **Section A:** Completed scrapped/written-off moves (`is_scrap=True`, `state='done'`) with Date, Medicine, Generic Salt, Lot, Loss Reason, Qty, Unit Cost (`standard_price`), and Total Loss.
  - **Section B:** Un-scrapped `expired` stock still sitting in internal locations with On-Hand Qty and Cost Value at Risk.
  - **Summary:** Grand Total Financial Loss box rendered to PDF via `wkhtmltopdf`.
- **Enhanced POS Session Daily Closing / Z-Report (`report.point_of_sale.report_saledetails`):**
  - Accessible from **Point of Sale -> Reporting -> Daily POS Sales & Payment Summary** (and Session closing Z-Report).
  - Appends **Pharmacy Daily Closing Summary** showing:
    - Breakdown by Payment Method & Channel (`Cash`, `JazzCash / Online`, `Card`, `Customer Account / Udhar`) with transaction counts.
    - **Prescription (Rx) Dispensing Summary:** Rx Orders, Rx Order Lines, Total Rx Units Dispensed, and Total Rx Sales Revenue.

---

## 3. Repository Structure

```text
.
├── docker-compose.yml
├── GEMINI.md
├── README.md
└── addons/
    └── pharmacy_pos/
        ├── __init__.py
        ├── __manifest__.py
        ├── data/
        │   ├── __init__.py
        │   ├── ir_cron_data.xml
        │   └── pk_salt_mapping.py
        ├── models/
        │   ├── __init__.py
        │   ├── pharmacy_barcode_mixin.py
        │   ├── pos_session.py
        │   ├── product_template.py
        │   ├── stock_lot.py
        │   └── stock_scrap.py
        ├── receipt/
        │   └── pos_order_receipt.xml
        ├── reports/
        │   ├── pharmacy_loss_report.xml
        │   ├── pharmacy_loss_report_templates.xml
        │   └── pos_session_closing_inherit.xml
        ├── security/
        │   └── ir.access.csv
        ├── static/src/
        │   ├── js/pos_pharmacy.js
        │   └── xml/pos_receipt.xml
        ├── views/
        │   ├── pharmacy_menus.xml
        │   ├── product_template_views.xml
        │   ├── stock_lot_views.xml
        │   └── stock_scrap_views.xml
        └── wizards/
            ├── __init__.py
            ├── pharmacy_loss_report_wizard.py
            ├── pharmacy_loss_report_wizard_views.xml
            ├── pharmacy_quick_scan_wizard.py
            └── pharmacy_quick_scan_wizard_views.xml
```

---

## 4. Local Setup & Deployment (Docker)

1. **Start containers:**
   ```bash
   docker compose up -d
   ```
2. **Validate Python & XML syntax:**
   ```bash
   docker exec odoo-local-web-1 python3 -m compileall -q /mnt/extra-addons/pharmacy_pos && \
   docker exec odoo-local-web-1 python3 -c "
   import pathlib, lxml.etree as ET
   for p in sorted(pathlib.Path('/mnt/extra-addons/pharmacy_pos').rglob('*.xml')):
       ET.parse(str(p))
   print('All XML files valid.')
   "
   ```
3. **Install or Upgrade `pharmacy_pos`:**
   ```bash
   # Install
   docker exec odoo-local-web-1 /entrypoint.sh odoo --stop-after-init -d odoo -i pharmacy_pos

   # Upgrade after changes
   docker exec odoo-local-web-1 /entrypoint.sh odoo --stop-after-init -d odoo -u pharmacy_pos
   ```
4. **Restart web service:**
   ```bash
   docker compose restart web
   ```
   Open Odoo at `http://localhost:8069`.
