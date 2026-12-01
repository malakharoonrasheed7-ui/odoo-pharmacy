# Project Architectural Standards (`odoo-local`)

This document defines the environment configuration, coding standards, and deployment workflow for all Odoo development tasks in this repository.

---

## 1. Environment & Infrastructure

Detected from `docker-compose.yml` and active Docker containers:

| Setting | Value |
| :--- | :--- |
| **Odoo Container** | `odoo-local-web-1` (Compose service: `web`, image: `odoo:latest`, port `8069:8069`) |
| **Database Container** | `odoo-local-db-1` (Compose service: `db`, image: `postgres:16`) |
| **Database Host / Port** | `db` / `5432` |
| **Database Credentials** | User: `odoo`, Password: `odoo` |
| **Active Odoo Database** | `odoo` (PostgreSQL container default DB is `postgres`; active Odoo instance DB is `odoo`) |
| **Custom Addons Path (Host)** | `./addons` (`/home/haroonrasheed/Projects/odoo-local/addons`) |
| **Custom Addons Path (Container)** | `/mnt/extra-addons` (`addons_path = /mnt/extra-addons` in `/etc/odoo/odoo.conf`) |
| **Web Data Volume** | `odoo-web-data` -> `/var/lib/odoo` |
| **DB Data Volume** | `odoo-db-data` -> `/var/lib/postgresql/data/pgdata` |

> **Note:** The running `odoo:latest` container currently reports `Odoo Server 20.0-20261112` with `Python 3.12.3`. Target compatibility and coding standards below follow **Odoo 18.0 Community Edition** conventions; avoid deprecated APIs and test against the active container runtime.

---

## 2. Target Framework & Module Scope

- **Target Framework:** Odoo 18.0 Community Edition
  - **Backend:** Python 3.10+ (container runs Python 3.12.3)
  - **Database:** PostgreSQL 16
  - **Views / Data:** XML
  - **Frontend / POS UI:** OWL 2 / ES Modules JavaScript (`/** @odoo-module **/`)
- **Primary Custom Module:** `pharmacy_pos`
  - **Host Directory:** `./addons/pharmacy_pos`
  - **Container Directory:** `/mnt/extra-addons/pharmacy_pos`

---

## 3. Code Quality & OCA Guidelines

All code in `pharmacy_pos` must strictly adhere to **Odoo Community Association (OCA)** guidelines:

### Directory Structure
```text
addons/pharmacy_pos/
├── __init__.py
├── __manifest__.py
├── models/
│   ├── __init__.py
│   └── ...
├── security/
│   └── ir.model.access.csv
├── views/
│   └── ...
├── data/                # Optional seed/reference data
├── static/
│   └── src/
│       ├── js/          # Or app/, overrides/, screens/, popups/
│       ├── xml/         # OWL QWeb templates
│       └── scss/
└── tests/               # Python/JS unit & integration tests
```

### Python & Models
- **Proper Model Inheritance:**
  - Use `_inherit = "model.name"` (without redefining `_name`) when extending existing Odoo models.
  - Provide explicit `_name` and `_description` on all new models.
  - Order model attributes cleanly: `_name`, `_inherit`, `_description`, `_order`, fields, compute/constrains/onchange methods, CRUD overrides (`create`, `write`, `unlink`), and business methods.
- **Modern Odoo 18 API:**
  - Use `@api.depends`, `@api.constrains`, `@api.onchange`, and `models.Model` / `models.TransientModel` properly.
  - Always call `super()` with standard Python 3 syntax and respect batch recordsets (`for record in self:` / `@api.model_create_multi`).
  - Avoid raw SQL unless strictly necessary; if used, parameterize all queries.
  - Follow PEP 8, clear naming, concise docstrings, and clean imports (`from odoo import api, fields, models, _`).

### Security & Access Control
- **Explicit `security/ir.model.access.csv`:**
  - Every custom model must have explicit ACL entries in `security/ir.model.access.csv` with unique IDs (`access_<model>_<group>`), explicit `model_id:id`, `group_id:id`, and explicit `perm_read`, `perm_write`, `perm_create`, `perm_unlink` flags.
  - Add record rules (`ir.rule`) in `security/` XML files whenever multi-company or user-level isolation is required.
  - Register `security/ir.model.access.csv` first in `__manifest__.py` `data` (before views/menus).

### XML Views & Inheritance
- **Valid XPath Expressions:**
  - Always target stable, semantic attributes such as `//field[@name='...']`, `//div[@id='...']`, `//xpath[@expr="..."]`, or `//page[@name='...']`.
  - Never rely on brittle positional XPaths (e.g., `//div[3]/span[2]`) unless no stable attribute exists.
  - Ensure `inherit_id` references the exact external XML ID (`module.xml_id`).
  - Use Odoo 18 view tags (`<list>` instead of deprecated `<tree>` for list views, `<chatter/>` where applicable).

### OWL 2 / JS & Manifest Assets
- **Modular Assets in `__manifest__.py`:**
  - Register all JS, OWL XML templates, and SCSS files cleanly under the `assets` key in `__manifest__.py` (e.g., `point_of_sale._assets_pos` for POS extensions, `web.assets_backend` for backend widgets).
  - Begin every JS module with `/** @odoo-module **/` and use clean ES module imports (`@odoo/owl`, `@web/...`, `@point_of_sale/...`).
  - Use `patch` from `@web/core/utils/patch` for extending existing POS stores, models, screens, or components without mutating prototypes directly.
  - Keep OWL templates modular with unique `t-name` identifiers prefixed with `pharmacy_pos.`.

---

## 4. Validation & Deployment Workflow

After generating or modifying any files in `./addons/pharmacy_pos`, **always** run the following checks and deployment steps before considering a change complete:

### 1. Validate Python & XML Syntax
Run syntax checks inside `odoo-local-web-1` (where `python3` and `lxml.etree` are available):

```bash
docker exec odoo-local-web-1 python3 -m compileall -q /mnt/extra-addons/pharmacy_pos && \
docker exec odoo-local-web-1 python3 -c "
import pathlib, lxml.etree as ET
for p in sorted(pathlib.Path('/mnt/extra-addons/pharmacy_pos').rglob('*.xml')):
    ET.parse(str(p))
print('All XML files valid.')
"
```

### 2. Install or Upgrade `pharmacy_pos` in Docker
Use `/entrypoint.sh odoo` inside `odoo-local-web-1` so container database flags (`--db_host db --db_port 5432 --db_user odoo --db_password odoo`) are automatically applied:

- **First-time install:**
  ```bash
  docker exec odoo-local-web-1 /entrypoint.sh odoo --stop-after-init -d odoo -i pharmacy_pos
  ```
- **Upgrade after changes:**
  ```bash
  docker exec odoo-local-web-1 /entrypoint.sh odoo --stop-after-init -d odoo -u pharmacy_pos
  ```

### 3. Restart Odoo Web Service (When Needed)
Restart `odoo-local-web-1` after Python code changes, manifest/asset updates, or module upgrades so worker processes reload cleanly, and verify logs:

```bash
docker compose restart web && docker compose logs --tail=50 web
```
