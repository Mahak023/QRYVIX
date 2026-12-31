import { expect, test } from "@playwright/test";

const DATASET_A_MESSY = [
  "Order Date,Region,Revenue,Empty Col,Notes",
  "2024-01-10, north ,\"$1,000.00\",,ok",
  "2024-01-10, north ,\"$1,000.00\",,ok",
  "15/02/2024,NORTH,\"$1,500.50\",,ok",
  "2024-02-20,North,\"$1,200.00\",,N/A",
  "2024-03-05, south ,\"$900.00\",,ok",
  "2024-03-10,South,\"$950.00\",,null",
  "2024-03-18,SOUTH,,-,missing",
  "2024-04-01,East,\"$1,100.00\",,ok",
  "2024-04-05,East,\"$1,050.00\",,ok",
  "2024-04-12,East,\"$1,120.00\",,ok",
  "2024-05-01,West,\"$1,000.00\",,ok",
  "2024-05-05,West,\"$99,999.00\",,outlier",
].join("\n");

const DATASET_B_HR = [
  "Department,Salary,Bonus",
  "Engineering,120000,15000",
  "Engineering,130000,18000",
  "Sales,90000,25000",
  "HR,80000,5000",
].join("\n");

test.describe("QRYVIX Dynamic Multi-Dataset Acceptance E2E", () => {
  test("no Hinglish toggle, uploads messy Dataset A, cleans & approves, switches to Dataset B with zero stale data", async ({
    page,
  }, testInfo) => {
    await page.goto("/");

    // Language selector (English / Hinglish) MUST be completely removed
    await expect(page.getByRole("button", { name: "Hinglish" })).toHaveCount(0);
    await expect(page.getByText("Answer Language")).toHaveCount(0);

    // Official QRYVIX logo renders properly
    const headerIcon = page.getByTestId("header-icon");
    await expect(headerIcon).toBeVisible();
    expect(
      await headerIcon.evaluate((img: HTMLImageElement) => img.complete && img.naturalWidth > 0)
    ).toBe(true);

    // Start isolated guest session (open mobile drawer first on mobile viewports)
    if (testInfo.project.name === "mobile-chrome") {
      await page.getByRole("button", { name: "Open menu" }).click();
    }
    await page.getByTestId("sidebar-auth-btn").filter({ visible: true }).click();
    await page.getByRole("button", { name: /Start Isolated Guest Demo/i }).click();

    // Upload messy Dataset A via the real hidden file input
    const fileInput = page.getByTestId("file-upload-input");
    await fileInput.setInputFiles({
      name: "sales_messy_a.csv",
      mimeType: "text/csv",
      buffer: Buffer.from(DATASET_A_MESSY, "utf-8"),
    });

    // Wait for automatic analysis to finish
    await expect(page.getByTestId("ds-kpi-rows")).toContainText("11", { timeout: 25_000 });
    await expect(page.getByTestId("active-dataset-badge")).toContainText("sales_messy_a");

    if (testInfo.project.name === "desktop-chrome") {
      await page.screenshot({ path: "../docs/screenshots/qryvix-dataset-a-overview.png", fullPage: true });
    }

    // Verify Data Cleaning tab: before/after + pending approvals + apply
    await page.getByTestId("tab-cleaning").click();
    await expect(page.getByTestId("clean-rows-diff")).toContainText("12 → 11");
    await expect(page.getByTestId("pending-action-impute_median:revenue")).toBeVisible();
    await page.getByTestId("pending-action-impute_median:revenue").click();
    await page.getByTestId("apply-cleaning-btn").click();
    await expect(page.getByTestId("pending-action-impute_median:revenue")).toHaveCount(0, {
      timeout: 15_000,
    });

    // Chat on Dataset A
    await page.getByTestId("tab-chat").click();
    await page.getByTestId("chat-input").fill("Total revenue by region");
    await page.getByTestId("chat-send-btn").click();
    const replyA = page.getByTestId("chat-msg-assistant").first();
    await expect(replyA).toContainText("sales_messy_a");
    await expect(replyA).toContainText("region");

    // SQL injection blocked
    await page.getByTestId("chat-input").fill("DROP TABLE data");
    await page.getByTestId("chat-send-btn").click();
    await expect(page.getByTestId("chat-msg-assistant").nth(1).getByTestId("badge-blocked")).toBeVisible();

    // FINAL ACCEPTANCE TEST: Upload completely different Dataset B (HR)
    await fileInput.setInputFiles({
      name: "hr_comp_b.csv",
      mimeType: "text/csv",
      buffer: Buffer.from(DATASET_B_HR, "utf-8"),
    });

    await expect(page.getByTestId("active-dataset-badge")).toContainText("hr_comp_b", {
      timeout: 25_000,
    });
    await expect(page.getByTestId("ds-kpi-rows")).toContainText("4", { timeout: 25_000 });
    // Ensure Dataset A column names are NOT in Dataset B's overview
    await expect(page.locator("main")).not.toContainText("sales_messy_a");

    // Schema tab shows strictly Dataset B columns
    await page.getByTestId("tab-schema").click();
    await expect(page.locator("main")).toContainText("department");
    await expect(page.locator("main")).toContainText("salary");
    await expect(page.locator("main")).not.toContainText("order_date");

    // Chat on Dataset B returns HR numbers with zero Dataset A bleed
    await page.getByTestId("tab-chat").click();
    await expect(page.getByTestId("chat-msg-assistant")).toHaveCount(0);
    await page.getByTestId("chat-input").fill("Total salary by department");
    await page.getByTestId("chat-send-btn").click();
    const replyB = page.getByTestId("chat-msg-assistant").first();
    await expect(replyB).toContainText("250,000.00");
    await expect(replyB).toContainText("Engineering");
    await expect(replyB).not.toContainText("North");

    if (testInfo.project.name === "desktop-chrome") {
      await page.screenshot({ path: "../docs/screenshots/qryvix-dataset-b-chat.png", fullPage: true });
    }

    // New Analysis button clears active workspace back to upload screen
    if (testInfo.project.name === "mobile-chrome") {
      await page.getByRole("button", { name: "Open menu" }).click();
    }
    await page.getByTestId("new-analysis-btn").filter({ visible: true }).click();
    await expect(page.getByText("Start a New Dataset Analysis")).toBeVisible();
  });

  test("mobile drawer, upload button, and light/dark logo render cleanly without overflow", async ({
    page,
    isMobile,
  }) => {
    test.skip(!isMobile, "Mobile viewport check");
    await page.goto("/");
    const hasOverflow = await page.evaluate(
      () => document.documentElement.scrollWidth > document.documentElement.clientWidth + 2
    );
    expect(hasOverflow).toBe(false);
    await page.getByRole("button", { name: "Open menu" }).click();
    await expect(page.getByRole("button", { name: /Upload Dataset/i })).toBeVisible();
    await expect(page.getByRole("button", { name: /New Analysis/i })).toBeVisible();
    await expect(page.getByRole("button", { name: "Hinglish" })).toHaveCount(0);
    await page.getByRole("button", { name: /Switch to light mode/i }).click();
    await expect(page.locator("html")).toHaveAttribute("data-theme", "light");
  });
});
