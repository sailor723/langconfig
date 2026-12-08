# RYRXVY5R × G Dong：本体 / LLM / 人工 三方对照

模型 deepseek-chat（2.1s）。同一份材料：JD 7 条引用（逐字可回查）+ 简历全文 14998 字。
本体侧按**引用**判（原 `judge_all` 按 requirement 存键，同一要求被引两次会互相覆盖）。

| 条款 | 要求 | 层级 | 本体 | LLM | 人工 |
|---|---|---|---|---|---|
| RY-01 | REQ-B-EDU-LEVEL | essential | 满足 | 满足 | 满足 |
| RY-02 | REQ-C-YEARS-DOMAIN | essential | 满足 | 未知 | 满足 |
| RY-03 | REQ-B-MAJOR | desirable | 不满足 | 满足 | 满足 |
| RY-04 | REQ-C-PROD-MGMT-YEARS | essential | 不可判 | 未知 | 未知 |
| RY-05 | REQ-C-YEARS-DOMAIN | desirable | 不可判 | 满足 | 满足 |
| RY-06 | REQ-D-WT-PROCESS | desirable | 不可判 | 满足 | 未知 |
| RY-07 | REQ-D-LOCALIZATION | essential | 不可判 | 未知 | 未知 |

与人工一致：本体 **2/7**、LLM **5/7**

## 本体侧的理由

- `RY-01` **满足**：>=3 vs 4
- `RY-02` **满足**：>=3 vs 20
- `RY-03` **不满足**：专业名没命中白名单（Mechanical Design, Manufacturing & Automation）
- `RY-04` **不可判**：属性/组件未建
- `RY-05` **不可判**：算子 >= 但 JD 没给取值
- `RY-06` **不可判**：属性/组件未建
- `RY-07` **不可判**：属性/组件未建
