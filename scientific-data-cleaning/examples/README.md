# 合成示例（非正式案例结果）

> **本目录全部内容都是人工构造的合成示例，用于演示接口、故障类型与预期输出。它不是官方固定案例、不是白板结果，也不是平台评分证据。**

## 示例故障设计

`raw_table.csv` 使用 **UTF-8 编码、分号分隔**，包含以下故障：

- 表头/样品号周围有多余空白（`" S1 "`）；
- 一个双重编码乱码单元：`Âµg/mL`（UTF-8 字节被当 CP1252 解码），由 `ENC-REPAIR` 修复成 `µg/mL`，原始 `Âµg/mL` 保留在审计；
- 同一分析物的单位混用：`mg/L` 与 `µg/mL`（按 SI 定义 `1 µg/mL = 1 mg/L`；引擎单位表已校正）；
- 缺失来源混合：`ND`、空值、`-999` 哨兵；
- 真值 `0`（不能当缺失）；
- 科学计数法 `1.23E+01`；
- 小数逗号 `1,23`；
- 非法数字 `abc`；
- 超出 QC 上限的 `250.0`（在工单中只允许保留并标记，不删除）；
- 样品 S1 的重复记录（大小写/空白/单位写法经规范化后冲突）。

`workorder.md` 明确给出：不插补、`-999`/`ND` 视为缺失、`µg/mL` 转 `mg/L`（`1 µg/mL = 1 mg/L`）、按 `sample_id+analyte+unit+date` 去重（keep first）、越界与离群只标记、报告转换/缺失/重复/无效计数。`data_dictionary.csv` 给出字段语义与 QC 0–200 范围。

## 输入文件

| 文件 | 说明 |
|---|---|
| `case.json` | 合成案例标识、资源列表、`output_contract` |
| `raw_table.csv` | 故障表（UTF-8，分号；含双重编码乱码单元） |
| `data_dictionary.csv` | 字段字典 |
| `workorder.md` | 清洗工单 |
| `plan.json` | 根据工单编写的完整计划 |

## 复跑命令

```bash
cd <本作品根目录>
python3 scripts/science_clean.py inspect \
  --case examples/case.json --work /tmp/example_work
python3 scripts/science_clean.py apply \
  --case examples/case.json --plan examples/plan.json \
  --out examples/output --work /tmp/example_work
python3 scripts/science_clean.py verify \
  --case examples/case.json --result examples/output/result.json \
  --out examples/output/verification_recheck.json
```

## 预期关键计数

运行 `apply` 后，以下数字来自本次实际输出（`examples/output/result.json`；以重新运行结果为准）：

| 项目 | 数值 |
|---|---:|
| 输入行数 | 11 |
| 输出（清洗表）行数 | 10 |
| 字段数 | 7 |
| 缺失单元 | 3 |
| 无效单元 | 1 |
| 因声明主键剔除的重复行 | 1 |
| 单位换算单元 | 1 |
| 统计离群候选单元（按单元格计，只标记） | 2 |
| QC 越界单元（按 `keep` 保留） | 1 |
| 缺失/无效必需字段单元 | 4 |
| `verification_passed` | true |
| `status` | completed |

> 示例特别覆盖了旧版本曾出错的一个单位换算：**`µg/mL → mg/L` 的 SI 系数是 1，不是 0.001**（1 µg/mL = 1 mg/L）。`references/unit_conversions.csv` 现由基准单位生成并做了断言校验。

产物：`cleaned.csv`（10 行）、`audit.csv`（77 行 = 11×7）、`changes.csv`、`record_status.csv`、`quality_report.md/.json`、`issue_counts.csv`、`rules_applied.json`、`result.json`、`verification.json`、`raw_snapshot.csv`、`raw_source/`、`run.log`。

**对照（同一合成示例，引擎的保守 `auto` 模式）**：`auto` 会读取数据字典并应用其中可直接解析的单位/QC 规则，但不会执行工单专属的行内单位换算、主键去重或派生列，只给出 `status: partial` 的安全中间结果：11 行输入/11 行输出、6 字段、0 次单位换算、0 个统计离群筛选标记、QC 标记 1 个，并缺少 `plan` 中的统一单位列。它证明了为什么不能停在“通用自动清洗”，必须读取数据字典和 workorder 后运行 `plan.json`。复跑：

```bash
python3 scripts/science_clean.py auto --case examples/case.json --out /tmp/example_auto_out --work /tmp/example_auto_work
```

> 本示例只用于接口演示与自检；正式评估以平台注入的 3 个固定案例和外部 Harbor 验证器为准。
