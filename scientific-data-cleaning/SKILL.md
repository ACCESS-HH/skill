---
name: scientific-data-cleaning
description: >-
  Use when a task asks to clean, standardize, audit, or quality-check scientific
  tabular data, especially when the input includes /input/case.json, a data
  dictionary, a cleaning workorder, per-metric unit/QC rules, expected output
  fields, or a cleaning-oriented output contract. Covers missing/ND/LOD/sentinel
  triage, invalid values, duplicate keys, encoding and unit conversion, field-
  level audit trails, and report/result reconciliation.
  适用于科研数据清洗、字段字典与清洗工单、缺失值、异常值、重复记录、单位/格式转换、数据质量报告和可复核结果。
---

# 科研数据清洗与处理

本 Skill 把一个**由数据字典、单位/QC 规则、清洗工单及输出契约描述的真实科研表格任务**，变成一次可复跑、可逐字段核对的清洗运行。核心引擎是本目录下的 `scripts/science_clean.py`（仅使用 Python 标准库；`.xlsx` 需要 openpyxl，YAML 规则文件需要 PyYAML），`scripts/workorder_rules.py` 负责把**显式自由文本工单**保守解释成 plan 规则（单位、去重、QC/LOD、行过滤、输出列、舍入/小数格式等），并逐条记录已应用/未解决项。v4.0.0 支持 output_contract **五种形状**（list-of-key/value、dict-of-specs、plain mapping、JSON Schema、`file_map`+`fields`）与 `.xlsx`/`.jsonl`/`rules_manifest` 文件；字典 `source_col`/`unit_col`/`target_unit`/`valid_range`/`semantics`（仿射安全 SD）/`missing_sentinels`；`per_metric_rules` 长表、`per_metric_quality`；Markdown/XLSX 字典与 QC 表；`±`/区间保留；功率与 °F/°C/K 换算。同时保留 v3 的 long table 行级规则、xlsx 自动 sheet/两行表头与 v2 的 SQLite/多表对齐/版式恢复等能力。

**适用**：科研汇总表/文献转录表/仪器导出表的缺失值与检出限、异常值筛选、重复记录、编码/单位/数字格式转换、逐字段质量报告、原始值/变更审计。  
**不适用**：替代原始实验、统计建模/显著性检验、凭空填补缺失、推断总体参数、编造数据或来源。

引擎不内置 PDF/OCR 表格抽取。如果案例只提供 PDF 而环境又提供了 PDF/OCR 工具，先提取表格到工作区的 CSV/TSV 并记录页码/表号等定位，再运行本流程；无法提取时如实说明，不能编造单元格。

## 不可违反的规则

1. **先读输入，再动手。** 必读 `/input/case.json`、`/input/task.md`；如果存在 `environment/resources.yaml` 或 `/input/environment/resources.yaml` 也一并读取。不要根据文件名或领域标签臆造数据或软件状态。
2. **示例不是数据。** `interface-example*`、`examples/`、`example/` 下的表格是接口示例，不是正式案例数据。`draft-plan`/`auto` 会自动排除它们；除非你明确用 `--table` 选中，否则不得清洗示例来冒充正式结果。`case.json` 自身也不会被当主表。
3. **数据字典、单位和 QC 规则、清洗工单是最高约束。** 其中明确指定字段语义、缺失码、单位换算、去重键、异常判据和输出字段时，以它为准；没有依据的规则不得写进 plan。
4. **缺失/无效值绝不插补。** 缺失码与无效数值在清洗表中置空，原因写入 `audit.csv` 和 `_flags`；真值 `0` 不得当缺失。区分 `empty`、`not_recorded`、`not_detected`、`below_lod`、`sentinel_suspect` 等语义。只有字典/规则明确给出 `lod` 时才按检出限判缺失。
5. **不静默删除或修改。** 统计离群筛选只标记；QC 越界默认视为无效值 `blank` 并保留审计/标记（工单或字典明确 `flag`/`keep` 时保留并标记；`cap` 仅在明确要求时使用）。去重仅在工单给出真实主键和动作时执行；相似行可能属于不同批次，批次必须进入主键。
6. **原始值与结果并存。** 必须保留 `raw_snapshot.csv`、`audit.csv`、`changes.csv`、`record_status.csv` 和 `result.json`；单位换算要记录原单位、目标单位、系数/偏移；缺失和转换都要能追溯到来源行。
7. **报告数字与输出同源。** 不要手写一份与引擎结果不一致的摘要。`quality_report.json`、`quality_report.md`、`issue_counts.csv` 与 `result.json.summary` 由同一次运行产生；人工补充的说明必须引用这些数字并放入 `uncertainties`。
8. **输出契约是硬约束。** 逐项核对 `output_contract` 要求的文件名、字段名和样本标识；需要额外字段时用 `plan.result_extra`；需要额外文件时在重跑 `apply` 前创建并验证。无法满足的契约字段保留为缺口并如实标记 `partial`，不得编造。
9. **不提交预制答案、不冒充正式案例结果。** 只运行给出的案例输入；示例仅用于接口演示，必须标明为示例。
10. **结束时诚实报告。** `status` 只能由真实证据支持；有未解决项时保留 `partial`/`failed` 和 `uncertainties`，不要改成 `complete`。

## 文件入口

| 路径（相对本 Skill） | 用途 |
|---|---|
| `scripts/science_clean.py` | 清洗引擎与命令行入口（inspect / draft-plan / apply / auto / verify） |
| `scripts/workorder_rules.py` | 显式自由文本工单解释器（单位/去重/QC/LOD/行过滤/输出列/舍入；未支持条款会进入 unresolved） |
| `references/plan_schema.md` | `plan.json` 完整字段、自动规则吸收、多表 additional_sources 与契约适配 |
| `references/cleaning_playbook.md` | 工单条款到规则的对照、常见坑与人审清单 |
| `references/data_dictionary_template.csv` | 数据字典模板 |
| `references/missing_codes.csv` | 默认缺失码语义表 |
| `references/unit_conversions.csv` | 内置单位换算（按质量/体积/物质的量等基准生成并断言；案例规则优先） |
| `examples/` | 一组**合成**输入、调用方式和示例输出（非正式案例） |
| `tests/selftest.py` | 离线合成自检（基础能力；可用 `python3 -B tests/selftest.py` 运行；非官方评分证据） |
| `tests/test_v2_features.py` | v2 功能回归（工单解释、跨表对齐、SQLite、版式恢复；非官方评分证据） |
| `tests/test_v3_features.py` | v3 功能回归（per-metric 行级规则、xlsx 多 sheet/两行表头、契约别名；非官方评分证据） |
| `tests/test_v4_features.py` | v4 功能回归（契约五形状、unit_col/仿射/±区间、per_metric_rules、Markdown/XLSX 字典；非官方评分证据） |

## 快速开始（在官方运行环境中）

```bash
SKILL_DIR=/skills/weekly-skill
WORK=/app/work
OUT=/app/output
mkdir -p "$WORK" "$OUT"

# 0) 推荐先跑一次端到端自动路径：读字典/规则/工单/契约，生成 cleaned/audit/quality/result/verification
#    支持 CSV/TSV/JSON/SQLite/XLSX、Markdown/XLSX 字典与 QC 表、per_metric_rules、unit_col/valid_range/semantics、
#    output_contract 五种形状（含 file_map/fields）。status=complete 且 unresolved=[] 时即可交付并 verify。
python3 "$SKILL_DIR/scripts/science_clean.py" auto \
  --case /input/case.json --out "$OUT" --work "$WORK"
python3 "$SKILL_DIR/scripts/science_clean.py" verify \
  --case /input/case.json --result "$OUT/result.json" --out "$WORK/verification_recheck.json"
# 若 auto 仍有 unresolved / 契约 gap / verification 失败，再走下面的 inspect→draft-plan→apply 人工路径。

# 1) 读取输入并生成 profile；看 EXAMPLE/rule-file/metadata 标记和实际编码/分隔符
python3 "$SKILL_DIR/scripts/science_clean.py" inspect \
  --case /input/case.json --work "$WORK"

# 2) 生成字段计划（自动读取字典、内嵌 case: 字典、结构化 unit/QC 规则和外置规则文件）
python3 "$SKILL_DIR/scripts/science_clean.py" draft-plan \
  --case /input/case.json --work "$WORK" --out "$WORK/plan.json"

# 3) 阅读 /input/task.md、workorder、字典与输出契约；检查 plan.json 的 source、plan_notes
#    和 workorder_interpretation（工单逐条解释，含 unresolved）
#    若 source 是示例/错误表，改用：draft-plan ... --table PATH 或 --table case:JSON_PATH
#    draft-plan 已自动解释显式工单并合并结构化单位/QC 规则；只需补齐 unresolved 中的动作

# 4) 执行清洗（目录里应生成 cleaned/audit/quality/result/verification 等）
python3 "$SKILL_DIR/scripts/science_clean.py" apply \
  --case /input/case.json --plan "$WORK/plan.json" --out "$OUT" --work "$WORK"

# 5) 复核并修正不通过项
python3 "$SKILL_DIR/scripts/science_clean.py" verify \
  --case /input/case.json --result "$OUT/result.json" --out "$WORK/verification_recheck.json"
```

**预算紧张时**，在确认了实际数据表后可以运行下面的命令保存一份第一版交付：它会排除示例文件，应用可解析的字典/结构化规则和**显式工单解释器**；若工单条款全部被处理且输出契约通过，`status` 可为 `complete`，否则保持 `partial` 并列出 unresolved。**如 `workorder_interpretation.unresolved` 非空，必须补齐后再交付；不要把 `auto` 当成免审路径**：

```bash
python3 "$SKILL_DIR/scripts/science_clean.py" auto \
  --case /input/case.json --out "$OUT" --work "$WORK"
# 如已确定主表，可追加 --table PATH 或 --table case:JSON_PATH；--dictionary 同理
# 需要查看未自动执行条款时的工单解释：draft-plan 输出 workorder_interpretation
```

## 执行顺序

### 1. 读取契约并列出检查清单

从 `/input/case.json` 和 `/input/task.md` 找出并抄下：

- `case_id` / 本案例标识；
- 清洗工单（workorder）的每一条要求；
- 数据字典、每个指标的单位与 QC 规则、检出限（`lod`）；
- 输入表、编码、分隔符、主键/批次/时间字段；
- `output_contract` 中的必需文件名、`result.json` 必需字段；
- 明确禁止事项（尤其是否要求“不插补”“不推断总体”）。

如果某个文件或软件缺失，如实记录，不要编造。`inspect` 会把 `output_contract`、字典、工单、候选表和示例/规则文件标记写入 `case_profile.json`。

### 2. 解析实际数据，而非依赖标签

- 用 `inspect` 查看编码、分隔符、行数、列名、JSON 表候选和文件标记。
- 打开实际数据/字典确认；文件名和列名可能被故意破坏。`draft-plan` 会排除 `case.json` 自身、`interface-example*` 和字典/工单/示例文件后选择主表。
- 如果数据不是标准 CSV，可以使用 `plan.source` 的 `case_json` 形式直接读取 `case.json` 内的表，或用 `inline_text`。
- 表头乱码会由引擎修复（保留原始表头）；无 BOM 的 UTF-16 由 NUL 位置启发式识别；仍无法无损解码时如实记录 warning。
- **多张表时**：v2.0.0 会在工单/task 明确要求 merge/join/combine/align 时自动发现副表并写入 `additional_sources`：同构表按行 concat，互补表按共同主键 left join；`inspect` 还会列出 `additional_sources` 候选。也可手工在 plan 中写 `additional_sources`（`mode: concat|join`、`on`、`how`）。合并后 `audit.csv`/`record_status.csv`/`cleaned.csv` 带 `_source_table`/join 元数据；无法自动推断连接键时会在 `workorder_interpretation.unresolved` 报告，不要强行拼接。若工单指定了别名/非键列连接，先人工确认 `on` 并保留 join 证据。

### 3. 生成计划并核对自动规则

- `draft-plan` 会读取字典并推断字段类型/单位/QC，给出 `key_candidates`；同时自动吸收结构化 `unit_rules`/`qc_rules`/`limits`/规则文件中的字段级规则（字段带 `RULE-AUTO`），并默认运行 `workorder_rules.py` 解析显式工单（单位、精确/主键去重、QC/LOD、行过滤、输出列、舍入/小数格式、canonical unit）。未支持或无法映射的条款必须进入 `workorder_interpretation.unresolved`；v3/v4 会同时读取 `per_metric_rules`/`qc_rules`/`unit_rules` 中按 metric 键控的条目并生成 `row_rules`（long table）、读取 `unit_col`/`valid_range`/`semantics`/`missing_sentinels`，xlsx 自动选数据 sheet、自动合并两行分组表头，并把五种 output_contract 形状的字段/文件一次补齐；仍建议人工核对 `row_rules`/`source.sheet`/`source.header_rows`/`per_metric_quality` 与 unresolved。值映射/复杂派生/3+ 行表头/多 sheet 纵向合并等请先人工确认后写入 plan。可用 `--no-workorder` 关闭自动解释。
- 对每个字段核对 `name`、`source`/`source_columns`、`type`、`unit`、`missing_tokens`、`qc`、`lod`、`required`、`rule_refs`。若自动字段与工单冲突，以工单/字典为准并记录依据。
- 把工单规则编号写进字段的 `rule_refs` 和 `plan.rules`；这是逐字段核对时定位规则的依据。
- 若 `plan_notes` 提到只看得到示例、规则文件未应用或 source 有疑点，先解决再继续。

### 4. 工单条款到计划的映射

| 工单/字典要求 | 在 plan 中怎样写 |
|---|---|
| ND / 空 / -999 / <LOD 等缺失码 | `missing_tokens`（可给 token → reason 映射）或 `sentinel_tokens`；默认常见码可用 `use_default_missing`；不要加均值/中位数插补 |
| 某个字段 `0` 是有效值 | 不加进缺失码；清洗时保留 `0` |
| 缺失是“未检测/低于检出限” | 设置对应的 `missing_tokens` map，如 `{"ND":"not_detected","<LOD":"below_lod"}`；结果表中保持空值，原因进审计；规则给 `lod` 时使用 `lod` |
| 将 µg/mL 转成 mg/L | `unit`：固定来源用 `from`，行内来源用 `from_column`；`1 µg/mL = 1 mg/L`（内置表已校正），或用工单给定的 `factor`；若输出要求统一单位，另加一个 `constant: "mg/L"` 的 `unit` 字段 |
| 单位不一致（ug/mL、μg/mL 等） | `unit.map`/`unit.factors` + 内置单位表；无法解析时保留数值并写入不确定性，不要猜 |
| 按 sample_id+analyte+date（+batch/unit）去重 | `duplicates.enabled=true`，`key` 写真实主键（包含批次等区分字段），`action:"drop"`，`keep:"first"`（或 `last`/`best`） |
| 只要求报告重复，不得删除 | `duplicates.action:"flag"`，或用 `key_candidates` 先查看分组后再决定 |
| 异常值/越界值必须保留但标记 | `qc` 给出 min/max/allowed 并可设 `on_violation:"keep"`；`anomalies` 只用 flag-only，不要设删除 |
| 异常值允许盖帽/置空 | QC 越界默认 `blank`（审计保留原值）；若工单要求保留/标记则设 `qc.on_violation:"keep"`；`cap` 仅在明确允许时使用 |
| 日期/数字格式转换 | `type:"date"`/`"number"`，按需设 `day_first`、`parse.decimal_sep`、`parse.thousands_sep`、`parse.embedded_unit` |
| 输出文件名/字段有指定 | 改 `plan.outputs` 的文件名；用 `result_extra` 和 `{{...}}` 补 `output_contract` 的顶层字段 |
| 要求固定列集合 | 设置 `include_unlisted:false`，仅在 `columns` 中列出要求的字段（原始列仍在 `raw_snapshot.csv`） |
| 要求保留审计/变更 | 保持 `include_provenance_columns` 为 true（默认），不要删除 `audit.csv`/`changes.csv`/`record_status.csv` |

完整字段说明见 `references/plan_schema.md`。**没有明确工单要求时：统计离群只 flag 不删除；QC 越界默认 blank 并保留审计；缺失/无效值绝不插补；去重/盖帽仅在明确授权时执行。**

### 5. 运行与复核

- 运行 `apply` 后确认终端输出 `verification_passed: True`，并检查 `verification.json` 中：
  - 行数守恒：`rows_in == rows_out + rows_excluded`；
  - 每个字段状态计数合计等于总行数；
  - `audit.csv` 行数等于 `rows_in × fields`；
  - 所有 `missing`/`invalid`/`qc_violation` 的清洗值为空；
  - `output_contract` 要求的文件存在、字段非空且没有未解析的 `{{...}}`。
- 如失败，修正 plan 后**重跑 `apply`**；不要手工修改 `result.json` 来绕过失败检查。
- 如 `verification` 显示 `contract_fields` 缺口，或 `contract_files` 缺文件：
  - 字段：在 plan 的 `result_extra` 中用占位符填入（见 `plan_schema.md`）；引擎已自动映射的常见别名见 `result.contract_field_aliases`；
  - 文件：先把文件生成到同一输出目录，再用同样的输出名重跑 `apply`。若契约只是要求同内容的不同文件名，引擎会生成并记录 `contract_file_aliases`，但应核对映射是否语义正确。
- 如果 `output_contract` 要求一个引擎未覆盖的特定结构，可写一个小的案例适配器读取 `/app/output/result.json`，只添加缺失字段，**不要改小报告数字**；然后重跑 `apply` 使验证覆盖。v2 已提供 `methodology`/`audit_trail`/`duplicate_records`/`unit_conversions`/`cleaned_columns`/`quality_checks` 等常用字段；仍无法派生的字段保留为 gap，不得编造。

### 6. 最终交付检查

- `result.json` 顶层存在真实 `case_id`、`status`、`summary`、`quality`、`outputs`、`uncertainties`、`limitations`、`verification`；保留了 `output_contract`。
- 交付目录有清洗表、原始快照、逐单元格审计、变更记录、记录状态、字段级质量报告、可复核的 `result.json` 和 `verification.json`。
- 若使用了内置默认缺失码或内置单位表，而案例没有明确授权，写入 `uncertainties`/`assumptions`，必要时在最后答复中说明。
- 结果中绝不包含账号凭证、API Key 或未脱敏的个人数据。
- 若使用了规则的自动合并（`RULE-AUTO`），确认 `source`、单位因子和 QC 边界与工单一致；不要假定旧版单位表或其他案例的默认值适用于本案。

## 异常与边界

- **选错了示例/表头**：如果 `draft-plan` 的 source 是 `interface-example`、`examples/` 或明显错误的文件，或 `plan_notes` 报告只找到示例，使用 `--table PATH` 明确选择；这就是不能盲信默认源的原因。
- **无法读的编码**：`source.encoding` 写明确字符集；先用 `inspect` 的诊断，不要用替换字符静默掩盖；不能修复时记录 `source_decoding_warning` 并保留原文。
- **空表/全列缺失**：保守运行可正常产出空清洗表和完整校验；如完全没有表头则记录失败，不伪造数据。
- **主键冲突/缺少区分字段**：键不完整时不要自动删除；`duplicates.allow_missing_in_key=false` 会把不完整键记入 `incomplete_key_records`。
- **单位无法解析**：保持原数值，记录 `unit_conversion_unresolved`，把人审问题列入 `uncertainties`。
- **检出限规则**：只有字典/规则明确给出 `lod` 才把低于阈值的数值标为缺失 `below_lod`；原始数值保留在审计。不要把无依据的 LOD 猜成某个整数或 0。
- **区间值（1.2–1.4）或 ± 不确定度**：不会擅自取中点或静默丢精度。v4 默认保留原记法并标记：区间按 `a–b` 输出（单位换算时两端点一起换算），`±` 保留 `central ± uncertainty`（仿射单位下中心/端点平移、SD/宽度/不确定度只缩放）；`audit.csv` 保留原文与端点/不确定度，数值统计仍用中心值。若工单要求拆成独立均值/SD/上下界列，需在 plan/适配器显式声明；不要未经说明压成标量。
- **小数/千分位歧义**：默认按约定启发式解析并在 flags 中记录 `decimal_separator_assumed`/`thousands_separator_assumed`；工单若规定，必须在 plan 的 `parse` 中显式设置并复核。
- **额外软件依赖**：CSV/TSV/JSON/SQLite 只需 Python 标准库；xlsx 需要 openpyxl；YAML 规则文件需要 PyYAML。缺失时如实汇报，不编造转换结果。
- **新版边界**：SQLite 输入默认读取用户表/首个表，可用 `source.table` 指定；多表自动用于工单明确要求合并的场景；xlsx 自动选数据 sheet、合并两行分组表头（3+ 行/多 sheet 纵向合并/旧 `.xls`/百分比单元/数据区合并单元格仍需适配器）；long table 行级 unit/QC/LOD 支持标准 metric+value 命名与 `per_metric_rules`，非标准命名需手工 `row_rules`；`±`/区间默认保留文本而不自动拆列；PDF/OCR 抽取仍不在引擎内。遇到边界情况在 plan/`additional_sources`/适配器中显式处理，并在 `workorder_interpretation.unresolved`/`uncertainties` 如实记录。

## 工单要求的额外分析（统计量/图表/数据库查询/统计假设）

核心引擎只负责清洗表、审计和字段级质量报告；若 `output_contract` 或工单还要求统计量、图表、数据库查询或统计假设说明：

- 先基于 `result.json`、`quality_report.json`、`audit.csv` 取数，不要另起一套口径；每个数字要能回指到字段/记录。
- 图表要标明数据来源和选择理由（例如字段级缺失计数用条形图、重复组计数用分组表）；图表不能替代审计表，也不能改变清洗规则。环境有 scientific-python 时可使用 matplotlib 等工具。
- 统计假设要写明样本/分组、删失与缺失处理、独立性与适用范围；不得把缺失/低于检出限当 0，不得由清洗后的汇总表推断总体。若工单指定某项检验，按工单执行并保存代码/版本。
- 数据库查询要保留连接目标、查询语句、时间/版本和结果文件；不要用查询结果覆盖原始输入。

这些额外产物由案例适配器写入同一 `/app/output`；完成后重跑 `apply` 让验证/契约文件检查把它们纳入。

## 本地自检（可选）

如果环境允许且时间充足，可在临时目录运行 `python3 -B "$SKILL_DIR/tests/selftest.py"` 复现合成自检（示例文件过滤、内嵌字典、单位/QC 规则、契约、UTF-16、表头乱码、LOD、随包示例）。它是本地工程证据，**不是**官方固定案例或基础 Agent 对照结果。

## 求解结束时的汇报格式

简洁说明：`case_id`、最终状态、输入/输出行数、字段数、缺失/无效/QC/离群/重复/行过滤/合并表/换算计数、验证是否通过、`workorder_interpretation.unresolved`（工单未自动执行项）以及需要人工确认的项。所有数字从 `result.json` 读取，不要另行手算。
