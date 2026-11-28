#!/usr/bin/env python3
"""
================================================================================
ELECTRICITY BILL CALCULATION SYSTEM
================================================================================
Overview:
  Read unit consumption tiers from a file or user input,
  apply commercial vs. domestic rates, and generate invoices.

Core Capabilities:
  1. Read Unit Consumption Tiers:
     - From User Input: Direct keyboard entry, Smart Meter AMI dials.
     - From File: Rate tier matrix (config/rate_tiers.csv) and customer
       meter reading records (data/sample_readings.csv).
  2. Apply Commercial vs. Domestic Rates:
     - Domestic (Residential LT-1A): Progressive slab tiers + base charge + tax.
     - Commercial (Business LT-2): Enterprise progressive tiers + commercial tax.
  3. Generate Invoices:
     - Itemized ASCII receipts, print-ready HTML statements, batch summary CSV,
       and persistent zero-duplicate SQLite database ledger.
================================================================================
"""

import os
import sys
import csv
import json
import webbrowser
from datetime import datetime, timedelta
from dataclasses import dataclass
from typing import List, Dict, Optional, Tuple
from http.server import HTTPServer, BaseHTTPRequestHandler
import socket
import sqlite3
import urllib.parse
from contextlib import contextmanager

DEFAULT_INVOICE_DIR = "invoices"
DEFAULT_READINGS_FILE = "data/sample_readings.csv"
DEFAULT_CONFIG_FILE = "config/rate_tiers.csv"
DEFAULT_DB_FILE = "data/billing_system.db"
DEFAULT_LEDGER_CSV = "data/billing_ledger.csv"


# ==============================================================================
# DATA MODELS
# ==============================================================================

@dataclass
class Tier:
    tier_number: int
    min_units: float
    max_units: float  # float('inf') for uncapped tier
    rate_per_unit: float

    @property
    def description(self) -> str:
        if self.max_units == float('inf') or self.max_units < 0:
            return f"Tier {self.tier_number} (> {self.min_units:.0f} units)"
        return f"Tier {self.tier_number} ({self.min_units:.0f} - {self.max_units:.0f} units)"

    def calculate_units_in_tier(self, total_units: float) -> float:
        if total_units <= self.min_units:
            return 0.0
        effective_max = float('inf') if (self.max_units == float('inf') or self.max_units < 0) else self.max_units
        units = min(total_units, effective_max) - self.min_units
        return max(0.0, units)


@dataclass
class TariffPlan:
    category: str  # "Domestic" or "Commercial"
    tiers: List[Tier]
    fixed_monthly_charge: float
    tax_percentage: float

    @classmethod
    def get_default_domestic(cls) -> "TariffPlan":
        tiers = [
            Tier(1, 0, 100, 3.00),
            Tier(2, 100, 300, 4.50),
            Tier(3, 300, 500, 6.50),
            Tier(4, 500, float('inf'), 8.00),
        ]
        return cls("Domestic", tiers, fixed_monthly_charge=50.00, tax_percentage=5.0)

    @classmethod
    def get_default_commercial(cls) -> "TariffPlan":
        tiers = [
            Tier(1, 0, 100, 5.50),
            Tier(2, 100, 300, 7.50),
            Tier(3, 300, 500, 10.00),
            Tier(4, 500, float('inf'), 13.00),
        ]
        return cls("Commercial", tiers, fixed_monthly_charge=150.00, tax_percentage=10.0)

    @classmethod
    def load_from_csv(cls, file_path: str) -> Dict[str, "TariffPlan"]:
        tier_map = {}
        fixed_charges = {}
        taxes = {}

        if not os.path.exists(file_path):
            return {"domestic": cls.get_default_domestic(), "commercial": cls.get_default_commercial()}

        with open(file_path, "r", encoding="utf-8") as f:
            reader = csv.reader(f)
            for row in reader:
                if not row or not row[0] or row[0].strip().startswith("#"):
                    continue
                if len(row) < 7:
                    continue
                cat = row[0].strip().title()
                t_num = int(row[1].strip())
                min_u = float(row[2].strip())
                max_str = row[3].strip()
                max_u = float('inf') if (max_str.upper() in ("INF", "-1")) else float(max_str)
                rate = float(row[4].strip())
                fixed = float(row[5].strip())
                tax = float(row[6].strip())

                if cat not in tier_map:
                    tier_map[cat] = []
                tier_map[cat].append(Tier(t_num, min_u, max_u, rate))
                fixed_charges[cat] = fixed
                taxes[cat] = tax

        result = {}
        for cat, t_list in tier_map.items():
            t_list.sort(key=lambda t: t.tier_number)
            result[cat.lower()] = cls(
                category=cat,
                tiers=t_list,
                fixed_monthly_charge=fixed_charges.get(cat, 0.0),
                tax_percentage=taxes.get(cat, 0.0)
            )
        return result


@dataclass
class TierBreakdown:
    tier: Tier
    units_billed: float
    rate_per_unit: float

    @property
    def amount(self) -> float:
        return self.units_billed * self.rate_per_unit


@dataclass
class CustomerReading:
    meter_number: str
    customer_name: str
    category: str  # "Domestic" or "Commercial"
    units_consumed: float
    billing_month: str

    def is_commercial(self) -> bool:
        return self.category.strip().lower().startswith("com")


# ==============================================================================
# INVOICE BUILDER (ENTERPRISE HTML & TEXT)
# ==============================================================================

class Invoice:
    _seq = 1000

    def __init__(self, reading: CustomerReading, plan: TariffPlan, breakdowns: List[TierBreakdown]):
        Invoice._seq += 1
        prefix = "COM" if reading.is_commercial() else "DOM"
        self.invoice_number = f"INV-{prefix}-{Invoice._seq:05d}"
        self.invoice_date = datetime.now()
        self.due_date = self.invoice_date + timedelta(days=15)
        self.reading = reading
        self.plan = plan
        self.breakdowns = breakdowns

        self.energy_charges_subtotal = sum(tb.amount for tb in breakdowns)
        self.fixed_charge = plan.fixed_monthly_charge
        self.subtotal_before_tax = self.energy_charges_subtotal + self.fixed_charge
        self.tax_amount = (self.subtotal_before_tax * plan.tax_percentage) / 100.0
        self.total_payable = self.subtotal_before_tax + self.tax_amount

    def generate_invoice_text(self) -> str:
        date_str = self.invoice_date.strftime("%d-%b-%Y")
        due_str = self.due_date.strftime("%d-%b-%Y")
        prompt_date = (self.invoice_date + timedelta(days=6)).strftime("%d-%b-%Y")
        prompt_total = self.total_payable * 0.98
        late_total = self.total_payable * 1.015
        line = "=" * 74 + "\n"
        dashed = "-" * 74 + "\n"

        out = []
        out.append(line)
        out.append("                   VOLTAIC ENERGY & UTILITIES CORPORATION                 \n")
        out.append("             OFFICIAL ELECTRICITY BILL & SMART GRID STATEMENT             \n")
        out.append(line)
        out.append(f"Invoice Number: {self.invoice_number:<24} Invoice Date: {date_str}\n")
        out.append(f"Meter Serial  : {self.reading.meter_number:<24} Payment Due : {due_str}\n")
        out.append(f"Customer Name : {self.reading.customer_name:<24} Billing Month: {self.reading.billing_month}\n")
        out.append(f"Tariff Class  : {self.reading.category:<24} Total Units  : {self.reading.units_consumed:.2f} kWh\n")
        out.append(f"Grid Feeder   : Substation 04 North Circuit  Power Factor : 0.98 (Optimal)\n")
        out.append(line)
        out.append("PROGRESSIVE TIER CONSUMPTION BREAKDOWN:\n")
        out.append(dashed)
        out.append(f"{'Consumption Slab':<30} {'Units Billed':>12} {'Rate/Unit':>14} {'Amount ($)':>14}\n")
        out.append(dashed)

        for tb in self.breakdowns:
            out.append(f"{tb.tier.description:<30} {tb.units_billed:>12.2f} {tb.rate_per_unit:>14.2f} {tb.amount:>14.2f}\n")

        out.append(dashed)
        out.append(f"{'Energy Charges Subtotal:':<44} {self.energy_charges_subtotal:>28.2f}\n")
        out.append(f"{'Base Service / Fixed Infrastructure:':<44} {self.fixed_charge:>28.2f}\n")
        out.append(f"{'Subtotal before Regulatory Taxes:':<44} {self.subtotal_before_tax:>28.2f}\n")
        out.append(f"{f'Electricity Duty / Tax ({self.plan.tax_percentage:.1f}%):':<44} {self.tax_amount:>28.2f}\n")
        out.append(line)
        out.append(f"{'TOTAL AMOUNT DUE ($):':<44} {self.total_payable:>28.2f}\n")
        out.append(line)
        out.append(f"{f'Prompt Payment Rebate (Pay before {prompt_date}):':<44} {prompt_total:>28.2f}\n")
        out.append(f"{f'Late Payment Surcharge (Settled after {due_str}):':<44} {late_total:>28.2f}\n")
        out.append(line)
        out.append("Payment Terms: Due within 15 days of issue date.\n")
        out.append("Thank you for choosing Voltaic Energy. Conserve energy for a greener tomorrow!\n")
        out.append(line)
        return "".join(out)

    def generate_invoice_html(self) -> str:
        date_str = self.invoice_date.strftime("%d-%b-%Y")
        due_str = self.due_date.strftime("%d-%b-%Y")
        is_com = self.reading.is_commercial()

        theme_gradient = "linear-gradient(135deg, #1e3a8a 0%, #0284c7 100%)" if not is_com else "linear-gradient(135deg, #0f172a 0%, #334155 100%)"
        badge_bg = "#dbeafe" if not is_com else "#f1f5f9"
        badge_color = "#1e40af" if not is_com else "#0f172a"
        category_label = "RESIDENTIAL / DOMESTIC" if not is_com else "COMMERCIAL / INDUSTRIAL"

        table_rows = []
        progress_bars = []
        colors = ["#10b981", "#3b82f6", "#f59e0b", "#ef4444"]

        for i, tb in enumerate(self.breakdowns):
            c = colors[i % len(colors)]
            table_rows.append(f"""
            <tr>
                <td><span style="display:inline-block; width:10px; height:10px; border-radius:50%; background:{c}; margin-right:8px;"></span>{tb.tier.description}</td>
                <td style="text-align: right; font-weight: 500;">{tb.units_billed:.2f} kWh</td>
                <td style="text-align: right; color: #4b5563;">${tb.rate_per_unit:.2f}</td>
                <td style="text-align: right; font-weight: 700; color: #111827;">${tb.amount:.2f}</td>
            </tr>
            """)

            if self.reading.units_consumed > 0 and tb.units_billed > 0:
                pct = (tb.units_billed / self.reading.units_consumed) * 100
                progress_bars.append(f"""
                <div style="width: {pct:.1f}%; background: {c}; height: 10px;" title="{tb.tier.description}: {tb.units_billed:.1f} kWh ({pct:.0f}%)"></div>
                """)

        tier_progress_html = "".join(progress_bars) if progress_bars else "<div style='width: 100%; background: #e5e7eb; height: 10px;'></div>"

        if self.reading.units_consumed <= 150:
            eco_badge = '<span style="background:#ecfdf5; color:#047857; padding:4px 10px; border-radius:6px; font-weight:600; font-size:12px;">🌱 Tier A+ High Efficiency</span>'
        elif self.reading.units_consumed <= 400:
            eco_badge = '<span style="background:#eff6ff; color:#1d4ed8; padding:4px 10px; border-radius:6px; font-weight:600; font-size:12px;">⚡ Tier B Standard Usage</span>'
        else:
            eco_badge = '<span style="background:#fffbeb; color:#b45309; padding:4px 10px; border-radius:6px; font-weight:600; font-size:12px;">⚠️ High Consumption Load</span>'

        html = f"""<!DOCTYPE html>
<html lang="en">
<head>
    <meta charset="UTF-8">
    <meta name="viewport" content="width=device-width, initial-scale=1.0">
    <title>Invoice {self.invoice_number} - {self.reading.customer_name}</title>
    <style>
        * {{ box-sizing: border-box; }}
        body {{
            font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, "Helvetica Neue", Arial, sans-serif;
            background: #0f172a;
            margin: 0;
            padding: 30px 15px;
            color: #1f2937;
        }}
        .print-toolbar {{
            max-width: 820px;
            margin: 0 auto 20px auto;
            display: flex;
            justify-content: space-between;
            align-items: center;
        }}
        .btn {{
            background: #2563eb;
            color: white;
            border: none;
            padding: 10px 22px;
            border-radius: 8px;
            font-weight: 600;
            font-size: 14px;
            cursor: pointer;
            box-shadow: 0 4px 6px -1px rgba(0, 0, 0, 0.2);
            transition: all 0.2s ease;
        }}
        .btn:hover {{ background: #1d4ed8; transform: translateY(-1px); }}
        .btn-outline {{
            background: transparent;
            color: #94a3b8;
            border: 1px solid #334155;
        }}
        .btn-outline:hover {{ background: #1e293b; color: white; }}
        .invoice-card {{
            max-width: 820px;
            margin: 0 auto;
            background: #ffffff;
            border-radius: 16px;
            box-shadow: 0 20px 25px -5px rgba(0, 0, 0, 0.3), 0 10px 10px -5px rgba(0, 0, 0, 0.2);
            overflow: hidden;
            border: 1px solid rgba(255, 255, 255, 0.1);
        }}
        .header {{
            background: {theme_gradient};
            color: white;
            padding: 36px 40px;
            display: flex;
            justify-content: space-between;
            align-items: center;
        }}
        .brand {{
            display: flex;
            align-items: center;
            gap: 14px;
        }}
        .logo-icon {{
            width: 44px;
            height: 44px;
            background: rgba(255, 255, 255, 0.15);
            border-radius: 10px;
            display: flex;
            align-items: center;
            justify-content: center;
            font-size: 24px;
            border: 1px solid rgba(255, 255, 255, 0.25);
        }}
        .brand h1 {{
            margin: 0;
            font-size: 22px;
            font-weight: 800;
            letter-spacing: -0.5px;
        }}
        .brand p {{
            margin: 4px 0 0 0;
            font-size: 13px;
            opacity: 0.85;
            letter-spacing: 0.5px;
            text-transform: uppercase;
        }}
        .header-meta {{
            text-align: right;
        }}
        .invoice-tag {{
            background: rgba(255, 255, 255, 0.2);
            border: 1px solid rgba(255, 255, 255, 0.3);
            padding: 5px 14px;
            border-radius: 20px;
            font-size: 13px;
            font-weight: 700;
            display: inline-block;
            margin-bottom: 6px;
        }}
        .body-content {{
            padding: 36px 40px;
        }}
        .meta-grid {{
            display: grid;
            grid-template-columns: repeat(4, 1fr);
            gap: 16px;
            background: #f8fafc;
            border: 1px solid #e2e8f0;
            padding: 20px;
            border-radius: 12px;
            margin-bottom: 28px;
        }}
        .meta-col h4 {{
            margin: 0 0 4px 0;
            font-size: 11px;
            text-transform: uppercase;
            letter-spacing: 0.6px;
            color: #64748b;
        }}
        .meta-col p {{
            margin: 0;
            font-size: 14px;
            font-weight: 600;
            color: #0f172a;
        }}
        .customer-card {{
            display: grid;
            grid-template-columns: 1.5fr 1fr;
            gap: 24px;
            margin-bottom: 28px;
            padding-bottom: 24px;
            border-bottom: 1px solid #e2e8f0;
        }}
        .cust-details h3 {{
            margin: 0 0 8px 0;
            font-size: 18px;
            color: #0f172a;
        }}
        .badge-cat {{
            display: inline-block;
            background: {badge_bg};
            color: {badge_color};
            padding: 3px 10px;
            border-radius: 6px;
            font-size: 11px;
            font-weight: 700;
            letter-spacing: 0.5px;
        }}
        .usage-bar-card {{
            margin-bottom: 24px;
            background: #fdfdfd;
            border: 1px solid #e2e8f0;
            padding: 16px 20px;
            border-radius: 10px;
        }}
        .usage-bar-header {{
            display: flex;
            justify-content: space-between;
            font-size: 12px;
            margin-bottom: 8px;
            color: #64748b;
            font-weight: 600;
        }}
        .bar-container {{
            display: flex;
            border-radius: 6px;
            overflow: hidden;
            background: #e2e8f0;
        }}
        table {{
            width: 100%;
            border-collapse: collapse;
            margin-bottom: 24px;
        }}
        th {{
            background: #f1f5f9;
            color: #475569;
            font-size: 12px;
            text-transform: uppercase;
            letter-spacing: 0.6px;
            font-weight: 700;
            padding: 12px 14px;
            border-bottom: 2px solid #cbd5e1;
            text-align: left;
        }}
        td {{
            padding: 14px;
            border-bottom: 1px solid #f1f5f9;
            font-size: 14px;
        }}
        .totals-grid {{
            display: grid;
            grid-template-columns: 1.3fr 1fr;
            gap: 28px;
            margin-top: 10px;
        }}
        .notes-card {{
            background: #f8fafc;
            border: 1px solid #e2e8f0;
            border-radius: 10px;
            padding: 18px;
            font-size: 12px;
            color: #64748b;
            line-height: 1.6;
        }}
        .totals-table {{
            background: #fafafa;
            border-radius: 10px;
            padding: 14px 18px;
            border: 1px solid #e2e8f0;
        }}
        .t-row {{
            display: flex;
            justify-content: space-between;
            padding: 6px 0;
            font-size: 14px;
            color: #475569;
        }}
        .grand-total-box {{
            display: flex;
            justify-content: space-between;
            align-items: center;
            background: #0f172a;
            color: white;
            padding: 16px 20px;
            border-radius: 10px;
            margin-top: 14px;
        }}
        .grand-total-box span {{
            font-size: 13px;
            text-transform: uppercase;
            letter-spacing: 0.5px;
            color: #94a3b8;
        }}
        .grand-total-box h2 {{
            margin: 0;
            font-size: 26px;
            color: #38bdf8;
            font-weight: 800;
        }}
        .remittance-stub {{
            margin-top: 36px;
            padding-top: 24px;
            border-top: 2px dashed #cbd5e1;
            display: flex;
            justify-content: space-between;
            align-items: center;
            font-size: 12px;
            color: #64748b;
        }}
        .barcode-box {{
            font-family: monospace;
            letter-spacing: 4px;
            font-size: 14px;
            background: #f1f5f9;
            padding: 8px 14px;
            border-radius: 6px;
            color: #1e293b;
            font-weight: 700;
        }}
        @media print {{
            body {{ background: white; padding: 0; }}
            .print-toolbar {{ display: none; }}
            .invoice-card {{ box-shadow: none; border: none; max-width: 100%; }}
        }}
    </style>
</head>
<body>

    <div class="print-toolbar">
        <a href="javascript:history.back()" class="btn btn-outline" style="text-decoration:none;">&larr; Back to App</a>
        <button class="btn" onclick="window.print()">🖨️ Print / Save as PDF</button>
    </div>

    <div class="invoice-card">
        <div class="header">
            <div class="brand">
                <div class="logo-icon">⚡</div>
                <div>
                    <h1>VOLTAIC UTILITIES</h1>
                    <p>Clean Power & Grid Operations</p>
                </div>
            </div>
            <div class="header-meta">
                <div class="invoice-tag">{self.invoice_number}</div>
                <div style="font-size: 12px; opacity: 0.85;">TAX INVOICE / STATEMENT</div>
            </div>
        </div>

        <div class="body-content">
            <div class="meta-grid">
                <div class="meta-col">
                    <h4>Bill Issue Date</h4>
                    <p>{date_str}</p>
                </div>
                <div class="meta-col">
                    <h4>Payment Due Date</h4>
                    <p style="color: #dc2626;">{due_str}</p>
                </div>
                <div class="meta-col">
                    <h4>Billing Period</h4>
                    <p>{self.reading.billing_month}</p>
                </div>
                <div class="meta-col">
                    <h4>Account Status</h4>
                    <p style="color: #16a34a;">Active / Verified</p>
                </div>
            </div>

            <div class="customer-card">
                <div class="cust-details">
                    <span class="badge-cat">{category_label}</span>
                    <h3 style="margin-top: 8px;">{self.reading.customer_name}</h3>
                    <p style="margin: 2px 0; color: #64748b; font-size: 13px;">Consumer ID / Meter No: <strong>{self.reading.meter_number}</strong></p>
                    <p style="margin: 2px 0; color: #64748b; font-size: 13px;">Service Connection: Metropolitan Grid Substation 04</p>
                </div>
                <div style="text-align: right;">
                    <div style="font-size: 12px; color: #64748b; margin-bottom: 4px;">Energy Efficiency Assessment</div>
                    {eco_badge}
                    <div style="margin-top: 12px; font-size: 24px; font-weight: 800; color: #0f172a;">
                        {self.reading.units_consumed:.1f} <span style="font-size: 14px; font-weight: 500; color: #64748b;">kWh</span>
                    </div>
                </div>
            </div>

            <div class="usage-bar-card">
                <div class="usage-bar-header">
                    <span>Progressive Tier Slab Distribution</span>
                    <span>Total Billed: {self.reading.units_consumed:.2f} kWh</span>
                </div>
                <div class="bar-container">
                    {tier_progress_html}
                </div>
            </div>

            <table>
                <thead>
                    <tr>
                        <th>Consumption Bracket</th>
                        <th style="text-align: right;">Units Consumed</th>
                        <th style="text-align: right;">Tariff Rate</th>
                        <th style="text-align: right;">Tier Amount</th>
                    </tr>
                </thead>
                <tbody>
                    {table_rows}
                </tbody>
            </table>

            <div class="totals-grid">
                <div class="notes-card">
                    <strong>Payment Information & Remittance:</strong>
                    <p style="margin: 6px 0;">Please ensure payment is settled on or before <strong>{due_str}</strong> to maintain uninterrupted power delivery.</p>
                    <p style="margin: 6px 0;">Direct wire transfers or online auto-debit payments reference: <strong>{self.invoice_number}</strong>.</p>
                    <p style="margin: 6px 0;">For 24/7 technical customer support or outage reporting, dial <strong>1-800-VOLTAIC</strong>.</p>
                </div>
                <div class="totals-table">
                    <div class="t-row">
                        <span>Energy Charges Subtotal:</span>
                        <span>${self.energy_charges_subtotal:.2f}</span>
                    </div>
                    <div class="t-row">
                        <span>Base Infrastructure Charge:</span>
                        <span>${self.fixed_charge:.2f}</span>
                    </div>
                    <div class="t-row">
                        <span>Net Subtotal:</span>
                        <span>${self.subtotal_before_tax:.2f}</span>
                    </div>
                    <div class="t-row">
                        <span>Electricity Duty / Tax ({self.plan.tax_percentage:.1f}%):</span>
                        <span>${self.tax_amount:.2f}</span>
                    </div>
                    <div class="grand-total-box">
                        <div>
                            <span>Total Due</span>
                            <div style="font-size: 11px; opacity: 0.7;">INCLUDES ALL TAXES</div>
                        </div>
                        <h2>${self.total_payable:.2f}</h2>
                    </div>
                </div>
            </div>

            <div class="remittance-stub">
                <div>
                    <strong>VOLTAIC ENERGY REMITTANCE ADVICE</strong><br>
                    <span>Meter: {self.reading.meter_number} | Invoice: {self.invoice_number} | Due: {due_str}</span>
                </div>
                <div class="barcode-box">
                    ||| | |||| || ||||| |||||
                </div>
            </div>
        </div>
    </div>

</body>
</html>
"""
        return html

    def save_to_file(self, directory_path: str = DEFAULT_INVOICE_DIR) -> str:
        os.makedirs(directory_path, exist_ok=True)
        safe_month = "".join(c if c.isalnum() or c in "_-" else "_" for c in self.reading.billing_month)
        safe_meter = "".join(c if c.isalnum() or c in "_-" else "_" for c in self.reading.meter_number)
        filename = f"Invoice_{safe_meter}_{safe_month}.txt"
        filepath = os.path.join(directory_path, filename)
        with open(filepath, "w", encoding="utf-8") as f:
            f.write(self.generate_invoice_text())

        html_filename = f"Invoice_{safe_meter}_{safe_month}.html"
        html_filepath = os.path.join(directory_path, html_filename)
        with open(html_filepath, "w", encoding="utf-8") as f:
            f.write(self.generate_invoice_html())

        return filepath


# ==============================================================================
# BILLING SERVICE
# ==============================================================================

class BillingService:
    @staticmethod
    def calculate_invoice(reading: CustomerReading, plan: TariffPlan) -> Invoice:
        breakdowns = []
        for tier in plan.tiers:
            units = tier.calculate_units_in_tier(reading.units_consumed)
            breakdowns.append(TierBreakdown(tier, units, tier.rate_per_unit))
        return Invoice(reading, plan, breakdowns)

    @staticmethod
    def read_readings_from_csv(file_path: str) -> List[CustomerReading]:
        readings = []
        if not os.path.exists(file_path):
            return readings
        with open(file_path, "r", encoding="utf-8") as f:
            reader = csv.reader(f)
            line_num = 0
            for row in reader:
                line_num += 1
                if not row or not row[0] or row[0].strip().startswith("#"):
                    continue
                if line_num <= 2 and ("meter" in row[0].lower() or "units" in "".join(row).lower()):
                    continue
                if len(row) >= 4:
                    meter = row[0].strip()
                    name = row[1].strip()
                    cat = "Commercial" if row[2].strip().lower().startswith("com") else "Domestic"
                    try:
                        units = float(row[3].strip())
                    except ValueError:
                        continue
                    month = row[4].strip() if len(row) > 4 else "Current Month"
                    readings.append(CustomerReading(meter, name, cat, units, month))
        return readings

    @staticmethod
    def export_summary_csv(invoices: List[Invoice], output_path: str = "invoices/batch_summary_report.csv"):
        os.makedirs(os.path.dirname(output_path) or ".", exist_ok=True)
        with open(output_path, "w", newline="", encoding="utf-8") as f:
            writer = csv.writer(f)
            writer.writerow([
                "InvoiceNumber", "MeterNumber", "CustomerName", "Category",
                "BillingMonth", "UnitsConsumed", "EnergyCharges",
                "FixedCharge", "TaxAmount", "TotalPayable"
            ])
            for inv in invoices:
                r = inv.reading
                writer.writerow([
                    inv.invoice_number, r.meter_number, r.customer_name, r.category,
                    r.billing_month, f"{r.units_consumed:.2f}", f"{inv.energy_charges_subtotal:.2f}",
                    f"{inv.fixed_charge:.2f}", f"{inv.tax_amount:.2f}", f"{inv.total_payable:.2f}"
                ])


# ==============================================================================
# REAL-TIME DATABASE & AUDIT LEDGER (SQLITE + CSV SYNC)
# ==============================================================================

class BillingDatabase:
    """
    Real-time data persistence engine using SQLite with synchronized CSV export.
    Enforces uniqueness across (meter_number, billing_month) to guarantee ZERO DUPLICATES.
    """
    def __init__(self, db_path: str = DEFAULT_DB_FILE, ledger_csv_path: str = DEFAULT_LEDGER_CSV):
        self.db_path = db_path
        self.ledger_csv_path = ledger_csv_path
        os.makedirs(os.path.dirname(self.db_path) or ".", exist_ok=True)
        os.makedirs(os.path.dirname(self.ledger_csv_path) or ".", exist_ok=True)
        self.init_db()

    @contextmanager
    def get_connection(self):
        conn = sqlite3.connect(self.db_path, check_same_thread=False)
        conn.row_factory = sqlite3.Row
        try:
            yield conn
        finally:
            conn.close()

    def init_db(self):
        with self.get_connection() as conn:
            cur = conn.cursor()
            cur.execute("""
                CREATE TABLE IF NOT EXISTS live_billing_records (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    invoice_number TEXT NOT NULL,
                    meter_number TEXT NOT NULL,
                    customer_name TEXT NOT NULL,
                    category TEXT NOT NULL,
                    billing_month TEXT NOT NULL,
                    prev_reading REAL DEFAULT 0.0,
                    curr_reading REAL DEFAULT 0.0,
                    units_consumed REAL NOT NULL,
                    energy_charges REAL NOT NULL,
                    fixed_charge REAL NOT NULL,
                    tax_amount REAL NOT NULL,
                    total_payable REAL NOT NULL,
                    prompt_rebate_amount REAL NOT NULL,
                    late_surcharge_amount REAL NOT NULL,
                    created_at TEXT NOT NULL,
                    status TEXT DEFAULT 'RECORDED',
                    UNIQUE(meter_number, billing_month) ON CONFLICT REPLACE
                )
            """)
            conn.commit()
        self.sync_to_csv()

    def record_live_transaction(self, invoice: Invoice, prev_reading: float = 0.0, curr_reading: float = 0.0, status: str = "RECORDED") -> Dict:
        """
        Stores or updates a real-time transaction in the database.
        Replaces any existing entry for the same (meter_number, billing_month) to prevent duplicates.
        """
        now_str = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        prompt_total = round(invoice.total_payable * 0.98, 2)
        late_total = round(invoice.total_payable * 1.015, 2)

        prev_val = float(prev_reading)
        curr_val = float(curr_reading) if curr_reading > 0 else float(prev_val + invoice.reading.units_consumed)

        with self.get_connection() as conn:
            cur = conn.cursor()
            cur.execute("""
                INSERT INTO live_billing_records (
                    invoice_number, meter_number, customer_name, category, billing_month,
                    prev_reading, curr_reading, units_consumed, energy_charges, fixed_charge,
                    tax_amount, total_payable, prompt_rebate_amount, late_surcharge_amount,
                    created_at, status
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """, (
                invoice.invoice_number,
                invoice.reading.meter_number,
                invoice.reading.customer_name,
                invoice.reading.category,
                invoice.reading.billing_month,
                prev_val,
                curr_val,
                float(invoice.reading.units_consumed),
                round(invoice.energy_charges_subtotal, 2),
                round(invoice.fixed_charge, 2),
                round(invoice.tax_amount, 2),
                round(invoice.total_payable, 2),
                prompt_total,
                late_total,
                now_str,
                status
            ))
            conn.commit()
            record_id = cur.lastrowid

        self.sync_to_csv()
        return {
            "id": record_id,
            "invoice_number": invoice.invoice_number,
            "meter_number": invoice.reading.meter_number,
            "customer_name": invoice.reading.customer_name,
            "category": invoice.reading.category,
            "billing_month": invoice.reading.billing_month,
            "prev_reading": prev_val,
            "curr_reading": curr_val,
            "units_consumed": invoice.reading.units_consumed,
            "total_payable": invoice.total_payable,
            "created_at": now_str,
            "status": status
        }

    def get_all_records(self, query: Optional[str] = None, category: Optional[str] = None) -> List[Dict]:
        with self.get_connection() as conn:
            cur = conn.cursor()
            sql = "SELECT * FROM live_billing_records"
            params = []
            conditions = []
            if category and category.lower() in ("domestic", "commercial"):
                conditions.append("LOWER(category) = LOWER(?)")
                params.append(category)
            if query:
                q = f"%{query.strip()}%"
                conditions.append("(meter_number LIKE ? OR customer_name LIKE ? OR invoice_number LIKE ?)")
                params.extend([q, q, q])
            if conditions:
                sql += " WHERE " + " AND ".join(conditions)
            sql += " ORDER BY id DESC"
            cur.execute(sql, params)
            return [dict(row) for row in cur.fetchall()]

    def delete_record(self, record_id: int) -> bool:
        with self.get_connection() as conn:
            cur = conn.cursor()
            cur.execute("DELETE FROM live_billing_records WHERE id = ?", (record_id,))
            conn.commit()
            deleted = cur.rowcount > 0
        if deleted:
            self.sync_to_csv()
        return deleted

    def deduplicate(self) -> int:
        """
        Scans and deletes any duplicate entries by (meter_number, billing_month),
        keeping only the newest entry with the highest ID.
        """
        with self.get_connection() as conn:
            cur = conn.cursor()
            cur.execute("""
                DELETE FROM live_billing_records
                WHERE id NOT IN (
                    SELECT MAX(id)
                    FROM live_billing_records
                    GROUP BY meter_number, billing_month
                )
            """)
            conn.commit()
            removed = cur.rowcount
        self.sync_to_csv()
        return removed

    def sync_to_csv(self):
        try:
            with self.get_connection() as conn:
                cur = conn.cursor()
                cur.execute("SELECT * FROM live_billing_records ORDER BY id ASC")
                rows = cur.fetchall()

            with open(self.ledger_csv_path, "w", newline="", encoding="utf-8") as f:
                writer = csv.writer(f)
                writer.writerow([
                    "RecordID", "InvoiceNumber", "MeterNumber", "CustomerName", "Category",
                    "BillingMonth", "PreviousReading", "CurrentReading", "UnitsConsumed",
                    "EnergyCharges", "FixedCharge", "TaxAmount", "TotalPayable",
                    "PromptPayAmount", "LatePayAmount", "CreatedAt", "Status"
                ])
                for r in rows:
                    writer.writerow([
                        r["id"], r["invoice_number"], r["meter_number"], r["customer_name"], r["category"],
                        r["billing_month"], f"{r['prev_reading']:.2f}", f"{r['curr_reading']:.2f}",
                        f"{r['units_consumed']:.2f}", f"{r['energy_charges']:.2f}", f"{r['fixed_charge']:.2f}",
                        f"{r['tax_amount']:.2f}", f"{r['total_payable']:.2f}", f"{r['prompt_rebate_amount']:.2f}",
                        f"{r['late_surcharge_amount']:.2f}", r["created_at"], r["status"]
                    ])
        except Exception:
            pass

    def seed_initial_readings(self, readings_file: str, service: 'BillingService', dom_plan: TariffPlan, com_plan: TariffPlan):
        """
        Loads baseline readings from CSV if the database has 0 records, avoiding any duplicates.
        """
        try:
            with self.get_connection() as conn:
                cur = conn.cursor()
                cur.execute("SELECT COUNT(*) FROM live_billing_records")
                count = cur.fetchone()[0]

            if count == 0 and os.path.exists(readings_file):
                readings = service.read_readings_from_csv(readings_file)
                base_prev = {"Domestic": 14200.0, "Commercial": 32100.0}
                for r in readings:
                    plan = com_plan if r.is_commercial() else dom_plan
                    inv = service.calculate_invoice(r, plan)
                    prev = base_prev.get(r.category, 15000.0)
                    curr = prev + r.units_consumed
                    base_prev[r.category] = curr + 50.0
                    self.record_live_transaction(inv, prev_reading=prev, curr_reading=curr, status="VERIFIED")
        except Exception:
            pass


# ==============================================================================
# DESKTOP GUI (TKINTER)
# ==============================================================================

class ModernDesktopGUI:
    def __init__(self, domestic_plan: TariffPlan, commercial_plan: TariffPlan, service: BillingService):
        self.domestic_plan = domestic_plan
        self.commercial_plan = commercial_plan
        self.service = service
        self.current_invoice: Optional[Invoice] = None

    def launch(self):
        import tkinter as tk
        from tkinter import ttk, messagebox, filedialog

        root = tk.Tk()
        root.title("Voltaic Utilities - Electricity Billing System")
        root.geometry("980x720")
        root.minsize(860, 640)

        style = ttk.Style()
        try:
            style.theme_use("clam")
        except Exception:
            pass

        bg_dark = "#0f172a"
        bg_card = "#1e293b"
        text_white = "#f8fafc"

        root.configure(bg=bg_dark)

        header = tk.Frame(root, bg=bg_card, height=70, padx=25, pady=15)
        header.pack(fill="x")

        lbl_logo = tk.Label(header, text="⚡", font=("Segoe UI Emoji", 24), bg=bg_card, fg="#fbbf24")
        lbl_logo.pack(side="left", padx=(0, 12))

        header_text = tk.Frame(header, bg=bg_card)
        header_text.pack(side="left")
        tk.Label(header_text, text="VOLTAIC POWER & UTILITIES", font=("Segoe UI", 16, "bold"), fg=text_white, bg=bg_card).pack(anchor="w")
        tk.Label(header_text, text="Enterprise Progressive Tier Billing Engine", font=("Segoe UI", 10), fg="#94a3b8", bg=bg_card).pack(anchor="w")

        notebook_frame = tk.Frame(root, bg=bg_dark, padx=15, pady=10)
        notebook_frame.pack(fill="both", expand=True)

        notebook = ttk.Notebook(notebook_frame)
        notebook.pack(fill="both", expand=True)

        tab_single = tk.Frame(notebook, bg="#f8fafc", padx=15, pady=15)
        notebook.add(tab_single, text="  Single Customer Billing  ")

        tab_batch = tk.Frame(notebook, bg="#f8fafc", padx=15, pady=15)
        notebook.add(tab_batch, text="  Batch Processing (CSV)  ")

        tab_slabs = tk.Frame(notebook, bg="#f8fafc", padx=15, pady=15)
        notebook.add(tab_slabs, text="  Tariff Slabs & Rates  ")

        # TAB 1: SINGLE CUSTOMER
        left_form = tk.LabelFrame(tab_single, text=" Customer & Consumption Input ", font=("Segoe UI", 11, "bold"), bg="#f8fafc", padx=15, pady=15)
        left_form.pack(side="left", fill="both", expand=False, padx=(0, 10))

        fields = [
            ("Meter Number:", "MTR-2001"),
            ("Customer Name:", "Sarah Jenkins"),
            ("Billing Month:", "October 2026")
        ]
        entries = {}
        for r, (label, default_val) in enumerate(fields):
            tk.Label(left_form, text=label, font=("Segoe UI", 10), bg="#f8fafc", anchor="w").grid(row=r, column=0, sticky="w", pady=6)
            ent = tk.Entry(left_form, font=("Segoe UI", 10), width=24, relief="solid", bd=1)
            ent.insert(0, default_val)
            ent.grid(row=r, column=1, sticky="w", pady=6, padx=(10, 0))
            entries[label] = ent

        tk.Label(left_form, text="Tariff Category:", font=("Segoe UI", 10), bg="#f8fafc", anchor="w").grid(row=3, column=0, sticky="w", pady=6)
        cat_var = tk.StringVar(value="Domestic")
        cat_combo = ttk.Combobox(left_form, textvariable=cat_var, values=["Domestic", "Commercial"], state="readonly", width=22)
        cat_combo.grid(row=3, column=1, sticky="w", pady=6, padx=(10, 0))

        tk.Label(left_form, text="Units Consumed (kWh):", font=("Segoe UI", 10, "bold"), bg="#f8fafc", anchor="w").grid(row=4, column=0, sticky="w", pady=6)
        ent_units = tk.Entry(left_form, font=("Segoe UI", 11, "bold"), width=24, relief="solid", bd=1, fg="#0284c7")
        ent_units.insert(0, "245")
        ent_units.grid(row=4, column=1, sticky="w", pady=6, padx=(10, 0))

        preset_frame = tk.LabelFrame(left_form, text=" Quick Presets ", font=("Segoe UI", 9), bg="#f8fafc", padx=6, pady=6)
        preset_frame.grid(row=5, column=0, columnspan=2, sticky="ew", pady=(10, 10))

        def set_preset(name, cat, units):
            entries["Customer Name:"].delete(0, tk.END)
            entries["Customer Name:"].insert(0, name)
            cat_var.set(cat)
            ent_units.delete(0, tk.END)
            ent_units.insert(0, str(units))
            calculate_bill()

        tk.Button(preset_frame, text="Home (85 kWh)", font=("Segoe UI", 8), command=lambda: set_preset("John Doe", "Domestic", 85)).pack(side="left", padx=2, fill="x", expand=True)
        tk.Button(preset_frame, text="Family (245 kWh)", font=("Segoe UI", 8), command=lambda: set_preset("Priya Sharma", "Domestic", 245)).pack(side="left", padx=2, fill="x", expand=True)
        tk.Button(preset_frame, text="Retail (650 kWh)", font=("Segoe UI", 8), command=lambda: set_preset("Apex Retail", "Commercial", 650)).pack(side="left", padx=2, fill="x", expand=True)
        tk.Button(preset_frame, text="Factory (1250 kWh)", font=("Segoe UI", 8), command=lambda: set_preset("Techno IT", "Commercial", 1250)).pack(side="left", padx=2, fill="x", expand=True)

        btn_calc = tk.Button(left_form, text="⚡ Calculate & Generate Invoice", font=("Segoe UI", 11, "bold"), bg="#2563eb", fg="white", relief="flat", padx=10, pady=8, cursor="hand2")
        btn_calc.grid(row=6, column=0, columnspan=2, sticky="ew", pady=(8, 4))

        btn_browser = tk.Button(left_form, text="🌐 Open HTML Bill in Browser", font=("Segoe UI", 10), bg="#0f172a", fg="white", relief="flat", padx=10, pady=6, cursor="hand2")
        btn_browser.grid(row=7, column=0, columnspan=2, sticky="ew", pady=4)

        btn_save = tk.Button(left_form, text="💾 Save Invoice to Disk", font=("Segoe UI", 10), bg="#10b981", fg="white", relief="flat", padx=10, pady=6, cursor="hand2")
        btn_save.grid(row=8, column=0, columnspan=2, sticky="ew", pady=4)

        right_panel = tk.Frame(tab_single, bg="#f8fafc")
        right_panel.pack(side="right", fill="both", expand=True)

        meter_frame = tk.LabelFrame(right_panel, text=" Progressive Tier Allocation Meter ", font=("Segoe UI", 10, "bold"), bg="#f8fafc", padx=10, pady=6)
        meter_frame.pack(fill="x", pady=(0, 10))

        meter_canvas = tk.Canvas(meter_frame, height=24, bg="#e2e8f0", highlightthickness=0)
        meter_canvas.pack(fill="x", pady=4)

        lbl_meter_legend = tk.Label(meter_frame, text="Tier 1 (Green) | Tier 2 (Blue) | Tier 3 (Yellow) | Tier 4 (Red)", font=("Segoe UI", 8), fg="#64748b", bg="#f8fafc")
        lbl_meter_legend.pack()

        txt_preview = tk.Text(right_panel, font=("Consolas", 10), bg="#ffffff", fg="#0f172a", relief="solid", bd=1, wrap="none", padx=10, pady=10)
        txt_preview.pack(fill="both", expand=True)

        def draw_tier_meter(invoice: Invoice):
            meter_canvas.delete("all")
            total = invoice.reading.units_consumed
            if total <= 0:
                return
            w = meter_canvas.winfo_width()
            if w <= 1:
                w = 400
            colors = ["#10b981", "#3b82f6", "#f59e0b", "#ef4444"]
            x = 0
            for i, tb in enumerate(invoice.breakdowns):
                if tb.units_billed > 0:
                    seg_w = (tb.units_billed / total) * w
                    meter_canvas.create_rectangle(x, 0, x + seg_w, 24, fill=colors[i % len(colors)], width=0)
                    x += seg_w

        def calculate_bill():
            meter = entries["Meter Number:"].get().strip() or "MTR-TEMP"
            name = entries["Customer Name:"].get().strip() or "Customer"
            cat = cat_var.get()
            month = entries["Billing Month:"].get().strip() or "Current Month"
            try:
                units = float(ent_units.get().strip() or 0)
                if units < 0:
                    messagebox.showerror("Validation Error", "Units consumed cannot be negative.")
                    return
            except ValueError:
                messagebox.showerror("Validation Error", "Please enter a valid numeric value for Units Consumed.")
                return

            reading = CustomerReading(meter, name, cat, units, month)
            plan = self.commercial_plan if reading.is_commercial() else self.domestic_plan
            invoice = self.service.calculate_invoice(reading, plan)
            self.current_invoice = invoice

            txt_preview.delete("1.0", tk.END)
            txt_preview.insert(tk.END, invoice.generate_invoice_text())
            draw_tier_meter(invoice)

        def save_bill():
            if not self.current_invoice:
                calculate_bill()
            if self.current_invoice:
                p = self.current_invoice.save_to_file(DEFAULT_INVOICE_DIR)
                messagebox.showinfo("Invoice Saved", f"Invoice successfully saved to:\n{os.path.abspath(p)}")

        def open_browser():
            if not self.current_invoice:
                calculate_bill()
            if self.current_invoice:
                self.current_invoice.save_to_file(DEFAULT_INVOICE_DIR)
                safe_month = "".join(c if c.isalnum() or c in "_-" else "_" for c in self.current_invoice.reading.billing_month)
                safe_meter = "".join(c if c.isalnum() or c in "_-" else "_" for c in self.current_invoice.reading.meter_number)
                html_file = os.path.join(DEFAULT_INVOICE_DIR, f"Invoice_{safe_meter}_{safe_month}.html")
                webbrowser.open(os.path.abspath(html_file))

        btn_calc.config(command=calculate_bill)
        btn_save.config(command=save_bill)
        btn_browser.config(command=open_browser)

        root.after(100, calculate_bill)

        # TAB 2: BATCH CSV FILE
        batch_top = tk.Frame(tab_batch, bg="#f8fafc")
        batch_top.pack(fill="x", pady=(0, 10))

        tk.Label(batch_top, text="Readings CSV File:", font=("Segoe UI", 10, "bold"), bg="#f8fafc").pack(side="left")
        ent_batch_path = tk.Entry(batch_top, font=("Segoe UI", 10), width=45)
        ent_batch_path.insert(0, DEFAULT_READINGS_FILE)
        ent_batch_path.pack(side="left", padx=8)

        def browse_csv():
            fn = filedialog.askopenfilename(filetypes=[("CSV Files", "*.csv"), ("All Files", "*.*")])
            if fn:
                ent_batch_path.delete(0, tk.END)
                ent_batch_path.insert(0, fn)

        tk.Button(batch_top, text="Browse...", font=("Segoe UI", 9), command=browse_csv).pack(side="left", padx=4)

        columns = ("Meter No", "Customer Name", "Category", "Units (kWh)", "Energy ($)", "Tax ($)", "Total Due ($)")
        tree = ttk.Treeview(tab_batch, columns=columns, show="headings", height=15)
        for col in columns:
            tree.heading(col, text=col)
            tree.column(col, anchor="center", width=120)
        tree.column("Customer Name", width=180, anchor="w")
        tree.pack(fill="both", expand=True, pady=10)

        lbl_summary = tk.Label(tab_batch, text="Status: Ready to process batch file.", font=("Segoe UI", 10, "bold"), bg="#f8fafc", fg="#0f172a")
        lbl_summary.pack(anchor="w", pady=(0, 10))

        def process_batch():
            path = ent_batch_path.get().strip()
            if not os.path.exists(path):
                messagebox.showerror("Error", f"File not found: {path}")
                return
            readings = self.service.read_readings_from_csv(path)
            for item in tree.get_children():
                tree.delete(item)

            t_units = 0.0
            t_billed = 0.0
            invoices = []
            for r in readings:
                plan = self.commercial_plan if r.is_commercial() else self.domestic_plan
                inv = self.service.calculate_invoice(r, plan)
                inv.save_to_file(DEFAULT_INVOICE_DIR)
                invoices.append(inv)
                t_units += r.units_consumed
                t_billed += inv.total_payable
                tree.insert("", "end", values=(
                    r.meter_number, r.customer_name, r.category,
                    f"{r.units_consumed:.2f}", f"${inv.energy_charges_subtotal:.2f}",
                    f"${inv.tax_amount:.2f}", f"${inv.total_payable:.2f}"
                ))

            self.service.export_summary_csv(invoices, os.path.join(DEFAULT_INVOICE_DIR, "batch_summary_report.csv"))
            lbl_summary.config(text=f"Processed {len(readings)} invoices | Total Units: {t_units:.2f} kWh | Total Revenue: ${t_billed:.2f}")
            messagebox.showinfo("Success", f"Generated {len(readings)} invoices and exported summary report into folder:\n'{os.path.abspath(DEFAULT_INVOICE_DIR)}'")

        tk.Button(batch_top, text="🚀 Process All Invoices", font=("Segoe UI", 10, "bold"), bg="#10b981", fg="white", relief="flat", padx=12, pady=4, command=process_batch).pack(side="left", padx=8)

        # TAB 3: TARIFF SLABS VIEWER
        slab_container = tk.Frame(tab_slabs, bg="#f8fafc")
        slab_container.pack(fill="both", expand=True)

        for plan, title, col_idx in [(self.domestic_plan, "Domestic (Residential) Tariff", 0), (self.commercial_plan, "Commercial (Business) Tariff", 1)]:
            f = tk.LabelFrame(slab_container, text=f" {title} ", font=("Segoe UI", 11, "bold"), bg="#f8fafc", padx=15, pady=15)
            f.grid(row=0, column=col_idx, sticky="nsew", padx=10, pady=10)
            slab_container.columnconfigure(col_idx, weight=1)

            tk.Label(f, text=f"Base Fixed Charge : ${plan.fixed_monthly_charge:.2f} / month", font=("Segoe UI", 10), bg="#f8fafc").pack(anchor="w", pady=2)
            tk.Label(f, text=f"Electricity Tax Rate: {plan.tax_percentage:.1f}%", font=("Segoe UI", 10), bg="#f8fafc").pack(anchor="w", pady=2)
            tk.Label(f, text="Progressive Slabs:", font=("Segoe UI", 10, "bold"), bg="#f8fafc").pack(anchor="w", pady=(10, 4))

            t_box = tk.Text(f, height=8, font=("Consolas", 10), bg="#ffffff", relief="solid", bd=1)
            t_box.pack(fill="x", pady=4)
            for t in plan.tiers:
                t_box.insert(tk.END, f"  * {t.description:<24} : ${t.rate_per_unit:.2f} / unit\n")
            t_box.config(state="disabled")

        root.mainloop()


# ==============================================================================
# LOCAL WEB DASHBOARD (ZERO DEPENDENCIES)
# ==============================================================================

class WebDashboardHandler(BaseHTTPRequestHandler):
    domestic_plan = TariffPlan.get_default_domestic()
    commercial_plan = TariffPlan.get_default_commercial()
    service = BillingService()
    db = BillingDatabase()

    def log_message(self, format, *args):
        # Clean logging
        pass

    def do_OPTIONS(self):
        self.send_response(200)
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS, DELETE")
        self.send_header("Access-Control-Allow-Headers", "Content-Type")
        self.end_headers()

    def do_GET(self):
        if self.path in ("/", "/index.html"):
            content = self.load_index_html()
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Access-Control-Allow-Origin", "*")
            self.end_headers()
            self.wfile.write(content.encode("utf-8"))
        elif self.path == "/api/status":
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Access-Control-Allow-Origin", "*")
            self.end_headers()
            self.wfile.write(json.dumps({
                "status": "online",
                "service": "Voltaic Energy & Utilities Billing Engine",
                "version": "2.1.0",
                "db_connected": True,
                "active_records": len(self.db.get_all_records())
            }).encode("utf-8"))
        elif self.path == "/api/tiers":
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Access-Control-Allow-Origin", "*")
            self.end_headers()
            data = {
                "domestic": {
                    "fixed_charge": self.domestic_plan.fixed_monthly_charge,
                    "tax_pct": self.domestic_plan.tax_percentage,
                    "tiers": [
                        {"min": t.min_units, "max": t.max_units if t.max_units != float('inf') else None, "rate": t.rate_per_unit, "desc": t.description}
                        for t in self.domestic_plan.tiers
                    ]
                },
                "commercial": {
                    "fixed_charge": self.commercial_plan.fixed_monthly_charge,
                    "tax_pct": self.commercial_plan.tax_percentage,
                    "tiers": [
                        {"min": t.min_units, "max": t.max_units if t.max_units != float('inf') else None, "rate": t.rate_per_unit, "desc": t.description}
                        for t in self.commercial_plan.tiers
                    ]
                }
            }
            self.wfile.write(json.dumps(data).encode("utf-8"))
        elif self.path.startswith("/api/records/export"):
            if os.path.exists(DEFAULT_LEDGER_CSV):
                try:
                    with open(DEFAULT_LEDGER_CSV, "r", encoding="utf-8") as f:
                        csv_content = f.read()
                    self.send_response(200)
                    self.send_header("Content-Type", "text/csv; charset=utf-8")
                    self.send_header("Content-Disposition", "attachment; filename=billing_ledger.csv")
                    self.send_header("Access-Control-Allow-Origin", "*")
                    self.end_headers()
                    self.wfile.write(csv_content.encode("utf-8"))
                    return
                except Exception:
                    pass
            self.send_response(404)
            self.end_headers()
        elif self.path.startswith("/api/records") or self.path.startswith("/api/history"):
            query = None
            category = None
            if "?" in self.path:
                try:
                    qpart = self.path.split("?", 1)[1]
                    for item in qpart.split("&"):
                        if "=" in item:
                            k, v = item.split("=", 1)
                            if k == "query":
                                query = urllib.parse.unquote(v)
                            elif k in ("cat", "category"):
                                category = urllib.parse.unquote(v)
                except Exception:
                    pass
            records = self.db.get_all_records(query=query, category=category)
            total_kwh = sum(float(r["units_consumed"]) for r in records)
            total_rev = sum(float(r["total_payable"]) for r in records)
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Access-Control-Allow-Origin", "*")
            self.end_headers()
            self.wfile.write(json.dumps({
                "success": True,
                "count": len(records),
                "total_kwh": round(total_kwh, 2),
                "total_revenue": round(total_rev, 2),
                "records": records
            }).encode("utf-8"))
        elif self.path in ("/batch_process", "/api/batch"):
            readings = self.service.read_readings_from_csv(DEFAULT_READINGS_FILE)
            invoices = []
            rows = []
            base_prev = {"Domestic": 14200.0, "Commercial": 32100.0}
            for r in readings:
                p = self.commercial_plan if r.is_commercial() else self.domestic_plan
                inv = self.service.calculate_invoice(r, p)
                inv.save_to_file(DEFAULT_INVOICE_DIR)
                invoices.append(inv)

                prev_v = base_prev.get(r.category, 15000.0)
                curr_v = prev_v + r.units_consumed
                base_prev[r.category] = curr_v + 100.0

                self.db.record_live_transaction(inv, prev_reading=prev_v, curr_reading=curr_v, status="BATCH_PROCESSED")
                rows.append({
                    "meter": inv.reading.meter_number,
                    "name": inv.reading.customer_name,
                    "cat": inv.reading.category,
                    "units": f"{inv.reading.units_consumed:.2f}",
                    "total": f"${inv.total_payable:.2f}"
                })
            self.service.export_summary_csv(invoices, os.path.join(DEFAULT_INVOICE_DIR, "batch_summary_report.csv"))

            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Access-Control-Allow-Origin", "*")
            self.end_headers()
            self.wfile.write(json.dumps({"success": True, "count": len(rows), "rows": rows}).encode("utf-8"))
        else:
            self.send_response(404)
            self.end_headers()

    def do_POST(self):
        content_length = int(self.headers.get("Content-Length", 0))
        body = self.rfile.read(content_length).decode("utf-8") if content_length > 0 else "{}"
        try:
            data = json.loads(body) if body else {}
        except Exception:
            data = {}

        if self.path in ("/calculate", "/api/calculate"):
            try:
                meter = str(data.get("meter") or "MTR-1001").strip()
                name = str(data.get("name") or "Valued Customer").strip()
                category = str(data.get("category") or "Domestic").strip()
                month = str(data.get("month") or "October 2026").strip()

                try:
                    units = float(data.get("units") or 0)
                    if units < 0:
                        units = 0.0
                except (ValueError, TypeError):
                    units = 0.0

                prev_reading = float(data.get("prev_reading") or 0.0)
                curr_reading = float(data.get("curr_reading") or (prev_reading + units))

                reading = CustomerReading(meter, name, category, units, month)
                plan = self.commercial_plan if reading.is_commercial() else self.domestic_plan
                invoice = self.service.calculate_invoice(reading, plan)

                # Persist to disk and record live in database & CSV ledger
                invoice.save_to_file(DEFAULT_INVOICE_DIR)
                rec = self.db.record_live_transaction(invoice, prev_reading=prev_reading, curr_reading=curr_reading, status="LIVE_RECORDED")

                response = {
                    "invoice_number": invoice.invoice_number,
                    "meter": invoice.reading.meter_number,
                    "name": invoice.reading.customer_name,
                    "category": invoice.reading.category,
                    "units": invoice.reading.units_consumed,
                    "month": invoice.reading.billing_month,
                    "total_payable": f"{invoice.total_payable:.2f}",
                    "energy_charges": f"{invoice.energy_charges_subtotal:.2f}",
                    "fixed_charge": f"{invoice.fixed_charge:.2f}",
                    "tax_amount": f"{invoice.tax_amount:.2f}",
                    "tax_percentage": invoice.plan.tax_percentage,
                    "stored": True,
                    "record_id": rec["id"],
                    "created_at": rec["created_at"],
                    "breakdowns": [
                        {
                            "desc": b.tier.description,
                            "min": b.tier.min_units,
                            "max": b.tier.max_units if b.tier.max_units != float('inf') else None,
                            "units": b.units_billed,
                            "rate": b.rate_per_unit,
                            "amount": b.amount
                        }
                        for b in invoice.breakdowns
                    ],
                    "invoice_html": invoice.generate_invoice_html(),
                    "invoice_text": invoice.generate_invoice_text()
                }

                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Access-Control-Allow-Origin", "*")
                self.end_headers()
                self.wfile.write(json.dumps(response).encode("utf-8"))
            except Exception as e:
                self.send_response(500)
                self.send_header("Content-Type", "application/json")
                self.send_header("Access-Control-Allow-Origin", "*")
                self.end_headers()
                self.wfile.write(json.dumps({"error": str(e)}).encode("utf-8"))

        elif self.path == "/api/save_invoice":
            try:
                meter = str(data.get("meter") or "MTR-1001").strip()
                name = str(data.get("name") or "Valued Customer").strip()
                category = str(data.get("category") or "Domestic").strip()
                month = str(data.get("month") or "October 2026").strip()
                units = float(data.get("units") or 0)
                if units < 0:
                    units = 0.0

                prev_reading = float(data.get("prev_reading") or 0.0)
                curr_reading = float(data.get("curr_reading") or (prev_reading + units))

                reading = CustomerReading(meter, name, category, units, month)
                plan = self.commercial_plan if reading.is_commercial() else self.domestic_plan
                invoice = self.service.calculate_invoice(reading, plan)
                saved_path = invoice.save_to_file(DEFAULT_INVOICE_DIR)

                rec = self.db.record_live_transaction(invoice, prev_reading=prev_reading, curr_reading=curr_reading, status="SAVED")

                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Access-Control-Allow-Origin", "*")
                self.end_headers()
                self.wfile.write(json.dumps({
                    "success": True,
                    "path": os.path.abspath(saved_path),
                    "invoice_number": invoice.invoice_number,
                    "record_id": rec["id"],
                    "status": "SAVED"
                }).encode("utf-8"))
            except Exception as e:
                self.send_response(500)
                self.send_header("Content-Type", "application/json")
                self.send_header("Access-Control-Allow-Origin", "*")
                self.end_headers()
                self.wfile.write(json.dumps({"error": str(e)}).encode("utf-8"))

        elif self.path == "/api/records/deduplicate":
            try:
                removed = self.db.deduplicate()
                all_recs = self.db.get_all_records()
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Access-Control-Allow-Origin", "*")
                self.end_headers()
                self.wfile.write(json.dumps({
                    "success": True,
                    "removed": removed,
                    "active_records": len(all_recs)
                }).encode("utf-8"))
            except Exception as e:
                self.send_response(500)
                self.send_header("Content-Type", "application/json")
                self.send_header("Access-Control-Allow-Origin", "*")
                self.end_headers()
                self.wfile.write(json.dumps({"error": str(e)}).encode("utf-8"))

        elif self.path == "/api/records/delete":
            try:
                record_id = int(data.get("id") or 0)
                deleted = self.db.delete_record(record_id)
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Access-Control-Allow-Origin", "*")
                self.end_headers()
                self.wfile.write(json.dumps({"success": deleted}).encode("utf-8"))
            except Exception as e:
                self.send_response(500)
                self.send_header("Content-Type", "application/json")
                self.send_header("Access-Control-Allow-Origin", "*")
                self.end_headers()
                self.wfile.write(json.dumps({"error": str(e)}).encode("utf-8"))
        else:
            self.send_response(404)
            self.end_headers()

    def load_index_html(self) -> str:
        candidates = [
            "index.html",
            os.path.join(os.path.dirname(__file__), "index.html"),
            os.path.join(os.getcwd(), "index.html")
        ]
        for p in candidates:
            if os.path.exists(p):
                try:
                    with open(p, "r", encoding="utf-8") as f:
                        return f.read()
                except Exception:
                    pass
        return "<h1>Voltaic Billing Platform</h1><p>index.html not found.</p>"


# ==============================================================================
# MAIN APPLICATION CONTROLLER
# ==============================================================================

class ElectricityBillingApp:
    def __init__(self):
        self.domestic_plan = TariffPlan.get_default_domestic()
        self.commercial_plan = TariffPlan.get_default_commercial()
        self.service = BillingService()
        self._try_autoload_config()

    def _try_autoload_config(self):
        for candidate in [DEFAULT_CONFIG_FILE, os.path.join("Electricity_Billing_System-main", DEFAULT_CONFIG_FILE)]:
            if os.path.exists(candidate):
                try:
                    loaded = TariffPlan.load_from_csv(candidate)
                    if "domestic" in loaded: self.domestic_plan = loaded["domestic"]
                    if "commercial" in loaded: self.commercial_plan = loaded["commercial"]
                    break
                except Exception:
                    pass

    def run(self):
        print("=" * 74)
        print("   ELECTRICITY BILL CALCULATION SYSTEM")
        print("   Read unit consumption tiers from a file or user input,")
        print("   apply commercial vs. domestic rates, and generate invoices.")
        print("=" * 74)

        while True:
            print("\n---------------------- MAIN APPLICATION MENU ----------------------")
            print("1. Read Consumption from User Input & Generate Itemized Invoice")
            print("2. Read Consumption Tiers & Customer Readings from File (CSV Batch)")
            print("3. View Active Consumption Tiers (Commercial vs. Domestic Rates)")
            print("4. Load Custom Rate Tiers from File (config/rate_tiers.csv)")
            print("5. View Real-Time Database Ledger & Stored Records")
            print("6. Launch Modern Desktop GUI Window (Tkinter)")
            print("7. Launch Interactive Fullstack Web Dashboard (Browser)")
            print("8. Run Zero-Duplicate Database Integrity Check")
            print("9. Exit")
            print("-------------------------------------------------------------------")

            choice = input("Enter your selection (1-9): ").strip()
            if choice == "1":
                self.handle_manual_input()
            elif choice == "2":
                self.handle_file_input()
            elif choice == "3":
                self.display_rate_tiers()
            elif choice == "4":
                self.load_custom_tiers()
            elif choice == "5":
                self.view_stored_records()
            elif choice == "6":
                self.launch_desktop_gui()
            elif choice == "7":
                self.launch_web_dashboard()
            elif choice == "8":
                self.run_deduplication_check()
            elif choice in ("9", "exit", "quit", "q"):
                print("\nThank you for using the Electricity Bill Calculation System. Goodbye!")
                break
            else:
                print("Invalid choice. Please select an option between 1 and 9.")

    def view_stored_records(self):
        print("\n--- [5] REAL-TIME DATABASE LEDGER & AUDIT VAULT ---")
        records = self.db.get_all_records()
        if not records:
            print("No transactions recorded yet.")
            return
        print(f"Total Stored Transactions: {len(records)} (Zero Duplicates Enforced)")
        border = "+----+----------------+------------+----------------------+------------+------------+---------------+---------------------+"
        print(border)
        print(f"| {'ID':<2} | {'Invoice #':<14} | {'Meter No':<10} | {'Customer Name':<20} | {'Type':<10} | {'Units (kWh)':>10} | {'Total Due ($)':>13} | {'Recorded At':<19} |")
        print(border)
        for r in records[:15]:
            print(f"| {r['id']:<2} | {r['invoice_number']:<14} | {r['meter_number']:<10} | {r['customer_name'][:20]:<20} | {r['category']:<10} | {r['units_consumed']:>10.2f} | {r['total_payable']:>13.2f} | {r['created_at'][:19]:<19} |")
        print(border)
        print(f"Synced CSV Ledger: {self.db.ledger_csv_path}")

    def run_deduplication_check(self):
        print("\n--- [8] DATABASE DEDUPLICATION INTEGRITY SCAN ---")
        removed = self.db.deduplicate()
        active = len(self.db.get_all_records())
        print(f">> Scan complete. Removed: {removed} duplicates. Active unique records: {active}.")

    def handle_manual_input(self):
        print("\n--- [1] MANUAL BILL CALCULATION ---")
        meter = input("Enter Meter Number [e.g. MTR-2001]: ").strip() or "MTR-2001"
        name = input("Enter Customer Name: ").strip() or "Valued Customer"

        print("Select Tariff Category:")
        print("  1. Domestic (Residential)")
        print("  2. Commercial (Business)")
        cat_ch = input("Choice (1 or 2, default 1): ").strip()
        category = "Commercial" if cat_ch == "2" else "Domestic"

        while True:
            try:
                units = float(input("Enter Units Consumed (kWh): ").strip() or 0)
                if units < 0:
                    print("Units consumed cannot be negative.")
                    continue
                break
            except ValueError:
                print("Please enter a valid numeric value.")

        month = input("Enter Billing Month [e.g. October 2026]: ").strip() or "Current Month"

        reading = CustomerReading(meter, name, category, units, month)
        plan = self.commercial_plan if reading.is_commercial() else self.domestic_plan
        invoice = self.service.calculate_invoice(reading, plan)

        print("\n" + invoice.generate_invoice_text())

        saved_path = invoice.save_to_file(DEFAULT_INVOICE_DIR)
        print(f">> Text receipt saved : {os.path.abspath(saved_path)}")
        html_path = saved_path.replace(".txt", ".html")
        print(f">> HTML invoice saved: {os.path.abspath(html_path)}")

        open_b = input("\nOpen printable invoice in web browser? (Y/n): ").strip().lower()
        if not open_b or open_b.startswith("y"):
            webbrowser.open(os.path.abspath(html_path))

    def handle_file_input(self):
        print("\n--- [2] BATCH BILLING FROM FILE ---")
        path = input(f"Enter CSV file path [Press Enter for '{DEFAULT_READINGS_FILE}']: ").strip() or DEFAULT_READINGS_FILE

        if not os.path.exists(path):
            print(f"Error: File not found at {path}")
            return

        readings = self.service.read_readings_from_csv(path)
        if not readings:
            print("No valid customer readings found.")
            return

        print(f"\nProcessing {len(readings)} reading(s)...\n")
        border = "+------------+---------------------------+------------+------------+---------------+"
        print(border)
        print(f"| {'Meter No':<10} | {'Customer Name':<25} | {'Type':<10} | {'Units (kWh)':>10} | {'Total Due ($)':>13} |")
        print(border)

        total_units = 0.0
        total_billed = 0.0
        invoices = []

        for r in readings:
            plan = self.commercial_plan if r.is_commercial() else self.domestic_plan
            inv = self.service.calculate_invoice(r, plan)
            inv.save_to_file(DEFAULT_INVOICE_DIR)
            invoices.append(inv)
            total_units += r.units_consumed
            total_billed += inv.total_payable
            name_disp = r.customer_name[:25]
            print(f"| {r.meter_number:<10} | {name_disp:<25} | {r.category:<10} | {r.units_consumed:>10.2f} | {inv.total_payable:>13.2f} |")

        print(border)
        print(f"| {'TOTAL SUMMARY:':<49} | {total_units:>10.2f} | {total_billed:>13.2f} |")
        print(border)

        summary_csv = os.path.join(DEFAULT_INVOICE_DIR, "batch_summary_report.csv")
        self.service.export_summary_csv(invoices, summary_csv)
        print(f"\n>> Successfully created {len(invoices)} text & HTML invoices in folder '{os.path.abspath(DEFAULT_INVOICE_DIR)}'")
        print(f">> Summary report exported to: {os.path.abspath(summary_csv)}\n")

    def display_rate_tiers(self):
        print("\n--- [3] TARIFF PLANS & RATE SLABS ---")
        for plan in [self.domestic_plan, self.commercial_plan]:
            print(f"\n[{plan.category.upper()} TARIFF]")
            print(f"Fixed Monthly Service Charge: ${plan.fixed_monthly_charge:.2f}")
            print(f"Electricity Duty / Tax:       {plan.tax_percentage:.1f}%")
            print("Consumption Slabs:")
            for t in plan.tiers:
                print(f"   - {t.description:<30} Rate: ${t.rate_per_unit:.2f} per unit")
        print("-" * 55)

    def load_custom_tiers(self):
        print("\n--- [4] LOAD CUSTOM RATE TIERS FROM FILE ---")
        path = input(f"Enter CSV file path [Press Enter for '{DEFAULT_CONFIG_FILE}']: ").strip() or DEFAULT_CONFIG_FILE
        if not os.path.exists(path):
            print(f"File not found: {path}")
            return
        try:
            loaded = TariffPlan.load_from_csv(path)
            if "domestic" in loaded: self.domestic_plan = loaded["domestic"]
            if "commercial" in loaded: self.commercial_plan = loaded["commercial"]
            print(f">> Successfully updated rates from {os.path.basename(path)}!")
            self.display_rate_tiers()
        except Exception as e:
            print(f"Error loading tiers: {e}")

    def launch_desktop_gui(self):
        gui = ModernDesktopGUI(self.domestic_plan, self.commercial_plan, self.service)
        gui.launch()

    def launch_web_dashboard(self, initial_port=5000):
        # Auto-fallback to next available port if port is taken
        ports_to_try = [initial_port, 5001, 8000, 8080, 8888, 3000]
        httpd = None
        bound_port = None

        for port in ports_to_try:
            try:
                server_address = ("0.0.0.0", port)
                httpd = HTTPServer(server_address, WebDashboardHandler)
                bound_port = port
                break
            except Exception:
                try:
                    server_address = ("127.0.0.1", port)
                    httpd = HTTPServer(server_address, WebDashboardHandler)
                    bound_port = port
                    break
                except Exception:
                    continue

        if not httpd:
            print("[ERROR] Could not bind web server to any local port.")
            return

        url = f"http://127.0.0.1:{bound_port}"
        print(f"\n==========================================================")
        print(f"   VOLTAIC FULLSTACK WEB PLATFORM RUNNING")
        print(f"==========================================================")
        print(f"   Web App URL  : {url}")
        print(f"   Localhost    : http://localhost:{bound_port}")
        print(f"   REST API     : {url}/calculate")
        print(f"   Server Status: {url}/api/status")
        print(f"==========================================================")
        print(">> Opening dashboard in your default web browser...")
        print(">> Press Ctrl+C in this terminal to stop the server.\n")

        try:
            webbrowser.open(url)
        except Exception:
            pass

        try:
            httpd.serve_forever()
        except KeyboardInterrupt:
            print("\nWeb server stopped cleanly.")


if __name__ == "__main__":
    app = ElectricityBillingApp()
    if len(sys.argv) > 1:
        arg = sys.argv[1].lower()
        if arg in ("--gui", "-g"):
            app.launch_desktop_gui()
        elif arg in ("--web", "-w"):
            app.launch_web_dashboard()
        elif arg in ("--cli", "-c"):
            app.run()
        else:
            app.run()
    else:
        # Default behavior: Launch desktop GUI if display available, otherwise CLI
        try:
            app.launch_desktop_gui()
        except Exception:
            app.run()
