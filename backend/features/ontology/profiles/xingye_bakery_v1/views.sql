-- =====================================================================
-- xingye_bakery 本体 · 派生视图
--
-- 为什么要视图（db-ontology-build 的 L20/L21/L22 三条）：
--   * 断货是一个**跨两张表的判定**（销售在 fact_sales，实发在 fact_store_daily_request），
--     不能写成某一个指标的「对某列的聚合」——所以判定落在视图里，指标只对结果求 count/sum。
--   * 报损率的分子在月、分母在日，**不同 grain**，必须先拉平到同一个 grain（月），
--     否则拿到的比率是两次扫描的偶然结果，而不是一个可复算的定义。
--   * 派生量（topup_qty = delivered - requested）用派生方式算，不要在指标里做跨列减法。
--
-- 生成器：backend/skills/builtin/db-ontology-build/examples/xingye-bakery/gen_xingye_bakery.py
-- 本文件幂等：视图不存数据，可随时重建。
-- =====================================================================

-- 1) 每天每店每商品一行：把「有销售」和「发了多少」并在一起，并判定它是不是一次断货。
--    口径来自简报 §五：断货 = 当天该商品有销售记录、但要货记录里实发量为 0。
--    「压根没有要货行」也按实发 0 处理 —— 这一条是 S0 要问的问题，本视图选了「算」
--    （理由：POS 有销售说明有需求，要货系统里没有它，等于那批货没走系统）；
--    两个口径的差额由 :stockoutEventsNoOrderRow 与 :stockoutEventsZeroDelivered 分开暴露。
CREATE OR REPLACE VIEW v_store_sku_day AS
SELECT d.store_no,
       d.sku,
       d.sale_date,
       d.sold_qty,
       d.sold_amount,
       r.requested_qty,
       r.delivered_qty,
       (r.store_no IS NULL)                              AS has_no_order_row,
       (r.store_no IS NULL OR coalesce(r.delivered_qty, 0) = 0) AS is_stockout
FROM (SELECT store_no, sku, sold_at::date AS sale_date,
             sum(qty)::int AS sold_qty, sum(amount) AS sold_amount
      FROM fact_sales
      WHERE sku IS NOT NULL                 -- 未识别商品进不了商品口径（120 条，单独计数）
      GROUP BY 1, 2, 3) d
LEFT JOIN fact_store_daily_request r
       ON r.store_no = d.store_no AND r.sku = d.sku AND r.stock_date = d.sale_date;

-- 2) 每店每自然周（周一起算，brief §五）一行：断货率的分母与分子在同一 grain。
CREATE OR REPLACE VIEW v_store_week AS
SELECT store_no,
       (sale_date - (extract(isodow FROM sale_date)::int - 1))::date AS week_start,
       count(*)                                        AS demand_slots,
       count(*) FILTER (WHERE is_stockout)             AS stockout_events,
       count(*) FILTER (WHERE has_no_order_row)        AS stockout_no_order_row,
       sum(sold_amount)                                AS sold_amount,
       sum(sold_qty)                                   AS sold_qty
FROM v_store_sku_day
GROUP BY 1, 2;

-- 3) 每月每店每品类一行（销售侧）。未识别商品单独成一类，不并进任何真实品类。
CREATE OR REPLACE VIEW v_month_sales AS
SELECT date_trunc('month', f.sold_at)::date AS month_start,
       f.store_no,
       coalesce(p.category, '未识别')            AS category,
       sum(f.qty)::int                           AS sold_qty,
       sum(f.amount)                             AS sold_amount
FROM fact_sales f
LEFT JOIN dim_product p USING (sku)
GROUP BY 1, 2, 3;

-- 4) 每月一行：报损与销售拉平到同一个 grain（月），报损率才是一个定义而不是一次巧合。
--    报损只有月粒度（brief §三），所以这里不提供任何周/日维度的报损。
CREATE OR REPLACE VIEW v_month_waste_rate AS
SELECT w.month_start,
       w.waste_cost,
       coalesce(s.sales_amount, 0) AS sales_amount
FROM (SELECT month AS month_start, sum(waste_amount_cost) AS waste_cost
      FROM fact_waste_month GROUP BY 1) w
LEFT JOIN (SELECT month_start, sum(sold_amount) AS sales_amount
           FROM v_month_sales GROUP BY 1) s USING (month_start);

-- 5) 电话补送：实发大于申请的那些行，派生量落在视图里（L22）。
CREATE OR REPLACE VIEW v_order_topup AS
SELECT stock_date, store_no, sku, (delivered_qty - requested_qty)::int AS topup_qty
FROM fact_store_daily_request
WHERE delivered_qty > requested_qty;

-- 6) 每店一行（带城市）：让「按城市看销售额」成为一个同颗粒的聚合，而不是跨表拼。
CREATE OR REPLACE VIEW v_store_sales AS
SELECT s.store_no, s.city, sum(f.amount) AS sold_amount, sum(f.qty)::int AS sold_qty
FROM fact_sales f JOIN dim_store s USING (store_no)
GROUP BY 1, 2;
