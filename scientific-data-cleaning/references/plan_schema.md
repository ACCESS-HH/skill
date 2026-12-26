# Science Clean Plan — 计划格式完整说明

`plan.json` 是一次清洗运行的唯一配置。它必须足以回答四个问题：**读哪张表、每个字段怎么处理、何时去重/换算、最终交付什么**。所有动作都有规则编号并写入 `changes.csv` / `rules_applied.json`。

最小骨架（完整可运行示例见 `examples/`）：

```json
{
  "schema_version": "science-clean-plan/1",
  "case_id": "case-001",
  "source": {"path": "raw_table.csv", "encoding": "auto", "delimiter": ","},
  "columns": [
    {
      "name": "value_mg_L",
      "source": "Value",
      "type": "number",
      "unit": {"from_column": "unit_original", "to": "mg/L",
               "factors": {"mg/L": {"factor": "1"}, "µg/mL": {"factor": "1"}}},
      "qc": {"min": 0, "max": 200, "on_violation": "keep"},
      "required": true,
      "rule_refs": ["W1", "W3"]
    },
    {"name": "unit", "type": "string", "constant": "mg/L"},
    {"name": "unit_original", "source": "Unit", "type": "unit"}
  ],
  "duplicates": {"enabled": true, "action": "drop",
                  "key": ["sample_id", "analyte", "unit", "date"], "keep": "first"},
  "outputs": {"include_provenance_columns": true}
}
```

## 1. 顶层字段

| 字段 | 说明 |
|---|---|
| `schema_version` | 固定写 `"science-clean-plan/1"`（建议写）。 |
| `case_id` | 案例标识；写入 `result.json.case_id`。若省略则从 `case.json` 读取。 |
| `description` | 自由文本，记录计划目的。 |
| `source` | 表格来源。支持路径字符串或对象，见下。**不写 `source` 时**，`apply` 会调用 `inspect` 并选一个主表，但最好显式写。 |
| `columns` | 输出字段列表。省略或 `[]` 时为每列自动建字段；建议显式写出。 |
| `include_unlisted` | 是否把未在 `columns` 中列出的原始列也纳入输出。省略时：`columns` 省略则 true，否则 false。这些列仍总在 `raw_snapshot.csv` 中。 |
| `dictionary` | 仅 `draft-plan` 使用；`apply` 不使用。把字典条目复制到 `columns` 后再运行。 |
| `default_type` | `columns[].type` 省略时的默认类型，见类型取值。 |
| `use_default_missing` | 顶层开关，覆盖每个字段的默认缺失码策略。省略时：数值/整数/日期/布尔/分类/单位/键等默认 true；**普通自由文本字符串**（无 `map`/`allowed`，role 不是 key/category）默认 false，以免抹掉 note 中的 “not detected”。 |
| `missing_tokens` | 全局附加缺失码：字符串列表或 `{"token": "reason"}` 映射。会与字段级和默认值合并。 |
| `sentinel_tokens` | 全局哨兵码映射，如 `{"-999": "sentinel_suspect"}`。 |
| `treat_sentinels_as_missing` | 默认 true。在启用默认缺失码的字段上，内置 `-999`、`-9999`、`-8888` 等会被标成缺失（原始值仍保留在审计与快照）。普通自由文本默认不受影响。 |
| `duplicates` | 去重规则，见 §5。 |
| `anomalies` | 统计离群筛选，见 §6。永远是标记，不删除/不盖帽。 |
| `outputs` | 输出文件名与审计列开关，见 §7。 |
| `rules` | 案例规则/工单规则元数据，见 §8。 |
| `result_extra` | 把案例要求的额外字段填入 `result.json`，支持 `{{summary.rows_out}}` 占位符。 |
| `result_template_path` | 存放额外结果字段的 JSON 模板（同样支持占位符）。 |
| `result_status` | 可选 `"partial"` / `"failed"`；用于主动声明部分完成。`auto` 在工单条款全部处理、契约满足且验证通过时输出 `status: "complete"`，否则自动保持 `partial`。 |
| `limitations` | 字符串或列表，合并进 `result.json.limitations`。 |
| `workorder_summary` | 任意 JSON，写入 `result.json.workorder`（如条款摘要、来源定位）。 |

### `source` 形式

**文件路径**（相对于 plan 所在目录、case.json 所在目录或当前目录）：

```json
{"path": "raw_table.csv", "encoding": "auto", "delimiter": ",", "header_row": 0, "skip_lines": 0}
```

- `encoding`: `auto`（默认）或明确字符集，如 `utf-8`、`utf-8-sig`、`cp1252`、`gb18030`。
- `delimiter`: 省略时自动嗅探；有 `,` `;` `\t` `|`。
- `format`: `csv` / `tsv` / `json` / `xlsx`；通常由扩展名推断。
- `sheet`: xlsx 的页名或页序号（0 起始）；省略时 v3 自动选择非空单元最多的数据 sheet。
- `header_row`: 表头在矩阵中的 0 起始行号（显式指定后不再自动跳过标题行）。
- `header_rows`: 可选；v3 支持两行分组表头合并（省略时自动检测），空白单元格按前向填充后再组合。
- `table` / `query`: SQLite 表名或只读 SELECT（`query`）；默认首个用户表。
- `json_path`: JSON 文件中指向表格的路径（如 `data.rows`）。
- `skip_lines`: 在读 CSV 前丢弃的物理行数（一般不用）。

**`case.json` 内嵌表**：

```json
{"kind": "case_json", "json_path": "cases[0].table", "format": "json"}
```

如果该 `json_path` 指向的是字符串，则按内嵌 CSV 处理；如果是记录数组/二维数组，则按 JSON 表处理。可以在 `format` 写 `csv`/`tsv`/`json`。`json_path` 支持 `a.b[0].c` 或 `/a/b/0/c` 形式。

**内联文本**：

```json
{"kind": "inline_text", "text": "id,value\nS1,5.2\n", "format": "csv", "delimiter": ","}
```

### 主表/字典自动选择与示例资源

- `draft-plan` 不会把 `case.json` 自身当数据表，也不会把 dictionary/schema/workorder/readme 当主表；`interface-example*` 以及 `examples/`、`example/` 下的示例数据会被降权，只有没有其它表时才作为最后回退并写入 `plan_notes`。
- `case.json` 明确引用的数据文件、内嵌 JSON 表优先于示例；若仍选错，显式传 `--table data/table.csv` 或 `--table case:data.rows`。
- `inspect` 的 `files`/`json_table_candidates` 会标记 `EXAMPLE`、`rule-file`、`metadata`、`explicit-ref`。**不要把 interface-example 当正式数据清洗。**
- 数据字典可来自外部 CSV/TSV/JSON/YAML 文件或 `case.json`/`case:path` 的结构化字段。字典条目中的 `unit`、`target_unit`、`missing_codes`、`min/max`、`precision`、`lod` 等会进入草稿计划。
- 另外支持结构化规则：`case.json` 中 `unit_rules`、`qc_rules`、`metrics/fields`、`limits/thresholds`、`workorder` 对象或列表，以及名称含 `unit_rule(s)`/`unit_conversion(s)`/`qc_rule(s)`/`limits`/`rules` 等的外部 JSON/YAML/CSV/TSV 文件。只有能匹配到已知字段名、且含明确单位/QC/缺失规则时才会合并；字段会被标记 `RULE-AUTO`。
- v2.0.0 支持多表：`additional_sources` 是副表列表（每项 `{id, source, mode: concat|join, on, how, suffix}`）；工单/task 明确要求 merge/join 时 `draft-plan` 会自动发现并填入。同构表 concat；互补表按 `on` 主键 left join；`on` 可用 `{left_key: right_key}` 映射。合并后 audit/record_status/cleaned 带 `_source_table`，结果含 `table.joins`、`sources.merged_from` 与副本 `raw_source/`。无法推断连接键时进入 `workorder_interpretation.unresolved`。

## 2. `columns[]` 字段

| 字段 | 说明 |
|---|---|
| `name` | 输出列名（必填/默认取 source）。输出名不得重复。 |
| `source` / `source_columns` | 原始列名，必须与 `case_profile.json`/实际表头一致；大小写/空格差异会被尝试匹配。列表表示合并多个来源列：取第一个非缺失值；冲突会标记 `coalesce_conflict`。 |
| `type` | `string`、`number`（Decimal）、`integer`、`date`、`datetime`、`boolean`、`category`、`unit`。省略/auto 会根据样本推断。 |
| `role` | 语义角色，如 `key`、`metric`、`dimension`、`note`、`time`。`role=key`（或 `key:true`）在没有显式 `duplicates.key` 时会被用于找候选键和去重。 |
| `constant` | 输出固定字符串，不需要来源列。例如统一单位字段 `{"name":"unit","constant":"mg/L"}`。 |
| `required` | 布尔；缺失/无效时在 flags 中标记 `required_field_missing`。 |
| `rule_refs` | 规则编号列表，写入该字段每一行的审计，对应 `rules[].id`。 |
| `fix_mojibake` | 默认 true；仅当 UTF-8-as-legacy 乱码特征减少时才修复。 |
| `collapse_whitespace` | 默认 false；是否把字段内部连续空白折叠为一个空格。外部空白总是 trim。 |
| `map` | 值重编码字典；精确匹配优先，其次大小写/空白归一匹配。可把 `"F"`→`"female"`、`"ug/mL"`→`"µg/mL"`。 |
| `map_strict` | 默认 false；true 时不在 `map` 中的值会加 `unmapped_value` 标记（除非地图为空）。 |
| `case` | `preserve`（默认）、`lower`、`upper`、`casefold`。 |
| `missing_tokens` | 字段级缺失码；字符串列表或 `{"token":"reason"}`。会与默认/全局缺失码合并。 |
| `use_default_missing` | 字段级开启/关闭默认缺失码（见顶层说明）。 |
| `sentinel_tokens` | 字段级附加哨兵码映射。 |
| `treat_sentinels_as_missing` | 字段级开关，默认继承顶层。 |
| `unit` | 单位元数据/转换，见 §3。 |
| `qc` | 物理/QC 约束，见 §4。 |
| `lod` | 可选数值（与清洗后的目标单位一致）：数值严格小于 `lod` 时判为缺失 `below_lod`，原值保留在审计；仅在数据字典/规则明确提供检出限时使用。 |
| `precision` | 可选整数：小数位数；仅当明确需要四舍五入时设置。省略时保留 Decimal 有效位。 |
| `day_first` | 日期解析时是否 ad-first：`true`/`false`/省略（省略时 ISO 优先，其他格式走保守回退并记 flag）。 |
| `timezone` | ISO 时间带时区时转换到的时区名（如 `"UTC"`）；需要标准库 `zoneinfo` 数据。 |
| `parse` | 解析选项：`decimal_sep`（如 `","`）、`thousands_sep`（如 `"."`）、`embedded_unit`（默认 true，识别 `"1.2 mg/L"` 并记录）。 |
| `coalesce` | `first_nonmissing`（默认）或 `require_agree`；后者在多个来源列不一致时把该单元格标为无效。 |
| `order` | 可选排序号，用于安排输出字段顺序。 |
| `optional` | draft-plan 内部使用；apply 中仍按 source 校验。 |

**缺失语义要点**

- `ND`、`N.D.`、`not detected` 默认映射 `not_detected`；`BDL`/`BLD`/`trace`/`<0.05` 默认映射低于检出限（`below_lod`）；`NA`/`N/A`/`n.a.`/`null`/`not measured`/空串映射 `not_recorded`/`empty`；`-999` 等哨兵映射 `sentinel_suspect`。
- 判缺失前先做 NFKC 兼容归一与 U+2212 负号归一，因此 `−999` 与 `-999`、全角数字与 ASCII 数字同等处理。
- 真值 `0` 永远不会被默认当缺失。
- **任何情况下都不会插补**。缺失/无效输出的清洗值为空字符串，并写 `missing:<reason>` / `invalid:<reason>` 到 `_flags`。
- v4 默认保留 `±`/区间记法：`±` 输出 `central ± uncertainty`，区间输出 `a–b` 并在单位换算时换算端点/中心（仿射单位下 SD/宽度/不确定度仅缩放）；`audit.csv` 保留原文。可用字段选项 `preserve_intervals:false` / `preserve_uncertainty_notation:false` 恢复旧行为（区间置空/只留中心值）。

## 3. `unit`

固定来源的简单换算：

```json
"unit": {"from": "µg/mL", "to": "mg/L", "factor": "1", "offset": "0"}
```

- `from` + `to` 不写 `factor` 时，查 `references/unit_conversions.csv`（大小写敏感的常见单位别名会先规范化，如 `ug/mL`→`µg/mL`）。该表按质量/体积/物质的量/质量分数等基准单位生成，当前 78 个单位、752 条有序换算（`µg/mL → mg/L` 为 `1`，`µg/L → mg/L` 为 `0.001`，含 `µg/m3`、`mg/kg`、`ppm/ppb`、功率与 °F 等），并带温度偏移；找不到则保持原值并标记 `unit_conversion_unresolved`。
- 只提供 `to` + `factor`（不给 `from`/`from_column`）时，`factor` 被当作显式乘数（审计中从单位记为 `declared_factor`）；因子必须由工单/字典给出，不能凭空猜。
- `from_column` 指向同一行中给出单位的列（可以是输出字段名或原始列名）。常见写法：

```json
"unit": {"from_column": "unit_original", "to": "mg/L",
         "factors": {"mg/L": {"factor": "1", "to": "mg/L"},
                     "µg/mL": {"factor": "1", "to": "mg/L"}}}
```

- `factors` 的键是**规范化后**的原单位；值可为 `{factor, offset?, to?}`。`unit.map` 可把同义单位先映射到规范单位（仅在 `from_column` 取值时使用）。
- 只写 `{"to": "mg/L"}` 表示“目标单位元数据”，不会触发换算。
- 若行的来源单位缺失/未知：保持原值并标记 `source_unit_unknown` 或 `unit_conversion_unresolved`，不要猜。
- **单位字段本身也要进入清洗表**：通常加一个 `constant` 的目标单位列，避免数值已换算而表里的单位仍显示旧值。

## 4. `qc`

```json
"qc": {"min": 0, "max": 200, "allowed": ["m", "f"],
       "required": true, "inclusive": true, "on_violation": "keep"}
```

- 数值字段在单位换算后检查 min/max；`allowed` 对字符串/数值都可用（大小写不敏感）。
- `on_violation`：`blank`（默认：清空清洗值但保留原值与审计）、`keep`（保留数值并标记 `qc_violation:...`，适用于“flag only/do not delete”工单）、`cap`（仅对数值，按越界的 min/max 盖帽）。工单/规则明确 `flag`/`keep` 时使用 `keep`；未声明动作时默认 `blank`。
- `required` 缺失/无效时加 `required_field_missing`。
- 统计离群与 QC 是两套证据：QC 是字段的物理/规则上下限，统计筛选是分布诊断，两者都会出现在字段摘要中。

## 5. `duplicates`

```json
"duplicates": {"enabled": true, "action": "drop",
               "key": ["sample_id", "analyte", "date", "batch"],
               "keep": "first", "casefold": true, "allow_missing_in_key": false}
```

- `enabled`（默认：有 key 时为 true）；`action`: `flag`（默认，只分组标记）、`drop`（从清洗表剔除）、`none`。
- `key`: 输出字段名列表，应是真实主键（样品/受试者/时间/分析物/批号/单位等）。**“所有列相等”不是默认主键**；相似行可能属于不同批次。
- `keep`: `first`、`last` 或 `best`（非空清洗单元格最多，平局取最靠前）。
- `casefold` 默认 true：键比较时忽略大小写与首尾/多余空白；不要用它代替真正的规范列。
- `allow_missing_in_key` 默认 false：缺键行不分组，列入 `incomplete_key_records`。
- 无论是否有关键去重，**整行完全相同的记录**都会作为 `exact_duplicate_candidate` 单独统计，但不会被擅自删除。
- 每行保留 `_record_id`、`_source_row`；`record_status.csv` 可查 keeper/dropped 与排除原因。`changes.csv` 有记录级去重变更行。

## 6. `anomalies`

```json
"anomalies": {"enabled": true, "method": "robust_z", "threshold": 3.5,
              "min_n": 8, "method": "both", "iqr_factor": 1.5,
              "fields": "all_numeric", "group_by": ["analyte"]}
```

- 仅对 `status=valid` 的数值（且保留在清洗表中的行）统计；`method` 可为 `robust_z`、`iqr` 或 `both`。MAD/IQR 为 0 时跳过并记入质量报告的 note。
- **永远只标记**，不删除、不盖帽、不填值；同一单元格被两种方法命中时，`outlier_flagged_cells` 只按单元格计一次。
- 可选 `group_by` 按基质/指标分组计算；样本太少（`min_n` 以下）不筛选。

## 7. `outputs`

```json
"outputs": {
  "clean_table": "cleaned.csv",
  "raw_snapshot": "raw_snapshot.csv",
  "audit": "audit.csv",
  "changes": "changes.csv",
  "record_status": "record_status.csv",
  "quality_report_json": "quality_report.json",
  "quality_report_md": "quality_report.md",
  "issue_counts": "issue_counts.csv",
  "result_json": "result.json",
  "rules_json": "rules_applied.json",
  "verification_json": "verification.json",
  "include_provenance_columns": true
}
```

- 所有文件名必须唯一且位于输出目录内。契约要求的文件名直接写在这里（例如把 `cleaned.csv` 改成契约要求的名字）。
- `include_provenance_columns` 可为 true（`_record_id,_source_row,_flags`）、false，或仅包含其中某些列名的列表。
- 如果输出契约要求额外文件（引擎不产生的摘要、图等），先在输出目录生成它，然后**重跑 `apply`** 以让验证覆盖；或使用同一输出名。
- `raw_snapshot.csv` 是逐行原始值的表格快照；对文件来源还会复制原始文件到 `raw_source/`，并在 `outputs.raw_source_copy` 记录 sha256。`run.log` 总会被写出并登记。`result.json` 自身不记录自己的 sha256；`verification.json` 会记录。

## 8. `rules` 与 `rule_refs`

```json
"rules": [
  {"id": "W1", "description": "保留源值并记录所有变更", "source": "workorder item 1"},
  {"id": "W2", "description": "blank/ND/-999 为缺失，不插补", "source": "workorder item 2"}
]
```

- `rules[].id` 可被字段的 `rule_refs` 引用；`changes.csv.rule_refs` 和 `rules_applied.json` 会汇总。
- `draft-plan` 会自动把可匹配的字典/结构化单位-QC规则合并进字段，并给相应字段标 `RULE-AUTO`；它只应用有明确字段名和值结构的规则，不会解析/猜测自由文本工单中的动作。
- `rules_applied.json` 区分引擎生成规则（`ENC-REPAIR`、`TXT-NORM`、`MISSING`、`PARSE-NUMBER`、`CONVERT-UNIT`、`QC`、`DEDUPE` 等）、`RULE-AUTO` 自动规则与工单规则，并给出计数。

## 9. `result_extra` 与输出契约

`result.json` 默认含 `case_id`、`status`、`summary`、`quality`、`duplicates`、`outlier_screening`、`table`、`outputs`、`rules`、`sources`、`uncertainties`、`assumptions`、`limitations`、`provenance`、`verification`、`spec_warnings`，并在存在 `output_contract` 时附上它；`workorder` 在 plan 未提供时从 `case.json` 读取。

若 `output_contract.required_fields` 要求引擎未生成的名字，在计划中写：

```json
"result_extra": {
  "cleaned_rows": "{{summary.rows_out}}",
  "missing_cells": "{{summary.missing_cells}}",
  "duplicate_rows_removed": "{{summary.rows_excluded}}",
  "outlier_flag_cells": "{{summary.outlier_flagged_cells}}",
  "process_note": "ND and -999 were classified as missing; no values were imputed."
}
```

- 占位符在 `result_extra` 写入时针对**当时的计算结果**解析。可用路径：`summary.*`、`quality.*`、`duplicates.*`、`outlier_screening.*`、`table.*`、`rules.*`、`sources.*`、`case_id`、`status`。精确的 `{{path}}` 返回原始类型；嵌入字符串的占位符变为文本。
- `outputs.<kind>.path` 在契约增强阶段已预填（供 `cleaned_table_path` 等别名使用），但此时没有最终 hash/字节数；`verification` 尚未最终写入，**不要**在 `result_extra` 中依赖它的具体内容。完成后如需追加，重跑 `apply` 并让校验覆盖。
- 引擎会递归提取常见 `output_contract` 写法（`required_files/files/artifacts/deliverables`、`required_fields/result_fields/properties/required` 等），并自动补齐 `cleaned_rows`、`missing_cells`、`rows_excluded`、`outlier_flag_cells`、`field_count`、`cleaned_table_path`、`output_files` 等无歧义别名；使用了哪些别名记在 `result.contract_field_aliases`。复杂结构请自己用 `result_extra`。
- 若契约要求的文件名与引擎默认名不同但语义清楚（如 `cleaned_data.csv`、`quality_summary.json`），引擎会生成同内容副本并在 `result.contract_file_aliases` 记录映射；不会静默改计数。仍无法映射的文件名会如实留在 `contract_file_gaps`/`status: partial`。
- `verify --case` 会重新检查契约字段/文件、输出哈希与审计行数；它不会手改结果绕过缺口。
- 若契约还要求合法 JSON Schema 的嵌套结构，`result_extra`/`result_template_path` 可放入整个对象/数组；不要编造数据，只引用计算字段或声明 `null`/不确定。

## 10. 可复用的结果字段与常见命令

```bash
# 计划草稿（会自动找字典、推断类型、报告 key_candidates）
python3 scripts/science_clean.py draft-plan --case /input/case.json --work /app/work --out /app/work/plan.json

# 执行并检查（退出码 0 且 verification_passed=True 表示硬校验通过）
python3 scripts/science_clean.py apply --case /input/case.json --plan /app/work/plan.json --out /app/output --work /app/work

# 重验输出文件哈希/审计行数
python3 scripts/science_clean.py verify --case /input/case.json --result /app/output/result.json --out /app/output/verification_recheck.json
```

**结果路径速查**：`summary.rows_in`、`summary.rows_out`、`summary.missing_cells`、`summary.invalid_cells`、`summary.converted_cells`、`summary.duplicate_groups`、`summary.rows_excluded`、`summary.outlier_flagged_cells`、`quality.per_field[]`、`quality.missing_by_reason`、`outputs.<kind>.path`、`rules.action_counts`、`uncertainties[]`、`verification.checks[]`。

## 11. v2.0.0 新增字段与行为

### 工单解释 `workorder_interpretation`
`draft-plan`/`auto` 默认调用 `scripts/workorder_rules.py`，从 `case.json` 的 `workorder`（字符串、列表或文件路径）、工单文件与 `task.md` 的显式条款中提取：

- `unit_conversions`（字段/单位/因子；支持行内单位列→`factors`）；
- `duplicates`（`key`、`action`、`keep`、`exact`）；
- `qc_rules` / `lod_rules`（含 `unit`，应用时换算到字段目标单位）；
- `row_filters`（`require_nonempty`，如 “keep only rows with sample_id”）；运行后结果含 `row_filters` 与 `summary.row_filters_excluded`；
- `output_columns`（限制/排序输出列并关闭 cleaned 表 provenance；未知列进 unresolved）；
- `precision`、`format_options`（`decimal_sep`/`thousands_sep`）；
- `missing_tokens`（可按字段 scope 设置）；
- `outlier`（flag-only；显式统计离群删除/盖帽暂不自动执行并报告 unresolved）。

每条 clause 的原文、来源与处理结果均写入 `plan.workorder_interpretation`；未处理/无法映射的进入 `unresolved`，并有 `unsupported_clause`/`unmapped_scope` 等 kind。`--no-workorder` 可关闭解释。`auto` 只有在无 unresolved、无契约 gap 且验证通过时才可能 `complete`。

### 其他新增
- `source` 支持 SQLite：`{"path":"data.sqlite","table":"measurements"}`（默认首个用户表；可用 `query` 只读 SELECT）。自动跳过标题/空行/重复表头/脚注行并在 `table.issues` 记录 `auto_header_row`、`skipped_*`。
- `duplicates`: `"exact": true` 支持按完整清洗后行去重（`action: drop|flag`、`keep`）；键去重与 exact 模式可分别配置。
- `additional_sources`: 见 §1；另支持 `row_filters`、`outputs.include_provenance_columns`、`outputs` 的契约别名。
- `anomalies`: 计数现在按**唯一单元格**统计；`summary.outlier_flagged_cells == outlier_screening.flags`。统计离群仍只标记，不删除/盖帽。
- 默认结果新增 `cleaned_columns`、`methodology`、`audit_trail`、`duplicate_records`、`unit_conversions`、`quality_checks`、`source_files`、`row_filters`、`workorder_interpretation`，并可被 `required_fields` 直接检查。
- 严格文件别名：未知 `.csv` 不再静默复制为 `cleaned.csv`；只做语义明确的别名（如 `cleaned_data.csv`→clean、`audit_log.csv`→audit、`quality_report.csv`→issue_counts、`quality_report.md`→md）；无法映射的文件进入 `contract_file_gaps` / `partial`。
- 尚未内置自动化：3+ 行表头、多 sheet 自动纵向合并、旧 `.xls`、百分比格式单元、PDF/OCR 抽取、统计离群删除/盖帽。相关条款会在 unresolved/uncertainties 如实记录；不要伪造完成。

## 12. v3.0.0 新增：行级 per-metric 规则、xlsx 与契约

### `row_rules`（long table）
当表为 `metric/analyte/pollutant/parameter` + `value/measurement/concentration` 等长表时，可按 metric 值逐行覆盖 unit/QC/LOD/precision：

```json
"row_rules": {
  "selector": "metric",
  "default_field": "value",
  "rules": {
    "PM2.5": {"field": "value", "unit": {"from": "µg/m3", "to": "mg/m3"},
               "qc": {"min": 0, "max": 500, "unit": "µg/m3", "on_violation": "keep"}},
    "PM10":  {"field": "value", "unit": {"from": "µg/m3", "to": "mg/m3"},
               "qc": {"min": 0, "max": 150, "unit": "µg/m3"}}
  }
}
```

- `draft-plan` 自动识别：工单 `For PM2.5 use 0-500 µg/m3` 等范围条款；结构化 `qc_rules`/`unit_rules` 中带 `metric`/`analyte` 键或按 metric 值键控的条目；两者会合并。
- 应用时：选择器值来自清洗后的 `metric` 文本；该行 unit 先按规则/行单位列换算到目标，QC 边界按规则单位换算到目标尺度（`500 µg/m3 → 0.5 mg/m3`）；LOD 亦支持 `lod_unit`；`cell.rule_refs` 含 `ROW-RULE`。
- 无法识别选择器/数值目标时：工单条款进入 `unresolved`；结构化规则保持可见但不会被错误套到全表 `value`。非标准列名请手工写 `row_rules.selector`/`default_field`。

### xlsx 输入
- `source.sheet` 可指定名称/索引；未指定时自动选择非空单元最多的数据 sheet（README/Notes/cover/metadata 等命名降权），`result.table.sheet` 与 `source` 会记录实际 sheet。
- `source.header_rows`（默认自动检测两行）把分组表头与子表头合并为 `PM2.5 | µg/m3` 形式；空位按前向填充处理合并单元格；`table.issues` 记录 `combined_header_rows`。3+ 行表头建议显式预处理或扩展 `header_rows` 逻辑。
- `inspect` 的 xlsx 文件条目列出 `sheets[]`（name/header/first_rows）与自动 `xlsx_sheet`；日期单元格按日期处理。
- 契约要求 `.xlsx`（如 `cleaned.xlsx`）时由对应 CSV 生成同内容工作簿；`rules.csv` 由 `rules_applied.json` 的 `generated_rules` 生成；均记入 `contract_file_aliases`。

### 宽表 per-field 与窄表 per-metric 判定
- 若 `for PM2.5 use 0-500 µg/m3` 中的 `PM2.5` 匹配到字段（含合并表头 `PM2.5 | µg/m3` 的 base name），按列级 QC 应用，且只作用于数值字段（排除 `qc_flag` 等字符串列）。
- 若 `PM2.5` 不是字段而是表内 metric 值，则进入 `row_rules`，按行选择；两者不会把 long table 的范围误套到全表。

## 13. v4.0.0 新增：契约五形状、unit_col/仿射、±/区间、per_metric_rules

### 输出契约（`output_contract`）
支持：list-of-`{"key"/"name", "value"/"file"/"path", "type", "description"}`；dict-of-specs `{field: {file, type}}`；plain mapping `{field: "file.csv"}`；JSON Schema `{properties, required}`；`file_map`+`fields`；`result`/`schema`/`output_contract` 包装。解析结果同时用于：
- 必需文件：语义明确的文件名自动生成（clean/audit/change/record_status/quality/rule/raw_snapshot/...；CSV/TSV/PSV、`.xlsx`、`.jsonl`、`.json`、`.md`）；`change_log.jsonl` 由 changes.csv 转 JSONL，`rules.csv` 由 rules_applied 生成，`rules_manifest.json` 由 rules_applied 复制/别名；
- 顶层字段：文件项把 `result[field]` 指向实际相对路径（并保留 `*_detail` 对象）；对象/数组项按声明类型返回结构化值（如 `quality_report` object 返回 `quality`+dup/outlier，`field_issues` array 返回 `quality.per_field`）；常见数值/路径别名自动映射；无文件且无法映射的字段仍进 `contract_gaps`，不伪造；
- 新增默认字段：`per_metric_quality`/`per_metric_summary`、`row_counts`、`cleaned_records`（前 2000 行）、`cleaned_tables`、`case_status`（complete/partial/failed）等。

### 字典/规则字段（JSON/YAML/CSV/Markdown/XLSX）
字典每项新增识别：`source_col`（实际源列）、`unit_col`（行内单位列，逐行换算并把单位列同步到目标单位）、`target_unit`、`valid_range`（`"200 to 400"`/`[0,14]`）、`semantics`（`absolute`/`standard_deviation`/`width` 等，仿射安全：SD/宽度只乘系数不加偏移）、`missing_sentinels`（顶层全局缺失词表）；`missing_sentinels` 也可在 `case.json` 顶层。Markdown 管道表与 XLSX 的表可作为字典/QC 规则表（中英文表头映射）；`per_metric_rules` 按 metric 值键控生成 `row_rules`，同时输出 `per_metric_quality`。

### `±` 与区间
- 默认 `preserve_intervals:true`、`preserve_uncertainty_notation:true`：`20–25` 保留为 `20–25`（换算后 `293.15–298.15`）；`30 ± 0.6` 保留为 `30 ± 0.6`（换算后 `303.15 ± 0.6`；仿射单位下中心加偏移、不确定度只乘系数）。`audit.csv` 保存原文本，`cell` 保留 `interval`/`uncertainty`；数值统计仍取中心值，`decimal` 为 `None` 的区间不参与均值/离群。
- 如需只保留中心值或把区间置空/拆分，请在 plan 显式设 `preserve_uncertainty_notation:false` / `preserve_intervals:false` 或使用适配器；不要在未说明时压成标量。

### 其他
- 单位表新增功率（`µW/mW/W/kW/MW/GW`，大小写敏感）与 `°F/°C/K` 换算，共 78 单位/752 对；`unit_col` 行内单位列换算后同步输出单位列。
- 长表 robust-z/IQR 自动按 metric 选择列分组，避免跨 metric 误报离群。
- 仍非自动：3+ 行表头、多 sheet 纵向合并、旧 `.xls`、百分比格式、PDF/OCR、统计离群删除/盖帽、±/区间自动拆列。
