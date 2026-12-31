# Data Notes — QRYVIX Analytics Warehouse

All data is consolidated into a single DuckDB warehouse covering an online store in Brazil from **January 2018 to early September 2018**.

## Base Tables

| Table | Source | Grain | Columns |
|---|---|---|---|
| `customers` | SQLite (`sales.db`) | 1 row per customer | `customer_id`, `customer_city`, `customer_state` |
| `products` | SQLite (`sales.db`) | 1 row per product | `product_id`, `product_category_name`, `product_weight_g` |
| `sellers` | SQLite (`sales.db`) | 1 row per seller | `seller_id`, `seller_city`, `seller_state` |
| `orders` | SQLite (`sales.db`) | 1 row per order | `order_id`, `customer_id`, `order_status`, `order_purchase_timestamp`, `order_approved_at`, `order_delivered_customer_date`, `order_estimated_delivery_date` |
| `order_items` | SQLite (`sales.db`) | 1 row per item in an order | `order_id`, `order_item_id`, `product_id`, `seller_id`, `price`, `freight_value` |
| `payments` | SQLite (`sales.db`) | 1 row per payment record | `order_id`, `payment_sequential`, `payment_type`, `payment_installments`, `payment_value` |
| `targets` | Excel (`Monthly_Targets`) | 1 row per month/region/category | `month`, `region`, `category`, `target_revenue` |
| `region_map` | Excel (`Region_Map`) | 1 row per state | `state`, `region`, `region_manager` |
| `promos` | Google Sheet CSV | 1 row per unique campaign (deduplicated) | `campaign_id`, `campaign_name`, `start_date`, `end_date`, `channel`, `category`, `region`, `discount_pct`, `spend` |
| `reviews` | CSV | 1 row per review | `review_id`, `order_id`, `review_score`, `review_comment_message`, `review_creation_date` |

## Fan-Out-Safe Semantic Views (Preferred for Analytics)

| View | Grain | Purpose |
|---|---|---|
| `v_order_reviews_dedup` | 1 row per `order_id` | Deduplicates orders with multiple reviews (`avg_review_score`, `review_count`) |
| `v_order_financials` | 1 row per `order_id` | Pre-aggregates `order_items`, `payments`, and `reviews` onto `orders` + `region_map` |
| `v_order_item_sales` | 1 row per order item | Item-level revenue with NULL categories mapped to `'unknown'` |
| `v_monthly_kpis` | 1 row per `month` | Monthly delivered orders, revenue, freight, AOV, avg review score, late rate, partial-month flags |
| `v_monthly_region_category_sales` | 1 row per month/region/category | Delivered revenue & orders rolled up safely |
| `v_sales_vs_targets` | 1 row per month/region/category | `FULL OUTER JOIN` of actuals vs `targets` with `variance`, `attainment_pct`, `missed_target`, `target_missing` |
| `v_delivery_reviews` | 1 row per reviewed delivered order | Late delivery flag (`> 1 day` past estimate) joined to deduplicated review score |
| `v_promo_performance` | 1 row per campaign | Deduplicated campaign spend, attributed delivered orders, revenue, and ROAS |
| `v_payment_summary` | 1 row per `payment_type` | Delivered order payments without item fan-out |

## Metadata & Quality Audit Tables

- `data_quality_checks`: automated ETL audit findings (severity, table, category, summary, affected_rows, details)
- `etl_metadata`: build timestamp, source SHA-256 hashes, date coverage, latest complete month, partial months, row counts

## Business Definitions

- **Revenue** = `SUM(order_items.price)` for orders with `order_status = 'delivered'`. Freight is excluded.
- **Order month** = month of `orders.order_purchase_timestamp` (`YYYY-MM`).
- **Number of orders** = `COUNT(DISTINCT order_id)`.
- **Average order value (AOV)** = `revenue / delivered_orders`.
- **Late delivery** = `order_delivered_customer_date > order_estimated_delivery_date + INTERVAL 1 DAY` (delivered orders only).
- **Last complete month** = `2018-08` (August 2018), not today's wall-clock date.

## Known Data Quality Findings

- **September 2018** has only 14 orders, all still `'shipped'` (0 delivered). Do not interpret as a real revenue drop.
- **August 2018** has 126 orders still `'shipped'` (16.4% of August orders), depressing recognized delivered revenue.
- Canceled and shipped orders have NULL `order_delivered_customer_date` (expected).
- **4 products** have NULL `product_category_name` (mapped to `'unknown'` in `v_order_item_sales` and target comparisons).
- **50 orders** have 2 customer reviews. Always use `v_order_reviews_dedup` or `v_delivery_reviews` when aggregating review scores per order.
- **135 orders** have split payments (>1 row in `payments`). Never join `order_items` directly to `payments` without pre-aggregating by `order_id`.
- Target cell **`2018-06` / `North` / `toys`** is missing (`target_missing = TRUE`).
- Campaign **`CMP06`** appears twice in the raw CSV and is deduplicated to 1 row during ETL.
- Campaign **`CMP03`** uses `DD/MM/YYYY` (`15/03/2018`) in raw CSV and is parsed deterministically during ETL.
