# Electricity Billing System — Java Project Document

## 1. Project summary

The Java Edition is a local electricity billing and customer ledger application for Domestic and Commercial accounts. It calculates progressive slab charges from meter consumption, creates invoices, processes CSV readings, and stores transaction history in SQLite with a synchronized CSV export.

The browser UI is the original project dashboard, served by the Java application. The same dashboard can therefore be used with the Java REST backend without changing its layout or interaction flow.

## 2. Functional specification

### Inputs

- Customer meter number, name, tariff category, consumed units, and billing month.
- Previous/current AMI meter readings for displaying and saving dial values.
- Rate tiers from `config/rate_tiers.csv`.
- Batch customer records from `data/sample_readings.csv`.

### Calculation

For each slab, bill only the units falling within its range:

`Energy charges = Σ (units in slab × slab rate)`

`Subtotal = energy charges + fixed monthly charge`

`Tax = subtotal × category tax rate`

`Total payable = subtotal + tax`

Domestic uses $50 fixed charges and 5% tax. Commercial uses $150 fixed charges and 10% tax. The system also calculates the displayed 2% prompt-payment rebate and 1.5% late surcharge.

### Outputs and persistence

- Itemized text and print-ready HTML invoices under `invoices/`.
- Batch summary CSV under `invoices/batch_summary_report.csv`.
- SQLite live ledger in `data/billing_system.db`.
- CSV audit ledger in `data/billing_ledger.csv`.
- Web dashboard at `http://127.0.0.1:5000`.

### Duplicate handling

The unique key `(meter_number, billing_month)` guarantees one current ledger record for each account and billing cycle. Recalculating that account/month updates the existing record. A deduplication endpoint is also provided.

## 3. Technologies

- Java 17
- JDK built-in `HttpServer` and Swing
- Maven
- SQLite JDBC
- Jackson JSON
- JUnit 5
- Existing HTML, CSS, and JavaScript dashboard

## 4. Components

`ElectricityBillingApplication.java` contains the billing models/engine, REST server, data access, CSV utilities, CLI, and small Swing desktop entry point. The Maven test suite checks representative Domestic/Commercial calculations and zero-unit billing.

The Java backend exposes the route contracts required by the existing dashboard, including live calculation, invoice save, batch processing, ledger search/export, deletion, and deduplication.

## 5. Setup and execution

1. Install JDK 17+ and Maven 3.8+.
2. Open a terminal in the `java-version` directory.
3. Run `mvn test` to execute the tests.
4. Run `mvn exec:java -Dexec.args=--web` to start the dashboard and REST service.
5. Use `mvn exec:java -Dexec.args=--cli`, `--gui`, or `--demo` for the other modes.

On Windows, `run-java.bat` provides a menu for these commands.

## 6. Example calculation

Domestic usage of 250 kWh:

- First 100 kWh: 100 × $3.00 = $300.00
- Next 150 kWh: 150 × $4.50 = $675.00
- Energy subtotal: $975.00
- Fixed charge: $50.00
- Tax: 5% × $1,025.00 = $51.25
- Amount due: **$1,076.25**

