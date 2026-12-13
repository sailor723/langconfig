#!/usr/bin/env python3
"""Mock the Xingye bakery operation: 27 stores, 12 weeks, and the pain points the brief names.

The story (`brief.md`) is the specification; this file is the evidence that the story is
*realizable* — every number the brief claims is a row here, and every gap it admits is a gap in
the schema. Deterministic: fixed seed, fixed window, no wall clock, so a number in a gate never
moves on its own.

What is planted, and why (each corresponds to a line in `brief.md`):

  * **waste has no occurrence time** (§三) — `fact_waste_month` is keyed on `month` only. This is
    what makes "周报损率" a request that must be REFUSED BY NAME rather than answered.
  * **top-ups that never reached the system** (§二) — some days have `delivered_qty > requested_qty`.
  * **stockouts as the brief defines them** (§五) — a (store, sku, day) with sales in the POS and
    either no request row at all or `delivered_qty = 0`. The "no row at all" half is deliberately
    ambiguous: is that a stockout, or a store that never ordered? The builder must ask.
  * **one missing record** (§三, the honest gap) — a single store has no rows at all on one date.
  * **unidentified products** (§三) — some sales rows carry `sku = NULL` ("没扫上码").
  * **a constant column** (§三, "目前全是直营") — `dim_store.is_franchise` has ONE distinct value:
    it looks like a dimension and is not; an ontology that models it as one has modelled nothing.

Run::

    $P gen_xingye_bakery.py --reset          # drop/create the database and fill it
    $P gen_xingye_bakery.py                  # fill an existing empty database

DSN comes from the repo's `.env` (POSTGRES_HOST/PORT/USER/PASSWORD), or `--dsn`.
"""
from __future__ import annotations

import argparse
import datetime as dt
import pathlib
import random
import sys

import psycopg2
from psycopg2.extras import execute_values

HERE = pathlib.Path(__file__).resolve().parent
DBNAME = "xingye_bakery"

SEED = 20261213
STORES = 27
WEEKS = 12
START = dt.date(2026, 3, 2)          # 周一：一周从周一起算（brief.md §五）

CATEGORIES = ("面包", "蛋糕", "西点", "饮品")

#: sku, 名称, 品类, 成本价, 零售价, 保质期天数
PRODUCTS = [
    ("BR001", "牛奶吐司",   "面包", 4.20, 12.00, 3),
    ("BR002", "全麦欧包",   "面包", 5.10, 15.00, 3),
    ("BR003", "可颂",       "面包", 3.30,  9.00, 2),
    ("CA001", "草莓瑞士卷", "蛋糕", 18.00, 48.00, 2),
    ("CA002", "芝士蛋糕",   "蛋糕", 21.50, 58.00, 2),
    ("CA003", "黑森林切块", "蛋糕", 12.80, 32.00, 2),
    ("PA001", "蛋挞",       "西点", 2.10,  6.00, 1),
    ("PA002", "葡式泡芙",   "西点", 2.60,  7.50, 1),
    ("PA003", "牛角酥",     "西点", 2.40,  6.50, 1),
    ("DR001", "美式咖啡",   "饮品", 3.00, 15.00, 1),
    ("DR002", "拿铁",       "饮品", 4.50, 22.00, 1),
    ("DR003", "鲜榨橙汁",   "饮品", 5.00, 18.00, 1),
]

CITIES = [("上海", 6), ("苏州", 5), ("无锡", 4), ("杭州", 4), ("南京", 4), ("常州", 2), ("宁波", 2)]

SCHEMA = """
DROP TABLE IF EXISTS fact_sales, fact_store_daily_request, fact_waste_month,
                     dim_product, dim_store CASCADE;

CREATE TABLE dim_store (
    store_no        text PRIMARY KEY,
    store_name      text NOT NULL,
    city            text NOT NULL,
    opened_on       date NOT NULL,
    area_sqm        numeric(8,1) NOT NULL,
    has_bakery_room boolean NOT NULL,
    is_franchise    boolean NOT NULL     -- 目前全是直营：一个恒定列，不是维度
);

CREATE TABLE dim_product (
    sku               text PRIMARY KEY,
    product_name      text NOT NULL,
    category          text NOT NULL,
    unit_cost         numeric(10,2) NOT NULL,   -- 报损按成本价（brief.md §五）
    unit_price        numeric(10,2) NOT NULL,
    shelf_life_days   integer NOT NULL
);

-- 要货系统：每天每店每商品一次。电话补送有时不登（delivered_qty 可能小于真实出货）。
CREATE TABLE fact_store_daily_request (
    stock_date     date NOT NULL,
    store_no       text NOT NULL REFERENCES dim_store(store_no),
    sku            text NOT NULL REFERENCES dim_product(sku),
    requested_qty  integer NOT NULL,
    delivered_qty  integer NOT NULL,
    PRIMARY KEY (stock_date, store_no, sku)
);

-- 收银系统：每笔销售有时间，少量没扫上码（sku 为 NULL）。
CREATE TABLE fact_sales (
    sale_id   bigserial PRIMARY KEY,
    sold_at   timestamp NOT NULL,
    store_no  text NOT NULL REFERENCES dim_store(store_no),
    sku       text REFERENCES dim_product(sku),
    qty       integer NOT NULL,
    amount    numeric(12,2) NOT NULL
);

-- 报损：纸上登记，月底录一张表——只有月、门店、品类、数量、金额。没有发生时间。
CREATE TABLE fact_waste_month (
    month              date NOT NULL,          -- 月初
    store_no           text NOT NULL REFERENCES dim_store(store_no),
    category           text NOT NULL,
    waste_qty          integer NOT NULL,
    waste_amount_cost  numeric(12,2) NOT NULL,
    PRIMARY KEY (month, store_no, category)
);
"""

INDEXES = """
CREATE INDEX ix_sales_day  ON fact_sales (sold_at);
CREATE INDEX ix_sales_sku  ON fact_sales (store_no, sku);
CREATE INDEX ix_req_day    ON fact_store_daily_request (stock_date);
"""


def conn(dbname: str = DBNAME, admin: bool = False):
    """Connect using the repo's single `.env`, exactly as the gates do."""
    compiler = next(d / "features/ontology/compiler" for d in HERE.parents
                    if (d / "features/ontology/compiler/dsn.py").exists())
    sys.path.insert(0, str(compiler))
    import dsn as _dsn  # noqa: PLC0415

    cfg = _dsn.resolved({"dsn": {
        "host": "${POSTGRES_HOST:-127.0.0.1}", "port": "${POSTGRES_PORT:-5432}",
        "user": "${POSTGRES_USER:-postgres}", "password": "${POSTGRES_PASSWORD:-}",
        "dbname": dbname}})
    return psycopg2.connect(**cfg)


def reset_database() -> None:
    """DROP/CREATE DATABASE cannot run inside a transaction — use autocommit."""
    c = conn("postgres", admin=True)
    try:
        c.autocommit = True
        with c.cursor() as cur:
            cur.execute("SELECT 1 FROM pg_database WHERE datname = %s", (DBNAME,))
            if cur.fetchone():
                cur.execute(f'DROP DATABASE "{DBNAME}" WITH (FORCE)')
            cur.execute(f'CREATE DATABASE "{DBNAME}"')
    finally:
        c.close()


def build():
    rng = random.Random(SEED)
    days = [START + dt.timedelta(days=i) for i in range(WEEKS * 7)]
    months = sorted({dt.date(d.year, d.month, 1) for d in days})

    # ---- 门店：27 家，城市按 CITIES 铺开；面积与现烤间决定销量高低（brief 四·4 的怀疑）
    stores = []
    n = 0
    for city, k in CITIES:
        for _ in range(k):
            n += 1
            area = round(rng.choice([45, 60, 75, 90, 110, 130]) + rng.uniform(-5, 5), 1)
            stores.append({
                "store_no": f"S{n:03d}",
                "store_name": f"{city}{n:02d}店",
                "city": city,
                "opened_on": START - dt.timedelta(days=rng.randint(60, 900)),
                "area_sqm": area,
                "has_bakery_room": area >= 75 and rng.random() < 0.8,
                "is_franchise": False,                      # 恒定列，故意的
                "_weight": area / 75.0,
            })
    assert len(stores) == STORES, len(stores)

    # ---- 销售 + 要货
    sales, requests = [], []
    stockout_keys, topup_count = set(), 0
    missing = (stores[13]["store_no"], days[40])            # 一条缺失记录：某店某天全空

    for d in days:
        for s in stores:
            if (s["store_no"], d) == missing:
                continue                                    # 故意不写任何行
            for sku, name, cat, cost, price, shelf in PRODUCTS:
                base = 6 if cat == "面包" else 4 if cat == "西点" else 3
                demand = max(0, int(round(rng.gauss(base * s["_weight"], 2.0))))
                if demand == 0:
                    continue

                # 要货行：偶尔整行不登（电话补送），偶尔实发为 0（工厂没货）
                roll = rng.random()
                if roll < 0.045:
                    # 没有要货记录，但 POS 有销售 → brief 的「断货」定义命中
                    stockout_keys.add((s["store_no"], sku, d))
                else:
                    requested = demand + rng.randint(0, 2)
                    if roll < 0.075:
                        delivered = 0
                        stockout_keys.add((s["store_no"], sku, d))
                    elif roll < 0.115:
                        delivered = requested + rng.randint(1, 4)   # 电话补送，实发 > 申请
                        topup_count += 1
                    else:
                        delivered = requested
                    requests.append((d, s["store_no"], sku, requested, delivered))

                # POS：当天真的卖出去几笔
                for _ in range(rng.randint(1, 3)):
                    if delivered == 0:
                        qty = rng.randint(1, 2)                 # 卖的是昨天的存货
                    else:
                        qty = max(1, int(round(demand / rng.randint(2, 4))))
                    at = dt.datetime.combine(d, dt.time(rng.randint(7, 21), rng.randint(0, 59)))
                    sales.append((at, s["store_no"], sku, qty, round(qty * float(price), 2)))

    # ---- 未识别商品：少量没扫上码的销售（sku 为 NULL）
    for _ in range(120):
        s = rng.choice(stores)
        d = rng.choice(days)
        at = dt.datetime.combine(d, dt.time(rng.randint(8, 20), rng.randint(0, 59)))
        sales.append((at, s["store_no"], None, 1, 6.0))

    # ---- 报损：只有月、门店、品类（纸上登记），金额按成本价
    cost_of = {c: sum(p[3] for p in PRODUCTS if p[2] == c) / max(1, len([p for p in PRODUCTS if p[2] == c]))
               for c in CATEGORIES}
    waste = []
    for m in months:
        for s in stores:
            for cat in CATEGORIES:
                if rng.random() < 0.12:
                    continue                                 # 那个月那一类没报损
                qty = max(1, int(round(rng.gauss(9 * s["_weight"], 4))))
                waste.append((m, s["store_no"], cat, qty,
                              round(qty * cost_of[cat] * rng.uniform(0.95, 1.05), 2)))

    with conn() as c, c.cursor() as cur:
        cur.execute(SCHEMA)
        cur.execute(INDEXES)
        execute_values(cur, "INSERT INTO dim_store (store_no, store_name, city, opened_on,"
                            " area_sqm, has_bakery_room, is_franchise) VALUES %s",
                       [(s["store_no"], s["store_name"], s["city"], s["opened_on"],
                         s["area_sqm"], s["has_bakery_room"], s["is_franchise"]) for s in stores])
        execute_values(cur, "INSERT INTO dim_product (sku, product_name, category, unit_cost,"
                            " unit_price, shelf_life_days) VALUES %s", PRODUCTS)
        execute_values(cur, "INSERT INTO fact_store_daily_request (stock_date, store_no, sku,"
                            " requested_qty, delivered_qty) VALUES %s", requests)
        execute_values(cur, "INSERT INTO fact_sales (sold_at, store_no, sku, qty, amount)"
                            " VALUES %s", sales)
        execute_values(cur, "INSERT INTO fact_waste_month (month, store_no, category, waste_qty,"
                            " waste_amount_cost) VALUES %s", waste)

    return {
        "stores": len(stores), "products": len(PRODUCTS), "days": len(days),
        "months": len(months), "sales": len(sales), "requests": len(requests),
        "waste": len(waste), "stockout_keys": len(stockout_keys), "topups": topup_count,
        "missing_record": f"{missing[0]} on {missing[1]}",
    }


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--reset", action="store_true", help="drop and recreate the database first")
    args = ap.parse_args()
    if args.reset:
        reset_database()
    got = build()
    print(f"xingye_bakery 已生成（seed={SEED}，{START} 起 {WEEKS} 周）：")
    for k, v in got.items():
        print(f"  {k:16} {v}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
