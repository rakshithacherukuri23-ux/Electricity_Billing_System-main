package com.voltaic.billing;

import org.junit.jupiter.api.Test;

import static org.junit.jupiter.api.Assertions.assertEquals;

class BillingCalculationTest {
    @Test
    void domesticProgressiveSlabsMatchOriginalSpecification() {
        assertEquals(1076.25, calculate("Domestic", 250), 0.001);
    }

    @Test
    void commercialHighUsageUsesUncappedFourthTier() {
        assertEquals(6765.00, calculate("Commercial", 650), 0.001);
    }

    @Test
    void zeroUnitsStillIncludeFixedChargeAndTax() {
        assertEquals(52.50, calculate("Domestic", 0), 0.001);
    }

    private double calculate(String category, double units) {
        var engine = new ElectricityBillingApplication.BillingEngine(
                ElectricityBillingApplication.TariffPlan.defaults());
        return engine.calculate(new ElectricityBillingApplication.CustomerReading(
                "M1", "Test", category, units, "Nov 2026")).totalPayable;
    }
}
