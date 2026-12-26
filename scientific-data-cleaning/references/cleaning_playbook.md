# 清洗 Playbook：从工单到可核对结果

## 0. 先回答“字段在物理/实验上是什么意思”

清洗不是把异常值变“好看”。先确认每个字段的语义、单位、测量对象、缺失的生成机制和允许的取值。一个 `-999` 可能是仪器缺失码，也可能是温度等物理量；一个高值可能是真实极端观测，也可能是加样/换算错误。**没有来源依据时，只标记，不改变结论。**

## 1. 解码与结构故障

- **先看字节再判编码。** `inspect` 会尝试 UTF-8/BOM、无 BOM 的 UTF-16（NUL 位置启发式）、GB18030/Big5、CP1252 等并报告胜出者与替换字符数。若工单/字典给出字符集，优先使用显式 `encoding`。
- **示例不是正式数据。** 运行环境可能提供 `interface-example*` 或 `examples/` 资源；`inspect`/`draft-plan` 会标记并排除它们，除非你显式 `--table`。不要清洗示例来冒充正式案例。
- **表头也要修复。** 双重编码/乱码表头会先按同一 `ENC-REPAIR` 规则修复后再与字典匹配；原始表头仍保存在 `raw_snapshot.csv` 的原始列中，修复动作记录在质量报告的 table issues。`case.json` 自身不会被当数据表。
- **典型故障**：UTF-8 被当成 CP1252 解码出现 `Ã©`/`â€“`/`Â±`（工具在 marker 数下降时修复并记 `ENC-REPAIR`）；分号/制表符替代逗号；表头前有说明行；重复列名；行尾/行中空行；数字中含 NBSP 或全角字符。
- **不要用“替换字符”掩盖失败的解码。** 如果 `inspect` 显示 `replacement_chars` > 0，人工确认或换 encoding 后重跑。
- **表头是缩写/乱码时**用数据字典映射，不要直接把 `sample_id` 等词生硬替换进正文。字典字段名与实际表头不一致时，`draft-plan` 会保留未匹配项；请修正 `columns[].source`。

## 2. 缺失、检出限与真值 0

| 原始写法举例 | 建议 reason | 说明 |
|---|---|---|
| 空、空白、`NA`、`N/A`、`null` | `empty` / `not_recorded` | 录入缺失；不要填 0 |
| `ND`、`not detected`、`n.d.` | `not_detected` | 未检测；清洗值为空，保留原始 token |
| `BDL`、`<LOD`、`<0.05`、`trace` | `below_lod` | 低于检出限；不要当 0 或取中点 |
| `BLQ`、`<LOQ` | `below_loq` | 低于定量限 |
| `-999`、`-9999` 等哨兵（含 U+2212 `−999`） | `sentinel_suspect` | 需字典/工单确认；默认引擎会标缺失并在审计保留 |
| `0` | 有效值 | 除非字典明确声明“0=未测”，否则保留 |
| 字典/规则给出的 `lod` 阈值 | `below_lod` | 数值严格小于 `lod` 时按低于检出限判缺失；原始数值保留在审计 |
| `1.23 ± 0.05` | 有效中心值 + `uncertainty_present` | 原始 text 保留在审计；不要把区间压成标量 |
| `1.2–1.4` | `interval_not_scalar` | 数值字段不自动取均值；按工单拆上下界或保持文本 |

**原则**：缺失/低于检出限/无效值均不做插补；清洗表留空，`audit.csv` 保留原值、reason、规则。下游统计应先读取 `_flags`/`audit.csv` 决定怎么处理删失。

## 3. 数值与格式

- 支持科学计数法、Unicode 负号/全角数字、千分位与小数逗号、括号负值、尾随星号脚注、嵌入常见单位（如 `1.2 mg/L`，记 `unit_embedded_in_value`）。
- **小数/千分位歧义**（`1,234` 既可能 1.234 也可能 1234）：默认启发式规则会猜测并把 `decimal_separator_assumed`/`thousands_separator_assumed` 写入 flags。只要工单/字典能判定，就应在 `parse.decimal_sep` / `parse.thousands_sep` 显式指定，然后核对 flags 是否消失。
- **有效位**：引擎用 Decimal，不做二进制浮点转换；显示时保留原始有效位（`1.200` 仍是 `1.200`）。只有工单明确要求四舍五入时才设 `precision`。
- **换单位**：保留原值与换算路径（原单位、目标单位、factor、offset、规则编号）。不要因为数值相同而删除单位信息。统一单位列常通过 `constant` 目标单位列实现。
- **日期**：ISO 优先；`day_first` 不确定时不要随意假定。结果为 ISO 字符串，原始值在审计。带时区的时间按工单时区转换；无时区时间不擅自加减时区。

## 4. 重复记录：主键优先，而非“看起来像”

- **先定义真实主键**：样品/受试者/时间/分析物/批次/处理/重复号。把“批次”“重复测量”错误排除在键外，会把真正的高值/离群点删掉。
- 规范化键时消除大小写、首尾/内部多余空白、Unicode 兼容差异；不要把整行哈希当主键。单位换算后的目标单位字段（常为常量）也应进入键。
- `action:"flag"` 是默认安全动作；只有工单明确要求合并/剔除且键完整时才用 `action:"drop"`。
- 保留/剔除规则必须确定（first/last/best），并在 `changes.csv` 中留下每组的 keeper/dropped 依据。`record_status.csv` 可查每行是否在清洗表中。
- 整行完全相同的记录会单独标为 `exact_duplicate_candidate`，但不自动删除；重复测量可以是合法重复。

## 5. QC 边界与统计离群

- 物理/QC 边界来自字典、仪器规格、工单或领域规则。`qc.on_violation` 默认 `blank`（置空但保留原值与审计）；工单/规则明确 `flag`/`keep` 时用 `keep`；`cap` 仅在明确要求时使用。统计离群始终只标记。
- 统计筛选（robust z、IQR）只回答“在给定样本里这个值离群”，不回答“这个值是错误”。在 n 小、偏态、删失多时尤其不可靠；必须报告方法、阈值和 `min_n`，且不删除。
- 分组统计要按基质/指标/仪器批次分组；不要把不同量纲混在同一组算 MAD。
- 报告同时给出 QC 标记数与统计筛选标记数，并说明二者不可互相替代。

## 6. 报告一致性的机械核对

以下检查应全部由程序/文件复核，不靠目测：

1. `rows_in = rows_out + rows_excluded`；
2. 每个字段 `valid + missing + invalid + qc_blank = rows_in`；
3. `audit.csv` 数据行数 = `rows_in × fields`（常量字段也占一行）；
4. 所有 `missing`/`invalid`/`qc_violation` 的清洗值为空——验证没有插补；
5. `quality_report.json` 的计数与 `result.json.summary`、`issue_counts.csv` 一致；
6. `outputs` 清单中每个文件的 sha256/字节数与磁盘一致；`verification.json` 记录 `result.json` 的 sha256；
7. `output_contract` 要求的每个文件存在，每个必需字段存在且非空；若有未解决字段，`status` 必须是 `partial`，并在 `uncertainties` 写明。

## 7. 常见失败（逐项拦截）

- 把 `ND` 和 `0` 混为一谈；把缺失填成均值/0；把 `<LOD` 当 0。
- 只删整行重复，忽略大小写/空白/单位写法导致的近似重复；或把不同批次的相似样品当重复删除。
- 单位换算丢了原单位/系数；同一列混合单位却没按行判断。
- 把日期转成文本后丢失 ISO 形式；用科学计数法时损失有效位。
- 把统计离群当错误值直接删除/盖帽；把 QC 越界当缺失插补。
- 报告数字是手写的，和输出表对不上；输出契约缺字段/文件但仍宣称完成。
- 把 `source_unit_unknown` 猜成某个“最常见单位”，或在无依据时编造单位系数。

## 8. 第一次接手一个案例的 15 分钟路径

1. `inspect` 看实际文件/编码/表候选与 EXAMPLE/rule-file 标记，记录 `case_id` 和 `output_contract`；
2. 读 `task.md` 和 workorder，把每一条编号（W1、W2…）记在纸上；
3. `draft-plan`：自动读取字典、结构化 unit_rules/qc_rules/规则文件并合并；对照实际表头修正 `source`，确认 source 不是示例；类型/单位/边界按字典填；
4. 把 W 条款映射到 plan（去重键、换算系数、缺失码、QC 策略、输出字段/额外文件）；已自动合并的字段核对即可，不要重复或覆盖冲突；
5. `apply`，读 `verification.json`；
6. 若有失败：先修 plan 再重跑；不要手工改 `result.json` 掩盖失败；
7. 若输出契约要求额外字段/文件，补进 `result_extra`/输出目录并重跑，让验证同步；
8. 最后汇报时引用 `result.json` 的数字与 `uncertainties`，说明未解决项。

## 9. v3.0.0 专用检查清单

- **long table（metric + value）**：先确认选择列（metric/analyte/pollutant/parameter）与数值列（value/concentration/...）；看 `draft-plan` 的 `row_rules` 是否包含每个 metric 的 unit/QC/LOD；看 `audit.csv` 的 `rule_refs` 是否有 `ROW-RULE`，并确认每行 QC 使用的是该行 metric 的边界。
- **宽表 + 合并表头**：确认 xlsx 选中了正确 sheet（`result.table.sheet`），合并表头变成 `PM2.5 | µg/m3` 这类列名；工单 `For PM2.5 ...` 应落到数值列而不是 `qc_flag`/字符串列；检查 `table.issues` 是否记录 `combined_header_rows`。
- **xlsx 契约**：若 `output_contract` 要求 `cleaned.xlsx`/`rules.csv`，检查 `contract_file_aliases` 与文件内容；`rules.csv` 来自 `rules_applied.json.generated_rules`，不是空壳。
- **未解决项**：`workorder_interpretation.unresolved` 为空才考虑 `complete`；若存在 `for <metric>` 无法匹配 selector/数值列、3+ 行表头、多 sheet 合并等，保持 `partial` 并在汇报中说明。
- **不要**把 long table 的 metric 边界误套全表；不要因为 `qc_flag` 等字符串列也含 metric 名就把它当数值目标。
