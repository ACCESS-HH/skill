# 提交说明 — 科研数据清洗与处理

GitHub 公开作品目录：<https://github.com/ACCESS-HH/skill/tree/main/scientific-data-cleaning>

## 好任务

本题的固定案例不是干净的统计输入，而是已发表汇总表的转录件：表里注入了存储/编码故障，同时提供数据字典、逐指标单位/QC 规则和明确的清洗工单。它要求的结果不是“生成一份看起来干净的 CSV”，而是**字段语义、规则、结果、证据、契约能够互相核对**：

- 缺失码（空、ND、`-999`/U+2212、`<LOD`、低于检出限）、真值 0、无效值和统计离群必须分开处理；
- 单位换算（例如 `mg/L` 与 `µg/mL`）必须使用正确系数并保留原值/换算路径；
- 表头/单元格编码故障、分隔符、小数点、BOM、UTF-16 等不能静默丢精度或替换字符；
- 去重需要真实主键与保留依据，不能把不同批次/不同实验的相似行合并；
- 输出契约、质量报告和清洗表必须由同一次运行产生同一组数字。

这类任务值得做，是因为基础 Agent 很容易在“看似理解”中犯可量化错误：把 `µg/mL→mg/L` 算错、把 `interface-example` 当正式数据、忽略内嵌数据字典、把缺失码当成 0、或者报告数字与结果表对不上。作品的价值在于把这些检查变成可复跑、可审计的确定性流程，而不是一段临时清洗脚本。

> 本题材料说明：固定案例是**实际发表汇总表的转录件**，已显式注入存储/编码故障，并配有字典、单位/QC 规则和清洗工单；不应推断总体统计、不应插补缺失/无效源值，也没有承诺存在 `quality-gold.md`。

## 好作品

**入口**：`SKILL.md`；**引擎**：`scripts/science_clean.py` + `scripts/workorder_rules.py`（v4.0.0，纯 Python 标准库；xlsx 用 openpyxl，YAML 规则文件用 PyYAML）。

### 工作流

0. **推荐一键路径**：`auto --case /input/case.json --out /app/output --work /app/work` 自动读取字典（JSON/YAML/CSV/Markdown/XLSX）、结构化 `per_metric_rules`/`qc_rules`/`unit_rules`、工单与 `output_contract`，生成 cleaned/audit/quality/result/verification；随后 `verify`。若 `unresolved`/契约 gap/验证失败，再走下面的细化路径；
1. `inspect` 读取 `/input/case.json`、实际输入文件、字典、规则文件和输出契约，写 `case_profile.json`；
2. `draft-plan` 生成可读的字段级 `plan.json`，自动合并数据字典和结构化 `unit_rules`/`qc_rules`/`per_metric_rules` 规则；
3. Agent 阅读 `/input/task.md` 和自由文本工单，补齐无法自动推断的动作（真实去重键、值映射、输出字段等）；
4. `apply` 生成清洗表、原始快照、逐单元格审计、变更记录、记录状态、字段级质量报告、`result.json` 和 `verification.json`；
5. `verify --case` 复查契约字段/文件、输出哈希和审计行数；失败即修正 plan 后重跑。

### 关键能力与 v4.0.0 加固（在 v3 基础上）

- **输出契约五形状**（新增/关键修复）：支持 list-of-`{key,value}`、dict-of-specs、plain mapping、JSON Schema、`file_map`+`fields`、`result`/`schema` 包装；文件项把指定文件路径镜像到 `result[field]`（并生成 aliases），对象项按声明类型返回结构化对象；不再遗漏契约文件和字段，`contract_gaps`/`contract_file_gaps` 为 0。新增 `change_log.jsonl`、`rules.csv`/`rules_manifest.json`、`.xlsx` 契约文件、`per_metric_quality`、`row_counts`、`cleaned_records`、`case_status`。
- **数据字典/规则形状**（新增）：`source_col`、`unit_col`、`target_unit`、`valid_range`、`semantics`（`standard_deviation`/width 仿射安全，仅缩放不平移）、`missing_sentinels`、`per_metric_rules`；`unit_col` 行内单位列自动换算并同步单位列；Markdown/XLSX 字典与 QC 规则表；功率（µW/mW/W/kW/MW/GW，大小写敏感）与 °F/°C/K。
- **报告值保真**（新增）：`mean ± SD` 保留 `central ± uncertainty`（仿射换算分别处理中心与不确定度）；范围 `20–25` 保留两端点并换算（`293.15–298.15`）；不再把区间静默置空或把 ± 压成单个标量。数值统计仍以中心值参与 QC；审计同时保留原文本与端点/不确定度。
- **长表与报告一致性**（新增/修复）：`per_metric_rules`/`per_metric_quality`；robust-z/IQR 在 long table 自动按 metric 分组，避免把 pH 与温度互相当离群；`change_log.jsonl`、`rules_manifest.json` 与契约字段/文件在同一运行中生成；`per_metric_quality` 计数可复核。
- **long table 按 metric 值行级规则**（v3）：`row_rules` 支持 long table（`metric`/`analyte`/`pollutant`/`parameter` + `value`/`concentration` 等）按 metric 值逐行切换 unit/QC/LOD/precision；工单 `For PM2.5 use 0-500 µg/m3; For PM10 use ...` 可解析为行级 QC；结构化 `qc_rules`/`unit_rules` 中按 metric 键控的条目（如 `{"metric":"PM2.5","min":0,"max":500,"unit":"µg/m3"}` 或 `{"PM2.5":{"from":"µg/m3","to":"mg/m3"}}`）会转为 `row_rules`，不再静默丢失或错配到全表 value；unit、QC、LOD 尺度均按该行 metric 目标单位换算。
- **宽表合并表头 × 工单字段作用域**（新增/修复）：`source.header_rows` 或自动检测的两行分组表头（如 `PM2.5 / µg/m3`、`PM2.5 / qc_flag`）会合并为 `PM2.5 | µg/m3` 等字段名并前向填充合并单元格空位；工单 `For PM2.5 use 0-500 µg/m3` 可通过 base-name 匹配落到数值字段（排除 qc_flag 等字符串列），不再误判 unresolved 或套到全表。
- **xlsx 输入增强**（新增）：自动选择非空单元最多的数据 sheet（Notes/README/cover 等降权），支持两行分组表头、日期类型；`inspect` 列出每个 sheet 的 header/first_rows；保留显式 `source.sheet`/`source.header_rows`/`source.header_row`。
- **契约文件增强**（新增）：`cleaned.xlsx`/`audit.xlsx` 等 `.xlsx` 契约文件由 CSV 生成（openpyxl），`rules.csv` 由 `rules_applied.json` 生成；未知语义仍留 gap，不伪造。
- **显式自由文本工单解释**（v2）：`scripts/workorder_rules.py` 把工单条款保守转为可审计规则：单位/行内单位列、精确去重、主键去重（first/last/best）、QC 边界与 blank/cap、LOD、行过滤、输出列/顺序、舍入/小数/千分位、canonical unit、per-field 缺失码。每条 clause 都有处置记录；无法自动执行的进入 `workorder_interpretation.unresolved`，`auto` 不会在存在 unresolved 时假报 `completed`。
- **跨表对齐**（新增）：工单/task 明确要求 merge/join/combine/align 时，自动发现副表并写入 `additional_sources`：同构表按行 concat，互补表按共同主键 left join；支持手工 `on`/`how`/`suffix`、来源表/来源行/join 证据。`metadata.csv` 等显式副表可被识别；无法推断连接键时进入 unresolved。
- **输入与布局**（v2/v3）：SQLite 输入（`source.table`）；标题行/前导空行/重复表头/空行/脚注行识别并记录 `table.issues`；两行分组表头合并；xlsx 自动选数据 sheet；无 BOM UTF-16/乱码/编码修复保留。xlsx 需 openpyxl；3+ 行表头/多 sheet 纵向合并/旧 `.xls`/百分比格式仍需适配器。
- **单位/QC 尺度**（新增/强化）：单位表扩至 **78 单位/752 条**有序换算（v4 增加功率 µW/mW/W/kW/MW/GW 与 °F/°C/K；保留 `µg/m3`、`mg/kg`、`ppm/ppb`、`mmHg` 等）；`unit_col` 行内单位列逐行换算并同步单位列；`semantics: standard_deviation/width` 仿射安全（温度换算只缩放不平移）；QC/LOD 声明单位换算到目标尺度；`valid_range`、`missing_sentinels`；含表头单位（`Value (µg/mL)`、`PM2.5 (µg/m³)`）；`allowed` 数值按 Decimal；identity 短路。
- **报告/契约**（新增/强化）：新增 `cleaned_columns`、`methodology`、`audit_trail`、`duplicate_records`、`unit_conversions`、`quality_checks`、`source_files` 等常用字段；严格文件别名不再把未知 CSV 静默复制成 cleaned 表；`quality_report.md` 在最终 checks 后重写，补齐 duplicate/outlier 节并消除检查数不一致；离群计数按唯一单元格统计。
- **cell 级护栏**（新增）：缺失感知类型推断（数值列缺很多仍可判 number）、key/code 保留前导零、不补造日期/时间、脚注上标（`12.3¹`、`ND*`、`<0.05†`）识别、`<DL/<MDL/N/A/N-D` 等缺失码、标题/脚注行与 `Na`（钠）分类保留；区间/科学计数/近似值处理。
- **主表/字典选择**：不把 `case.json` 自身、dictionary/schema/workorder、`interface-example*` 或 `examples/` 示例文件当正式数据；优先 case 明确引用的文件或内嵌表，`inspect` 明确标记 `EXAMPLE`/`rule-file`/`metadata`；仍可显式 `--table` 覆盖。
- **规则吸收**：支持 `case.json` 内嵌字典、`unit_rules`/`qc_rules`/`metrics` 等结构化字段，也支持独立 JSON/YAML/CSV/TSV 规则文件；字段标记 `RULE-AUTO`。只应用能匹配已知字段且值结构明确的规则，不解析/臆造自由文本工单。
- **单位换算**：内置表由质量、体积、物质的量、质量分数等基准定义生成并断言；修正旧版 `µg/mL→mg/L` 误为 0.001 的严重错误（正确为 1；`µg/L→mg/L` 为 0.001），现覆盖 78 个单位、752 条有序换算（含 `µg/m3`、`mg/kg`、`ppm/ppb`、功率与 °F 等）；工单显式因子优先，无法解析则保留原值并标记。
- **缺失/编码/格式**：默认缺失码含 `ND`、`NA`、`n.a.`、`not measured`、`BDL`、`<LOD`、`-999` 等；判缺失前做 NFKC 与 U+2212 负号归一；无 BOM UTF-16 自动识别；表头/单元格双重编码乱码修复；小数逗号/科学计数法用 Decimal 解析且不丢有效位。
- **安全边界**：绝不插补缺失/无效源值；真值 0 默认保留；QC 越界默认按无效值 `blank` 并保留原值与审计（工单/字典明确 `flag`/`keep` 时保留并标记；`cap` 仅在明确要求时）；统计离群只标记不删除；去重只有真实主键和动作才执行；字典/规则给出 `lod` 时才按检出限判缺失；原始值与每次动作都在 `audit.csv`/`raw_snapshot.csv`。
- **契约与报告一致性**：递归提取嵌套 `output_contract` 的必需文件/字段，常见别名自动补齐并记录在 `result.contract_field_aliases`；语义明确的等价文件名生成同内容副本并记录在 `result.contract_file_aliases`；无法满足的缺口保留为 `partial` + `uncertainties`。`result.json` 的 `summary`、`quality`、`issue_counts.csv`、质量报告来自同一次运行。
- **可复用资源**：`references/plan_schema.md`、`references/cleaning_playbook.md`、数据字典/缺失码/单位模板、合成 `examples/`；`tests/selftest.py` 提供离线合成自检。

**使用命令（运行时）：**

```bash
SKILL_DIR=/skills/weekly-skill; WORK=/app/work; OUT=/app/output
python3 "$SKILL_DIR/scripts/science_clean.py" inspect --case /input/case.json --work "$WORK"
python3 "$SKILL_DIR/scripts/science_clean.py" draft-plan --case /input/case.json --work "$WORK" --out "$WORK/plan.json"
# 阅读 task.md 与 workorder；检查 source/plan_notes；必要时用 --table 明确主表
python3 "$SKILL_DIR/scripts/science_clean.py" apply --case /input/case.json --plan "$WORK/plan.json" --out "$OUT" --work "$WORK"
python3 "$SKILL_DIR/scripts/science_clean.py" verify --case /input/case.json --result "$OUT/result.json" --out "$WORK/verification_recheck.json"
```

输入：`/input/case.json`、`task.md`、数据文件/内嵌表、数据字典、单位/QC 规则与输出契约。  
输出：`cleaned.csv`（可配置）、`raw_snapshot.csv`、`audit.csv`、`changes.csv`、`record_status.csv`、`issue_counts.csv`、`quality_report.json/.md`、`result.json`、`verification.json` 等。

**适用与限制**：适用于结构化科研表格的缺失/异常/重复/格式/单位/质量报告与审计；不替代原始实验、不插补、不推断总体、不做统计建模/因果判断/实验设计。多表在工单明确要求合并时自动 concat/join；否则需显式配置 `additional_sources`。xlsx 需 openpyxl；支持自动选数据 sheet、两行分组表头；3+ 行表头、多 sheet 自动纵向合并、旧 `.xls`、百分比格式单元、数据区合并单元格、PDF/OCR 抽取仍需适配器；long table 行级规则支持标准 metric+value 命名与 `per_metric_rules`，非标准命名需手工 `row_rules.selector/default_field`；`±`/区间默认保留文本（不自动拆分出独立均值/SD/上下界列，除非工单/适配器另行拆分）。无法自动处理的条款会进入 unresolved/uncertainties，不伪造完成。

## 好效果

**官方 3 个隐藏固定案例的逐项结果当前不可见；本提交不声称、也不编造逐案例分数或基础 Agent 对照数值。** 前两版（v2.0.0，Attempt 168890；v3.0.0，Attempt 168968）公开官方总分均为 **73.3333/100（partial）**，作为迭代前基线；本 v4 针对仍失分的契约形状/文件、字典 `unit_col`/`semantics`/`valid_range`、仿射 ±/区间、`per_metric_rules`/`per_metric_quality` 与 Markdown/XLSX 字典做了实质补强，正式效果以平台记录为准。

本作品可复核的本地证据：

1. **离线自检**：`python3 -B tests/selftest.py`（合成数据，非官方案例）当前 **68/68 项断言通过**；`python3 -B tests/test_v2_features.py` 另有 **23/23 项** v2 回归（工单解释、行内单位列、精确/主键去重、canonical unit、多表 concat+join、SQLite、标题/空行/重复表头/脚注恢复）；`python3 -B tests/test_v3_features.py` 另有 **17/17 项** v3 回归（工单/结构化 per-metric 行级 unit/QC、xlsx 多 sheet/两行表头、`.xlsx`/`rules.csv` 契约别名）；`python3 -B tests/test_v4_features.py` 另有 **66/66 项** v4 回归（五种契约形状、file_map/fields、change_log.jsonl/rules_manifest、unit_col/valid_range/semantics、±/范围保留、功率/°F、per_metric_rules/per_metric_quality、Markdown/XLSX 字典、missing_sentinels）。均非官方评分证据。
2. **随包合成示例**（`examples/`，已明确标注非正式案例结果）：11 行输入 → 10 行输出（按声明主键剔除 1 行）；7 个字段；缺失 3 单元；无效 1 单元；单位换算 1 单元；统计离群候选 2 单元（只标记）；QC 越界 1 单元（保留并标记）；`verification_passed=true`、`status=complete`。`auto` 走同一工单解释器，可得相同 11→10 行、7 字段结果。
3. **单位换算关键修复**：`µg/mL→mg/L` 现为 1（旧版曾误为 0.001）、`µg/L→mg/L` 为 0.001；单位表扩展为 78 单位/752 条有序换算并由基准定义生成与断言，可在 `tests/selftest.py` 与 `examples/` 复跑；v4 增补功率和 °F/°C/K 仿射换算。
4. **工单解释与行级规则证据**：随包示例的 `workorder.md` 通过 `workorder_rules.py` 解析出 1 条单位换算、1 条 canonical unit、1 条主键去重（sample_id+analyte+unit+date）、1 条 QC 范围与 outlier flag；v3 合成回归进一步证明 `For PM2.5 use 0-500 µg/m3`（long table）与结构化 `qc_rules`/`unit_rules` 中 metric 键控条目会按行应用并换算到该 metric 的目标尺度；`workorder_interpretation` 保留逐条 clause、来源与 unresolved。对于仍未自动化的 `Clean sheet`/3+ 行表头/多 sheet 纵向合并等，会明确进入 unresolved，而不是假报 `completed`。
5. **对照说明**：`auto` 现在是“字典/结构化规则 + 显式工单解释器”的一次运行路径；仅在条款全部处理、契约满足且验证通过时为 `complete`，否则 `partial`。平台的基础 Agent/Skill Agent 对照由官方运行产生，本提交不声称/不编造官方分数。

## 公开链接与提交

- `GITHUB_URL.txt` 第一行：<https://github.com/ACCESS-HH/skill/tree/main/scientific-data-cleaning>
- 仓库包含多个作品；本链接直接指向本题作品目录。
- 已在未登录 GitHub 的全新浏览器会话（独立 Edge 配置）中验证该目录可打开（HTTP 200），可见 `SKILL.md`、`README.md`、`SUBMISSION.md`、`scripts/science_clean.py` 等文件。
- 提交包只包含文本类 Skill 资源（含合成示例输出与自检脚本），不写入账号凭证、API Key 或平台 token。
