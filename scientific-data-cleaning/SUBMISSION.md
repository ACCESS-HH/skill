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

**入口**：`SKILL.md`；**引擎**：`scripts/science_clean.py` + `scripts/workorder_rules.py`（v2.0.0，纯 Python 标准库；xlsx 用 openpyxl，YAML 规则文件用 PyYAML）。

### 工作流

1. `inspect` 读取 `/input/case.json`、实际输入文件、字典、规则文件和输出契约，写 `case_profile.json`；
2. `draft-plan` 生成可读的字段级 `plan.json`，自动合并数据字典和结构化 `unit_rules`/`qc_rules` 规则；
3. Agent 阅读 `/input/task.md` 和自由文本工单，补齐无法自动推断的动作（真实去重键、值映射、输出字段等）；
4. `apply` 生成清洗表、原始快照、逐单元格审计、变更记录、记录状态、字段级质量报告、`result.json` 和 `verification.json`；
5. `verify --case` 复查契约字段/文件、输出哈希和审计行数；失败即修正 plan 后重跑。

### 关键能力与 v2.0.0 加固

- **显式自由文本工单解释**（新增）：`scripts/workorder_rules.py` 把工单条款保守转为可审计规则：单位/行内单位列、精确去重、主键去重（first/last/best）、QC 边界与 blank/cap、LOD、行过滤、输出列/顺序、舍入/小数/千分位、canonical unit、per-field 缺失码。每条 clause 都有处置记录；无法自动执行的进入 `workorder_interpretation.unresolved`，`auto` 不会在存在 unresolved 时假报 `completed`。
- **跨表对齐**（新增）：工单/task 明确要求 merge/join/combine/align 时，自动发现副表并写入 `additional_sources`：同构表按行 concat，互补表按共同主键 left join；支持手工 `on`/`how`/`suffix`、来源表/来源行/join 证据。`metadata.csv` 等显式副表可被识别；无法推断连接键时进入 unresolved。
- **输入与布局**（新增）：SQLite 输入（`source.table`）；标题行/前导空行/重复表头/空行/脚注行识别并记录 `table.issues`；无 BOM UTF-16/乱码/编码修复保留。xlsx 需 openpyxl；多行表头/多 sheet 合并留待显式配置。
- **单位/QC 尺度**（新增/强化）：单位表扩至 71 单位/718 条有序换算（`µg/m3`、`mg/kg`、`ppm/ppb`、`mmHg` 等）；支持行内单位列逐行换算；QC/LOD 声明单位会先换算到目标尺度；含表头单位（`Value (µg/mL)`、`PM2.5 (µg/m³)`）的字典/规则匹配；`allowed` 数值按 Decimal 比较；identity 转换短路。
- **报告/契约**（新增/强化）：新增 `cleaned_columns`、`methodology`、`audit_trail`、`duplicate_records`、`unit_conversions`、`quality_checks`、`source_files` 等常用字段；严格文件别名不再把未知 CSV 静默复制成 cleaned 表；`quality_report.md` 在最终 checks 后重写，补齐 duplicate/outlier 节并消除检查数不一致；离群计数按唯一单元格统计。
- **cell 级护栏**（新增）：缺失感知类型推断（数值列缺很多仍可判 number）、key/code 保留前导零、不补造日期/时间、脚注上标（`12.3¹`、`ND*`、`<0.05†`）识别、`<DL/<MDL/N/A/N-D` 等缺失码、标题/脚注行与 `Na`（钠）分类保留；区间/科学计数/近似值处理。
- **主表/字典选择**：不把 `case.json` 自身、dictionary/schema/workorder、`interface-example*` 或 `examples/` 示例文件当正式数据；优先 case 明确引用的文件或内嵌表，`inspect` 明确标记 `EXAMPLE`/`rule-file`/`metadata`；仍可显式 `--table` 覆盖。
- **规则吸收**：支持 `case.json` 内嵌字典、`unit_rules`/`qc_rules`/`metrics` 等结构化字段，也支持独立 JSON/YAML/CSV/TSV 规则文件；字段标记 `RULE-AUTO`。只应用能匹配已知字段且值结构明确的规则，不解析/臆造自由文本工单。
- **单位换算**：内置表由质量、体积、物质的量、质量分数等基准定义生成并断言；修正旧版 `µg/mL→mg/L` 误为 0.001 的严重错误（正确为 1；`µg/L→mg/L` 为 0.001），现覆盖 71 个单位、718 条有序换算（含 `µg/m3`、`mg/kg`、`ppm/ppb` 等）；工单显式因子优先，无法解析则保留原值并标记。
- **缺失/编码/格式**：默认缺失码含 `ND`、`NA`、`n.a.`、`not measured`、`BDL`、`<LOD`、`-999` 等；判缺失前做 NFKC 与 U+2212 负号归一；无 BOM UTF-16 自动识别；表头/单元格双重编码乱码修复；小数逗号/科学计数法用 Decimal 解析且不丢有效位。
- **安全边界**：绝不插补缺失/无效源值；真值 0 默认保留；QC 越界默认只标记，仅工单明确要求才 `blank`/`cap`；统计离群只标记；去重只有真实主键和动作才执行；字典/规则给出 `lod` 时才按检出限判缺失；原始值与每次动作都在 `audit.csv`/`raw_snapshot.csv`。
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

**适用与限制**：适用于结构化科研表格的缺失/异常/重复/格式/单位/质量报告与审计；不替代原始实验、不插补、不推断总体、不做统计建模/因果判断/实验设计。多表在工单明确要求合并时自动 concat/join；否则需显式配置 `additional_sources`。xlsx 需 openpyxl 且当前只读指定/首个 sheet；多行表头、合并单元格、多 sheet 自动对齐、PDF/OCR 抽取和按 metric 值分组的行级规则不在内置范围，遇到时会在 unresolved/uncertainties 如实报告；复杂案例可用适配器扩展。

## 好效果

**官方 3 个隐藏固定案例与平台对照结果当前不可见；本提交不声称、也不编造官方分数或基础 Agent 对照数值。** 平台将按要求在相同输入和工具条件下运行基础 Agent 与加载本 Skill 的 Agent；正式效果以平台记录为准。

本作品可复核的本地证据：

1. **离线自检**：`python3 -B tests/selftest.py`（合成数据，非官方案例）当前 **68/68 项断言通过**；`python3 -B tests/test_v2_features.py` 另有 **23/23 项** v2 回归（工单解释、行内单位列、精确/主键去重、canonical unit、多表 concat+join、SQLite、标题/空行/重复表头/脚注恢复）。均非官方评分证据。
2. **随包合成示例**（`examples/`，已明确标注非正式案例结果）：11 行输入 → 10 行输出（按声明主键剔除 1 行）；7 个字段；缺失 3 单元；无效 1 单元；单位换算 1 单元；统计离群候选 2 单元（只标记）；QC 越界 1 单元（保留并标记）；`verification_passed=true`、`status=completed`。`auto` 走同一工单解释器，可得相同 11→10 行、7 字段结果。
3. **单位换算关键修复**：`µg/mL→mg/L` 现为 1（旧版曾误为 0.001）、`µg/L→mg/L` 为 0.001；单位表扩展为 71 单位/718 条有序换算并由基准定义生成与断言，可在 `tests/selftest.py` 与 `examples/` 复跑。
4. **工单解释证据**：随包示例的 `workorder.md` 通过 `workorder_rules.py` 解析出 1 条单位换算、1 条 canonical unit、1 条主键去重（sample_id+analyte+unit+date）、1 条 QC 范围与 outlier flag；`workorder_interpretation` 保留逐条 clause、来源与 unresolved。对于 `Clean sheet`/多行表头/按 metric 值行级规则等尚未自动化的条款，会明确进入 unresolved，而不是假报 `completed`。
5. **对照说明**：`auto` 现在是“字典/结构化规则 + 显式工单解释器”的一次运行路径；仅在条款全部处理、契约满足且验证通过时为 `completed`，否则 `partial`。平台的基础 Agent/Skill Agent 对照由官方运行产生，本提交不声称/不编造官方分数。

## 公开链接与提交

- `GITHUB_URL.txt` 第一行：<https://github.com/ACCESS-HH/skill/tree/main/scientific-data-cleaning>
- 仓库包含多个作品；本链接直接指向本题作品目录。
- 已在未登录 GitHub 的全新浏览器会话（独立 Edge 配置）中验证该目录可打开（HTTP 200），可见 `SKILL.md`、`README.md`、`SUBMISSION.md`、`scripts/science_clean.py` 等文件。
- 提交包只包含文本类 Skill 资源（含合成示例输出与自检脚本），不写入账号凭证、API Key 或平台 token。
