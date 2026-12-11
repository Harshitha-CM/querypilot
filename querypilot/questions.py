"""Benchmark: 50 questions with reference ("gold") SQL over the synthetic shop database.
Answers are not hard-coded: they are computed by running the gold SQL, so the benchmark stays correct if the data changes."""
REV = "SUM(oi.quantity * p.unit_price * (1 - oi.discount))"
GP = "SUM(oi.quantity * (p.unit_price * (1 - oi.discount) - p.unit_cost))"
J = "FROM orders o JOIN order_items oi ON oi.order_id = o.order_id JOIN products p ON p.product_id = oi.product_id"
DONE = "o.status = 'completed'"
CUST_REV = f"SELECT o.customer_id, {REV} AS rev {J} WHERE {DONE} GROUP BY o.customer_id"
ORDER_REV = f"SELECT o.order_id, o.customer_id, o.order_date, {REV} AS rev {J} WHERE {DONE} GROUP BY o.order_id, o.customer_id, o.order_date"

Q = []
def add(level, question, sql): Q.append({"id": len(Q) + 1, "level": level, "question": question, "gold_sql": sql})

# ---- easy: single table, simple aggregates ----
add("easy", "How many customers are there?", "SELECT COUNT(*) FROM customers")
add("easy", "How many orders were placed in total?", "SELECT COUNT(*) FROM orders")
add("easy", "How many orders were cancelled?", "SELECT COUNT(*) FROM orders WHERE status = 'cancelled'")
add("easy", "How many products are there in each category?", "SELECT category, COUNT(*) FROM products GROUP BY category")
add("easy", "Which product has the highest unit price?", "SELECT name FROM products ORDER BY unit_price DESC LIMIT 1")
add("easy", "How many customers are there in each country?", "SELECT country, COUNT(*) FROM customers GROUP BY country")
add("easy", "How many orders were placed through each channel?", "SELECT channel, COUNT(*) FROM orders GROUP BY channel")
add("easy", "What is the average unit price of Electronics products?", "SELECT AVG(unit_price) FROM products WHERE category = 'Electronics'")
add("easy", "How many Enterprise-segment customers are there?", "SELECT COUNT(*) FROM customers WHERE segment = 'Enterprise'")
add("easy", "How many different customers have placed at least one order?", "SELECT COUNT(DISTINCT customer_id) FROM orders")
add("easy", "What are the earliest and latest order dates?", "SELECT MIN(order_date), MAX(order_date) FROM orders")
add("easy", "How many products have a unit price above 100?", "SELECT COUNT(*) FROM products WHERE unit_price > 100")
add("easy", "How many orders were placed in 2024?", "SELECT COUNT(*) FROM orders WHERE EXTRACT(year FROM order_date) = 2024")
add("easy", "How many order line items have a discount above 20%?", "SELECT COUNT(*) FROM order_items WHERE discount > 0.2")
add("easy", "How many customers signed up in 2024?", "SELECT COUNT(*) FROM customers WHERE EXTRACT(year FROM signup_date) = 2024")

# ---- medium: joins, grouping, business definitions ----
add("medium", "What is the total revenue?", f"SELECT {REV} {J} WHERE {DONE}")
add("medium", "What is the total revenue for each product category?", f"SELECT p.category, {REV} {J} WHERE {DONE} GROUP BY p.category")
add("medium", "What is the total revenue for each sales channel?", f"SELECT o.channel, {REV} {J} WHERE {DONE} GROUP BY o.channel")
add("medium", "Who are the top 5 customers by revenue? Give their names.",
    f"SELECT c.name FROM customers c JOIN ({CUST_REV}) r ON r.customer_id = c.customer_id ORDER BY r.rev DESC LIMIT 5")
add("medium", "Which 3 countries generate the most revenue?",
    f"SELECT c.country FROM customers c JOIN ({CUST_REV}) r ON r.customer_id = c.customer_id GROUP BY c.country ORDER BY SUM(r.rev) DESC LIMIT 3")
add("medium", "What was the revenue for each month of 2024? Give the month number (1-12) and the revenue.",
    f"SELECT EXTRACT(month FROM o.order_date), {REV} {J} WHERE {DONE} AND EXTRACT(year FROM o.order_date) = 2024 GROUP BY 1")
add("medium", "What is the average order value?", f"SELECT SUM(rev) / COUNT(*) FROM ({ORDER_REV})")
add("medium", "How many returned orders contain at least one Apparel item?",
    f"SELECT COUNT(DISTINCT o.order_id) {J} WHERE o.status = 'returned' AND p.category = 'Apparel'")
add("medium", "What is the return rate for each channel?",
    "SELECT channel, COUNT(*) FILTER (WHERE status = 'returned') * 1.0 / COUNT(*) FILTER (WHERE status IN ('completed','returned')) FROM orders GROUP BY channel")
add("medium", "Which product category earned the highest gross profit?", f"SELECT p.category {J} WHERE {DONE} GROUP BY p.category ORDER BY {GP} DESC LIMIT 1")
add("medium", "What is the gross profit for each customer segment?",
    f"SELECT c.segment, {GP} {J} JOIN customers c ON c.customer_id = o.customer_id WHERE {DONE} GROUP BY c.segment")
add("medium", "What is the average discount per line item for each channel?",
    "SELECT o.channel, AVG(oi.discount) FROM orders o JOIN order_items oi ON oi.order_id = o.order_id GROUP BY o.channel")
add("medium", "How many customers have never placed an order?",
    "SELECT COUNT(*) FROM customers c WHERE NOT EXISTS (SELECT 1 FROM orders o WHERE o.customer_id = c.customer_id)")
add("medium", "For each segment, how many customers placed at least one completed order?",
    "SELECT c.segment, COUNT(DISTINCT c.customer_id) FROM customers c JOIN orders o ON o.customer_id = c.customer_id WHERE o.status = 'completed' GROUP BY c.segment")
add("medium", "Which 5 products generated the most revenue? Give the product names.", f"SELECT p.name {J} WHERE {DONE} GROUP BY p.name ORDER BY {REV} DESC LIMIT 5")
add("medium", "What was the total revenue in Q1 (January to March) of each year? Give the year and revenue.",
    f"SELECT EXTRACT(year FROM o.order_date), {REV} {J} WHERE {DONE} AND EXTRACT(month FROM o.order_date) <= 3 GROUP BY 1")
add("medium", "Which country has the most customers?", "SELECT country FROM customers GROUP BY country ORDER BY COUNT(*) DESC LIMIT 1")
add("medium", "On average, how many line items does an order have?", "SELECT COUNT(*) * 1.0 / COUNT(DISTINCT order_id) FROM order_items")
add("medium", "How many orders were placed by customers in each segment?",
    "SELECT c.segment, COUNT(*) FROM orders o JOIN customers c ON c.customer_id = o.customer_id GROUP BY c.segment")
add("medium", "How much revenue came from customers who signed up in 2024?",
    f"SELECT {REV} {J} JOIN customers c ON c.customer_id = o.customer_id WHERE {DONE} AND EXTRACT(year FROM c.signup_date) = 2024")

# ---- hard: windows, CTEs, multi-step logic ----
add("hard", "Which month in 2025 had the largest increase in revenue compared with the previous month? Give the month number.",
    f"WITH m AS (SELECT DATE_TRUNC('month', o.order_date) AS mo, {REV} AS rev {J} WHERE {DONE} GROUP BY 1), "
    "d AS (SELECT mo, rev - LAG(rev) OVER (ORDER BY mo) AS diff FROM m) "
    "SELECT EXTRACT(month FROM mo) FROM d WHERE mo >= DATE '2025-01-01' ORDER BY diff DESC LIMIT 1")
add("hard", "For each category, which product generated the most revenue? Return the category and the product name.",
    f"SELECT category, name FROM (SELECT p.category, p.name, ROW_NUMBER() OVER (PARTITION BY p.category ORDER BY {REV} DESC) AS rn {J} WHERE {DONE} GROUP BY p.category, p.name) WHERE rn = 1")
add("hard", "How many customers have above-average revenue? Compare against the average across customers who have at least one completed order.",
    f"WITH r AS ({CUST_REV}) SELECT COUNT(*) FROM r WHERE rev > (SELECT AVG(rev) FROM r)")
add("hard", "What is the cumulative (running total) revenue at the end of each month of 2024? Give the month number and running total.",
    f"WITH m AS (SELECT EXTRACT(month FROM o.order_date) AS mo, {REV} AS rev {J} WHERE {DONE} AND EXTRACT(year FROM o.order_date) = 2024 GROUP BY 1) "
    "SELECT mo, SUM(rev) OVER (ORDER BY mo) FROM m")
add("hard", "Which customer placed the single largest completed order by revenue? Give the customer's name.",
    f"SELECT c.name FROM ({ORDER_REV}) r JOIN customers c ON c.customer_id = r.customer_id ORDER BY r.rev DESC LIMIT 1")
add("hard", "What percentage of total revenue (a number between 0 and 100) does each product category contribute?",
    f"SELECT p.category, 100.0 * {REV} / SUM({REV}) OVER () {J} WHERE {DONE} GROUP BY p.category")
add("hard", "How many customers have placed more than 3 completed orders?",
    "SELECT COUNT(*) FROM (SELECT customer_id FROM orders WHERE status = 'completed' GROUP BY customer_id HAVING COUNT(*) > 3)")
add("hard", "What is the average order value in each country?",
    f"SELECT c.country, SUM(r.rev) / COUNT(*) FROM ({ORDER_REV}) r JOIN customers c ON c.customer_id = r.customer_id GROUP BY c.country")
add("hard", "Which month had the highest cancellation rate (cancelled orders divided by all orders placed that month)? Give it as YYYY-MM.",
    "SELECT STRFTIME(order_date, '%Y-%m') FROM orders GROUP BY 1 ORDER BY COUNT(*) FILTER (WHERE status = 'cancelled') * 1.0 / COUNT(*) DESC LIMIT 1")
add("hard", "How many customers placed completed orders in both 2024 and 2025?",
    "SELECT COUNT(*) FROM (SELECT customer_id FROM orders WHERE status = 'completed' GROUP BY customer_id HAVING COUNT(DISTINCT EXTRACT(year FROM order_date)) = 2)")
add("hard", "On average, how many days pass between a customer's signup date and their first order (any status)? Only include customers with at least one order.",
    "SELECT AVG(DATEDIFF('day', c.signup_date, f.first_order)) FROM customers c JOIN (SELECT customer_id, MIN(order_date) AS first_order FROM orders GROUP BY customer_id) f ON f.customer_id = c.customer_id")
add("hard", "What is the median revenue of a completed order?", f"SELECT MEDIAN(rev) FROM ({ORDER_REV})")
add("hard", "Who are the top 2 customers by revenue within each segment? Return the segment and customer name.",
    f"SELECT segment, name FROM (SELECT c.segment, c.name, ROW_NUMBER() OVER (PARTITION BY c.segment ORDER BY r.rev DESC) AS rn FROM ({CUST_REV}) r JOIN customers c ON c.customer_id = r.customer_id) WHERE rn <= 2")
add("hard", "What share of total revenue (0 to 100) comes from the top 10 customers by revenue?",
    f"WITH r AS ({CUST_REV}) SELECT 100.0 * SUM(rev) FILTER (WHERE rk <= 10) / SUM(rev) FROM (SELECT rev, ROW_NUMBER() OVER (ORDER BY rev DESC) AS rk FROM r)")
add("hard", "How many products have revenue below the average revenue per product? Average over products that have completed sales.",
    f"WITH r AS (SELECT p.product_id, {REV} AS rev {J} WHERE {DONE} GROUP BY p.product_id) SELECT COUNT(*) FROM r WHERE rev < (SELECT AVG(rev) FROM r)")

QUESTIONS = Q
assert len(Q) == 50, len(Q)
