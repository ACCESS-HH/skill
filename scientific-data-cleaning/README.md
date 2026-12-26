# Scientific Data Cleaning Skill — 使用与方法说明

版本：**4.0.0**（计划格式 `science-clean-plan/1`，结果格式 `science-clean-result/1`）

> v4.0.0 关键变化（在 v3 基础上）：**输出契约全面加固**——支持 list-of-`{key,value}`、dict-of-specs、plain mapping、JSON Schema、`file_map`+`fields`、`result`/`schema` 包装；文件项把路径镜像到 `result[name]`，对象项按类型给结构化对象；新增 `change_log.jsonl`、`rules.csv`/`rules_manifest.json`、`.xlsx` 契约文件与 `per_metric_quality`/`row_counts`/`cleaned_records` 等字段。**字典/规则增强**——`source_col`、`unit_col`、`target_unit`、`valid_range`、`semantics`（`standard_deviation` 仿射安全：仅缩放不平移）、`missing_sentinels`、`per_metric_rules`、长表逐 metric 规则、`per_metric_quality`；Markdown/XLSX 字典与 QC 规则表；`±` 与区间（`20–25`）默认保留并按仿射规则换算端点/不确定度；新增功率（µW/mW/W/kW/MW/GW，大小写敏感）与 °F/°C/K 换算（78 单位/752 对）；单位列同步到目标单位。**契约/单元格护栏**——report digits、outlier 按 metric 分组、`case_status` 等。v1.1.0 的接口示例排除、内嵌字典、UTF-16/乱码修复、正确 `µg/mL→mg/L=1` 等全部保留。完整变更见下方“版本与维护”。

> v3.0.0 关键变化（在 v2 基础上）：新增 **long table 按 metric 值分组的行级 unit/QC/LOD 规则**（`row_rules`，支持工单 `For PM2.5 use 0-500 µg/m3` 与结构化 `qc_rules`/`unit_rules` 中按 metric 键控的规则；逐行覆盖 unit/QC/LOD/precision）；xlsx 自动选择数据 sheet、自动/显式合并**两行分组表头**（合并单元格留下的空位自动前向填充）、保留单元格日期类型；输出契约新增 **`.xlsx`（cleaned/audit/issue/...）与 `rules.csv`** 语义别名；`For PM2.5 ...` 这类宽表字段作用域可正确落到合并表头字段。v2.0.0 的工单解释器、多表 concat/join、SQLite、版式恢复、71 单位/718 对单位表、cell 级护栏与契约字段全部保留。完整变更见下方“版本与维护”。

> v2.0.0：新增 `scripts/workorder_rules.py`，默认把**显式自由文本工单**保守解释为单位换算、精确/主键去重、QC/LOD、行过滤、输出列、舍入/小数格式、canonical unit，并逐条报告 unresolved；新增多表 **concat / join 跨表对齐**（`additional_sources`）、**SQLite** 输入、标题行/空行/重复表头/脚注行版式恢复、行级单位列换算、单位表扩展至 **71 个单位 / 718 条有序换算**（含 `µg/m3`、`mg/kg`、`ppm/ppb` 等），以及更多输出契约字段/严格文件别名。v1.1.0 的接口示例排除、内嵌字典、UTF-16/乱码修复、正确 `µg/mL→mg/L=1` 等全部保留。

这是一个为「科研数据清洗与处理」任务制作的可调用 Skill。它把一次科研表格清洗拆成**可读计划 → 确定性执行 → 逐字段审计 → 机械自检**四步，重点解决：

- 缺失码（空白、NA、ND、<LOD、-999）语义混用与“均值插补”；
- 字段级 QC 上下限与统计离群混淆；
- 只删整行重复、忽略大小写/空白/单位写法差异，或把不同批次的相似样品错并；
- 单位、编码、分隔符、小数点/千分位、科学计数法等格式故障；
- 质量报告的数字和结果表/输出契约对不上。

## 文件结构

```text
├── SKILL.md                       # Agent 可加载的 Skill 指令（入口）
├── README.md                      # 本文件：人类可读的使用与方法说明
├── SUBMISSION.md                  # 好任务 / 好作品 / 好效果
├── GITHUB_URL.txt                 # 提交根目录的公开作品链接
├── references/
│   ├── plan_schema.md             # 完整计划格式与全部字段
│   ├── cleaning_playbook.md       # 工单到规则对照、常见坑、人工复核清单
│   ├── data_dictionary_template.csv
│   ├── missing_codes.csv
│   └── unit_conversions.csv
├── scripts/
│   ├── science_clean.py           # 清洗引擎与 CLI（纯标准库）
│   └── workorder_rules.py         # 显式自由文本工单解释器
├── tests/
│   ├── selftest.py                # 离线合成自检（非官方案例数据）
│   ├── test_v2_features.py        # 工单/多表/SQLite/版式回归（非官方案例）
│   ├── test_v3_features.py        # 行级 per-metric 规则/xlsx/契约别名回归（非官方案例）
│   └── test_v4_features.py        # 契约形状/unit_col/仿射/±区间/Markdown+XLSX字典回归（非官方案例）
└── examples/
    ├── README.md                  # 合成示例说明（非正式案例结果）
    ├── case.json / raw_table.csv / data_dictionary.csv / workorder.md / plan.json
    └── output/                    # 由本引擎实际运行生成的示例输出
```

## 依赖与安装

- **Python 3.10+**；CSV/TSV/JSON/内嵌表不需要第三方包。
- `.xlsx` 需要 `openpyxl`；YAML 规则/字典需要 `PyYAML`（如环境提供 scientific-python，通常已包含）。
- 无网络请求、无随机数、无外部模型调用；同一输入与同一 plan 的行级输出确定。
- 作为 Skill 使用时，把本目录安装/复制为 `/skills/weekly-skill`（或其余 Skill 扫描目录）；入口为 `SKILL.md`。

## 运行方式

```bash
python3 scripts/science_clean.py --version
python3 scripts/science_clean.py inspect --case /input/case.json --work /app/work
python3 scripts/science_clean.py draft-plan --case /input/case.json --work /app/work --out /app/work/plan.json
python3 scripts/science_clean.py apply --case /input/case.json --plan /app/work/plan.json \
  --out /app/output --work /app/work
python3 scripts/science_clean.py verify --case /input/case.json --result /app/output/result.json
```

`draft-plan` 默认运行显式工单解释器（`--no-workorder` 可关闭），自动吸收字典、结构化规则文件与工单文字中的单位/QC/LOD/去重/行过滤/输出列/舍入等规则，并打印 `workorder_interpretation` 与 unresolved。`auto` 复用同一 plan：若工单条款全部被处理、契约满足且验证通过，可为 `complete`；否则保持 `partial` 并说明原因。**任何 `workorder_interpretation.unresolved`、契约 gap 或验证失败都必须先处理，不应把 `auto` 当作免审路径。** 若选错表或选中了示例，显式传 `--table PATH` 或 `--table case:JSON_PATH`。完整流程、工单到字段的对照、常见坑和检查清单见 `SKILL.md` 与 `references/plan_schema.md`。

## 离线自检

```bash
python3 -B tests/selftest.py
```

`tests/selftest.py` 在临时目录生成合成输入（不依赖官方隐藏案例），覆盖：示例文件不被误选、内嵌字典、U+2212 负号/真值 0、正确单位系数、结构化/外置规则文件、LOD、UTF-16（无 BOM）、表头乱码、嵌套输出契约与文件别名，以及随包示例/auto 模式；当前 **68 项断言**。`tests/test_v2_features.py` 另有 **23 项** v2 回归，覆盖工单解释（行内单位列/精确去重/canonical unit/缺口语义）、多表 concat+join、SQLite、标题/空行/重复表头/脚注恢复。`tests/test_v3_features.py` 另有 **17 项** v3 回归，覆盖 long table 行级按 metric 的 unit/QC、工单 `For PM2.5 ...`、结构化 `qc_rules`/`unit_rules` 键控 metric、xlsx 多 sheet/两行表头合并、`.xlsx`/`rules.csv` 契约别名。`tests/test_v4_features.py` 另有 **66 项** v4 回归，覆盖五种 output_contract 形状与 file_map/fields、`change_log.jsonl`/`rules_manifest`、`unit_col`/`valid_range`/`semantics` 仿射安全换算、`±`/区间保留、功率/°F、`per_metric_rules` 长表与 `per_metric_quality`、Markdown/XLSX 字典与 QC 表、全局 `missing_sentinels`。任何失败都会以非 0 退出。

## 输入

- `case.json` 或等价 JSON：至少含案例标识、数据来源、数据字典、单位/QC 规则与清洗工单/输出契约；
- 实际表格文件（CSV/TSV/JSON/XLSX）或 `case.json` 内嵌表；UTF-8/UTF-16（有 BOM 或无 BOM，自动检测）/GB18030/CP1252 等存储/编码故障会被诊断，表头乱码会被修复；
- 清洗工单（Markdown/JSON）与输出契约（文件名、结果字段）；
- 数据字典可来自 JSON/YAML/CSV/TSV/Markdown 管道表/XLSX 文件或 `case.json` 结构化字段；`unit_rules`、`qc_rules`、`per_metric_rules`、`limits`、`rules` 等结构化规则可从 `case.json` 或外置 JSON/YAML/CSV/TSV/Markdown/XLSX 自动吸收；字典项支持 `source_col`/`unit_col`/`target_unit`/`valid_range`/`semantics`/`missing_sentinels`；自由文本工单由 `workorder_rules.py` 保守解析。
- 计划通过 `plan.source` 支持文件路径、内嵌 `case_json` 与 inline 文本；`draft-plan` 会自动选主表并排除 `case.json` 自身、dictionary/workorder 以及 `interface-example*`/示例文件（除非显式 `--table`）。输入损坏/缺表时不会编造数据。
- 多表：工单/task 明确要求 merge/join/align 时，`draft-plan`/`auto` 会自动发现副表并写入 `additional_sources`（同构 concat、互补表 left join）；也可在 plan 中手工指定。SQLite 输入通过 `source.table` 选表；默认首个用户表。

## 输出

| 文件 | 用途 |
|---|---|
| `cleaned.csv` | 清洗后的分析表；默认带 `_record_id,_source_row,_flags`，可配置 |
| `raw_snapshot.csv` + `raw_source/` | 原始值逐行快照与原始文件字节副本 |
| `audit.csv` | **逐来源行 × 字段**的完整审计：原值、预解析值、清洗值、状态、缺失原因、动作、规则编号、单位与换算路径、flags |
| `changes.csv` | 只包含发生过动作/标记的单元格及记录级去重决策 |
| `record_status.csv` | 每行是否进入清洗表、去重组、keeper/dropped、排除原因 |
| `issue_counts.csv` | 字段级问题计数，供表格工具直接核对 |
| `quality_report.md` / `.json` | 人类可读与机器可读的字段级质量报告；数字与 result/issue_counts 同源 |
| `rules_applied.json` | 引擎规则与工单规则的编号、描述、动作计数与引用 |
| `result.json` | 主结果、汇总、契约字段、来源、限制、不确定性与验证摘要 |
| `verification.json` | 逐项验证结果与 `result.json` 的最终 sha256 |
| `run.log` | 运行、参数与验证日志 |

**硬校验**（`verification.json`，全部由代码计算而不是人工填写）：

1. `rows_in = rows_out + rows_excluded`；
2. 字段状态计数和 = 总行数；`audit.csv` 行数 = `rows_in × fields`；
3. 所有缺失/无效/QC 置空单元格的 clean 值为空（防止隐性插补）；
4. 清洗表回读行数/列数、输出文件存在性；
5. 递归解析 `output_contract` 的必需文件名/顶层字段；缺失会留在 `contract_gaps`/`status: partial`，契约要求的等价文件名由 `contract_file_aliases` 明确记录；
6. 每个输出的 sha256/字节数与 manifest 一致（`verify --case` 可复验，并重新核对契约字段/文件）。

### 自动规则吸收与契约适配
- 字典条目中的 `unit`/`target_unit`/`missing_codes`/`min`/`max`/`lod`/`precision` 等，以及 `case.json`/规则文件中的结构化 unit/QC 规则，会进入 `draft-plan` 的字段定义（字段带 `RULE-AUTO`）。
- 只应用有具体字段名和值结构的规则；自由文本工单由 `workorder_rules.py` 保守解析，未支持/无法映射的条款进入 `unresolved`（不静默忽略）。
- 输出契约字段的常见别名自动补齐并记录在 `result.contract_field_aliases`；缺失的等价输出文件名会生成同内容副本并记录在 `result.contract_file_aliases`。无法推断的缺口不发明，保持 `partial` 并写入 `uncertainties`。

## 设计说明

### 不插补
缺失/无效值只被分类并置空；`audit.csv` 保留原值与 `missing_reason`，`_flags` 中标记 `missing:<reason>`/`invalid:<reason>`。真值 `0` 默认保留。缺失码区分 `empty`、`not_recorded`、`not_detected`、`below_lod`、`below_loq`、`sentinel_suspect` 等。

### 缺省安全策略
- 默认缺失码只应用于数值、日期、布尔、分类/单位/键等字段；**普通自由文本**（没有映射/允许集合）默认不应用 `ND` 等缺失码，避免把 `note` 里的 “not detected” 静默抹掉。
- 去重默认 `flag`（只分组），只有工单明确键与动作才 `drop`。
- 单位换算必须显式给出 `from/to`、`from_column`、`factor/factors` 或可由内置表唯一解析；内置表现由基准单位生成并断言（`µg/mL→mg/L=1`、`µg/L→mg/L=0.001` 等），未知单位保留原值并标记。
- 检出限只在字典/规则明确给出 `lod` 时应用；数值低于它标为缺失 `below_lod`，不猜阈值、不插补。
- 统计离群筛选永远只标记；QC 越界默认按无效值 `blank` 并保留审计（工单/字典明确 `flag`/`keep` 时保留并标记；`cap` 仅在明确要求时使用）。
- 区间值（如 1.2–1.4）不压成标量；± 不确定度保留中心值并标记，原文进审计。

### 可追溯性
每个动作有规则编号（`ENC-REPAIR`、`TXT-NORM`、`MISSING`、`CONVERT-UNIT`、`QC`、`DEDUPE`、`OUTLIER-SCREEN` 等）；字段可引用工单规则编号（`rule_refs`），`rules_applied.json` 汇总计数。原始输入文件的 sha256、编码诊断与分隔符、脚本 sha256、Python/平台、计划目录、运行时间均进入 `provenance`。

### 可扩展性
- 数据字典和结构化单位/QC 规则由 `draft-plan` 读取并生成字段骨架；`inspect` 递归发现候选表、内嵌 JSON 表、示例文件与结构化规则文件。`interface-example*`/示例文件绝不会被自动当正式数据。
- 不支持的转换（例如拆分区间为上下界、复杂派生列、跨表连接/合并）应在 plan 之外用一个小的案例适配器实现，读取 `result.json`/`audit.csv` 后仅追加必要字段和文件，再重跑 `apply`，不要手改内部计数使其“通过”。
- 单位表是普通 CSV，可增删；数据字典、缺失码表与计划均可另存为可读配置。
- 计划是显式 JSON：不用 Python 表达式/任意代码，便于评审与复跑。

## 限制与边界

- 不做 PDF/OCR 抽取；引擎处理“实际提供的表格”。需要从 PDF 取数时先另做抽取并保留页码证据。
- 多表自动对齐仅在工单/task 明确要求 merge/join 时触发；同构表 concat、互补表按共同主键 left join。无法推断连接键、外连接缺失、多行匹配等需人工审阅 `additional_sources`/`joins`；复杂多表适配器仍可作为案例扩展。
- xlsx：自动选择非空单元最多的数据 sheet（Notes/README 类命名降权）；自动/显式合并**两行**分组表头并前向填充合并单元格空位；日期单元格按 ISO 日期处理。仍需显式配置的边界：3 行及以上表头（`source.header_rows` 仅内置两行组合；可先在适配器合并）、多 sheet 自动纵向合并、旧 `.xls`、百分比格式单元格（按底层数值读取）、数据区合并单元格、图表/公式重算。
- long table 行级规则：自动识别 metric/analyte/pollutant/parameter 等选择列 + value/measurement/concentration 等数值列，支持工单 `For PM2.5 use 0-500 µg/m3`、结构化 `qc_rules`/`unit_rules` 与 `per_metric_rules` 的 metric 键控条目；也可在 plan 手工写 `row_rules`。非标准命名（无上述语义列名/多个数值列且无 value 类列）需手工指定 `row_rules.selector/default_field`；无法自动识别时条款会进入 unresolved。
- `±`/区间默认保留原文记法（`30 ± 0.6`、`20–25`）并随单位换算端点/中心；不自动拆成独立均值/SD/上下界列；需要拆列时用适配器或显式字段映射。仅保留中心值/区间置空的旧行为可用字段选项关闭。
- 字典/规则表支持 JSON/YAML/CSV/TSV/Markdown 管道表/XLSX；Markdown 仅解析管道表（不解析自由文本项目符号字典）；XLSX 字典默认选数据最多的 sheet，多 sheet 字典不自动合并。
- 不做插补、统计建模、假设检验、总体推断、因果判断、实验设计或出版级图表；这些属于题目范围之外。
- 数值/日期解析覆盖常见科研格式，但极端格式（自定义区间、非标准历法、时间区间）需显式适配器。
- `robust_z`/IQR 是诊断而非错误判定；小样本/偏态/删失数据下不可靠，必须结合 QC 与领域知识。
- 结果 JSON 的自哈希不在自身中记录；由 `verification.json` 记录 `result.json` 的 sha256。

## 版本与维护

- 版本：4.0.0（2026-12）。计划/结果格式版本见各 JSON 的 `schema_version`。
- v4.0.0 变更：output_contract 五形状（list/dict/plain/schema/file_map+fields/result 包装）与文件镜像、`change_log.jsonl`/`rules_manifest`/`.xlsx`/`rules.csv`；字典 `source_col`/`unit_col`/`valid_range`/`semantics`/`missing_sentinels`、Markdown/XLSX 字典与 QC 表、`per_metric_rules`/`per_metric_quality`；`±`/区间默认保留并仿射换算；功率与 °F/°C/K（78 单位/752 对）；单位列同步；长表离群按 metric 分组；`row_counts`/`cleaned_records`/`case_status` 等字段；新增 66 项 v4 回归。
- v3.0.0 变更：long table per-metric 行级 unit/QC/LOD（工单 + 结构化 + 手工 `row_rules`）；xlsx 自动数据 sheet、两行分组表头合并/前向填充、日期保留；输出契约 `.xlsx` 与 `rules.csv` 别名；宽表 `For PM2.5 ...` 对合并表头字段的作用域与数值字段过滤；新增 17 项 v3 回归。
- v2.0.0 变更：新增工单解释器（clause 级 disposition/unresolved）、多表 concat/join、SQLite、标题/空行/重复表头/脚注布局恢复、行内单位列换算、单位表扩展（71 单位/718 对）、缺失语义/前导零/日期补造/脚注上标/Na 分类等 cell 级护栏、更完整契约字段与严格文件别名、报告与最终 checks 同步、行过滤/精确去重/输出列/舍入/小数格式。保持 v1.1.0 全部已验证能力。
- v1.1.0 变更：修正单位表中两个错误换算；主表/字典选择排除 `case.json` 自身与 `interface-example`；修复内嵌字典崩溃；自动吸收结构化规则/外置规则文件；支持 `lod`、无 BOM UTF-16、表头编码修复、U+2212/NFKC 缺失码归一；递归契约字段/文件检查与显式别名；`verify` 重查契约。
- 维护要点：任何规则字段变更应同步更新 `SKILL.md`、`references/plan_schema.md` 和 `examples/`；修改引擎后重跑示例并确认 `verification_passed=true`。
- 外部来源：无（所有代码与示例为本作品原创；单位换算为公开 SI 定义的常用换算）。
