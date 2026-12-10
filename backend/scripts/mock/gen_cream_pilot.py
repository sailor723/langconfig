#!/usr/bin/env python3
"""生成《首期商业试点 · PILOT-2026-01》的模拟数据集 `cream_pilot`。

故事来源：`~/Downloads/03 首期商业试点方案.html` 与 `00 项目总方案.html`
（烘焙渠道稀奶油扩品卖进 · 20 家客户 / 4 批错峰 / 12 个月 / 增量贡献毛利为唯一验收口径）。

本数据集不是「把表填满」，而是让试点方案的每一条断言都能被 SQL 证伪：

* **80 家客户池，20 家在演练时层内随机抽签**（方案三：层内随机、留记录、可复现、不可替换）。
  抽签种子固定在 `SEED`，抽签结果落在 `dim_pilot_draw`，所以「随机」是可复现的随机。
* **处理效应是从验收目标往下分配的，不是随机加总再凑**：`TRUE_INCREMENTAL_GP = 220 万`
  先定死，再按客户基盘与爬坡曲线把增量摊到 20 家 × 上线后各月，于是
  「DID 终评命中区间」是构造出来的，不是碰巧。
* **3 个 BOM 是因果链的中间环**：稀奶油不只出现在 `BOM-CREAM`，它是芝士（12%）、黄油（15%）
  配方的原料 —— 拿下配方 = 拿下配方里的稀奶油，这才是「扩品卖进」的真实杠杆。
* **权重按毛利率加权，不是按金额**：稀奶油 1.5 / 芝士 1.0 / 黄油 0.8 由
  `gm_rate / gm_rate_芝士` 推出（33.0/22.0/17.6），锚点公开，可复算，不留魔数。
* **病理按设计植入**（14 处，见 spec 的 `invariants`/`constant_columns`/`null_rates`）：
  权重年度重置、退役配方仍在被引用、单位写成 g、充气出成、未登记促销、压货、
  批次 4 无同期对照、客户中途退出、重复拜访……

时间窗 2025-01-01 → 2027-12-31，`as_of = 2027-12-31`：这是**演练用的未来数据**，
把 12 个月的结局先造出来，供 agent 在真实启动前演一遍。

用法：
    python backend/scripts/mock/gen_cream_pilot.py --dbname cream_pilot --reset
    python backend/scripts/mock/gen_cream_pilot.py --dry-run        # 只算不写
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import math
import os
import pathlib
import random
import subprocess
import sys

import psycopg2
from psycopg2.extras import execute_values

# ── 方案里的数字：改数据前先改这里，否则门禁绿着而故事已经变了 ─────────────────
SEED = 20261208                     # 抽签种子（方案三：抽签可复现）
N_CUSTOMERS = 80                    # 客户池 80 家
DRAW_BY_STRATUM = {"A_已用竞品": 12, "B_未用": 8}   # 抽 20 家 = 12 + 8
LAUNCH = {1: dt.date(2027, 1, 19),   # 方案二：M2 第 7–14 周，每 2 周一批
          2: dt.date(2027, 2, 2),
          3: dt.date(2027, 2, 16),
          4: dt.date(2027, 3, 2)}
M0 = dt.date(2026, 12, 1)           # M0 准备期起点
DATA_START, DATA_END = dt.date(2025, 1, 1), dt.date(2027, 12, 1)
AS_OF = dt.date(2027, 12, 31)

TRUE_INCREMENTAL_GP = 2_200_000      # 验收目标的真实值（元）；DID 区间 180–260 万，中点 220 万

# 4.2 考核：按毛利率加权的品类权重（锚定芝士 = 1.0）
CATEGORIES = {                      # key: (中文名, 毛利率, 吨价元/MT, 品类权重)
    "cream":  ("稀奶油", 0.330, 42_000),
    "cheese": ("芝士",   0.220, 52_000),
    "butter": ("黄油",   0.176, 36_000),
}
ANCHOR_CATEGORY = "cheese"
WEIGHT_YEARS = (2025, 2026, 2027)   # 年度锁定：每年一行 → 不做 valid_from 过滤就会双计

SKUS = {                            # sku: (品类, 中文名, 规格, 权重系数, 吨价系数)
    "CS-35":  ("cream",  "稀奶油 35% 主品", "1L×12", 1.00, 1.00),
    "CS-38":  ("cream",  "稀奶油 38% 高端", "1L×12", 1.25, 1.18),
    "CS-30":  ("cream",  "稀奶油 30% 替代款", "1L×12", 0.80, 0.86),
    "CH-B25": ("cheese", "奶油芝士 25kg 块", "25kg", 1.00, 1.00),
    "CH-CS20":("cheese", "奶油芝士 20kg 箱", "20kg", 0.90, 0.95),
    "BT-82":  ("butter", "无盐黄油 82% 片", "1kg×10", 1.00, 1.00),
    "BT-82L": ("butter", "无盐黄油 82% 块", "25kg", 0.85, 0.94),
}
SKU_MIX = {                         # 品类内默认 SKU 结构（长尾 SKU 只在部分客户出现）
    "cream":  [("CS-35", 0.70), ("CS-38", 0.18), ("CS-30", 0.12)],
    "cheese": [("CH-B25", 0.75), ("CH-CS20", 0.25)],
    "butter": [("BT-82", 0.72), ("BT-82L", 0.28)],
}

# 4.1 季节系数：分月权重（该月均值 / 全年月均），2026 为基准年
SEASON_RAW = {
    "cream":  [1.05, 1.10, 0.95, 0.95, 1.00, 1.05, 1.08, 1.06, 0.95, 0.92, 0.94, 0.95],
    "cheese": [1.10, 1.02, 0.96, 0.94, 0.94, 0.88, 0.85, 0.86, 1.05, 0.98, 1.02, 1.20],
    "butter": [1.05, 0.98, 0.94, 0.92, 0.92, 0.85, 0.86, 0.90, 1.30, 1.15, 0.98, 1.10],
}

# 处理效应：层内爬坡（月 1/2/3/4+ 分别达到倍率），层 A 已用竞品 = 换牌空间更大
RAMP = (0.35, 0.65, 0.85, 1.00)
UPLIFT_RANGE = {"A_已用竞品": (0.20, 0.34), "B_未用": (0.10, 0.20)}
CAPACITY_CAP = 1.20                 # MT/月，仅这 2 家被产能卡住（方案「补产能后再扩」）
CAPACITY_CUSTOMERS = 2              # 按入围客户里基盘最大的 2 家
NOISE_SIGMA = 0.035                 # 月度吨位乘性噪声

# 3 个 BOM（物料行）：(物料, 中文名, 用量/100kg, 单位, 损耗%, 是否锚定 SKU)
BOM_ROWS = {
    ("BOM-CREAM", "v2"): [
        ("M-CREAM35", "稀奶油 35%", 38.0, "kg", 4.0, "CS-35"),
        ("M-SUGAR", "白砂糖", 7.0, "kg", 0.0, None),
        ("M-MILKPOW", "全脂奶粉", 2.0, "kg", 0.0, None),
        ("M-GELATIN", "吉利丁", 0.3, "kg", 0.0, None),
        ("M-VANILLA", "香草精", 0.2, "kg", 0.0, None),
    ],
    ("BOM-CREAM", "v1"): [
        ("M-CREAM35", "稀奶油 35%", 40.0, "kg", 5.0, "CS-35"),
        ("M-SUGAR", "白砂糖", 8.0, "kg", 0.0, None),
        ("M-SHORTEN", "植脂稳定剂（已停用）", 1.2, "kg", 0.0, None),
        ("M-GELATIN", "吉利丁", 0.4, "kg", 0.0, None),
    ],
    ("BOM-CHEESE", "v1"): [
        ("M-CREAMCHEESE", "奶油芝士", 55.0, "kg", 1.0, "CH-B25"),
        ("", "稀奶油", 12.0, "kg", 1.0, None),          # 未锚 SKU：故意留的口径缺口
        ("M-SUGAR", "白砂糖", 10.0, "kg", 0.0, None),
        ("M-EGG", "全蛋液", 18.0, "kg", 0.0, None),
        ("M-STARCH", "玉米淀粉", 3.0, "kg", 0.0, None),
        ("M-LEMON", "柠檬汁", 1.0, "kg", 0.0, None),
    ],
    ("BOM-BUTTER", "v1"): [
        ("M-BUTTER82", "无盐黄油 82%", 45.0, "kg", 4.5, "BT-82"),
        ("M-SUGARPOW", "糖粉", 20.0, "kg", 0.0, None),
        ("M-EGGWHITE", "蛋清", 15.0, "kg", 0.0, None),
        ("M-CREAM35", "稀奶油 35%", 15.0, "kg", 0.0, "CS-35"),
        ("M-SALT", "盐", 5.0, "g", None, None),          # 单位写成 g + 损耗未记
    ],
}
BOM_META = {                        # (bom_id, version) → (中文名, 状态, 修订日, 修订人, 来源)
    ("BOM-CREAM", "v2"): ("稀奶油 · 蛋糕抹面与裱花", "current", dt.date(2026, 1, 15), "应用厨师长", "2026 年度修订：去除植脂稳定剂"),
    ("BOM-CREAM", "v1"): ("稀奶油 · 蛋糕抹面与裱花", "retired", dt.date(2024, 6, 1), "应用厨师长", "历史配方库（20 年基底）"),
    ("BOM-CHEESE", "v1"): ("芝士 · 半熟芝士蛋糕", "current", dt.date(2025, 9, 1), "应用厨师长", "历史配方库（20 年基底）"),
    ("BOM-BUTTER", "v1"): ("黄油 · 黄油霜 / 开酥", "current", dt.date(2025, 9, 1), "应用厨师长", "历史配方库（20 年基底）"),
}
YIELD_NOTE = {
    ("BOM-CREAM", "v2"): "打发充气 2.1 倍体积：投料 47.5kg → 成品 100kg，质量出成率 <100% 属正常",
    ("BOM-CREAM", "v1"): "打发充气 2.0 倍体积：投料 49.6kg → 成品 100kg",
    ("BOM-CHEESE", "v1"): "烘烤失水 5%：投料 99.0kg → 成品 100kg（含冷凝水）",
    ("BOM-BUTTER", "v1"): "乳化充气：投料 95.0kg → 成品 100kg",
}

DDL = """
DROP VIEW IF EXISTS v_kpi_score_weighted, v_kpi_progress_weighted, v_kpi_data_trust,
    v_kpi_process, v_kpi_structure, v_kpi_incremental_gp, v_kpi_did_by_batch,
    v_kpi_weighted_mt, v_kpi_unit_gp, v_season_factor, v_kpi_category_weight_effective, v_pilot_enrolled CASCADE;
DROP TABLE IF EXISTS fact_reconciliation, fact_recipe_conversion, dim_plan_target,
    fact_customer_state, fact_visit, fact_proposal,
    fact_promotion, fact_recipe_bom, dim_bom, fact_sellin_monthly, fact_sellout_monthly,
    dim_pilot_launch, dim_pilot_draw, dim_customer_class, dim_customer, dim_rep,
    dim_material, dim_sku, dim_category_weight, dim_category, dim_month CASCADE;

-- ── 维度 ──────────────────────────────────────────────────────────────────────
CREATE TABLE dim_month (
  month_id      date PRIMARY KEY,              -- 月首日
  year          int  NOT NULL,
  month_no      int  NOT NULL CHECK (month_no BETWEEN 1 AND 12),
  quarter       int  NOT NULL,
  phase_label_zh text NOT NULL,                -- 历史 / M0 / M1 / M2 / M3-M11 / M12
  is_pilot_period boolean NOT NULL
  -- 季节系数 s_m 不在这张表里：方案 4.1 说它是「该月均值/全年月均」，即从销量算出来的。
  -- 手填一列 s_m 就等于把答案写进题目。算它在 v_season_factor。
);

CREATE TABLE dim_category (
  category_id       text PRIMARY KEY,
  category_label_zh text NOT NULL,
  mt_uom            text NOT NULL DEFAULT 'MT',
  category_order    int  NOT NULL
);

-- 4.2 年度锁定的品类权重：一年一行 —— 不做 valid_from/valid_to 过滤就会双计
CREATE TABLE dim_category_weight (
  category_id     text NOT NULL REFERENCES dim_category,
  valid_from      date NOT NULL,
  valid_to        date NOT NULL,
  weight          numeric(4,2) NOT NULL,
  gm_rate         numeric(5,4) NOT NULL,       -- 毛利率（权重从这里推出，不是从金额）
  unit_price_per_mt numeric(10,2) NOT NULL,    -- 含税吨价（RMB/MT）
  weight_rule     text NOT NULL,               -- 复算依据：weight = gm_rate / gm_rate_anchor
  publish_doc     text,
  PRIMARY KEY (category_id, valid_from),
  CHECK (valid_to >= valid_from)
);

CREATE TABLE dim_sku (
  sku_id            text PRIMARY KEY,
  category_id       text NOT NULL REFERENCES dim_category,
  sku_label_zh      text NOT NULL,
  pack_spec         text NOT NULL,
  weight_multiplier numeric(4,2) NOT NULL,     -- ±30% 带内由财务按毛利率定值
  price_per_mt      numeric(10,2) NOT NULL,
  is_active         boolean NOT NULL DEFAULT true
);

CREATE TABLE dim_material (
  material_id       text PRIMARY KEY,
  material_label_zh text NOT NULL,
  category_id       text REFERENCES dim_category
);

CREATE TABLE dim_rep (
  rep_id      text PRIMARY KEY,
  rep_label_zh text NOT NULL,
  role_zh     text NOT NULL,                   -- 客户经理 / 销售总监 / 应用厨师 / 财务 BP
  region      text NOT NULL,
  manager_id  text,
  -- 显示键：图上要能一眼看出「谁 + 哪个区」。它是列而不是前端拼接，理由与 v_sellout_dims
  -- 里那段相同：口径只能有一处。放在维表上，提案 / 拜访 / 动销三条链都能直接分组。
  rep_display text
);

CREATE TABLE dim_customer (
  customer_id       text PRIMARY KEY,
  customer_name_zh  text NOT NULL,
  chain_type_zh     text NOT NULL,             -- 全国连锁 / 区域连锁 / 独立饼房 / 工厂
  city              text NOT NULL,
  city_tier         int  NOT NULL CHECK (city_tier BETWEEN 1 AND 3),
  region            text NOT NULL,
  stratum           text NOT NULL CHECK (stratum IN ('A_已用竞品', 'B_未用')),
  -- 显示键：图上不能写 A_已用竞品 这种代码。分层对读者的意义是「A 类要求全案 / B 类标准案」，
  -- 所以把「类」和「是否已用竞品」都写进去。
  stratum_display   text,
  comp_penetration_pct numeric(5,2) NOT NULL,  -- 竞品渗透率（决定分层与提案深度）
  annual_purchase_amt numeric(14,2) NOT NULL,  -- 年采购额（2026 基准，元）
  size_band         text NOT NULL,             -- S/M/L/XL
  monthly_basket_mt numeric(8,2) NOT NULL,     -- 三品类合计月销（MT）
  first_order_date  date NOT NULL,
  credit_terms      text,
  rep_id            text NOT NULL REFERENCES dim_rep
);

-- 分层 A/B/C 是**决定记录**，不是客户属性：留档日期与人，可复算「强制升 A」
CREATE TABLE dim_customer_class (
  customer_id           text NOT NULL REFERENCES dim_customer,
  valid_from            date NOT NULL,
  valid_to              date,
  customer_class        text NOT NULL CHECK (customer_class IN ('A', 'B', 'C')),
  annual_purchase_band  text NOT NULL,
  comp_penetration_band text NOT NULL,
  forced_upgrade        boolean NOT NULL DEFAULT false,  -- 国际连锁且月销>20MT 强制升 A
  proposal_depth_zh     text NOT NULL,
  decided_by            text NOT NULL,
  decided_at            date NOT NULL,
  PRIMARY KEY (customer_id, valid_from)
);

-- 抽签（方案三：层内随机、留记录、可复现、销售判断不得改变批次）
CREATE TABLE dim_pilot_draw (
  customer_id text PRIMARY KEY REFERENCES dim_customer,
  draw_seed   int  NOT NULL,
  draw_cell   text NOT NULL,                   -- 层 × 城市级别 × 规模档
  draw_rank   int  NOT NULL,
  batch_no    int  NOT NULL CHECK (batch_no BETWEEN 1 AND 4),
  drawn_at    date NOT NULL
);

CREATE TABLE dim_pilot_launch (
  customer_id        text PRIMARY KEY REFERENCES dim_customer,
  batch_no           int  NOT NULL,
  planned_launch_date date NOT NULL,
  actual_launch_date  date NOT NULL,
  confirm_doc        text,
  exit_flag          boolean NOT NULL DEFAULT false,
  exit_date          date,
  exit_memo          text,
  transfer_to        text                       -- 中途退出不得用同层其他客户替换
);
"""

DDL_FACTS = """
-- ── 事实 ──────────────────────────────────────────────────────────────────────
-- 毛利不由事实表存放：事实表只有吨位与金额组件，毛利率来自语义层 (dim_category_weight)
CREATE TABLE fact_sellout_monthly (
  customer_id   text NOT NULL REFERENCES dim_customer,
  month_id      date NOT NULL REFERENCES dim_month,
  sku_id        text NOT NULL REFERENCES dim_sku,
  category_id   text NOT NULL REFERENCES dim_category,
  tonnage_mt    numeric(10,4) NOT NULL CHECK (tonnage_mt >= 0),
  source_system text NOT NULL,                 -- sell-out 系统
  loaded_at     timestamp NOT NULL,
  PRIMARY KEY (customer_id, month_id, sku_id)
);

CREATE TABLE fact_sellin_monthly (
  customer_id    text NOT NULL REFERENCES dim_customer,
  month_id       date NOT NULL REFERENCES dim_month,
  sku_id         text NOT NULL REFERENCES dim_sku,
  tonnage_mt     numeric(10,4) NOT NULL CHECK (tonnage_mt >= 0),
  invoice_amount numeric(14,2) NOT NULL,       -- 开票金额（元）
  discount_amount numeric(14,2) NOT NULL DEFAULT 0,
  rebate_amount  numeric(14,2) NOT NULL DEFAULT 0,
  freight_amount numeric(14,2) NOT NULL DEFAULT 0,
  loss_amount    numeric(14,2) NOT NULL DEFAULT 0,
  source_system  text NOT NULL,                -- sell-in 出货
  loaded_at      timestamp NOT NULL,
  PRIMARY KEY (customer_id, month_id, sku_id)
);

-- 3 个 BOM 的版本头（状态/有效期属于版本，不属于每一行）
CREATE TABLE dim_bom (
  bom_id          text NOT NULL,
  version         text NOT NULL,
  status          text NOT NULL CHECK (status IN ('current', 'retired')),
  bom_label_zh    text NOT NULL,
  revision_note   text NOT NULL,
  owner_zh        text NOT NULL,
  valid_from      date NOT NULL,
  valid_to        date,
  PRIMARY KEY (bom_id, version)
);

-- 3 个 BOM：配方版本 × 物料
CREATE TABLE fact_recipe_bom (
  bom_id          text NOT NULL,
  version         text NOT NULL,
  line_no         int  NOT NULL,
  material_id     text REFERENCES dim_material,
  material_label_zh text NOT NULL,
  qty_per_100kg   numeric(10,3) NOT NULL CHECK (qty_per_100kg > 0),
  unit            text NOT NULL,               -- kg / g（BOM-BUTTER 的盐故意写成 g）
  loss_pct        numeric(5,2),                -- NULL ≠ 0：未记录，不是零损耗
  yield_note      text,                        -- 充气/出成说明
  condition_text  text,                        -- 适用条件
  failure_case    text,                        -- 失败案例
  PRIMARY KEY (bom_id, version, line_no),
  FOREIGN KEY (bom_id, version) REFERENCES dim_bom (bom_id, version)
);

CREATE TABLE fact_proposal (
  proposal_id    text PRIMARY KEY,
  customer_id    text NOT NULL REFERENCES dim_customer,
  rep_id         text NOT NULL REFERENCES dim_rep,
  bom_id         text NOT NULL,
  bom_version    text NOT NULL,
  depth_zh       text NOT NULL,                -- 全案 / 标准案 / 简案
  created_date   date NOT NULL,
  delivered_date date,                         -- NULL = 未回（不是已交付）
  approved_date  date,
  status_zh      text NOT NULL,                -- 草稿/已交付/已采纳/已拒绝/未回
  is_shadow      boolean NOT NULL DEFAULT false,
  FOREIGN KEY (bom_id, bom_version) REFERENCES dim_bom (bom_id, version)
);

CREATE TABLE fact_visit (
  visit_id     text PRIMARY KEY,
  customer_id  text NOT NULL REFERENCES dim_customer,
  rep_id       text NOT NULL REFERENCES dim_rep,
  visit_date   date NOT NULL,
  purpose_zh   text,                           -- 有 NULL：CRM 字段缺失
  is_effective boolean,
  form_source  text NOT NULL,                  -- app / excel导出 / 电话补录
  dup_of       text                            -- 重复拜访指向原始行
);

CREATE TABLE fact_customer_state (
  customer_id  text NOT NULL REFERENCES dim_customer,
  month_id     date NOT NULL REFERENCES dim_month,
  color_zh     text NOT NULL CHECK (color_zh IN ('绿','黄','红','蓝')),
  reason_class_zh text,
  note         text,
  PRIMARY KEY (customer_id, month_id)
);

CREATE TABLE fact_promotion (
  promo_id     text PRIMARY KEY,
  customer_id  text NOT NULL REFERENCES dim_customer,
  category_id  text NOT NULL REFERENCES dim_category,
  start_date   date NOT NULL,
  end_date     date NOT NULL,
  promo_type_zh text NOT NULL,
  discount_pct numeric(5,2) NOT NULL,
  registered_by text NOT NULL,
  registered_at date NOT NULL
);

CREATE TABLE fact_reconciliation (
  month_id     date NOT NULL REFERENCES dim_month,
  source_pair  text NOT NULL,                  -- sellout_vs_sellin / sellin_vs_finance / sellout_vs_finance
  deviation_pct numeric(6,2) NOT NULL,
  flagged      boolean NOT NULL DEFAULT false,
  owner        text NOT NULL,
  note         text,
  PRIMARY KEY (month_id, source_pair)
);

-- U17 食谱转化：四信号（上架/试用/动销/客户反馈）的判定记录。
-- 注意：这是**判定记录**，不是四类原始事件——原始事件需要终端 POS 与客户产线数据，本数据集没有。
-- 因此「食谱转化率可复算、但不可回溯到事件级」是这条设计的已知缺口，写进 manifest.refused。
CREATE TABLE fact_recipe_conversion (
  proposal_id   text PRIMARY KEY REFERENCES fact_proposal,
  customer_id   text NOT NULL REFERENCES dim_customer,
  bom_id        text NOT NULL,
  bom_version   text NOT NULL,
  judged_month  date NOT NULL REFERENCES dim_month,
  signal_listed      boolean NOT NULL,         -- 上架
  signal_trial       boolean NOT NULL,         -- 试用
  signal_sellthrough boolean NOT NULL,         -- 动销
  signal_feedback    boolean NOT NULL,         -- 客户反馈
  converted     boolean NOT NULL,
  judged_by     text NOT NULL
);

-- 财务分解目标（口径的唯一来源；视图不得自己发明分母）
CREATE TABLE dim_plan_target (
  plan_version text NOT NULL,
  target_key   text NOT NULL,
  target_label_zh text NOT NULL,
  amount       numeric(16,4) NOT NULL,
  unit         text NOT NULL,
  owner        text NOT NULL,
  approved_by  text,
  approved_at  date,
  PRIMARY KEY (plan_version, target_key)
);
"""

DDL_VIEWS_PRE = """
DROP VIEW IF EXISTS v_kpi_score_weighted, v_kpi_progress_weighted, v_kpi_data_trust,
    v_kpi_process, v_kpi_structure, v_kpi_incremental_gp, v_kpi_did_by_batch,
    v_kpi_weighted_mt, v_kpi_unit_gp, v_season_factor, v_kpi_category_weight_effective,
    v_pilot_enrolled, v_control_index CASCADE;

-- 权重只在 valid_from..valid_to 内有效。不过滤 = 每个品类三行 = 权重 3.0/2.0/1.6
CREATE VIEW v_kpi_category_weight_effective AS
SELECT m.month_id, c.category_id, c.category_label_zh,
       w.weight, w.gm_rate, w.unit_price_per_mt,
       round(w.gm_rate * w.unit_price_per_mt, 2) AS unit_gp_per_mt
FROM dim_month m
CROSS JOIN dim_category c
JOIN dim_category_weight w
  ON w.category_id = c.category_id
 AND m.month_id >= date_trunc('month', w.valid_from)::date
 AND m.month_id <= w.valid_to;

CREATE VIEW v_pilot_enrolled AS
SELECT d.customer_id, c.customer_name_zh, c.stratum, c.city_tier, c.size_band,
       d.batch_no, d.draw_cell, d.draw_rank,
       l.actual_launch_date, l.exit_flag, l.exit_date,
       (SELECT avg(s.tonnage_mt) FROM fact_sellout_monthly s
         WHERE s.customer_id = d.customer_id AND s.category_id = 'cream'
           AND s.month_id >= '2026-01-01' AND s.month_id < '2026-12-01') AS pre_cream_mt
FROM dim_pilot_draw d
JOIN dim_customer c ON c.customer_id = d.customer_id
JOIN dim_pilot_launch l ON l.customer_id = d.customer_id;

-- 30% 项：品类权重 × SKU 系数（品类权重只是基准，±30% 带内由财务定值）
CREATE VIEW v_kpi_weighted_mt AS
SELECT s.customer_id, s.month_id,
       sum(s.tonnage_mt) AS mt_raw,
       round(sum(s.tonnage_mt * cw.weight * sk.weight_multiplier), 4) AS mt_weighted
FROM fact_sellout_monthly s
JOIN v_kpi_category_weight_effective cw
  ON cw.month_id = s.month_id AND cw.category_id = s.category_id
JOIN dim_sku sk ON sk.sku_id = s.sku_id
GROUP BY 1, 2;

CREATE VIEW v_kpi_structure AS
WITH so AS (
  SELECT customer_id, month_id, sum(tonnage_mt) AS mt_total,
         sum(tonnage_mt) FILTER (WHERE category_id = 'cream') AS mt_cream
  FROM fact_sellout_monthly GROUP BY 1, 2),
si AS (
  SELECT customer_id, month_id,
         sum(invoice_amount - discount_amount - rebate_amount - freight_amount - loss_amount) AS net_rev,
         sum(tonnage_mt) AS mt_in
  FROM fact_sellin_monthly GROUP BY 1, 2)
SELECT so.customer_id, so.month_id, so.mt_total, so.mt_cream,
       round(so.mt_cream / NULLIF(so.mt_total, 0), 4) AS cream_share,
       round(si.net_rev / NULLIF(si.mt_in, 0), 2) AS revenue_per_mt
FROM so LEFT JOIN si ON si.customer_id = so.customer_id AND si.month_id = so.month_id;

-- 4.1 季节系数：s_m = 该月均值 / 全年月均，**从销量算出来**，不是手填的常量。
-- 基准年 = 试点前最近 12 个月（2026-01…2026-12）。方案原文：「取近 12 个月各月销量」。
-- 换基准年就换一条数据事实，不需要改声明。
CREATE VIEW v_season_factor AS
WITH base AS (
  SELECT d.month_no, s.category_id, sum(s.tonnage_mt) AS t
  FROM fact_sellout_monthly s
  JOIN dim_month d ON d.month_id = s.month_id
  WHERE d.year = 2026
  GROUP BY 1, 2),
avg_t AS (SELECT category_id, avg(t) AS a FROM base GROUP BY 1)
SELECT b.category_id, b.month_no, round(b.t / a.a, 4) AS s_m
FROM base b JOIN avg_t a ON a.category_id = b.category_id;

-- 客户级单位贡献毛利（U10 财务口径：扣折扣返利、仓配、损耗；按客户）。
-- 注意它与 dim_category_weight.unit_gp_per_mt 不是同一个数：后者是品类基准（含税吨价 × 毛利率），
-- 前者才是结果层「Σ Δ吨位 × 客户级单位贡献毛利」里的那个乘数。
CREATE VIEW v_kpi_unit_gp AS
SELECT f.customer_id, f.month_id, sk.category_id,
       sum(f.invoice_amount - f.discount_amount - f.rebate_amount - f.freight_amount - f.loss_amount)
         AS net_revenue,
       sum(f.tonnage_mt) AS mt_in,
       round(sum(f.invoice_amount - f.discount_amount - f.rebate_amount - f.freight_amount - f.loss_amount)
             / NULLIF(sum(f.tonnage_mt), 0), 2) AS net_revenue_per_mt,
       max(cw.gm_rate) AS gm_rate,
       round(sum(f.invoice_amount - f.discount_amount - f.rebate_amount - f.freight_amount - f.loss_amount)
             / NULLIF(sum(f.tonnage_mt), 0) * max(cw.gm_rate), 2) AS unit_gp_per_mt
FROM fact_sellin_monthly f
JOIN dim_sku sk ON sk.sku_id = f.sku_id
JOIN v_kpi_category_weight_effective cw
  ON cw.month_id = f.month_id AND cw.category_id = sk.category_id
GROUP BY 1, 2, sk.category_id;
"""

DDL_VIEWS_DID = """
-- 对照组指数：60 家未参与客户的稀奶油吨位 / 其 2026-01..11 均值。
-- 批次 4 上线后（2027-04 起）已无「未上线批次」可作同期对照，这就是方案 R 里那条风险的量化形式。
CREATE VIEW v_control_index AS
WITH ctrl AS (
  SELECT s.month_id, sum(s.tonnage_mt) AS t
  FROM fact_sellout_monthly s
  WHERE s.category_id = 'cream'
    AND NOT EXISTS (SELECT 1 FROM dim_pilot_draw d WHERE d.customer_id = s.customer_id)
  GROUP BY 1),
pre AS (
  SELECT avg(t) AS t0 FROM ctrl
  WHERE month_id >= '2026-01-01' AND month_id < '2026-12-01')
SELECT c.month_id, round(c.t / p.t0, 6) AS g_m
FROM ctrl c CROSS JOIN pre p;

-- 逐批 DID：Δ = 实际 − 该客户上线前均值 × 对照组指数。
-- 两条排除口径必须显式写在这里，否则数字会「看起来更好」：
--   ① 蓝灯月不进分母（待判定，不是失败也不是成功）；
--   ② 客户退出后的月份不计入（退出要留书面记录，不得用同层客户替换）。
CREATE VIEW v_kpi_did_by_batch AS
WITH obs AS (
  SELECT e.batch_no, e.customer_id, s.month_id, s.tonnage_mt,
         e.pre_cream_mt, g.g_m, ug.unit_gp_per_mt,
         (s.tonnage_mt - e.pre_cream_mt * g.g_m) AS delta_mt
  FROM v_pilot_enrolled e
  JOIN fact_sellout_monthly s
    ON s.customer_id = e.customer_id AND s.category_id = 'cream'
   AND s.month_id >= date_trunc('month', e.actual_launch_date)::date
  JOIN v_control_index g ON g.month_id = s.month_id
  JOIN v_kpi_unit_gp ug
    ON ug.customer_id = s.customer_id AND ug.month_id = s.month_id AND ug.category_id = 'cream'
  LEFT JOIN fact_customer_state st
    ON st.customer_id = s.customer_id AND st.month_id = s.month_id
  WHERE (NOT e.exit_flag OR s.month_id < date_trunc('month', e.exit_date)::date)
    AND coalesce(st.color_zh, '绿') <> '蓝'
)
SELECT batch_no, month_id, count(DISTINCT customer_id) AS n_customers,
       round(sum(delta_mt), 4) AS did_mt,
       round(sum(delta_mt * unit_gp_per_mt), 2) AS did_gp
FROM obs GROUP BY 1, 2;

CREATE VIEW v_kpi_incremental_gp AS
SELECT round(sum(did_mt), 4) AS did_mt, round(sum(did_gp), 2) AS did_gp,
       round(avg(did_gp), 2) AS avg_batch_month_gp
FROM v_kpi_did_by_batch;

-- 增量按销售负责人拆。**口径必须与 v_kpi_did_by_batch 逐字同源**：同一个 obs 集合，
-- 只多一个「客户归属人」的分组键。这样 ∑(各销售) = ∑(各批次) = 全期增量，
-- 三条路线的和必须相等——它是本板最有价值的一条守恒，也是「销售业绩」这个东西
-- 唯一能站得住的算法：不是把总量按比例摊，而是同一套反事实基线换个维度归集。
--
-- 负责人取 dim_customer.rep_id（客户归属），不是 fact_proposal.rep_id（提案发起人）：
-- 业绩归属看盘子，不看谁写了那份提案。两者常常不是同一个人，这正是要分开的原因。
CREATE VIEW v_kpi_did_by_rep AS
WITH obs AS (
  SELECT e.batch_no, e.customer_id, s.month_id, s.tonnage_mt,
         e.pre_cream_mt, g.g_m, ug.unit_gp_per_mt,
         (s.tonnage_mt - e.pre_cream_mt * g.g_m) AS delta_mt
  FROM v_pilot_enrolled e
  JOIN fact_sellout_monthly s
    ON s.customer_id = e.customer_id AND s.category_id = 'cream'
   AND s.month_id >= date_trunc('month', e.actual_launch_date)::date
  JOIN v_control_index g ON g.month_id = s.month_id
  JOIN v_kpi_unit_gp ug
    ON ug.customer_id = s.customer_id AND ug.month_id = s.month_id AND ug.category_id = 'cream'
  LEFT JOIN fact_customer_state st
    ON st.customer_id = s.customer_id AND st.month_id = s.month_id
  WHERE (NOT e.exit_flag OR s.month_id < date_trunc('month', e.exit_date)::date)
    AND coalesce(st.color_zh, '绿') <> '蓝'
)
SELECT c.rep_id, r.rep_label_zh, r.region,
       -- 显示键：图上要能一眼看出「谁 + 哪个区」。
       r.rep_label_zh || ' · ' || r.region AS rep_display,
       -- 批次维度保留在粒度里：按销售汇总时它被 sum 掉（与按批次视图逐字同源），
       -- 按「销售 × 批次」堆叠时它成为第二级键。少这一列，堆叠图就只能是退化的。
       o.batch_no,
       '批 ' || o.batch_no::text AS batch_label,
       -- 显示键：图上不能只写「1 / 2 / 3 / 4」。批次号对读者没有信息，上线日才有。
       '批 ' || o.batch_no::text || ' · '
         || to_char((SELECT min(actual_launch_date) FROM dim_pilot_launch l
                     WHERE l.batch_no = o.batch_no), 'MM-DD') || ' 上线' AS batch_display,
       count(DISTINCT o.customer_id) AS n_customers,
       count(DISTINCT o.month_id)    AS n_customer_months,
       round(sum(o.delta_mt), 4) AS did_mt,
       round(sum(o.delta_mt * o.unit_gp_per_mt), 2) AS did_gp
FROM obs o
JOIN dim_customer c ON c.customer_id = o.customer_id
JOIN dim_rep r      ON r.rep_id = c.rep_id
GROUP BY 1, 2, 3, 4, 5, 6, 7;

-- 动销的维度合流。**存在的理由只有一个：柱状图需要一个可读的显示键。**
-- 「宏兴乳业（北京）」比 customer_id 有用，「陈立群 · 华东」比 rep_id 有用。把拼接放进视图
-- 而不是让前端拼，是因为口径只能有一处：客户名从 dim_customer 来、区域同源、SKU 名从 dim_sku 来，
-- 三个维度的拼接规则写在这里可以被复核，写在前端就只能靠肉眼。
-- 粒度仍是 (客户 × 月 × SKU)，所以任何按它分组的求和都与 fact_sellout_monthly 同源。
CREATE VIEW v_sellout_dims AS
SELECT s.customer_id, s.month_id, s.sku_id, s.category_id, s.tonnage_mt,
       c.customer_name_zh || ' · ' || c.region        AS customer_display,
       c.region                                        AS customer_region,
       r.rep_label_zh || ' · ' || r.region             AS rep_display,
       r.region                                        AS rep_region,
       k.sku_label_zh || ' · ' || cat.category_label_zh AS sku_display,
       cat.category_label_zh                           AS category_label
FROM fact_sellout_monthly s
JOIN dim_customer c  ON c.customer_id = s.customer_id
JOIN dim_rep r       ON r.rep_id = c.rep_id
JOIN dim_sku k       ON k.sku_id = s.sku_id
JOIN dim_category cat ON cat.category_id = s.category_id;

-- 拆分对账：按销售求和 vs 按批次求和 vs 全期。**这 0.01 元的差是真的，所以它有一个数**：
-- 三个视图各自在「每个分组一次 round」之后相加，舍入发生在不同层级，结果不可能逐分相等。
-- 不把它做成一条会失败的恒等式，而是做成一个可查的差额——差额本身是结论（「拆分没有口径差，
-- 只有两级舍入」），这比一句「已核对」诚实。
CREATE VIEW v_kpi_did_reconcile AS
SELECT round((SELECT sum(did_gp) FROM v_kpi_did_by_rep), 2)   AS rep_gp,
       round((SELECT sum(did_gp) FROM v_kpi_did_by_batch), 2) AS batch_gp,
       round((SELECT did_gp FROM v_kpi_incremental_gp), 2)    AS total_gp,
       round((SELECT sum(did_gp) FROM v_kpi_did_by_rep)
           - (SELECT did_gp FROM v_kpi_incremental_gp), 2)    AS gap_gp,
       round((SELECT sum(did_mt) FROM v_kpi_did_by_rep)
           - (SELECT did_mt FROM v_kpi_incremental_gp), 4)    AS gap_mt;
"""

DDL_VIEWS_KPI = """
-- 4.1 月度加权进度：年度目标按 s_m 分摊到月，偏差率三级阈值（U7：−10/−20/−30%）
CREATE VIEW v_kpi_progress_weighted AS
WITH pm AS (SELECT m.month_id, f.s_m AS s_m_cream
            FROM dim_month m JOIN v_season_factor f
              ON f.month_no = m.month_no AND f.category_id = 'cream'
            WHERE m.is_pilot_period),
den AS (SELECT sum(s_m_cream) AS s FROM pm),
tgt AS (SELECT amount FROM dim_plan_target WHERE target_key = 'gp_incremental_year'),
did AS (SELECT month_id, sum(did_gp) AS a_m FROM v_kpi_did_by_batch GROUP BY 1),
calc AS (
  SELECT pm.month_id, tgt.amount * pm.s_m_cream / den.s AS t_m, coalesce(did.a_m, 0) AS a_m
  FROM pm CROSS JOIN den CROSS JOIN tgt LEFT JOIN did ON did.month_id = pm.month_id)
SELECT month_id, round(t_m, 2) AS t_m, round(a_m, 2) AS a_m,
       round((a_m - t_m) / NULLIF(t_m, 0), 4) AS dev_pct,
       CASE WHEN month_id <= DATE '2027-03-01' THEN '校准期（不作检讨）'
            WHEN (a_m - t_m) / NULLIF(t_m, 0) <= -0.30 THEN '升级'
            WHEN (a_m - t_m) / NULLIF(t_m, 0) <= -0.20 THEN '检讨'
            WHEN (a_m - t_m) / NULLIF(t_m, 0) <= -0.10 THEN '提示'
            WHEN (a_m - t_m) / NULLIF(t_m, 0) >=  0.30 THEN '核对'
            ELSE '正常' END AS band_zh
FROM calc;

-- 4.2 考核：70% 增量贡献毛利 + 30% 加权 MT
CREATE VIEW v_kpi_score_weighted AS
WITH did AS (SELECT coalesce(sum(did_gp), 0) AS gp FROM v_kpi_did_by_batch),
tgt AS (SELECT
  (SELECT amount FROM dim_plan_target WHERE target_key = 'gp_incremental_year') AS gp_target,
  (SELECT amount FROM dim_plan_target WHERE target_key = 'mt_weighted_year') AS mt_target),
act AS (
  SELECT coalesce(sum(w.mt_weighted), 0) AS mt
  FROM v_kpi_weighted_mt w
  JOIN v_pilot_enrolled e ON e.customer_id = w.customer_id
  WHERE w.month_id >= '2027-01-01')
SELECT '试点合计'::text AS scope_zh,
       round(100 * 0.7 * did.gp / NULLIF(tgt.gp_target, 0), 2) AS gp_component,
       round(100 * 0.3 * act.mt / NULLIF(tgt.mt_target, 0), 2) AS mt_component,
       round(100 * 0.7 * did.gp / NULLIF(tgt.gp_target, 0)
           + 100 * 0.3 * act.mt / NULLIF(tgt.mt_target, 0), 2) AS score
FROM did, tgt, act;

-- 过程层（不进验收）
CREATE VIEW v_kpi_process AS
WITH prop AS (
  SELECT date_trunc('month', created_date)::date AS month_id,
         count(*) AS n_proposal,
         count(*) FILTER (WHERE delivered_date IS NOT NULL) AS n_delivered,
         count(*) FILTER (WHERE status_zh = '已采纳') AS n_adopted,
         avg(delivered_date - created_date) AS cycle_days
  FROM fact_proposal WHERE NOT is_shadow GROUP BY 1),
vis AS (
  SELECT date_trunc('month', visit_date)::date AS month_id,
         count(*) AS n_visit,
         count(*) FILTER (WHERE is_effective) AS n_effective,
         count(*) FILTER (WHERE dup_of IS NOT NULL) AS n_duplicate
  FROM fact_visit GROUP BY 1),
conv AS (
  SELECT judged_month AS month_id, count(*) AS n_judged,
         count(*) FILTER (WHERE converted) AS n_converted
  FROM fact_recipe_conversion GROUP BY 1)
SELECT m.month_id,
       coalesce(prop.n_proposal, 0) AS n_proposal,
       round(coalesce(prop.n_adopted, 0)::numeric / NULLIF(prop.n_delivered, 0), 4) AS adoption_rate,
       round(prop.cycle_days, 1) AS cycle_days,
       coalesce(vis.n_visit, 0) AS n_visit,
       round(coalesce(vis.n_effective, 0)::numeric / NULLIF(vis.n_visit, 0), 4) AS effective_visit_rate,
       coalesce(vis.n_duplicate, 0) AS n_duplicate_visit,
       round(coalesce(conv.n_converted, 0)::numeric / NULLIF(conv.n_judged, 0), 4) AS recipe_conversion_rate
FROM dim_month m
LEFT JOIN prop ON prop.month_id = m.month_id
LEFT JOIN vis ON vis.month_id = m.month_id
LEFT JOIN conv ON conv.month_id = m.month_id
WHERE m.is_pilot_period;

-- 数据层：三源偏差 + 压货标记 + 未登记促销
-- 品类经济性：一行一个品类，把「权重」「毛利率」「单价」「每吨贡献毛利」放在一起。
-- 存在的理由：30% 那一项的**权重**是按毛利率派生的（33/22=1.5、17.6/22=0.8），而**每吨贡献毛利**
-- 是毛利率×单价，两者不相等——芝士毛利率低但单价高，每吨毛利只差 21%，权重却差 50%。
-- 这三行让「卖哪个品类更划算」变成一个可查的表，而不是一段说明。
-- 毛利额：净收入 × 毛利率。**这一列本来算不出来**——DSL 只能对单列求和或两条同粒度指标相除，
-- 而「收入 × 毛利率」是两列相乘。物化进视图是唯一诚实的办法：不做代理（比如用品类基准单价反推），
-- 也不把乘法塞进指标。粒度仍是（客户 × 月 × 品类），与 v_kpi_unit_gp 逐行对应，所以任何按客户 /
-- 区域 / 品类分组的毛利额之和都等于全期毛利额。
--
-- 同时带上显示键（客户 · 区域、销售 · 区域），因为利润表要按人看、按区看、按客户看。
CREATE VIEW v_kpi_gp_econ AS
SELECT ug.customer_id, ug.month_id, ug.category_id,
       ug.net_revenue, ug.mt_in, ug.gm_rate, ug.unit_gp_per_mt,
       round(ug.net_revenue * ug.gm_rate, 2) AS gp_amount,
       -- 加权毛利：毛利额 × 品类年度权重（1.5 / 1.0 / 0.8）。
       -- **为什么要有它**：权重是按毛利率派生的（33/22=1.5），所以「毛利额 × 权重」正好把
       -- 品类毛利率差异折算掉——加权后各类的每吨含金量被拉平，比的是「按重要性折算后的贡献」。
       -- 不做加权，卖黄油多的区域天然吃亏，跨区比较会变成「谁卖得贵」而不是「谁卖得好」。
       cw.weight AS weight,
       round(ug.net_revenue * ug.gm_rate * cw.weight, 2) AS gp_weighted,
       -- 结构效应 = 加权 − 原始，**用减法派生，不独立取整**。三个数各自 round 再相减，
       -- 差额会漏出几分钱（实测 0.50），而图上的注记写着「加权毛利 − 原始毛利 = 增益」——
       -- 读者一减对不上，就会怀疑整张图。派生量就按派生方式算。
       round(ug.net_revenue * ug.gm_rate * cw.weight, 2)
         - round(ug.net_revenue * ug.gm_rate, 2) AS gp_mix,
       c.customer_name_zh || ' · ' || c.region AS customer_display,
       c.region                                AS region,
       r.rep_label_zh || ' · ' || r.region     AS rep_display,
       cat.category_label_zh                   AS category_label
FROM v_kpi_unit_gp ug
JOIN dim_customer c   ON c.customer_id = ug.customer_id
JOIN dim_rep r        ON r.rep_id = c.rep_id
JOIN dim_category cat ON cat.category_id = ug.category_id
JOIN dim_category_weight cw
  ON cw.category_id = ug.category_id AND cw.valid_from = DATE '2027-01-01';

-- 三层考核归集：**增量只归集到客户经理，上级是汇总视图，不做二次分配**（方案 4.3）。
-- 所以这张表的三层数字是「同一笔钱的三次呈现」，三层之和 ≠ 全期——谁把它加起来谁就三重计分。
-- 层级来自 dim_rep.role_zh 与 manager_id：客户经理直属客户；区域经理汇总其下属客户经理的客户；
-- 销售总监汇总全部。
CREATE VIEW v_kpi_did_by_level AS
WITH rep_did AS (
  -- 四舍五入必须发生在**同一点**。原来这里 sum 之后再 round，而 v_kpi_gp_econ 是每行 round 再 sum，
  -- 于是同一个人的毛利额在两张图上差几分（实测黄嘉怡 82 399 268.90 vs .92）。两个数都没算错，
  -- 但对外是「同一个人两个毛利额」——读者只会认为有一个是假的。所以这里改成每行先 round 再 sum，
  -- 与 gp_econ 用同一个取整点：客户经理之和 = 区域经理 = 销售总监 = 毛利合计，逐层可对。
  SELECT c.rep_id, r.rep_label_zh, r.rep_display, r.role_zh, r.manager_id,
         COALESCE(sum(ug.gp_row), 0) AS gp_all,
         count(DISTINCT c.customer_id) AS n_customers
  FROM dim_customer c
  JOIN dim_rep r ON r.rep_id = c.rep_id
  LEFT JOIN (SELECT customer_id, round(net_revenue * gm_rate, 2) AS gp_row
             FROM v_kpi_unit_gp) ug ON ug.customer_id = c.customer_id
  GROUP BY 1, 2, 3, 4, 5
),
mgrs AS (SELECT DISTINCT manager_id AS rep_id FROM dim_rep WHERE manager_id IS NOT NULL)
SELECT '客户经理' AS level_zh, rep_display AS owner_display, 1 AS n_reps,
       n_customers, gp_all
FROM rep_did
UNION ALL
SELECT '区域经理', m.rep_display, count(*), sum(d.n_customers), round(sum(d.gp_all), 2)
FROM rep_did d
JOIN (SELECT r.rep_id, r.rep_display FROM dim_rep r WHERE r.rep_id IN (SELECT rep_id FROM mgrs)) m
  ON m.rep_id = d.manager_id
GROUP BY m.rep_id, m.rep_display
UNION ALL
SELECT '销售总监', coalesce(t.rep_display, '销售总监'), (SELECT count(*) FROM rep_did), sum(d.n_customers), round(sum(d.gp_all), 2)
FROM rep_did d
LEFT JOIN (SELECT r.rep_id, r.rep_display FROM dim_rep r
           WHERE r.rep_id NOT IN (SELECT rep_id FROM mgrs) AND r.manager_id IS NULL
           LIMIT 1) t ON true
GROUP BY t.rep_display;

-- 批次排期：方案 2.1 那张表的可编译版本（批次 / 上线日 / 客户数 / 是否退出 / 有无同期对照）
CREATE VIEW v_kpi_batch_schedule AS
SELECT l.batch_no,
       '批 ' || l.batch_no::text AS batch_label,
       min(l.actual_launch_date) AS launch_date,
       '批 ' || l.batch_no::text || ' · '
         || to_char(min(l.actual_launch_date), 'MM-DD') || ' 上线' AS batch_display,
       count(*) AS n_customers,
       count(*) FILTER (WHERE l.exit_flag) AS n_exits,
       -- 方案 2.1：批 4 无同期对照（作为最终状态）；前几批对「后续批次未上线期」
       CASE WHEN l.batch_no = (SELECT max(batch_no) FROM dim_pilot_launch)
            THEN '无同期对照（最终状态）' ELSE '对后续批次未上线期' END AS control_relation
FROM dim_pilot_launch l
GROUP BY l.batch_no;

-- 转化判定的队列：已判定 / 已转化 / **待判定**（方案 4.4：M10 之后提的在试点期内判不了，须标待判定）
CREATE VIEW v_kpi_conversion_cohort AS
SELECT count(*) AS n_proposal,
       count(c.proposal_id) AS n_judged,
       count(c.proposal_id) FILTER (WHERE c.converted) AS n_converted,
       count(*) - count(c.proposal_id) AS n_pending
FROM fact_proposal p
LEFT JOIN fact_recipe_conversion c ON c.proposal_id = p.proposal_id
WHERE NOT p.is_shadow;

-- 敏感性口径：**剔除被转移客户**后重算一遍 DID（方案 3.2 / U20）。
-- 方案要求终评时另做「剔除被转客户」的敏感性分析；若剔除后结论反转，须在报告中声明。
-- 本期 transfer_to 全为空（无转移），所以两条口径必然相等——**相等本身是结论**，
-- 它说明结论不依赖于被转客户；一旦将来有转移，这张表会自动给出差异。
CREATE VIEW v_kpi_did_by_batch_ex_transfer AS
WITH obs AS (
  SELECT e.batch_no, e.customer_id, s.month_id,
         (s.tonnage_mt - e.pre_cream_mt * g.g_m) AS delta_mt, ug.unit_gp_per_mt
  FROM v_pilot_enrolled e
  JOIN fact_sellout_monthly s
    ON s.customer_id = e.customer_id AND s.category_id = 'cream'
   AND s.month_id >= date_trunc('month', e.actual_launch_date)::date
  JOIN v_control_index g ON g.month_id = s.month_id
  JOIN v_kpi_unit_gp ug
    ON ug.customer_id = s.customer_id AND ug.month_id = s.month_id AND ug.category_id = 'cream'
  LEFT JOIN fact_customer_state st
    ON st.customer_id = s.customer_id AND st.month_id = s.month_id
  JOIN dim_pilot_launch l ON l.customer_id = e.customer_id
  WHERE (NOT e.exit_flag OR s.month_id < date_trunc('month', e.exit_date)::date)
    AND coalesce(st.color_zh, '绿') <> '蓝'
    AND l.transfer_to IS NULL          -- ← 唯一的差别：剔除被转移的客户
)
SELECT round(sum(delta_mt), 4) AS did_mt,
       round(sum(delta_mt * unit_gp_per_mt), 2) AS did_gp,
       count(DISTINCT customer_id) AS n_customers
FROM obs;

-- 敏感性差额：全口径 − 剔除被转客户。一个视图一行，差额非零即说明结论敏感。
CREATE VIEW v_kpi_did_transfer_recon AS
SELECT round((SELECT did_gp FROM v_kpi_incremental_gp), 2) AS base_gp,
       round((SELECT did_gp FROM v_kpi_did_by_batch_ex_transfer), 2) AS ex_transfer_gp,
       round((SELECT did_gp FROM v_kpi_incremental_gp)
           - (SELECT did_gp FROM v_kpi_did_by_batch_ex_transfer), 2) AS gap_gp,
       (SELECT count(*) FROM dim_pilot_launch WHERE transfer_to IS NOT NULL) AS n_transfers;

-- 拜访覆盖率：有「有效拜访」的客户 ÷ 该销售的客户清单。
-- 方案过程层点名「拜访率」，而它的分母是**客户的清单**，不是拜访次数——所以必须先把
-- 「客户数」与「拜访数」拉到同一行，比率才成立（跨 grain 的比率会被编译器拒绝）。
CREATE VIEW v_kpi_visit_rate AS
SELECT r.rep_id, r.rep_display,
       count(DISTINCT v.customer_id) FILTER (WHERE v.is_effective) AS n_customers_effective,
       (SELECT count(*) FROM dim_customer c WHERE c.rep_id = r.rep_id) AS n_customers_book,
       count(v.visit_id) AS n_visit
FROM dim_rep r
LEFT JOIN fact_visit v ON v.rep_id = r.rep_id
WHERE EXISTS (SELECT 1 FROM dim_customer c2 WHERE c2.rep_id = r.rep_id)
GROUP BY r.rep_id, r.rep_display;

CREATE VIEW v_kpi_category_econ AS
SELECT cw.category_id,
       cat.category_label_zh,
       cw.weight,
       cw.gm_rate,
       cw.unit_price_per_mt,
       round(cw.gm_rate * cw.unit_price_per_mt, 2) AS gp_per_mt,
       (SELECT round(sum(s.tonnage_mt), 4) FROM fact_sellout_monthly s
         WHERE s.category_id = cw.category_id) AS tonnage_mt
FROM dim_category_weight cw
JOIN dim_category cat ON cat.category_id = cw.category_id
WHERE cw.valid_from = DATE '2027-01-01';

CREATE VIEW v_kpi_data_trust AS
WITH so AS (SELECT customer_id, month_id, sum(tonnage_mt) AS t FROM fact_sellout_monthly GROUP BY 1, 2),
si AS (SELECT customer_id, month_id, sum(tonnage_mt) AS t,
              sum(discount_amount) AS disc, sum(invoice_amount) AS inv
       FROM fact_sellin_monthly GROUP BY 1, 2),
stuffed AS (
  SELECT si.month_id, count(*) AS n FROM si JOIN so USING (customer_id, month_id)
  WHERE si.t > so.t * 1.20 GROUP BY 1),
unreg AS (
  SELECT si.month_id, count(*) AS n FROM si JOIN so USING (customer_id, month_id)
  WHERE si.disc > si.inv * 0.03
    AND NOT EXISTS (SELECT 1 FROM fact_promotion p
                     WHERE p.customer_id = si.customer_id
                       AND date_trunc('month', p.start_date)::date = si.month_id)
  GROUP BY 1)
SELECT r.month_id, r.source_pair, r.deviation_pct, r.flagged,
       coalesce(st.n, 0) AS n_stuffed_customer_months,
       coalesce(un.n, 0) AS n_unregistered_promo_customer_months
FROM fact_reconciliation r
LEFT JOIN stuffed st ON st.month_id = r.month_id
LEFT JOIN unreg un ON un.month_id = r.month_id;

-- 对账偏差的月度视图：把「月 × 源对」压成「月」，偏差取最坏的一组。
-- 方案数据层点名「三源偏差率」，而偏差是**比率**，不能跨源对求和；取当月最坏值才是
-- 「这个月的数据可不可信」的判据。
CREATE VIEW v_kpi_recon_month AS
SELECT month_id,
       max(abs(deviation_pct)) AS max_abs_dev_pct,
       count(*) FILTER (WHERE flagged) AS n_flagged_pairs,
       count(*) AS n_pairs
FROM v_kpi_data_trust
GROUP BY month_id;

"""


def q(cur, sql, params=None):
    cur.execute(sql, params or ())
    return cur.fetchall()


def month_grid(start: dt.date, end: dt.date) -> list[dt.date]:
    out, y, m = [], start.year, start.month
    while (y, m) <= (end.year, end.month):
        out.append(dt.date(y, m, 1))
        y, m = (y + 1, 1) if m == 12 else (y, m + 1)
    return out


def norm_season(raw: list[float]) -> list[float]:
    """季节系数 = 该月均值 / 全年月均（方案 4.1 的原文定义）。"""
    avg = sum(raw) / len(raw)
    return [round(v / avg, 4) for v in raw]


SEASON_NORM = {c: norm_season(v) for c, v in SEASON_RAW.items()}


def month_phase(d: dt.date) -> tuple[str, bool]:
    if d < dt.date(2026, 12, 1):
        return "历史", False
    if d == dt.date(2026, 12, 1):
        return "M0 准备", False
    if d == dt.date(2027, 1, 1):
        return "M2 上线（批次 1）", True
    if d == dt.date(2027, 2, 1):
        return "M2 上线（批次 2/3）", True
    if d == dt.date(2027, 3, 1):
        return "M2 上线（批次 4）", True
    if d == dt.date(2027, 12, 1):
        return "M12 终评", True
    return "M3–M11 运行", True


def days_in_month(d: dt.date) -> int:
    nxt = dt.date(d.year + (d.month == 12), (d.month % 12) + 1, 1)
    return (nxt - d).days


def build_month(cur, rng) -> list[dt.date]:
    rows = []
    for d in month_grid(DATA_START, DATA_END):
        phase, pilot = month_phase(d)
        rows.append((d, d.year, d.month, (d.month - 1) // 3 + 1, phase, pilot))
    execute_values(cur, "INSERT INTO dim_month (month_id, year, month_no, quarter, phase_label_zh,"
                        " is_pilot_period) VALUES %s", rows)
    return [r[0] for r in rows]


def build_category(cur) -> None:
    order = {c: i for i, c in enumerate(CATEGORIES)}
    execute_values(cur, "INSERT INTO dim_category (category_id, category_label_zh, category_order) VALUES %s",
                   [(k, v[0], order[k]) for k, v in CATEGORIES.items()])


def build_weight(cur) -> dict:
    """权重由毛利率推出：weight = gm_rate / gm_rate(芝士=1.0)，锚点公开可复算。"""
    anchor_gm = CATEGORIES[ANCHOR_CATEGORY][1]
    rows, eff = [], {}
    for year in WEIGHT_YEARS:
        for cid, (label, gm, price) in CATEGORIES.items():
            w = round(gm / anchor_gm, 1)
            rows.append((cid, dt.date(year, 1, 1), dt.date(year, 12, 31), w, gm, price,
                         f"weight = gm_rate / gm_rate_{ANCHOR_CATEGORY} = {gm:.4f}/{anchor_gm:.4f}",
                         f"财务 BP 公示 · {year} 年度品类权重（FM-{year}-01）"))
            eff[cid] = (gm, price, w)
    execute_values(cur, "INSERT INTO dim_category_weight (category_id, valid_from, valid_to, weight,"
                        " gm_rate, unit_price_per_mt, weight_rule, publish_doc) VALUES %s", rows)
    return eff


def build_sku(cur) -> None:
    rows = []
    for sku, (cid, label, spec, mult, pfactor) in SKUS.items():
        price = round(CATEGORIES[cid][2] * pfactor, -1)
        rows.append((sku, cid, label, spec, mult, price))
    execute_values(cur, "INSERT INTO dim_sku (sku_id, category_id, sku_label_zh, pack_spec,"
                        " weight_multiplier, price_per_mt) VALUES %s", rows)


def build_material(cur) -> None:
    seen = {}
    for lines in BOM_ROWS.values():
        for mat_id, label, _qty, _unit, _loss, _sku in lines:
            if mat_id:
                seen[mat_id] = (mat_id, label, None)
    seen["M-CREAMFG"] = ("M-CREAMFG", "蛋糕抹面与裱花（成品）", "cream")
    seen["M-CHEESEFG"] = ("M-CHEESEFG", "半熟芝士蛋糕（成品）", "cheese")
    seen["M-BUTTERFG"] = ("M-BUTTERFG", "黄油霜 / 开酥（成品）", "butter")
    execute_values(cur, "INSERT INTO dim_material (material_id, material_label_zh, category_id) VALUES %s",
                   [v for v in seen.values()])


def build_rep(cur) -> dict:
    managers = [
        ("R-01", "陈立群", "客户经理", "华东"), ("R-02", "周敏", "客户经理", "华东"),
        ("R-03", "李国维", "客户经理", "华南"), ("R-04", "黄嘉怡", "客户经理", "华南"),
        ("R-05", "吴天成", "客户经理", "华北"), ("R-06", "郑思远", "客户经理", "华北"),
        ("R-07", "冯雪", "客户经理", "西南"), ("R-08", "许文波", "客户经理", "华中"),
        ("R-90", "沈伟良", "销售总监", "总部"),
        ("R-91", "何锦成", "应用厨师长", "总部"),
        ("R-92", "梁家俊", "应用厨师", "华东"), ("R-93", "柳青", "应用厨师", "华南"),
        ("R-94", "施洁", "财务 BP", "总部"),
        ("R-95", "宋立行", "FDE", "总部"),
    ]
    rows = [(rid, name, role, region, None if rid in ("R-90", "R-91", "R-94", "R-95") else "R-90")
            for rid, name, role, region in managers]
    # rep_display 在插入时算好（不用 generated column：那会让 CREATE TABLE 与 INSERT 的列序耦合）
    rows = [tuple(r) + (f"{r[1]} · {r[3]}",) for r in rows]
    execute_values(cur, "INSERT INTO dim_rep (rep_id, rep_label_zh, role_zh, region, manager_id, rep_display)"
                        " VALUES %s", rows)
    return {rid: name for rid, name, _role, _region in managers}

CITY_TIER = {
    1: ["上海", "北京", "深圳", "广州"],
    2: ["杭州", "南京", "苏州", "成都", "武汉", "西安", "天津", "重庆", "长沙", "青岛", "厦门"],
    3: ["常州", "徐州", "洛阳", "汕头", "泉州", "珠海", "台州", "嘉兴"],
}
REGION_OF = {"上海": "华东", "杭州": "华东", "南京": "华东", "苏州": "华东", "常州": "华东",
             "嘉兴": "华东", "台州": "华东", "北京": "华北", "天津": "华北", "青岛": "华北",
             "深圳": "华南", "广州": "华南", "汕头": "华南", "泉州": "华南", "珠海": "华南",
             "厦门": "华南", "成都": "西南", "重庆": "西南", "武汉": "华中", "长沙": "华中",
             "西安": "西北", "徐州": "华东", "洛阳": "华中"}
NAME_STEMS = ["鑫焙", "麦香", "甜港", "禾丰", "优选", "金牌", "宏兴", "圣麦", "贝可", "好利",
              "威斯", "菲雪", "澳格", "田园", "四季", "品客", "凯特", "锦程", "东方", "宝盛"]
CHAIN_RANGE = {                     # 月销三品类合计（MT）
    "全国连锁": (22.0, 60.0), "区域连锁": (8.0, 22.0), "工厂": (15.0, 45.0), "独立饼房": (1.5, 6.0),
}
BLENDED_PRICE = 42_220.0            # 三品类结构 45/22/33 的混合吨价（元/MT）
CLASS_A_AMT = 5_000_000.0           # 年采购额高档线（元）
CLASS_PEN_HI = 0.25                 # 竞品渗透率高档线
FORCED_A_BASKET = 20.0              # 国际连锁且月销 >20MT 强制升 A（方案 3.1）
DEPTH_ZH = {"A": "全案（配方 + 出品测试 + 陪访）", "B": "标准案", "C": "简案或延后"}


def size_band(basket: float) -> str:
    return "XL" if basket >= 30 else "L" if basket >= 15 else "M" if basket >= 6 else "S"


def build_customers(cur, rng) -> dict:
    profiles = (["全国连锁"] * 10 + ["区域连锁"] * 26 + ["工厂"] * 16 + ["独立饼房"] * 28)
    rng.shuffle(profiles)
    reps = [f"R-0{i}" for i in range(1, 9)]
    rows, meta, used = [], {}, 0
    for i, chain in enumerate(profiles, start=1):
        cid = f"C{i:03d}"
        tier = 1 if chain == "全国连锁" else rng.choices([1, 2, 3], weights=[3, 5, 4])[0]
        city = rng.choice(CITY_TIER[tier])
        region = REGION_OF[city]
        stratum = "A_已用竞品" if used < 52 else "B_未用"
        used += 1
        pen = round(rng.uniform(0.25, 0.62), 3) if stratum == "A_已用竞品" else round(rng.uniform(0.0, 0.14), 3)
        lo, hi = CHAIN_RANGE[chain]
        basket = round(rng.uniform(lo, hi), 2)
        annual = round(basket * 12 * BLENDED_PRICE, 2)
        region_reps = [r for r in reps if r in ("R-01", "R-02", "R-03", "R-04", "R-05", "R-06", "R-07", "R-08")]
        rep = region_reps[(i - 1) % len(region_reps)]
        name = f"{NAME_STEMS[(i - 1) % len(NAME_STEMS)]}{['食品', '糕饼', '烘焙', '乳业'][i % 4]}（{city}）"
        rows.append((cid, name, chain, city, tier, region, stratum, pen, annual, size_band(basket),
                     basket, dt.date(2019 + (i % 6), 1 + (i % 12), 1 + (i % 27)),
                     rng.choice(["月结 30 天", "月结 45 天", "月结 60 天", "预付 30%"]), rep,
                     "A 类 · 已用竞品" if stratum == "A_已用竞品" else "B 类 · 未用竞品"))
        meta[cid] = {"chain": chain, "tier": tier, "stratum": stratum, "basket": basket,
                     "annual": annual, "rep": rep, "pen": pen, "size": size_band(basket),
                     "city": city, "region": region, "name": name}
    execute_values(cur, """INSERT INTO dim_customer (customer_id, customer_name_zh, chain_type_zh, city,
        city_tier, region, stratum, comp_penetration_pct, annual_purchase_amt, size_band,
        monthly_basket_mt, first_order_date, credit_terms, rep_id, stratum_display) VALUES %s""", rows)
    return meta


def classify(meta: dict) -> tuple[str, bool]:
    """返回 (分层, 是否强制升 A)。强制升 A = 双高条件不满足但「国际连锁且月销 >20MT」。"""
    amt_hi = meta["annual"] >= CLASS_A_AMT
    pen_hi = meta["pen"] >= CLASS_PEN_HI
    dual_hi = amt_hi and pen_hi
    forced = (not dual_hi) and meta["chain"] == "全国连锁" and meta["basket"] > FORCED_A_BASKET
    if dual_hi or forced:
        return "A", forced
    return ("B", False) if (amt_hi or pen_hi) else ("C", False)


def build_class(cur, meta: dict) -> None:
    rows = []
    for review, when in ((dt.date(2026, 11, 1), dt.date(2027, 5, 31)), (dt.date(2027, 6, 1), None)):
        for cid, m in meta.items():
            cls, forced = classify(m)
            rows.append((cid, review, when, cls,
                         "高档（≥500 万）" if m["annual"] >= CLASS_A_AMT else "低档（<500 万）",
                         "高渗透（≥25%）" if m["pen"] >= CLASS_PEN_HI else "低渗透（<25%）",
                         forced, DEPTH_ZH[cls], "沈伟良", review))
    execute_values(cur, """INSERT INTO dim_customer_class (customer_id, valid_from, valid_to,
        customer_class, annual_purchase_band, comp_penetration_band, forced_upgrade,
        proposal_depth_zh, decided_by, decided_at) VALUES %s""", rows)


def draw_cells(meta: dict, stratum: str, quota: int, rng) -> list[str]:
    """层内再按城市级别 / 规模档分层，按比例配额 + 最大余数法，抽完仍恰好 quota 家。"""
    pool = [cid for cid, m in meta.items() if m["stratum"] == stratum]
    cells: dict[tuple, list[str]] = {}
    for cid in pool:
        cells.setdefault((meta[cid]["tier"], meta[cid]["size"]), []).append(cid)
    exact = {k: quota * len(v) / len(pool) for k, v in cells.items()}
    base = {k: int(v) for k, v in exact.items()}
    rest = quota - sum(base.values())
    for k in sorted(exact, key=lambda k: exact[k] - base[k], reverse=True)[:rest]:
        base[k] += 1
    picked = []
    for k, n in base.items():
        members = sorted(cells[k])
        rng.shuffle(members)
        for cid in members[:n]:
            picked.append((cid, f"T{k[0]}-{k[1]}"))
    return picked


def build_draw(cur, meta: dict, rng) -> dict:
    drawn = []
    for stratum, quota in DRAW_BY_STRATUM.items():
        drawn.extend(draw_cells(meta, stratum, quota, rng))
    assert len(drawn) == sum(DRAW_BY_STRATUM.values()), len(drawn)
    drawn.sort(key=lambda x: x[0])
    rows, launch = [], []
    for stratum in DRAW_BY_STRATUM:
        members = [(cid, cell) for cid, cell in drawn if meta[cid]["stratum"] == stratum]
        rng.shuffle(members)
        per_batch = len(members) // 4
        for rank, (cid, cell) in enumerate(members, start=1):
            batch = (rank - 1) // per_batch + 1
            rows.append((cid, SEED, cell, rank, batch, dt.date(2026, 12, 5)))
            launch.append((cid, batch, LAUNCH[batch], LAUNCH[batch], f"批次上线确认 B{batch}-{rank}",
                           False, None, None, None))
    execute_values(cur, "INSERT INTO dim_pilot_draw (customer_id, draw_seed, draw_cell, draw_rank,"
                        " batch_no, drawn_at) VALUES %s", rows)
    # 病理：1 家批次 2 客户中途退出 → 留书面记录，且**不用同层客户替换**
    exit_idx = next(i for i, r in enumerate(launch) if r[1] == 2)
    cid, batch, planned, actual, doc, _f, _d, _m, _t = launch[exit_idx]
    launch[exit_idx] = (cid, batch, planned, actual, doc, True, dt.date(2027, 8, 15),
                        "客户产线改造，书面函告退出（同层客户不得替换，对照按少一家处理）", None)
    execute_values(cur, """INSERT INTO dim_pilot_launch (customer_id, batch_no, planned_launch_date,
        actual_launch_date, confirm_doc, exit_flag, exit_date, exit_memo, transfer_to)
        VALUES %s""", launch)
    return {r[0]: {"batch": r[1], "launch": r[3], "exit": (r[6] if r[5] else None),
                   "cell": next(x[1] for x in drawn if x[0] == r[0])} for r in launch}


def sku_plan(meta_i: dict, rng) -> list[tuple[str, float]]:
    """客户实际经营的 SKU 结构；长尾 SKU 不是每家都有。"""
    plan = []
    for cat, mix in SKU_MIX.items():
        kept = [(s, w) for s, w in mix if s == mix[0][0] or rng.random() < 0.55]
        total = sum(w for _, w in kept)
        plan.extend([(s, w / total) for s, w in kept])
    return plan


def build_promotion(cur, meta: dict, launched: dict, rng) -> dict:
    """登记促销 6 条 + 未登记 3 条（后者只体现在折扣上，没有任何 promotion 行）。"""
    ids = sorted(meta)
    months = [dt.date(2027, m, 1) for m in (3, 4, 6, 7, 9, 10, 11)]
    rows, registered = [], {}
    for k in range(6):
        cid = ids[(k * 7 + 3) % len(ids)]
        cat = ["cream", "cheese", "butter"][k % 3]
        m = months[k % len(months)]
        disc = round(rng.uniform(0.05, 0.10), 3)
        rows.append((f"P-{k + 1:02d}", cid, cat, m, dt.date(m.year, m.month, 28),
                     rng.choice(["陈列返利", "买赠", "限时折扣"]), disc * 100, "施洁", dt.date(m.year, m.month, 3)))
        registered[(cid, m, cat)] = disc
    execute_values(cur, """INSERT INTO fact_promotion (promo_id, customer_id, category_id, start_date,
        end_date, promo_type_zh, discount_pct, registered_by, registered_at) VALUES %s""", rows)
    # 未登记：3 个客户月，折扣在金额里，但没有任何促销登记（方案 4.2「未登记促销视为污染」）
    unregistered = {}
    for k in range(3):
        cid = ids[(k * 13 + 11) % len(ids)]
        m = dt.date(2027, (5, 8, 12)[k], 1)
        unregistered[(cid, m)] = round(rng.uniform(0.055, 0.085), 3)
    return {"registered": registered, "unregistered": unregistered}


def effect_multiplier(month: dt.date, launch: dt.date, exit_date) -> float:
    """爬坡：上线当月按天折算，其后 0.35/0.65/0.85/1.00；退出后归零。"""
    if exit_date and month >= dt.date(exit_date.year, exit_date.month, 1):
        return 0.0
    lm = dt.date(launch.year, launch.month, 1)
    k = (month.year - lm.year) * 12 + (month.month - lm.month)
    if k < 0:
        return 0.0
    if k == 0:
        share = (days_in_month(month) - launch.day + 1) / days_in_month(month)
        return RAMP[0] * share
    return RAMP[min(k, len(RAMP) - 1)]


def build_flows(cur, meta: dict, launched: dict, eff: dict, promo: dict, rng,
                rate_scale: float = 1.0, write: bool = True,
                capped: set | None = None) -> dict:
    capped = capped or set()
    months = month_grid(DATA_START, DATA_END)
    load_at = dt.datetime(2027, 12, 31, 23, 0)
    flat_gp = eff["cream"][0] * eff["cream"][1]           # 品类基准：毛利率 × 含税吨价（不是验算口径）
    so_rows, si_rows = [], []
    uplift_mt, base_cream = {}, {}
    acc_net, acc_t = {}, {}                              # 客户级净额累计，用于算客户级单位贡献毛利
    for cid, m in meta.items():
        close = m["stratum"] == "A_已用竞品"
        share = {"cream": rng.uniform(0.28, 0.38) if close else rng.uniform(0.40, 0.50),
                 "cheese": rng.uniform(0.18, 0.26)}
        share["butter"] = round(1 - share["cream"] - share["cheese"], 4)
        growth = rng.uniform(-0.03, 0.08)
        plan = sku_plan(m, rng)
        info = launched.get(cid)
        uplift_rate = 0.0
        if info:
            lo, hi = UPLIFT_RANGE[m["stratum"]]
            uplift_rate = rng.uniform(lo, hi) * rate_scale
        for month in months:
            yr = (month.year - 2025) + (month.month - 1) / 12
            trend = (1 + growth) ** yr
            for cat in CATEGORIES:
                s_m = q_season(month, cat)
                ton = m["basket"] * share[cat] * s_m * trend * (1 + rng.gauss(0, NOISE_SIGMA))
                ton = max(ton, 0.05)
                ramp = 0.0
                if info and cat == "cream":
                    ramp = effect_multiplier(month, info["launch"], info["exit"])
                    lifted = ton * uplift_rate * ramp
                    if cid in capped:
                        lifted = min(lifted, CAPACITY_CAP)
                    uplift_mt[(cid, month)] = uplift_mt.get((cid, month), 0.0) + lifted
                    base_cream[(cid, month)] = ton
                    ton += lifted
                for sku, wmix in plan:
                    if SKUS[sku][0] != cat:
                        continue
                    t = ton * wmix
                    so_rows.append((cid, month, sku, cat, round(t, 4), "sell-out 系统", load_at))
                    stuffed = 1.0
                    if cid in STUFFED_CUSTOMERS and month >= dt.date(2027, 9, 1):
                        stuffed = STUFF_FACTOR
                    t_in = t * stuffed * (1 + rng.gauss(0, 0.02))
                    price = q_price(sku)
                    inv = t_in * price
                    disc_pct = rng.uniform(0.008, 0.02)
                    if (cid, month, cat) in promo["registered"]:
                        disc_pct = promo["registered"][(cid, month, cat)]
                    if (cid, month) in promo["unregistered"]:
                        disc_pct = promo["unregistered"][(cid, month)]
                    disc = inv * disc_pct
                    reb = inv * rng.uniform(0.005, 0.015)
                    frt = t_in * 900
                    loss = inv * rng.uniform(0.002, 0.006)
                    si_rows.append((cid, month, sku, round(t_in, 4), round(inv, 2),
                                    round(disc, 2), round(reb, 2), round(frt, 2), round(loss, 2),
                                    "sell-in 出货", load_at))
                    key = (cid, month, cat)
                    acc_net[key] = acc_net.get(key, 0.0) + (inv - disc - reb - frt - loss)
                    acc_t[key] = acc_t.get(key, 0.0) + t_in
    if write:
        execute_values(cur, """INSERT INTO fact_sellout_monthly (customer_id, month_id, sku_id,
            category_id, tonnage_mt, source_system, loaded_at) VALUES %s""", so_rows, page_size=5000)
        execute_values(cur, """INSERT INTO fact_sellin_monthly (customer_id, month_id, sku_id, tonnage_mt,
            invoice_amount, discount_amount, rebate_amount, freight_amount, loss_amount, source_system,
            loaded_at) VALUES %s""", si_rows, page_size=5000)
    # 客户级单位贡献毛利 = 净收入 / 吨位 × 毛利率（U10 财务口径：扣折扣返利、仓配、损耗；按客户）
    unit_gp_cm = {cid_m: round(acc_net[(cid_m[0], cid_m[1], "cream")]
                               / acc_t[(cid_m[0], cid_m[1], "cream")] * eff["cream"][0], 2)
                  for cid_m in {(c, mth) for c, mth, cat in acc_net if cat == "cream"}}
    structural = round(sum(v * unit_gp_cm[cid_m] for cid_m, v in uplift_mt.items()), 2)
    mean_gp = round(sum(unit_gp_cm.values()) / len(unit_gp_cm), 2)
    return {"structural_gp": structural, "uplift_mt": uplift_mt, "base_cream": base_cream,
            "unit_gp_per_mt": mean_gp, "flat_gp_per_mt": flat_gp,
            "so_rows": len(so_rows), "si_rows": len(si_rows)}


STUFFED_CUSTOMERS = {"C004", "C017"}     # 压货：季末 sell-in 冲到 sell-out 的 1.35 倍
STUFF_FACTOR = 1.35


def q_season(month: dt.date, cat: str) -> float:
    return SEASON_NORM[cat][month.month - 1]


def q_price(sku: str) -> float:
    cid, _l, _s, _mult, pfactor = SKUS[sku]
    return round(CATEGORIES[cid][2] * pfactor, -1)

MAT_COND = {
    "M-CREAM35": "乳脂 ≥35%，打发温度 4–7 ℃，车间 <26 ℃",
    "M-SUGAR": "细砂糖，含水 <0.04%",
    "M-MILKPOW": "复原后静置 30 min 再用",
    "M-GELATIN": "成品需冷藏定型 ≥4 h",
    "M-VANILLA": "避光密封",
    "M-SHORTEN": "已停用（含反式脂肪，2026 年起禁用）",
    "M-CREAMCHEESE": "冷藏 4 ℃ 回温至 18 ℃ 再搅打",
    "M-EGG": "巴氏杀菌蛋液",
    "M-STARCH": "过 80 目筛",
    "M-LEMON": "pH 控制在 4.6–4.8",
    "M-BUTTER82": "室温 20 ℃ 软化至可塑",
    "M-SUGARPOW": "过 60 目筛",
    "M-EGGWHITE": "巴氏杀菌蛋清",
    "M-SALT": "细盐",
}
MAT_FAIL = {
    "M-CREAM35": "夏季车间 >26 ℃ 打发不稳定、塌陷",
    "M-SUGAR": "糖提前加入导致打发时间翻倍",
    "M-MILKPOW": "未复原直接投料导致颗粒",
    "M-GELATIN": "与酸性果酱同层接触导致不凝",
    "M-VANILLA": "",
    "M-SHORTEN": "反式脂肪超标，客户审核不通过",
    "M-CREAMCHEESE": "低温直接搅打 → 颗粒无法消解",
    "M-EGG": "未杀菌蛋液导致微生物超标",
    "M-STARCH": "未过筛结块沉底",
    "M-LEMON": "pH 过低导致蛋白絮凝",
    "M-BUTTER82": "软化过度导致霜体出油",
    "M-SUGARPOW": "",
    "M-EGGWHITE": "蛋清温度过高导致打发断裂",
    "M-SALT": "未标注单位，按 g 投料时易被误读为 kg",
}
BOM_VALID = {("BOM-CREAM", "v1"): (dt.date(2024, 6, 1), dt.date(2026, 1, 14)),
             ("BOM-CREAM", "v2"): (dt.date(2026, 1, 15), None),
             ("BOM-CHEESE", "v1"): (dt.date(2025, 9, 1), None),
             ("BOM-BUTTER", "v1"): (dt.date(2025, 9, 1), None)}


def build_bom(cur) -> int:
    heads, lines = [], []
    for (bom_id, version), rows in BOM_ROWS.items():
        label, status, revised, owner, source = BOM_META[(bom_id, version)]
        vfrom, vto = BOM_VALID[(bom_id, version)]
        heads.append((bom_id, version, status, label, f"{source} · 修订 {revised}", owner, vfrom, vto))
        for line_no, (mat_id, mat_label, qty, unit, loss, _sku) in enumerate(rows, start=1):
            lines.append((bom_id, version, line_no, mat_id or None, mat_label, qty, unit, loss,
                          YIELD_NOTE[(bom_id, version)] if line_no == 1 else None,
                          MAT_COND.get(mat_id, ""), MAT_FAIL.get(mat_id, "")))
    execute_values(cur, """INSERT INTO dim_bom (bom_id, version, status, bom_label_zh, revision_note,
        owner_zh, valid_from, valid_to) VALUES %s""", heads)
    execute_values(cur, """INSERT INTO fact_recipe_bom (bom_id, version, line_no, material_id,
        material_label_zh, qty_per_100kg, unit, loss_pct, yield_note, condition_text,
        failure_case) VALUES %s""", lines)
    return len(lines)


BOM_OF_CAT = {"cream": ("BOM-CREAM", "v2"), "cheese": ("BOM-CHEESE", "v1"), "butter": ("BOM-BUTTER", "v1")}


def build_proposal(cur, meta: dict, launched: dict, meta_class: dict, rng) -> tuple[int, list]:
    rows, adopted = [], []
    pid = 0
    for cid in sorted(launched):
        info = launched[cid]
        depth = DEPTH_ZH[meta_class[cid]]
        n = rng.randint(4, 7)
        cats = ["cream", "cheese", "butter"]
        for k in range(n):
            pid += 1
            created = dt.date(2027, 1 + (k * 8) % 11, rng.randint(2, 26))
            if created < info["launch"]:
                created = info["launch"] + dt.timedelta(days=rng.randint(1, 20))
            bom_id, version = BOM_OF_CAT[cats[k % 3]]
            cycle = rng.randint(5, 22)
            delivered = created + dt.timedelta(days=cycle)
            r = rng.random()
            if r < 0.42:
                status, approved = "已采纳", delivered + dt.timedelta(days=rng.randint(1, 10))
            elif r < 0.66:
                status, approved = "已拒绝", delivered + dt.timedelta(days=rng.randint(1, 12))
            elif r < 0.90:
                status, approved = "已交付", None
            else:
                status, approved, delivered = "未回", None, None
            rows.append((f"PR-{pid:04d}", cid, meta[cid]["rep"], bom_id, version, depth, created,
                         delivered, approved, status, False))
            if status in ("已采纳", "已拒绝"):
                adopted.append((f"PR-{pid:04d}", cid, bom_id, version, status))
    # 病理：2 份历史提案（退役前，合法）+ 1 份新提案（退役后被默认调用，违规）
    rows.append(("PR-H001", "C041", meta["C041"]["rep"], "BOM-CREAM", "v1", DEPTH_ZH["B"],
                 dt.date(2025, 8, 12), dt.date(2025, 8, 26), dt.date(2025, 9, 3), "已采纳", True))
    rows.append(("PR-H002", "C058", meta["C058"]["rep"], "BOM-CREAM", "v1", DEPTH_ZH["B"],
                 dt.date(2025, 11, 4), dt.date(2025, 11, 18), None, "已拒绝", True))
    rows.append(("PR-X001", "C004", meta["C004"]["rep"], "BOM-CREAM", "v1", DEPTH_ZH["A"],
                 dt.date(2027, 5, 6), dt.date(2027, 5, 20), None, "已交付", False))
    execute_values(cur, """INSERT INTO fact_proposal (proposal_id, customer_id, rep_id, bom_id,
        bom_version, depth_zh, created_date, delivered_date, approved_date, status_zh, is_shadow)
        VALUES %s""", rows)
    return len(rows), adopted


def build_visit(cur, launched: dict, meta: dict, rng) -> int:
    rows, dup = [], 0
    vid = 0
    for cid in sorted(launched):
        info = launched[cid]
        rep = meta[cid]["rep"]
        for month in month_grid(dt.date(2027, 1, 1), dt.date(2027, 12, 1)):
            if month < dt.date(info["launch"].year, info["launch"].month, 1):
                continue
            if info["exit"] and month >= dt.date(info["exit"].year, info["exit"].month, 1):
                continue
            for k in range(rng.randint(2, 4)):
                vid += 1
                day = dt.date(month.year, month.month, rng.randint(2, 26))
                purpose = (None if rng.random() < 0.08 else
                           rng.choice(["方案讲解", "出品测试", "例行拜访", "异常处理", "配方检讨"]))
                effective = None if rng.random() < 0.06 else rng.random() < 0.72
                source = rng.choices(["app", "excel导出", "电话补录"], weights=[6, 3, 1])[0]
                rows.append((f"V-{vid:05d}", cid, rep, day, purpose, effective, source, None))
    # 病理：4 条重复拜访 —— 复制 2 条已存在的拜访各一次，dup_of 指向原始行（拜访率会虚高）
    for src in rows[:1] + [r for r in rows if r[1] != rows[0][1]][:1]:
        for _ in range(2):
            vid += 1
            rows.append((f"V-{vid:05d}", src[1], src[2], src[3], src[4], src[5], "excel导出", src[0]))
            dup += 1
    execute_values(cur, """INSERT INTO fact_visit (visit_id, customer_id, rep_id, visit_date, purpose_zh,
        is_effective, form_source, dup_of) VALUES %s""", rows, page_size=2000)
    return len(rows)


def build_state(cur, launched: dict, rng) -> int:
    ids = sorted(launched)
    blue_cid = ids[3]
    rows = []
    for cid in ids:
        info = launched[cid]
        lm = dt.date(info["launch"].year, info["launch"].month, 1)
        for month in month_grid(dt.date(2027, 1, 1), dt.date(2027, 12, 1)):
            if month < lm:
                rows.append((cid, month, "蓝", "未上线", "批次未上线，不进 DID 分母"))
                continue
            if info["exit"] and month >= dt.date(info["exit"].year, info["exit"].month, 1):
                rows.append((cid, month, "红", "客户退出", "书面函告退出；不得用同层客户替换"))
                continue
            if cid == blue_cid and month in (dt.date(2027, 5, 1), dt.date(2027, 6, 1)):
                rows.append((cid, month, "蓝", "待判定", "三源差异未定案，本期不进分母"))
                continue
            if rng.random() < 0.13:
                rows.append((cid, month, "黄", rng.choice(["客户窗口未到", "提案供给不足", "数据待核对"]),
                             "月度检讨标记"))
            else:
                rows.append((cid, month, "绿", None, None))
    execute_values(cur, """INSERT INTO fact_customer_state (customer_id, month_id, color_zh,
        reason_class_zh, note) VALUES %s""", rows)
    return len(rows)


def build_conversion(cur, adopted: list, rng) -> int:
    rows = []
    for pid, cid, bom_id, version, status in adopted:
        m = dt.date(2027, rng.randint(1, 12), 1)
        listed = rng.random() < 0.78
        trial = status == "已采纳"
        sellthrough = trial and rng.random() < 0.62
        feedback = trial and rng.random() < 0.70
        converted = listed and trial and sellthrough and feedback
        rows.append((pid, cid, bom_id, version, m, listed, trial, sellthrough, feedback,
                     converted, "何锦成"))
    execute_values(cur, """INSERT INTO fact_recipe_conversion (proposal_id, customer_id, bom_id,
        bom_version, judged_month, signal_listed, signal_trial, signal_sellthrough, signal_feedback,
        converted, judged_by) VALUES %s""", rows)
    return len(rows)


def build_reconciliation(cur, rng) -> int:
    rows = []
    for month in month_grid(dt.date(2026, 1, 1), dt.date(2027, 12, 1)):
        for pair in ("sellout_vs_sellin", "sellin_vs_finance", "sellout_vs_finance"):
            dev = round(rng.gauss(0, 1.4), 2)
            rows.append((month, pair, dev, abs(dev) > 2.0, "施洁",
                         "偏离 >2% 需人工核" if abs(dev) > 2.0 else None))
    # 病理：2 个月三源差异大到无法定案 → 该月客户状态转蓝（待判定）
    for k, month in enumerate((dt.date(2027, 5, 1), dt.date(2027, 6, 1))):
        rows = [r for r in rows if not (r[0] == month and r[1] == "sellout_vs_sellin")]
        rows.append((month, "sellout_vs_sellin", -8.4 - k, True, "施洁", "差异未定案，本期不进分母"))
    execute_values(cur, """INSERT INTO fact_reconciliation (month_id, source_pair, deviation_pct,
        flagged, owner, note) VALUES %s""", rows)
    return len(rows)


def build_plan_target(cur) -> int:
    gp_target = 2_100_000.0        # 财务分解到试点的年度增量贡献毛利（元），区间 180–260 万内
    mt_actual = q(cur, """SELECT coalesce(sum(s.tonnage_mt * cw.weight * sk.weight_multiplier), 0)
        FROM fact_sellout_monthly s
        JOIN dim_pilot_draw d ON d.customer_id = s.customer_id
        JOIN dim_category_weight cw ON cw.category_id = s.category_id
             AND s.month_id >= date_trunc('month', cw.valid_from)::date AND s.month_id <= cw.valid_to
        JOIN dim_sku sk ON sk.sku_id = s.sku_id
        WHERE s.month_id >= '2027-01-01'""")[0][0]
    rows = [
        ("v1.0", "gp_incremental_year", "年度增量贡献毛利目标", gp_target, "RMB 元", "沈伟良", "施洁", dt.date(2026, 11, 20)),
        ("v1.0", "mt_weighted_year", "年度加权 MT 目标", round(float(mt_actual) / 1.05, 2), "加权 MT", "沈伟良", "施洁", dt.date(2026, 11, 20)),
        ("v1.0", "cream_mt_year", "稀奶油吨位目标", 0, "MT", "沈伟良", "施洁", dt.date(2026, 11, 20)),
    ]
    cream = q(cur, """SELECT coalesce(sum(s.tonnage_mt), 0) FROM fact_sellout_monthly s
        JOIN dim_pilot_draw d ON d.customer_id = s.customer_id
        WHERE s.category_id = 'cream' AND s.month_id >= '2027-01-01'""")[0][0]
    rows[2] = ("v1.0", "cream_mt_year", "稀奶油吨位目标", round(float(cream), 2), "MT", "沈伟良", "施洁", dt.date(2026, 11, 20))
    execute_values(cur, """INSERT INTO dim_plan_target (plan_version, target_key, target_label_zh,
        amount, unit, owner, approved_by, approved_at) VALUES %s""", rows)
    return len(rows)


TABLES = ["dim_month", "dim_category", "dim_category_weight", "dim_sku", "dim_material", "dim_bom", "dim_rep",
          "dim_customer", "dim_customer_class", "dim_pilot_draw", "dim_pilot_launch",
          "fact_sellout_monthly", "fact_sellin_monthly", "fact_recipe_bom", "fact_proposal",
          "fact_visit", "fact_customer_state", "fact_promotion", "fact_recipe_conversion",
          "fact_reconciliation", "dim_plan_target"]


def reset_db(dsn: dict) -> None:
    admin = dict(dsn, dbname="postgres")
    conn = psycopg2.connect(**admin)
    conn.autocommit = True
    cur = conn.cursor()
    cur.execute("""SELECT pg_terminate_backend(pid) FROM pg_stat_activity
                    WHERE datname = %s AND pid <> pg_backend_pid()""", (dsn["dbname"],))
    cur.execute(f'DROP DATABASE IF EXISTS "{dsn["dbname"]}"')
    cur.execute(f'CREATE DATABASE "{dsn["dbname"]}"')
    cur.close()
    conn.close()


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="Generate the cream_pilot mock dataset")
    ap.add_argument("--dbname", default="cream_pilot")
    ap.add_argument("--host", default=os.environ.get("PGHOST", "127.0.0.1"))
    ap.add_argument("--port", type=int, default=int(os.environ.get("PGPORT") or 5433))
    ap.add_argument("--user", default=os.environ.get("PGUSER", "langconfig"))
    ap.add_argument("--reset", action="store_true")
    ap.add_argument("--truth-out", default="work/pilot/truth.json")
    ap.add_argument("--quiet", action="store_true")
    args = ap.parse_args(argv)

    dsn = {"host": args.host, "port": args.port, "dbname": args.dbname, "user": args.user,
           "password": os.environ.get("PGPASSWORD", "")}
    if args.reset:
        reset_db(dsn)
    conn = psycopg2.connect(**dsn)
    conn.autocommit = False
    cur = conn.cursor()

    cur.execute(DDL)
    cur.execute(DDL_FACTS)
    for sql in (DDL_VIEWS_PRE, DDL_VIEWS_DID, DDL_VIEWS_KPI):
        cur.execute(sql)

    rng = random.Random(SEED)
    build_month(cur, rng)
    build_category(cur)
    eff = build_weight(cur)
    build_sku(cur)
    build_material(cur)
    build_rep(cur)
    meta = build_customers(cur, rng)
    build_class(cur, meta)
    launched = build_draw(cur, meta, rng)
    promo = build_promotion(cur, meta, launched, rng)

    # 产能受限的 2 家：入围客户里基盘最大的
    capped = {c for c, _ in sorted(((c, meta[c]["basket"]) for c in launched),
                                   key=lambda x: -x[1])[:CAPACITY_CUSTOMERS]}
    scale = 1.0
    for _ in range(6):                      # 定点迭代：让 structural 精确落在验收目标上
        probe = build_flows(cur, meta, launched, eff, promo, random.Random(SEED + 1),
                            rate_scale=scale, write=False, capped=capped)
        scale *= TRUE_INCREMENTAL_GP / probe["structural_gp"]
    flows = build_flows(cur, meta, launched, eff, promo, random.Random(SEED + 1),
                        rate_scale=scale, write=True, capped=capped)
    meta_class = {cid: classify(m)[0] for cid, m in meta.items()}
    n_bom = build_bom(cur)
    n_prop, adopted = build_proposal(cur, meta, launched, meta_class, random.Random(SEED + 2))
    n_visit = build_visit(cur, launched, meta, random.Random(SEED + 3))
    n_state = build_state(cur, launched, random.Random(SEED + 4))
    n_conv = build_conversion(cur, [a for a in adopted if a[4] == "已采纳"], random.Random(SEED + 5))
    n_recon = build_reconciliation(cur, random.Random(SEED + 6))
    n_target = build_plan_target(cur)

    did = q(cur, "SELECT did_mt, did_gp FROM v_kpi_incremental_gp")[0]
    per_batch = q(cur, """SELECT batch_no, round(sum(did_mt), 4), round(sum(did_gp), 2)
                            FROM v_kpi_did_by_batch GROUP BY 1 ORDER BY 1""")
    rows = {t: q(cur, f"SELECT count(*) FROM {t}")[0][0] for t in TABLES}

    truth = {
        "dataset": args.dbname, "seed": SEED, "drawn_at": "2026-12-05",
        "as_of": str(AS_OF), "db": f'{args.host}:{args.port}/{args.dbname}',
        "draw": {"seed": SEED, "n_pool": N_CUSTOMERS, "n_drawn": sum(DRAW_BY_STRATUM.values()),
                 "by_stratum": DRAW_BY_STRATUM,
                 "customers": [{"customer_id": c, "batch": v["batch"],
                                "launch": str(v["launch"]), "cell": v["cell"],
                                "exit": str(v["exit"]) if v["exit"] else None}
                               for c, v in sorted(launched.items())]},
        "truth": {
            "structural_incremental_gp": flows["structural_gp"],
            "structural_incremental_mt": round(sum(flows["uplift_mt"].values()), 4),
            "did_incremental_gp": float(did[1]),
            "did_incremental_mt": float(did[0]),
            "did_over_structural": round(float(did[1]) / flows["structural_gp"], 4),
            "unit_gp_per_mt_cream_customer_level": flows["unit_gp_per_mt"],
            "unit_gp_per_mt_cream_category_flat": flows["flat_gp_per_mt"],
            "by_batch": [{"batch": b, "did_mt": float(m), "did_gp": float(g)} for b, m, g in per_batch],
            "acceptance_band": [1_800_000, 2_600_000],
            "plan_target": 2_100_000,
        },
        "weights": {c: {"gm_rate": v[0], "unit_price_per_mt": v[1], "weight": v[2],
                        "unit_gp_per_mt": round(v[0] * v[1], 2)} for c, v in eff.items()},
        "rows": rows,
    }
    out = pathlib.Path(args.truth_out)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(truth, ensure_ascii=False, indent=2))

    conn.commit()
    if not args.quiet:
        print(f"DATASET {args.dbname} @ {args.host}:{args.port}  seed={SEED}")
        print(f"  80 家客户池，抽 20 家：{DRAW_BY_STRATUM}；4 批 × 5 家")
        print(f"  植入真值 structural = {flows['structural_gp']:,.2f} 元")
        print(f"  DID 复算     = {float(did[1]):,.2f} 元  "
              f"({float(did[1]) / flows['structural_gp']:.2%} of truth)")
        for t in TABLES:
            print(f"  {t:24} {rows[t]:>7}")
        print(f"  truth.json → {out}")
    cur.close()
    conn.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
