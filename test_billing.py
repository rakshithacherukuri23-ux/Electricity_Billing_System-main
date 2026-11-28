import unittest
import os
import tempfile
from billing_system import Tier, TariffPlan, CustomerReading, BillingService, BillingDatabase

class TestElectricityBilling(unittest.TestCase):
    def setUp(self):
        self.service = BillingService()
        self.dom = TariffPlan.get_default_domestic()
        self.com = TariffPlan.get_default_commercial()

    def test_domestic_tier1(self):
        # 50 units: 50 * 3.00 = 150. Fixed = 50. Sub = 200. Tax 5% = 10. Total = 210.00
        r = CustomerReading("M1", "Test", "Domestic", 50, "Nov 2026")
        inv = self.service.calculate_invoice(r, self.dom)
        self.assertAlmostEqual(inv.energy_charges_subtotal, 150.0)
        self.assertAlmostEqual(inv.total_payable, 210.0)

    def test_domestic_tier2(self):
        # 250 units: 100*3 + 150*4.5 = 300 + 675 = 975. Fixed = 50. Sub = 1025. Tax 5% = 51.25. Total = 1076.25
        r = CustomerReading("M2", "Test", "Domestic", 250, "Nov 2026")
        inv = self.service.calculate_invoice(r, self.dom)
        self.assertAlmostEqual(inv.energy_charges_subtotal, 975.0)
        self.assertAlmostEqual(inv.total_payable, 1076.25)

    def test_commercial_tier2(self):
        # 250 units: 100*5.5 + 150*7.5 = 550 + 1125 = 1675. Fixed = 150. Sub = 1825. Tax 10% = 182.50. Total = 2007.50
        r = CustomerReading("M3", "Corp", "Commercial", 250, "Nov 2026")
        inv = self.service.calculate_invoice(r, self.com)
        self.assertAlmostEqual(inv.energy_charges_subtotal, 1675.0)
        self.assertAlmostEqual(inv.total_payable, 2007.50)

    def test_commercial_high_tier(self):
        # 650 units: 100*5.50 (550) + 200*7.50 (1500) + 200*10.00 (2000) + 150*13.00 (1950) = 6000
        # Fixed: 150. Subtotal: 6150. Tax 10%: 615. Total: 6765.00
        r = CustomerReading("M4", "Factory", "Commercial", 650, "Nov 2026")
        inv = self.service.calculate_invoice(r, self.com)
        self.assertAlmostEqual(inv.energy_charges_subtotal, 6000.0)
        self.assertAlmostEqual(inv.total_payable, 6765.0)

    def test_zero_units(self):
        # 0 units: Energy = 0. Fixed = 50. Tax = 2.50. Total = 52.50
        r = CustomerReading("M5", "Vacant", "Domestic", 0, "Nov 2026")
        inv = self.service.calculate_invoice(r, self.dom)
        self.assertAlmostEqual(inv.energy_charges_subtotal, 0.0)
        self.assertAlmostEqual(inv.total_payable, 52.50)

    def test_database_recording_and_deduplication(self):
        # Test real-time database recording and guarantee of zero duplicates
        with tempfile.TemporaryDirectory() as tmpdir:
            test_db = os.path.join(tmpdir, "test_ledger.db")
            test_csv = os.path.join(tmpdir, "test_ledger.csv")
            db = BillingDatabase(db_path=test_db, ledger_csv_path=test_csv)

            r1 = CustomerReading("MTR-TEST-1", "Test Customer", "Domestic", 100, "October 2026")
            inv1 = self.service.calculate_invoice(r1, self.dom)
            db.record_live_transaction(inv1, prev_reading=14000, curr_reading=14100)

            # Record identical meter and month with updated consumption (simulating live meter recalculation)
            r2 = CustomerReading("MTR-TEST-1", "Test Customer", "Domestic", 150, "October 2026")
            inv2 = self.service.calculate_invoice(r2, self.dom)
            db.record_live_transaction(inv2, prev_reading=14000, curr_reading=14150)

            records = db.get_all_records()
            # Must have exactly 1 record (ZERO duplicates allowed)
            self.assertEqual(len(records), 1)
            self.assertEqual(records[0]["units_consumed"], 150.0)
            self.assertEqual(records[0]["curr_reading"], 14150.0)

            # Deduplication method returns 0 because unique constraints already prevent duplicates
            removed = db.deduplicate()
            self.assertEqual(removed, 0)
            self.assertEqual(len(db.get_all_records()), 1)

            # Verify CSV synchronization
            self.assertTrue(os.path.exists(test_csv))
            with open(test_csv, "r", encoding="utf-8") as f:
                csv_text = f.read()
                self.assertIn("MTR-TEST-1", csv_text)
                self.assertIn("150.00", csv_text)

    def test_read_consumption_from_file_and_generate_invoices(self):
        # Explicit test for requirement: Read from file, apply commercial vs domestic rates, generate invoices
        readings_file = "data/sample_readings.csv"
        self.assertTrue(os.path.exists(readings_file))
        readings = self.service.read_readings_from_csv(readings_file)
        self.assertEqual(len(readings), 8)

        # Apply domestic vs commercial rates and generate invoices
        invoices = []
        for r in readings:
            plan = self.com if r.is_commercial() else self.dom
            inv = self.service.calculate_invoice(r, plan)
            invoices.append(inv)
            # Verify invoice generation
            self.assertTrue(inv.invoice_number.startswith("INV-"))
            self.assertGreater(inv.total_payable, 0.0)
            text_receipt = inv.generate_invoice_text()
            html_bill = inv.generate_invoice_html()
            self.assertIn("VOLTAIC", text_receipt)
            self.assertIn("VOLTAIC", html_bill)

        self.assertEqual(len(invoices), 8)

if __name__ == "__main__":
    unittest.main()
