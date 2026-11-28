# Electricity Billing System — Java Edition

This Java 17 project ports the electricity billing application while retaining the original browser dashboard. The Java backend serves the existing `index.html` file and implements the same billing rules, REST endpoints, CSV inputs/exports, invoice files, and SQLite ledger.

## Requirements

- JDK 17 or newer
- Maven 3.8 or newer
- Internet access the first time Maven downloads dependencies

## Run on Windows

From this directory, run `run-java.bat` and select a mode, or use these commands:

```powershell
mvn test
mvn exec:java -Dexec.args=--web
mvn exec:java -Dexec.args=--cli
mvn exec:java -Dexec.args=--gui
mvn exec:java -Dexec.args=--demo
```

The web dashboard runs at <http://127.0.0.1:5000>. Keep the terminal open while using it.

## Billing rules

Rates are progressive, not flat-rate. Each slab applies only to the units within that slab.

| Slab (kWh) | Domestic rate | Commercial rate |
|---|---:|---:|
| 0–100 | $3.00 | $5.50 |
| 100–300 | $4.50 | $7.50 |
| 300–500 | $6.50 | $10.00 |
| Above 500 | $8.00 | $13.00 |

Domestic invoices add a $50 fixed charge and 5% tax. Commercial invoices add a $150 fixed charge and 10% tax. Invoice totals also show a 2% early-payment rebate and a 1.5% late-payment surcharge.

## Project layout

```text
java-version/
├── pom.xml
├── run-java.bat
├── config/rate_tiers.csv
├── data/sample_readings.csv
├── src/main/java/com/voltaic/billing/ElectricityBillingApplication.java
├── src/main/resources/static/index.html
└── src/test/java/com/voltaic/billing/BillingCalculationTest.java
```

At runtime, the application creates or updates `data/billing_system.db`, synchronizes `data/billing_ledger.csv`, and writes text/HTML invoices and a batch report to `invoices/`.

## REST API

| Route | Method | Purpose |
|---|---|---|
| `/` | GET | Original web dashboard |
| `/api/status` | GET | Server and ledger status |
| `/api/tiers` | GET | Domestic and commercial tariff tiers |
| `/calculate` or `/api/calculate` | POST | Calculate, save, and record an invoice |
| `/api/save_invoice` | POST | Save and mark invoice `SAVED` |
| `/batch_process` or `/api/batch` | GET | Process the configured readings CSV |
| `/api/records` | GET | Search and retrieve ledger records |
| `/api/records/export` | GET | Download the CSV ledger |
| `/api/records/deduplicate` | POST | Remove duplicate meter/month records |
| `/api/records/delete` | POST | Delete a ledger record by ID |

### Calculation request example

```json
{
  "meter": "MTR-2001",
  "name": "Sample Customer",
  "category": "Domestic",
  "units": 250,
  "month": "November 2026",
  "prev_reading": 1000,
  "curr_reading": 1250
}
```

## Notes

- The database enforces one record per meter and billing month; recalculating the same account/month updates that record.
- `config/rate_tiers.csv` is loaded at startup. `data/sample_readings.csv` is used by batch processing.
- The browser dashboard is intentionally reused without redesign so the interface remains the same as the original project.
