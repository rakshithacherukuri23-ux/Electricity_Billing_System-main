package com.voltaic.billing;

import com.fasterxml.jackson.databind.JsonNode;
import com.fasterxml.jackson.databind.ObjectMapper;
import com.sun.net.httpserver.HttpExchange;
import com.sun.net.httpserver.HttpServer;

import javax.swing.*;
import java.awt.*;
import java.io.*;
import java.net.InetSocketAddress;
import java.net.URLDecoder;
import java.nio.charset.StandardCharsets;
import java.nio.file.*;
import java.sql.*;
import java.time.LocalDate;
import java.time.LocalDateTime;
import java.time.format.DateTimeFormatter;
import java.util.List;
import java.util.*;
import java.util.concurrent.Executors;
import java.util.concurrent.atomic.AtomicInteger;

public class ElectricityBillingApplication {
    private static final ObjectMapper JSON = new ObjectMapper();
    private static final Path CONFIG = Path.of("config", "rate_tiers.csv");
    private static final Path READINGS = Path.of("data", "sample_readings.csv");
    private static final Path DATABASE = Path.of("data", "billing_system.db");
    private static final Path LEDGER = Path.of("data", "billing_ledger.csv");
    private static final Path INVOICES = Path.of("invoices");

    private final BillingEngine engine;
    private final BillingDatabase database;

    private ElectricityBillingApplication() throws Exception {
        engine = new BillingEngine(TariffPlan.load(CONFIG));
        database = new BillingDatabase(DATABASE, LEDGER);
    }

    public static void main(String[] args) throws Exception {
        ElectricityBillingApplication app = new ElectricityBillingApplication();
        String mode = args.length == 0 ? "--cli" : args[0];
        switch (mode) {
            case "--web" -> app.startWeb(5000);
            case "--gui" -> app.startGui();
            case "--demo" -> app.runDemo();
            case "--cli" -> app.runCli();
            default -> {
                System.out.println("Usage: --web | --gui | --demo | --cli");
                System.exit(2);
            }
        }
    }

    private void startWeb(int port) throws IOException {
        HttpServer server = HttpServer.create(new InetSocketAddress("127.0.0.1", port), 0);
        server.setExecutor(Executors.newCachedThreadPool());
        server.createContext("/", this::handleHttp);
        server.start();
        String url = "http://127.0.0.1:" + port;
        System.out.println("Voltaic Java Billing server: " + url);
        System.out.println("Press Ctrl+C to stop the server.");
        try {
            if (Desktop.isDesktopSupported()) Desktop.getDesktop().browse(java.net.URI.create(url));
        } catch (Exception ex) {
            System.out.println("Open this address in your browser: " + url);
        }
    }

    private void handleHttp(HttpExchange exchange) throws IOException {
        try {
            String method = exchange.getRequestMethod();
            String path = exchange.getRequestURI().getPath();
            if ("OPTIONS".equalsIgnoreCase(method)) {
                exchange.getResponseHeaders().set("Access-Control-Allow-Methods", "GET, POST, OPTIONS");
                exchange.getResponseHeaders().set("Access-Control-Allow-Headers", "Content-Type");
                send(exchange, 204, "", "text/plain; charset=utf-8");
                return;
            }
            if ("GET".equalsIgnoreCase(method)) {
                handleGet(exchange, path);
            } else if ("POST".equalsIgnoreCase(method)) {
                handlePost(exchange, path);
            } else {
                sendJson(exchange, 405, Map.of("error", "Method not allowed"));
            }
        } catch (IllegalArgumentException ex) {
            sendJson(exchange, 400, Map.of("error", ex.getMessage()));
        } catch (Exception ex) {
            ex.printStackTrace(System.err);
            sendJson(exchange, 500, Map.of("error", "Request failed: " + ex.getMessage()));
        }
    }

    private void handleGet(HttpExchange exchange, String path) throws Exception {
        if (path.equals("/") || path.equals("/index.html")) {
            Path html = Path.of("src", "main", "resources", "static", "index.html");
            send(exchange, 200, Files.readString(html, StandardCharsets.UTF_8), "text/html; charset=utf-8");
        } else if (path.equals("/api/status")) {
            sendJson(exchange, 200, Map.of(
                    "status", "online",
                    "service", "Voltaic Energy & Utilities Billing Engine",
                    "version", "1.0.0-java",
                    "db_connected", true,
                    "active_records", database.getAllRecords(null, null).size()));
        } else if (path.equals("/api/tiers")) {
            sendJson(exchange, 200, engine.tariffJson());
        } else if (path.equals("/api/records/export")) {
            if (!Files.exists(LEDGER)) {
                sendJson(exchange, 404, Map.of("error", "Ledger export is not available"));
                return;
            }
            exchange.getResponseHeaders().set("Content-Disposition", "attachment; filename=billing_ledger.csv");
            send(exchange, 200, Files.readString(LEDGER, StandardCharsets.UTF_8), "text/csv; charset=utf-8");
        } else if (path.equals("/api/records") || path.equals("/api/history")) {
            Map<String, String> query = parseQuery(exchange.getRequestURI().getRawQuery());
            List<Map<String, Object>> records = database.getAllRecords(query.get("query"),
                    query.containsKey("cat") ? query.get("cat") : query.get("category"));
            double totalUnits = records.stream().mapToDouble(r -> number(r.get("units_consumed"))).sum();
            double totalAmount = records.stream().mapToDouble(r -> number(r.get("total_payable"))).sum();
            sendJson(exchange, 200, Map.of(
                    "success", true,
                    "count", records.size(),
                    "total_kwh", round2(totalUnits),
                    "total_revenue", round2(totalAmount),
                    "records", records));
        } else if (path.equals("/batch_process") || path.equals("/api/batch")) {
            List<Map<String, Object>> rows = processBatch(READINGS, true);
            sendJson(exchange, 200, Map.of("success", true, "count", rows.size(), "rows", rows));
        } else {
            sendJson(exchange, 404, Map.of("error", "Not found"));
        }
    }

    private void handlePost(HttpExchange exchange, String path) throws Exception {
        JsonNode data = JSON.readTree(exchange.getRequestBody());
        if (data == null || !data.isObject()) throw new IllegalArgumentException("Expected a JSON object");
        if (path.equals("/calculate") || path.equals("/api/calculate")) {
            BillInput input = BillInput.from(data);
            Invoice invoice = engine.calculate(input.reading());
            invoice.save(INVOICES);
            Map<String, Object> record = database.record(invoice, input.previous(), input.current(), "LIVE_RECORDED");
            Map<String, Object> response = invoice.toApiResponse(record);
            sendJson(exchange, 200, response);
        } else if (path.equals("/api/save_invoice")) {
            BillInput input = BillInput.from(data);
            Invoice invoice = engine.calculate(input.reading());
            Path saved = invoice.save(INVOICES);
            Map<String, Object> record = database.record(invoice, input.previous(), input.current(), "SAVED");
            sendJson(exchange, 200, Map.of(
                    "success", true,
                    "path", saved.toAbsolutePath().toString(),
                    "invoice_number", invoice.invoiceNumber,
                    "record_id", record.get("id"),
                    "status", "SAVED"));
        } else if (path.equals("/api/records/deduplicate")) {
            int removed = database.deduplicate();
            sendJson(exchange, 200, Map.of(
                    "success", true,
                    "removed", removed,
                    "active_records", database.getAllRecords(null, null).size()));
        } else if (path.equals("/api/records/delete")) {
            long id = data.path("id").asLong(0);
            if (id <= 0) throw new IllegalArgumentException("A positive record id is required");
            sendJson(exchange, 200, Map.of("success", database.deleteRecord(id)));
        } else {
            sendJson(exchange, 404, Map.of("error", "Not found"));
        }
    }

    private void sendJson(HttpExchange exchange, int status, Object body) throws IOException {
        send(exchange, status, JSON.writeValueAsString(body), "application/json; charset=utf-8");
    }

    private void send(HttpExchange exchange, int status, String body, String contentType) throws IOException {
        byte[] bytes = body.getBytes(StandardCharsets.UTF_8);
        exchange.getResponseHeaders().set("Content-Type", contentType);
        exchange.getResponseHeaders().set("Access-Control-Allow-Origin", "*");
        exchange.sendResponseHeaders(status, bytes.length);
        try (OutputStream out = exchange.getResponseBody()) {
            out.write(bytes);
        }
    }

    private static Map<String, String> parseQuery(String rawQuery) {
        Map<String, String> result = new HashMap<>();
        if (rawQuery == null || rawQuery.isBlank()) return result;
        for (String part : rawQuery.split("&")) {
            String[] pair = part.split("=", 2);
            result.put(URLDecoder.decode(pair[0], StandardCharsets.UTF_8),
                    pair.length > 1 ? URLDecoder.decode(pair[1], StandardCharsets.UTF_8) : "");
        }
        return result;
    }

    private List<Map<String, Object>> processBatch(Path csvPath, boolean recordLedger) throws Exception {
        List<CustomerReading> readings = BillingEngine.readReadings(csvPath);
        List<Invoice> invoices = new ArrayList<>();
        List<Map<String, Object>> rows = new ArrayList<>();
        Map<String, Double> previousByCategory = new HashMap<>();
        previousByCategory.put("Domestic", 14200.0);
        previousByCategory.put("Commercial", 32100.0);
        for (CustomerReading reading : readings) {
            Invoice invoice = engine.calculate(reading);
            invoice.save(INVOICES);
            invoices.add(invoice);
            double previous = previousByCategory.getOrDefault(reading.category(), 15000.0);
            double current = previous + reading.units();
            previousByCategory.put(reading.category(), current + 100.0);
            if (recordLedger) database.record(invoice, previous, current, "BATCH_PROCESSED");
            rows.add(Map.of(
                    "meter", reading.meterNumber(),
                    "name", reading.customerName(),
                    "cat", reading.category(),
                    "units", fmt(reading.units()),
                    "total", "$" + fmt(invoice.totalPayable)));
        }
        BillingEngine.writeSummary(invoices, INVOICES.resolve("batch_summary_report.csv"));
        return rows;
    }

    private void runDemo() throws Exception {
        System.out.println("ELECTRICITY BILL CALCULATION SYSTEM - JAVA DEMO");
        System.out.println(engine.calculate(new CustomerReading(
                "MTR-1001", "John Doe", "Domestic", 85, "October 2026")).text());
        List<Map<String, Object>> rows = processBatch(READINGS, false);
        System.out.println("Processed sample accounts: " + rows.size());
        System.out.println("Invoice files and batch_summary_report.csv are in " + INVOICES.toAbsolutePath());
    }

    private void runCli() throws Exception {
        try (Scanner scanner = new Scanner(System.in)) {
            while (true) {
                System.out.println("\nELECTRICITY BILLING SYSTEM (JAVA)");
                System.out.println("1. Calculate invoice from manual input");
                System.out.println("2. Process sample CSV batch");
                System.out.println("3. Show tariff slabs");
                System.out.println("4. View stored records");
                System.out.println("5. Exit");
                System.out.print("Select: ");
                String choice = scanner.nextLine().trim();
                if (choice.equals("1")) {
                    System.out.print("Meter number: "); String meter = scanner.nextLine().trim();
                    System.out.print("Customer name: "); String name = scanner.nextLine().trim();
                    System.out.print("Category (Domestic/Commercial): "); String category = scanner.nextLine().trim();
                    System.out.print("Units (kWh): "); double units = Double.parseDouble(scanner.nextLine().trim());
                    System.out.print("Billing month: "); String month = scanner.nextLine().trim();
                    Invoice invoice = engine.calculate(new CustomerReading(meter, name, category, units, month));
                    System.out.println(invoice.text());
                    System.out.println("Saved: " + invoice.save(INVOICES).toAbsolutePath());
                } else if (choice.equals("2")) {
                    System.out.println("Processed " + processBatch(READINGS, false).size() + " sample readings.");
                } else if (choice.equals("3")) {
                    for (TariffPlan plan : engine.plans.values()) {
                        System.out.println("\n" + plan.category + " | Fixed $" + fmt(plan.fixedCharge) +
                                " | Tax " + fmt(plan.taxPercent) + "%");
                        plan.tiers.forEach(t -> System.out.println("  " + t.description() + " : $" + fmt(t.rate)));
                    }
                } else if (choice.equals("4")) {
                    for (Map<String, Object> record : database.getAllRecords(null, null)) {
                        System.out.println(record);
                    }
                } else if (choice.equals("5") || choice.equalsIgnoreCase("q")) {
                    return;
                } else {
                    System.out.println("Choose an option from 1 to 5.");
                }
            }
        }
    }

    private void startGui() {
        SwingUtilities.invokeLater(() -> {
            JFrame frame = new JFrame("Voltaic Utilities - Electricity Billing System");
            frame.setDefaultCloseOperation(JFrame.EXIT_ON_CLOSE);
            frame.setSize(760, 560);
            JPanel form = new JPanel(new GridLayout(0, 2, 8, 8));
            JTextField meter = new JTextField("MTR-2001");
            JTextField name = new JTextField("Sarah Jenkins");
            JComboBox<String> category = new JComboBox<>(new String[]{"Domestic", "Commercial"});
            JTextField units = new JTextField("245");
            JTextField month = new JTextField("October 2026");
            form.add(new JLabel("Meter number")); form.add(meter);
            form.add(new JLabel("Customer name")); form.add(name);
            form.add(new JLabel("Tariff category")); form.add(category);
            form.add(new JLabel("Units consumed (kWh)")); form.add(units);
            form.add(new JLabel("Billing month")); form.add(month);
            JTextArea result = new JTextArea();
            result.setEditable(false);
            JButton calculate = new JButton("Calculate and save invoice");
            calculate.addActionListener(event -> {
                try {
                    Invoice invoice = engine.calculate(new CustomerReading(meter.getText().trim(),
                            name.getText().trim(), Objects.toString(category.getSelectedItem()),
                            Double.parseDouble(units.getText().trim()), month.getText().trim()));
                    Path saved = invoice.save(INVOICES);
                    result.setText(invoice.text() + "\nSaved to " + saved.toAbsolutePath());
                } catch (Exception ex) {
                    JOptionPane.showMessageDialog(frame, ex.getMessage(), "Billing error", JOptionPane.ERROR_MESSAGE);
                }
            });
            frame.add(form, BorderLayout.NORTH);
            frame.add(new JScrollPane(result), BorderLayout.CENTER);
            frame.add(calculate, BorderLayout.SOUTH);
            frame.setLocationRelativeTo(null);
            frame.setVisible(true);
        });
    }

    private record BillInput(CustomerReading reading, double previous, double current) {
        static BillInput from(JsonNode node) {
            String meter = text(node, "meter", "MTR-1001");
            String name = text(node, "name", "Valued Customer");
            String category = text(node, "category", "Domestic");
            String month = text(node, "month", "October 2026");
            double units = numeric(node, "units", 0);
            double previous = numeric(node, "prev_reading", 0);
            double current = numeric(node, "curr_reading", previous + units);
            if (units < 0 || previous < 0 || current < 0) throw new IllegalArgumentException("Meter values cannot be negative");
            if (meter.isBlank() || name.isBlank() || month.isBlank()) throw new IllegalArgumentException("Meter, customer, and billing month are required");
            return new BillInput(new CustomerReading(meter, name, category, units, month), previous, current);
        }
        private static String text(JsonNode node, String key, String fallback) {
            JsonNode value = node.get(key);
            return value == null || value.isNull() ? fallback : value.asText().trim();
        }
        private static double numeric(JsonNode node, String key, double fallback) {
            JsonNode value = node.get(key);
            if (value == null || value.isNull()) return fallback;
            if (!value.isNumber()) throw new IllegalArgumentException(key + " must be numeric");
            return value.asDouble();
        }
    }

    record CustomerReading(String meterNumber, String customerName, String category, double units, String month) {
        boolean commercial() { return category.toLowerCase(Locale.ROOT).startsWith("com"); }
    }

    record Tier(int number, double min, double max, double rate) {
        String description() {
            return Double.isInfinite(max) || max < 0
                    ? "Tier " + number + " (> " + whole(min) + " units)"
                    : "Tier " + number + " (" + whole(min) + " - " + whole(max) + " units)";
        }
        double units(double consumption) {
            if (consumption <= min) return 0;
            return Math.max(0, Math.min(consumption, max) - min);
        }
    }

    static final class TariffPlan {
        final String category;
        final List<Tier> tiers;
        final double fixedCharge;
        final double taxPercent;
        TariffPlan(String category, List<Tier> tiers, double fixedCharge, double taxPercent) {
            this.category = category;
            this.tiers = List.copyOf(tiers);
            this.fixedCharge = fixedCharge;
            this.taxPercent = taxPercent;
        }
        static Map<String, TariffPlan> defaults() {
            Map<String, TariffPlan> result = new HashMap<>();
            result.put("domestic", new TariffPlan("Domestic", List.of(
                    new Tier(1, 0, 100, 3), new Tier(2, 100, 300, 4.5),
                    new Tier(3, 300, 500, 6.5), new Tier(4, 500, Double.POSITIVE_INFINITY, 8)), 50, 5));
            result.put("commercial", new TariffPlan("Commercial", List.of(
                    new Tier(1, 0, 100, 5.5), new Tier(2, 100, 300, 7.5),
                    new Tier(3, 300, 500, 10), new Tier(4, 500, Double.POSITIVE_INFINITY, 13)), 150, 10));
            return result;
        }
        static Map<String, TariffPlan> load(Path path) throws IOException {
            Map<String, TariffPlan> defaults = defaults();
            if (!Files.exists(path)) return defaults;
            Map<String, List<Tier>> tiers = new HashMap<>();
            Map<String, Double> fixed = new HashMap<>();
            Map<String, Double> taxes = new HashMap<>();
            for (String line : Files.readAllLines(path, StandardCharsets.UTF_8)) {
                String trimmed = line.trim();
                if (trimmed.isEmpty() || trimmed.startsWith("#")) continue;
                List<String> fields = parseCsvLine(line);
                if (fields.size() < 7) continue;
                String category = fields.get(0).trim();
                String key = category.toLowerCase(Locale.ROOT);
                if (key.isEmpty()) continue;
                int tierNo = Integer.parseInt(fields.get(1).trim());
                double min = Double.parseDouble(fields.get(2).trim());
                String maxText = fields.get(3).trim();
                double max = maxText.equalsIgnoreCase("INF") || maxText.equals("-1")
                        ? Double.POSITIVE_INFINITY : Double.parseDouble(maxText);
                double rate = Double.parseDouble(fields.get(4).trim());
                tiers.computeIfAbsent(key, ignored -> new ArrayList<>()).add(new Tier(tierNo, min, max, rate));
                fixed.put(key, Double.parseDouble(fields.get(5).trim()));
                taxes.put(key, Double.parseDouble(fields.get(6).trim()));
            }
            for (String key : tiers.keySet()) {
                tiers.get(key).sort(Comparator.comparingInt(Tier::number));
                String category = key.substring(0, 1).toUpperCase(Locale.ROOT) + key.substring(1);
                defaults.put(key, new TariffPlan(category, tiers.get(key), fixed.get(key), taxes.get(key)));
            }
            return defaults;
        }
    }

    static final class Invoice {
        private static final AtomicInteger SEQUENCE = new AtomicInteger(1000);
        private static final DateTimeFormatter DATE = DateTimeFormatter.ofPattern("dd-MMM-yyyy", Locale.ENGLISH);
        final String invoiceNumber;
        final LocalDateTime created = LocalDateTime.now();
        final CustomerReading reading;
        final TariffPlan plan;
        final List<TierLine> lines;
        final double energy;
        final double fixed;
        final double subtotal;
        final double tax;
        final double totalPayable;

        Invoice(CustomerReading reading, TariffPlan plan) {
            this.reading = reading;
            this.plan = plan;
            String prefix = reading.commercial() ? "COM" : "DOM";
            invoiceNumber = String.format(Locale.ROOT, "INV-%s-%05d", prefix, SEQUENCE.incrementAndGet());
            lines = plan.tiers.stream()
                    .map(t -> new TierLine(t, t.units(reading.units()), t.rate)).toList();
            energy = lines.stream().mapToDouble(line -> line.units * line.rate).sum();
            fixed = plan.fixedCharge;
            subtotal = energy + fixed;
            tax = subtotal * plan.taxPercent / 100.0;
            totalPayable = subtotal + tax;
        }

        String text() {
            StringBuilder out = new StringBuilder();
            String border = "=".repeat(74) + "\n";
            String dash = "-".repeat(74) + "\n";
            LocalDate issue = created.toLocalDate();
            String promptDate = DATE.format(issue.plusDays(6));
            out.append(border)
                    .append("                   VOLTAIC ENERGY & UTILITIES CORPORATION                 \n")
                    .append("             OFFICIAL ELECTRICITY BILL & SMART GRID STATEMENT             \n")
                    .append(border)
                    .append(String.format("Invoice Number: %-24s Invoice Date: %s%n", invoiceNumber, DATE.format(issue)))
                    .append(String.format("Meter Serial  : %-24s Payment Due : %s%n", reading.meterNumber(), DATE.format(issue.plusDays(15))))
                    .append(String.format("Customer Name : %-24s Billing Month: %s%n", reading.customerName(), reading.month()))
                    .append(String.format("Tariff Class  : %-24s Total Units  : %.2f kWh%n", reading.category(), reading.units()))
                    .append("Grid Feeder   : Substation 04 North Circuit  Power Factor : 0.98 (Optimal)\n")
                    .append(border).append("PROGRESSIVE TIER CONSUMPTION BREAKDOWN:\n").append(dash)
                    .append(String.format("%-30s %12s %14s %14s%n", "Consumption Slab", "Units Billed", "Rate/Unit", "Amount ($)"))
                    .append(dash);
            for (TierLine line : lines) {
                out.append(String.format(Locale.ROOT, "%-30s %12.2f %14.2f %14.2f%n",
                        line.tier.description(), line.units, line.rate, line.units * line.rate));
            }
            out.append(dash)
                    .append(String.format(Locale.ROOT, "%-44s %28.2f%n", "Energy Charges Subtotal:", energy))
                    .append(String.format(Locale.ROOT, "%-44s %28.2f%n", "Base Service / Fixed Infrastructure:", fixed))
                    .append(String.format(Locale.ROOT, "%-44s %28.2f%n", "Subtotal before Regulatory Taxes:", subtotal))
                    .append(String.format(Locale.ROOT, "%-44s %28.2f%n", "Electricity Duty / Tax (" + fmt(plan.taxPercent) + "%):", tax))
                    .append(border)
                    .append(String.format(Locale.ROOT, "%-44s %28.2f%n", "TOTAL AMOUNT DUE ($):", totalPayable))
                    .append(border)
                    .append(String.format(Locale.ROOT, "%-44s %28.2f%n",
                            "Prompt Payment Rebate (Pay before " + promptDate + "):", totalPayable * .98))
                    .append(String.format(Locale.ROOT, "%-44s %28.2f%n",
                            "Late Payment Surcharge (Settled after " + DATE.format(issue.plusDays(15)) + "):", totalPayable * 1.015))
                    .append(border)
                    .append("Payment Terms: Due within 15 days of issue date.\n")
                    .append("Thank you for choosing Voltaic Energy. Conserve energy for a greener tomorrow!\n")
                    .append(border);
            return out.toString();
        }

        String html() {
            StringBuilder rows = new StringBuilder();
            for (TierLine line : lines) {
                rows.append("<tr><td>").append(escape(line.tier.description())).append("</td><td>")
                        .append(fmt(line.units)).append(" kWh</td><td>$").append(fmt(line.rate))
                        .append("</td><td>$").append(fmt(line.units * line.rate)).append("</td></tr>");
            }
            LocalDate issue = created.toLocalDate();
            return """
                    <!doctype html><html><head><meta charset="utf-8"><title>Voltaic Invoice</title>
                    <style>body{font:15px Arial,sans-serif;background:#f1f5f9;color:#0f172a;padding:30px}
                    main{max-width:900px;margin:auto;background:white;padding:28px;border-radius:12px}
                    header{background:linear-gradient(135deg,#0f172a,#0284c7);color:white;padding:22px;border-radius:8px}
                    table{width:100%%;border-collapse:collapse;margin:22px 0}td,th{padding:10px;border-bottom:1px solid #ddd;text-align:left}
                    .total{text-align:right;font-size:22px;font-weight:bold;color:#047857}</style></head>
                    <body><main><header><h1>VOLTAIC POWER &amp; UTILITIES</h1><p>Official Electricity Bill &amp; Smart Grid Statement</p></header>
                    <h2>%s</h2><p>Customer: %s | Meter: %s</p><p>Category: %s | Billing month: %s</p>
                    <p>Issued: %s | Due: %s | Consumption: %s kWh</p>
                    <table><thead><tr><th>Slab</th><th>Units</th><th>Rate</th><th>Amount</th></tr></thead><tbody>%s</tbody></table>
                    <p>Energy charges: $%s</p><p>Fixed charge: $%s</p><p>Tax (%s%%): $%s</p>
                    <p class="total">Total due: $%s</p><p>Early payment (2%% off): $%s &nbsp; Late settlement (+1.5%%): $%s</p>
                    <p>Thank you for choosing Voltaic Energy.</p></main></body></html>
                    """.formatted(invoiceNumber, escape(reading.customerName()), escape(reading.meterNumber()),
                    escape(reading.category()), escape(reading.month()), DATE.format(issue), DATE.format(issue.plusDays(15)),
                    fmt(reading.units()), rows, fmt(energy), fmt(fixed), fmt(plan.taxPercent), fmt(tax),
                    fmt(totalPayable), fmt(totalPayable * .98), fmt(totalPayable * 1.015));
        }

        Path save(Path directory) throws IOException {
            Files.createDirectories(directory);
            String filename = "Invoice_" + safe(reading.meterNumber()) + "_" + safe(reading.month());
            Path textPath = directory.resolve(filename + ".txt");
            Files.writeString(textPath, text(), StandardCharsets.UTF_8);
            Files.writeString(directory.resolve(filename + ".html"), html(), StandardCharsets.UTF_8);
            return textPath;
        }

        Map<String, Object> toApiResponse(Map<String, Object> record) {
            List<Map<String, Object>> breakdowns = lines.stream().map(line -> {
                Map<String, Object> row = new LinkedHashMap<>();
                row.put("desc", line.tier.description());
                row.put("min", line.tier.min());
                row.put("max", Double.isInfinite(line.tier.max()) ? null : line.tier.max());
                row.put("units", line.units);
                row.put("rate", line.rate);
                row.put("amount", line.units * line.rate);
                return row;
            }).toList();
            Map<String, Object> response = new LinkedHashMap<>();
            response.put("invoice_number", invoiceNumber);
            response.put("meter", reading.meterNumber());
            response.put("name", reading.customerName());
            response.put("category", reading.category());
            response.put("units", reading.units());
            response.put("month", reading.month());
            response.put("total_payable", fmt(totalPayable));
            response.put("energy_charges", fmt(energy));
            response.put("fixed_charge", fmt(fixed));
            response.put("tax_amount", fmt(tax));
            response.put("tax_percentage", plan.taxPercent);
            response.put("stored", true);
            response.put("record_id", record.get("id"));
            response.put("created_at", record.get("created_at"));
            response.put("breakdowns", breakdowns);
            response.put("invoice_html", html());
            response.put("invoice_text", text());
            return response;
        }
    }

    record TierLine(Tier tier, double units, double rate) { }

    static final class BillingEngine {
        final Map<String, TariffPlan> plans;
        BillingEngine(Map<String, TariffPlan> plans) { this.plans = plans; }
        Invoice calculate(CustomerReading reading) {
            if (!Double.isFinite(reading.units()) || reading.units() < 0)
                throw new IllegalArgumentException("Units must be a non-negative number");
            String key = reading.commercial() ? "commercial" : "domestic";
            return new Invoice(reading, plans.get(key));
        }
        Map<String, Object> tariffJson() {
            Map<String, Object> result = new LinkedHashMap<>();
            for (String key : List.of("domestic", "commercial")) {
                TariffPlan plan = plans.get(key);
                List<Map<String, Object>> tiers = plan.tiers.stream().map(t -> {
                    Map<String, Object> item = new LinkedHashMap<>();
                    item.put("min", t.min()); item.put("max", Double.isInfinite(t.max()) ? null : t.max());
                    item.put("rate", t.rate()); item.put("desc", t.description());
                    return item;
                }).toList();
                result.put(key, Map.of("fixed_charge", plan.fixedCharge, "tax_pct", plan.taxPercent, "tiers", tiers));
            }
            return result;
        }
        static List<CustomerReading> readReadings(Path path) throws IOException {
            List<CustomerReading> result = new ArrayList<>();
            if (!Files.exists(path)) return result;
            int lineNumber = 0;
            for (String line : Files.readAllLines(path, StandardCharsets.UTF_8)) {
                lineNumber++;
                if (line.isBlank() || line.stripLeading().startsWith("#")) continue;
                List<String> row = parseCsvLine(line);
                if (row.isEmpty() || (lineNumber <= 2 && String.join("", row).toLowerCase(Locale.ROOT).contains("meter"))) continue;
                if (row.size() < 4) continue;
                try {
                    String category = row.get(2).trim().toLowerCase(Locale.ROOT).startsWith("com") ? "Commercial" : "Domestic";
                    result.add(new CustomerReading(row.get(0).trim(), row.get(1).trim(), category,
                            Double.parseDouble(row.get(3).trim()), row.size() > 4 ? row.get(4).trim() : "Current Month"));
                } catch (NumberFormatException ignored) {
                    System.err.println("Skipping invalid units at " + path + ":" + lineNumber);
                }
            }
            return result;
        }
        static void writeSummary(List<Invoice> invoices, Path output) throws IOException {
            Files.createDirectories(output.getParent());
            try (BufferedWriter writer = Files.newBufferedWriter(output, StandardCharsets.UTF_8)) {
                csvRow(writer, List.of("InvoiceNumber", "MeterNumber", "CustomerName", "Category", "BillingMonth",
                        "UnitsConsumed", "EnergyCharges", "FixedCharge", "TaxAmount", "TotalPayable"));
                for (Invoice invoice : invoices) {
                    CustomerReading r = invoice.reading;
                    csvRow(writer, List.of(invoice.invoiceNumber, r.meterNumber(), r.customerName(), r.category(), r.month(),
                            fmt(r.units()), fmt(invoice.energy), fmt(invoice.fixed), fmt(invoice.tax), fmt(invoice.totalPayable)));
                }
            }
        }
    }

    private static final class BillingDatabase {
        private final String url;
        private final Path ledger;
        BillingDatabase(Path database, Path ledger) throws SQLException, IOException {
            Files.createDirectories(database.getParent());
            Files.createDirectories(ledger.getParent());
            this.url = "jdbc:sqlite:" + database.toAbsolutePath();
            this.ledger = ledger;
            try (Connection connection = open(); Statement statement = connection.createStatement()) {
                statement.execute("""
                    CREATE TABLE IF NOT EXISTS live_billing_records (
                      id INTEGER PRIMARY KEY AUTOINCREMENT, invoice_number TEXT NOT NULL, meter_number TEXT NOT NULL,
                      customer_name TEXT NOT NULL, category TEXT NOT NULL, billing_month TEXT NOT NULL,
                      prev_reading REAL NOT NULL DEFAULT 0, curr_reading REAL NOT NULL DEFAULT 0,
                      units_consumed REAL NOT NULL, energy_charges REAL NOT NULL, fixed_charge REAL NOT NULL,
                      tax_amount REAL NOT NULL, total_payable REAL NOT NULL, prompt_rebate_amount REAL NOT NULL,
                      late_surcharge_amount REAL NOT NULL, created_at TEXT NOT NULL, status TEXT NOT NULL DEFAULT 'RECORDED',
                      UNIQUE(meter_number, billing_month))
                    """);
            }
            syncToCsv();
        }
        private Connection open() throws SQLException { return DriverManager.getConnection(url); }

        Map<String, Object> record(Invoice invoice, double previous, double current, String status) throws Exception {
            if (current <= 0) current = previous + invoice.reading.units();
            String now = LocalDateTime.now().format(DateTimeFormatter.ofPattern("yyyy-MM-dd HH:mm:ss"));
            String sql = """
                INSERT INTO live_billing_records(invoice_number,meter_number,customer_name,category,billing_month,
                prev_reading,curr_reading,units_consumed,energy_charges,fixed_charge,tax_amount,total_payable,
                prompt_rebate_amount,late_surcharge_amount,created_at,status)
                VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
                ON CONFLICT(meter_number,billing_month) DO UPDATE SET invoice_number=excluded.invoice_number,
                customer_name=excluded.customer_name,category=excluded.category,prev_reading=excluded.prev_reading,
                curr_reading=excluded.curr_reading,units_consumed=excluded.units_consumed,
                energy_charges=excluded.energy_charges,fixed_charge=excluded.fixed_charge,tax_amount=excluded.tax_amount,
                total_payable=excluded.total_payable,prompt_rebate_amount=excluded.prompt_rebate_amount,
                late_surcharge_amount=excluded.late_surcharge_amount,created_at=excluded.created_at,status=excluded.status
                """;
            try (Connection connection = open(); PreparedStatement statement = connection.prepareStatement(sql)) {
                statement.setString(1, invoice.invoiceNumber); statement.setString(2, invoice.reading.meterNumber());
                statement.setString(3, invoice.reading.customerName()); statement.setString(4, invoice.reading.category());
                statement.setString(5, invoice.reading.month()); statement.setDouble(6, previous);
                statement.setDouble(7, current); statement.setDouble(8, invoice.reading.units());
                statement.setDouble(9, round2(invoice.energy)); statement.setDouble(10, round2(invoice.fixed));
                statement.setDouble(11, round2(invoice.tax)); statement.setDouble(12, round2(invoice.totalPayable));
                statement.setDouble(13, round2(invoice.totalPayable * .98)); statement.setDouble(14, round2(invoice.totalPayable * 1.015));
                statement.setString(15, now); statement.setString(16, status);
                statement.executeUpdate();
            }
            syncToCsv();
            return getByMeterAndMonth(invoice.reading.meterNumber(), invoice.reading.month());
        }

        private Map<String, Object> getByMeterAndMonth(String meter, String month) throws SQLException {
            try (Connection connection = open(); PreparedStatement statement = connection.prepareStatement(
                    "SELECT * FROM live_billing_records WHERE meter_number=? AND billing_month=?")) {
                statement.setString(1, meter); statement.setString(2, month);
                try (ResultSet rs = statement.executeQuery()) {
                    if (!rs.next()) throw new SQLException("Saved ledger record could not be read back");
                    return rowMap(rs);
                }
            }
        }

        List<Map<String, Object>> getAllRecords(String query, String category) throws SQLException {
            StringBuilder sql = new StringBuilder("SELECT * FROM live_billing_records WHERE 1=1");
            List<String> params = new ArrayList<>();
            if (category != null && (category.equalsIgnoreCase("domestic") || category.equalsIgnoreCase("commercial"))) {
                sql.append(" AND LOWER(category)=LOWER(?)"); params.add(category);
            }
            if (query != null && !query.isBlank()) {
                sql.append(" AND (meter_number LIKE ? OR customer_name LIKE ? OR invoice_number LIKE ?)");
                String q = "%" + query.trim() + "%";
                params.add(q); params.add(q); params.add(q);
            }
            sql.append(" ORDER BY id DESC");
            List<Map<String, Object>> rows = new ArrayList<>();
            try (Connection connection = open(); PreparedStatement statement = connection.prepareStatement(sql.toString())) {
                for (int i = 0; i < params.size(); i++) statement.setString(i + 1, params.get(i));
                try (ResultSet rs = statement.executeQuery()) {
                    while (rs.next()) rows.add(rowMap(rs));
                }
            }
            return rows;
        }

        boolean deleteRecord(long id) throws Exception {
            boolean deleted;
            try (Connection connection = open(); PreparedStatement statement = connection.prepareStatement("DELETE FROM live_billing_records WHERE id=?")) {
                statement.setLong(1, id); deleted = statement.executeUpdate() > 0;
            }
            if (deleted) syncToCsv();
            return deleted;
        }

        int deduplicate() throws Exception {
            int removed;
            try (Connection connection = open(); Statement statement = connection.createStatement()) {
                removed = statement.executeUpdate("""
                    DELETE FROM live_billing_records WHERE id NOT IN
                    (SELECT MAX(id) FROM live_billing_records GROUP BY meter_number,billing_month)
                    """);
            }
            syncToCsv();
            return removed;
        }

        private void syncToCsv() throws Exception {
            List<Map<String, Object>> records = getAllRecords(null, null);
            Collections.reverse(records);
            try (BufferedWriter writer = Files.newBufferedWriter(ledger, StandardCharsets.UTF_8)) {
                csvRow(writer, List.of("RecordID","InvoiceNumber","MeterNumber","CustomerName","Category","BillingMonth",
                        "PreviousReading","CurrentReading","UnitsConsumed","EnergyCharges","FixedCharge","TaxAmount",
                        "TotalPayable","PromptPayAmount","LatePayAmount","CreatedAt","Status"));
                for (Map<String, Object> r : records) {
                    csvRow(writer, List.of(r.get("id"), r.get("invoice_number"), r.get("meter_number"),
                            r.get("customer_name"), r.get("category"), r.get("billing_month"),
                            fmt(number(r.get("prev_reading"))), fmt(number(r.get("curr_reading"))),
                            fmt(number(r.get("units_consumed"))), fmt(number(r.get("energy_charges"))),
                            fmt(number(r.get("fixed_charge"))), fmt(number(r.get("tax_amount"))),
                            fmt(number(r.get("total_payable"))), fmt(number(r.get("prompt_rebate_amount"))),
                            fmt(number(r.get("late_surcharge_amount"))), r.get("created_at"), r.get("status")));
                }
            }
        }

        private Map<String, Object> rowMap(ResultSet rs) throws SQLException {
            Map<String, Object> row = new LinkedHashMap<>();
            for (String column : List.of("id","invoice_number","meter_number","customer_name","category","billing_month",
                    "prev_reading","curr_reading","units_consumed","energy_charges","fixed_charge","tax_amount",
                    "total_payable","prompt_rebate_amount","late_surcharge_amount","created_at","status")) {
                row.put(column, rs.getObject(column));
            }
            return row;
        }
    }

    private static List<String> parseCsvLine(String line) {
        List<String> fields = new ArrayList<>();
        StringBuilder field = new StringBuilder();
        boolean quoted = false;
        for (int i = 0; i < line.length(); i++) {
            char c = line.charAt(i);
            if (c == '"') {
                if (quoted && i + 1 < line.length() && line.charAt(i + 1) == '"') {
                    field.append('"'); i++;
                } else quoted = !quoted;
            } else if (c == ',' && !quoted) {
                fields.add(field.toString()); field.setLength(0);
            } else field.append(c);
        }
        fields.add(field.toString());
        return fields;
    }

    private static void csvRow(Writer writer, List<?> fields) throws IOException {
        for (int i = 0; i < fields.size(); i++) {
            if (i > 0) writer.write(',');
            String value = Objects.toString(fields.get(i), "");
            if (value.contains(",") || value.contains("\"") || value.contains("\n")) {
                writer.write('"'); writer.write(value.replace("\"", "\"\"")); writer.write('"');
            } else writer.write(value);
        }
        writer.write(System.lineSeparator());
    }

    private static String fmt(double value) { return String.format(Locale.ROOT, "%.2f", value); }
    private static String whole(double value) { return String.format(Locale.ROOT, "%.0f", value); }
    private static double round2(double value) { return Math.round(value * 100.0) / 100.0; }
    private static double number(Object value) { return value instanceof Number n ? n.doubleValue() : 0; }
    private static String safe(String value) { return value.replaceAll("[^A-Za-z0-9_-]", "_"); }
    private static String escape(String value) {
        return value.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
                .replace("\"", "&quot;").replace("'", "&#39;");
    }
}
