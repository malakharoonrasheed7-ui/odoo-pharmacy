from odoo.tests.common import TransactionCase


class TestPharmacyDrapCatalog(TransactionCase):
    def test_parse_price_page(self):
        page = """
            <p>Showing page <span>1</span> of <span>42</span></p>
            <table><tbody><tr>
                <td>
                    <div class="text-sm font-medium text-gray-900">Oxaprin Injection 20mg</div>
                    <div class="text-sm text-gray-500">Enoxaparin Sodium 20mg/0.2ml</div>
                </td>
                <td>056859</td>
                <td>
                    <div class="text-sm text-gray-900">Werrick Pharmaceuticals</div>
                    <div class="text-sm text-gray-500">DML: 000340</div>
                </td>
                <td>Essential Drugs</td>
                <td>0.2mlx1's</td>
                <td><span>Rs</span><span>273.11</span></td>
                <td>17 Aug, 2026</td>
            </tr></tbody></table>
        """

        rows, last_page = self.env["pharmacy.drap.catalog"]._parse_price_page(page)

        self.assertEqual(last_page, 42)
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["name"], "Oxaprin Injection 20mg")
        self.assertEqual(rows[0]["composition"], "Enoxaparin Sodium 20mg/0.2ml")
        self.assertEqual(rows[0]["registration_number"], "056859")
        self.assertEqual(rows[0]["manufacturer"], "Werrick Pharmaceuticals")
        self.assertEqual(rows[0]["manufacturer_license"], "DML: 000340")
        self.assertEqual(rows[0]["category"], "Essential Drugs")
        self.assertEqual(rows[0]["pack_size"], "0.2mlx1's")
        self.assertEqual(rows[0]["price"], 273.11)
        self.assertEqual(rows[0]["effective_from"].isoformat(), "2026-08-17")

    def test_name_search_matches_registration_number(self):
        catalog = self.env["pharmacy.drap.catalog"].create(
            {
                "name": "Oxaprin Injection 20mg",
                "registration_number": "056859",
                "source_key": "test-drap-registration-search",
            }
        )

        result = self.env["pharmacy.drap.catalog"].name_search("056859")

        self.assertIn(
            (catalog.id, catalog.display_name),
            result,
        )

    def test_select_catalog_record_populates_product_fields(self):
        catalog = self.env["pharmacy.drap.catalog"].create(
            {
                "name": "Oxaprin Injection 20mg",
                "registration_number": "056859",
                "manufacturer": "Werrick Pharmaceuticals",
                "manufacturer_license": "DML: 000340",
                "category": "Essential Drugs",
                "pack_size": "0.2mlx1's",
                "price": 273.11,
                "effective_from": "2026-08-17",
                "source_key": "test-drap-product-prefill",
            }
        )
        wizard = self.env["pharmacy.quick.scan.wizard"].create(
            {"drap_catalog_id": catalog.id}
        )

        wizard._apply_drap_catalog_record()

        self.assertEqual(wizard.name, catalog.name)
        self.assertEqual(wizard.drap_registration_number, catalog.registration_number)
        self.assertEqual(wizard.drap_manufacturer_license, catalog.manufacturer_license)
        self.assertEqual(wizard.drap_category, catalog.category)
        self.assertEqual(wizard.pack_size, catalog.pack_size)
        self.assertEqual(wizard.list_price, catalog.price)
        self.assertEqual(wizard.drap_price_effective_from, catalog.effective_from)

    def test_source_key_is_stable(self):
        values = {
            "name": "Oxaprin Injection 20mg",
            "registration_number": "056859",
            "price": 273.11,
            "effective_from": "2026-08-17",
        }

        first_key = self.env["pharmacy.drap.catalog"]._make_source_key(values)
        second_key = self.env["pharmacy.drap.catalog"]._make_source_key(dict(values))

        self.assertEqual(first_key, second_key)

    def test_csv_and_xlsx_exports(self):
        self.env["pharmacy.drap.catalog"].create(
            {
                "name": "Oxaprin Injection 20mg",
                "registration_number": "056859",
                "price": 273.11,
                "source_key": "test-drap-export",
            }
        )
        wizard_model = self.env["pharmacy.drap.export.wizard"]

        csv_wizard = wizard_model.create({"export_format": "csv"})
        csv_wizard.action_export()
        csv_content = csv_wizard.file_data.content
        self.assertIn(b"Registration Number", csv_content)
        self.assertIn(b"056859", csv_content)

        xlsx_wizard = wizard_model.create({"export_format": "xlsx"})
        xlsx_wizard.action_export()
        xlsx_content = xlsx_wizard.file_data.content
        self.assertTrue(xlsx_content.startswith(b"PK"))
