from billing_system import TariffPlan, CustomerReading, BillingService

service = BillingService()
dom_plan = TariffPlan.get_default_domestic()
com_plan = TariffPlan.get_default_commercial()

print("========================================================================")
print("   ELECTRICITY BILL CALCULATION SYSTEM - VERIFICATION RUNNER")
print("   Requirement: Read unit consumption tiers from a file or user input,")
print("                apply commercial vs. domestic rates, and generate invoices.")
print("========================================================================\n")

# 1. User Input & Domestic Rate Tiers -> Generate Invoice
r_dom = CustomerReading("MTR-1001", "John Doe", "Domestic", 85.0, "October 2026")
inv_dom = service.calculate_invoice(r_dom, dom_plan)
print("--- [1] READ USER INPUT -> APPLY DOMESTIC RATES -> GENERATE INVOICE (85 kWh) ---")
print(inv_dom.generate_invoice_text())
inv_dom.save_to_file("invoices")

# 2. User Input & Commercial Rate Tiers -> Generate Invoice
r_com = CustomerReading("MTR-1002", "Apex Manufacturing Ltd", "Commercial", 650.0, "October 2026")
inv_com = service.calculate_invoice(r_com, com_plan)
print("--- [2] READ USER INPUT -> APPLY COMMERCIAL RATES -> GENERATE INVOICE (650 kWh) ---")
print(inv_com.generate_invoice_text())
inv_com.save_to_file("invoices")

# 3. Read Consumption Tiers from File & Batch Process -> Generate Invoices
print("--- [3] READ UNIT CONSUMPTION FROM FILE (data/sample_readings.csv) -> GENERATE INVOICES ---")
readings = service.read_readings_from_csv("data/sample_readings.csv")
invoices = []
total_units = 0.0
total_billed = 0.0

border = "+------------+---------------------------+------------+------------+---------------+"
print(border)
print(f"| {'Meter No':<10} | {'Customer Name':<25} | {'Type':<10} | {'Units':>10} | {'Total Due ($)':>13} |")
print(border)

for r in readings:
    p = com_plan if r.is_commercial() else dom_plan
    inv = service.calculate_invoice(r, p)
    inv.save_to_file("invoices")
    invoices.append(inv)
    total_units += r.units_consumed
    total_billed += inv.total_payable
    name = r.customer_name[:25]
    print(f"| {r.meter_number:<10} | {name:<25} | {r.category:<10} | {r.units_consumed:>10.2f} | {inv.total_payable:>13.2f} |")

print(border)
print(f"| {'TOTAL SUMMARY:':<49} | {total_units:>10.2f} | {total_billed:>13.2f} |")
print(border)

service.export_summary_csv(invoices, "invoices/batch_summary_report.csv")
print("\nInvoices saved to folder: invoices/")
print("Summary report saved to: invoices/batch_summary_report.csv")

