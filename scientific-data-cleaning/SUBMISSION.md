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

**入口**：`SKILL.md`；**引擎**：`scripts/science_clean.py`（v1.1.0，纯 Python 标准库；xlsx 用 openpyxl，YAML 规则文件用 PyYAML）。

### 工作流

1. `inspect` 读取 `/input/case.json`、实际输入文件、字典、规则文件和输出契约，写 `case_profile.json`；
2. `draft-plan` 生成可读的字段级 `plan.json`，自动合并数据字典和结构化 `unit_rules`/`qc_rules` 规则；
3. Agent 阅读 `/input/task.md` 和自由文本工单，补齐无法自动推断的动作（真实去重键、值映射、输出字段等）；
4. `apply` 生成清洗表、原始快照、逐单元格审计、变更记录、记录状态、字段级质量报告、`result.json` 和 `verification.json`；
5. `verify --case` 复查契约字段/文件、输出哈希和审计行数；失败即修正 plan 后重跑。

### 关键能力与 v1.1.0 加固

- **主表/字典选择**：不把 `case.json` 自身、dictionary/schema/workorder、`interface-example*` 或 `examples/` 示例文件当正式数据；优先 case 明确引用的文件或内嵌表，`inspect` 明确标记 `EXAMPLE`/`rule-file`/`metadata`；仍可显式 `--table` 覆盖。
- **规则吸收**：支持 `case.json` 内嵌字典、`unit_rules`/`qc_rules`/`metrics` 等结构化字段，也支持独立 JSON/YAML/CSV/TSV 规则文件；字段标记 `RULE-AUTO`。只应用能匹配已知字段且值结构明确的规则，不解析/臆造自由文本工单。
- **单位换算**：内置表由质量、体积、物质的量等 SI 基准定义生成并断言；修正旧版 `µg/mL→mg/L` 误为 0.001 的严重错误（正确为 1；`µg/L→mg/L` 为 0.001），共 324 条有序换算；工单显式因子优先，无法解析则保留原值并标记。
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

**适用与限制**：适用于结构化科研表格的缺失/异常/重复/格式/单位/质量报告与审计；不替代原始实验、不插补、不推断总体、不做统计建模/因果判断/实验设计。单次 `apply` 处理一个主表，多表/跨表连接需要案例适配器显式合并并保留来源与键证据；PDF/OCR 抽取不在引擎内。

## 好效果

**官方 3 个隐藏固定案例与平台对照结果当前不可见；本提交不声称、也不编造官方分数或基础 Agent 对照数值。** 平台将按要求在相同输入和工具条件下运行基础 Agent 与加载本 Skill 的 Agent；正式效果以平台记录为准。

本作品可复核的本地证据：

1. **离线自检**：`python3 -B tests/selftest.py`（合成数据，非官方案例）当前 **64/64 项断言通过**，覆盖示例文件不应被选为数据、内嵌字典、U+2212/真值 0/ND、正确单位换算、结构化/外置规则文件、LOD、无 BOM UTF-16、表头乱码、嵌套输出契约/文件别名以及随包示例与 auto 模式。
2. **随包合成示例**（`examples/`，已明确标注非正式案例结果）：11 行输入 → 10 行输出（按声明主键剔除 1 行）；7 个字段；缺失 3 单元；无效 1 单元；单位换算 1 单元；统计离群候选 2 单元（只标记）；QC 越界 1 单元（保留并标记）；`verification_passed=true`、`status=completed`。
3. **单位换算关键修复**：`µg/mL→mg/L` 现为 1（旧版曾误为 0.001）、`µg/L→mg/L` 为 0.001；内置 324 条有序换算由基准定义生成并断言，可在 `tests/selftest.py` 与 `examples/` 复跑。
4. **对照说明**：`auto` 是本 Skill 内部“不解析自由文本工单”的安全中间结果（固定 `partial`，不做主键去重/插补），不是基础 Agent 的替身；它说明为什么必须读取工单、写入 plan 后再交付最终结果。平台的基础 Agent/Skill Agent 对照由官方运行产生。

## 公开链接与提交

- `GITHUB_URL.txt` 第一行：<https://github.com/ACCESS-HH/skill/tree/main/scientific-data-cleaning>
- 仓库包含多个作品；本链接直接指向本题作品目录。
- 已在未登录 GitHub 的全新浏览器会话（独立 Edge 配置）中验证该目录可打开（HTTP 200），可见 `SKILL.md`、`README.md`、`SUBMISSION.md`、`scripts/science_clean.py` 等文件。
- 提交包只包含文本类 Skill 资源（含合成示例输出与自检脚本），不写入账号凭证、API Key 或平台 token。
