# Electricity Bill Calculation System

> **Overview**:
> *Read unit consumption tiers from a file or user input, apply commercial vs. domestic rates, and generate invoices.*

A high-performance, standalone electricity billing and customer management platform designed for modern electric utilities. Built with a zero-dependency architecture, this platform features progressive slab consumption calculations, dual-mode Smart Meter AMI index inputs, category-specific tariffs for **Domestic (Residential)** and **Commercial (Enterprise)** consumers, a responsive web dashboard with live invoice rendering, a desktop GUI with interactive tier allocation meters, and comprehensive batch processing.

---

## Core Capabilities & Implementation

| Requirement Component | Project Implementation | Core File References |
| :--- | :--- | :--- |
| **1. Read Unit Consumption Tiers from File or User Input** | **From File**: Dynamically ingests progressive rate slab tiers from [`config/rate_tiers.csv`](config/rate_tiers.csv) and batch customer readings from [`data/sample_readings.csv`](data/sample_readings.csv).<br>**From User Input**: Interactive keyboard input via CLI, cumulative Smart Meter AMI dials ($\text{Current} - \text{Previous} = \text{Units Billed}$), live consumption scrubber slider, and Desktop GUI inputs. | [`billing_system.py`](billing_system.py)<br>[`config/rate_tiers.csv`](config/rate_tiers.csv)<br>[`data/sample_readings.csv`](data/sample_readings.csv)<br>[`index.html`](index.html) |
| **2. Apply Commercial vs. Domestic Rates** | **Domestic Structure (LT-1A)**: Tier 1 ($3.00), Tier 2 ($4.50), Tier 3 ($6.50), Tier 4 ($8.00) + $50.00 Base Service Charge + 5.0% State Duty.<br>**Commercial Structure (LT-2)**: Tier 1 ($5.50), Tier 2 ($7.50), Tier 3 ($10.00), Tier 4 ($13.00) + $150.00 Infrastructure Fee + 10.0% State Duty. | [`billing_system.py`](billing_system.py)<br>[`config/rate_tiers.csv`](config/rate_tiers.csv) |
| **3. Generate Invoices** | **Multi-Format Invoice Generation**: Generates itemized ASCII text receipts (`.txt`), print-ready HTML statements (`.html`), bulk summary reports (`batch_summary_report.csv`), and persistent zero-duplicate records in the SQLite database (`data/billing_system.db`) and synced CSV audit ledger (`data/billing_ledger.csv`). | [`invoices/`](invoices/)<br>[`data/billing_system.db`](data/billing_system.db)<br>[`data/billing_ledger.csv`](data/billing_ledger.csv) |

---

## Key Highlights & Architectural Features

1. **Smart Meter AMI Dual-Input Engine**:
   - **Cumulative Dial Arithmetic**: Computes billed energy using real-world meter index subtraction:
     $$\text{Units Billed (kWh)} = \text{Current Meter Index} - \text{Previous Meter Index}$$
   - **Interactive Live Scrubber**: Allows operators to drag the consumption slider or enter direct kWh values with instant two-way synchronization.
   - **Anomaly & Rollover Detection**: Built-in safeguards flag counter rollovers or erroneous backwards readings.

2. **Progressive Consumption Tier (Slab) Calculation**:
   - Accurately splits energy consumption across progressive regulatory slabs rather than flat rate multiplication.
   - Distinct rate matrices for Domestic (Residential) and Commercial (Business/Industrial) consumers.
   - Configurable tariff structures loadable dynamically from [`config/rate_tiers.csv`](config/rate_tiers.csv).

3. **Authentic Utility Billing Statements & Remittance Stubs**:
   - **Enterprise Printable HTML Statements**: Styled after national power utilities with official branding, Consumer Account Numbers (`CA-8049-XXXX`), connection load ratings (`5.00 kW` / `25.00 kW`), supply voltage, grid feeder substation IDs, and power factor compliance.
   - **Payment Incentive Deadlines**:
     - *Prompt Payment Rebate (-2%)*: Discount applied for payments settled within 10 days of issuance.
     - *Net Due Amount*: Standard settlement window (15-day cycle).
     - *Late Payment Surcharge (+1.5%)*: Regulatory penalty for settlements after due date.
   - **Remittance Advice Slip**: Perforated slip with high-density Code 128 vector barcodes and mobile QR codes for instant online/app settlement.

4. **6-Month Historical Energy Consumption Graph**:
   - Dynamic bar chart comparing 6-month historical usage (May through October) with average daily consumption (`kWh/day`) metrics.

5. **Carbon Footprint & Environmental Impact KPI**:
   - Live carbon emissions calculated via EPA emission standards ($0.385\text{ kg CO}_2\text{e}$ per kWh).
   - Real-time tree offset equivalence computation.

6. **Three Execution Modes (100% Zero-Dependency)**:
   - **Fullstack Web Platform**: Built-in Python HTTP server serving the interactive web dashboard on `http://127.0.0.1:5000` with REST API endpoints.
   - **Modern Desktop GUI**: Native Tkinter application featuring a visual color-coded **Progressive Tier Allocation Meter** (Green, Blue, Amber, Red), quick customer presets, and live preview.
   - **Console CLI & Automated Demo**: Command-line interface for rapid manual entries, automated test runs, and batch processing.

---

## Tariff Slabs & Structure

| Tier Bracket | Range (kWh) | Domestic Rate ($/unit) | Commercial Rate ($/unit) | Color Indicator |
| :--- | :--- | :---: | :---: | :---: |
| **Tier 1** | 0 to 100 units | $3.00 | $5.50 | 🟢 Green |
| **Tier 2** | 101 to 300 units | $4.50 | $7.50 | 🔵 Blue |
| **Tier 3** | 301 to 500 units | $6.50 | $10.00 | 🟡 Amber |
| **Tier 4** | Above 500 units | $8.00 | $13.00 | 🔴 Red |
| **Fixed Infrastructure** | Monthly base service fee | $50.00 | $150.00 | — |
| **Electricity Duty / Tax** | Statutory state tax rate | 5.0% | 10.0% | — |

---

## Project Structure

```text
Electricity_Billing_System/
│
├── billing_system.py           # Core engine: Data models, calculation service, REST API, Tkinter GUI & CLI
├── index.html                  # Fullstack responsive web dashboard (Smart Meter dials, history chart, printable bill)
├── test_billing.py             # Automated unit test suite (100% passing across all edge cases)
├── run_demo.py                 # Live demonstration runner (Domestic, Commercial & Batch CSV)
├── run.bat                     # Windows interactive launch menu (Web, GUI, Demo, CLI, Tests)
├── start_web.bat               # 1-Click launcher for Fullstack Web Dashboard (http://127.0.0.1:5000)
│
├── config/
│   └── rate_tiers.csv          # Progressive rate slab configuration table
│
├── data/
│   ├── sample_readings.csv     # Production batch meter readings (Residential, Commercial, Industrial, Medical)
│   ├── billing_system.db       # Persistent SQLite real-time database with unique zero-duplicate constraints
│   └── billing_ledger.csv      # Synchronized CSV audit ledger for real-time transactions
│
└── invoices/                   # Generated output statements (HTML bills, text receipts, CSV summary reports)
```

---

## How to Run

### Method 1: 1-Click Windows Launchers
- **Fullstack Web Server**: Double-click [`start_web.bat`](start_web.bat) to launch the backend server and open the web dashboard in your browser (`http://127.0.0.1:5000`).
- **Interactive Multi-Mode Menu**: Double-click [`run.bat`](run.bat) to launch the interactive terminal launcher.
- **Standalone Offline Web App**: Double-click [`index.html`](index.html) to run the front-end directly in any browser (works 100% offline with zero dependencies).

### Method 2: Terminal Execution (Python)
```powershell
# 1. Start Fullstack Web Platform (Backend API + Web App at http://127.0.0.1:5000)
python billing_system.py --web

# 2. Launch Modern Desktop GUI (Tkinter with Visual Tier Meter)
python billing_system.py --gui

# 3. Interactive Command-Line Menu (CLI)
python billing_system.py --cli

# 4. Run Instant Live Demonstration
python run_demo.py

# 5. Run Automated Unit Tests (5/5 passing)
python test_billing.py
```

---

## REST API Specification

The built-in backend server (`python billing_system.py --web`) exposes the following endpoints:

| Endpoint | Method | Description |
| :--- | :---: | :--- |
| `/` | `GET` | Serves the interactive fullstack web dashboard (`index.html`) |
| `/api/status` | `GET` | Service health status, database connection, and active records count |
| `/api/tiers` | `GET` | Returns active Domestic and Commercial progressive tariff slabs |
| `/calculate` | `POST` | Calculates tiered invoice, stores real-time record in SQLite and CSV ledger, and returns JSON |
| `/batch_process` | `GET` | Ingests batch readings, writes invoices, and updates database with zero duplicates |
| `/api/save_invoice` | `POST` | Commits statement to `invoices/` and flags record status as `SAVED` in database |
| `/api/records` | `GET` | Retrieves all stored real-time transactions with search and category filtering |
| `/api/records/export` | `GET` | Downloads the full real-time database ledger as a CSV file |
| `/api/records/deduplicate` | `POST` | Scans and enforces deduplication, pruning redundant records |
| `/api/records/delete` | `POST` | Deletes a stored transaction by ID |

---

## Sample Generated Utility Statement

```text
==========================================================================
                   VOLTAIC ENERGY & UTILITIES CORPORATION                 
             OFFICIAL ELECTRICITY BILL & SMART GRID STATEMENT             
==========================================================================
Invoice Number: INV-DOM-01001            Invoice Date: 09-Nov-2026
Meter Serial  : MTR-1001                 Payment Due : 24-Nov-2026
Customer Name : John Doe                 Billing Month: October 2026
Tariff Class  : Domestic                 Total Units  : 85.00 kWh
Grid Feeder   : Substation 04 North Circuit  Power Factor : 0.98 (Optimal)
==========================================================================
PROGRESSIVE TIER CONSUMPTION BREAKDOWN:
--------------------------------------------------------------------------
Consumption Slab               Units Billed      Rate/Unit     Amount ($)
--------------------------------------------------------------------------
Tier 1 (0 - 100 units)               100.00           3.00         300.00
Tier 2 (100 - 300 units)             145.00           4.50         652.50
Tier 3 (300 - 500 units)               0.00           6.50           0.00
Tier 4 (> 500 units)                   0.00           8.00           0.00
--------------------------------------------------------------------------
Energy Charges Subtotal:                                           952.50
Base Service / Fixed Infrastructure:                                50.00
Subtotal before Regulatory Taxes:                                 1002.50
Electricity Duty / Tax (5.0%):                                      50.12
==========================================================================
TOTAL AMOUNT DUE ($):                                             1052.62
==========================================================================
Prompt Payment Rebate (Pay before 15-Nov-2026):                      1031.57
Late Payment Surcharge (Settled after 24-Nov-2026):                      1068.41
==========================================================================
Payment Terms: Due within 15 days of issue date.
Thank you for choosing Voltaic Energy. Conserve energy for a greener tomorrow!
==========================================================================
```
#   E l e c t r i c i t y _ B i l l i n g _ S y s t e m - m a i n  
 