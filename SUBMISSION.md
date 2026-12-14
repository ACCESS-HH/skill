# 提交说明 — 统计分析与结果解读

## 好任务

科研数据最终要回答的是“有没有差异、差异多大、这个结论有多确定、能不能写进报告”，而不只是一串 p 值。现实中常见的问题是：缺失被当成 0、重复记录被当新样本、异常值被无说明删除、三组数据套两样本 t 检验、正态性和方差齐性从不检查、只报 p 不报效应量与置信区间、多重比较不校正，以及代码/软件版本不可复跑。

本题把三套公开科研数据（Concrete 1030、Iris 150 Bezdek 校正版、Wine 178）和实际 SQLite 数据库作为固定案例，要求的是可复核的分析结果和解释。值得做的原因是：正确选择方法、区分统计显著与实际意义、保留完整证据，能直接减少科研人员对分析结果的返工与误读；这不是“多写几行脚本”，而是把统计判断变成可检查的流程。

## 好作品

本提交提供一个可被 Agent 加载的 Skill（入口 `SKILL.md`），并带一个可执行的统计工作台 `scripts/stats_analysis.py`（pandas/numpy；SciPy 可选，无 SciPy 时使用内置分布与回退方法并标注）。

**工作流：**

1. `inspect` 读取 `/input/case.json`、`task.md`、数据字典、CSV/JSON/Excel/SQLite 结构，写 `case_profile.json`。
2. 按实际案例写 `analysis_plan.json`：数据来源、缺失/重复/异常策略、分析列表、方法、α、校正、输出契约。
3. `run` 执行描述统计、组间/配对比较、相关、回归、列联表；内置正态性/方差齐性检查、方法选择、效应量、95% CI、多重比较、图与审计。
4. `verify` 重新核对 p 范围、CI 覆盖、文件/哈希、契约字段/文件和报告一致性。

**支持：**

- `describe`：n、mean/SD/SE、mean 95% CI、median、Q1/Q3、IQR、min/max、skew、kurtosis；分组统计。
- `compare`：独立/配对；Student/Welch t、Mann-Whitney、ANOVA/Welch ANOVA、Kruskal-Wallis、paired t/Wilcoxon；Hedges' g、Cohen's dz、η²/ω²、ε²、rank-biserial 及 CI；事后 raw/调整 p。
- `correlate`：Pearson/Spearman、n、95% CI、raw/调整 p、两方法对照。
- `regress`：OLS、系数/标准化系数、t/p/95% CI、R²/adj R²、整体 F、VIF、Breusch-Pagan、残差正态、Cook's D，可选 HC3。
- `crosstab`：χ²、期望频数、Cramér's V、Fisher exact、OR/CI。

**安全边界：** 不插补缺失；默认不删除异常/重复，只标记并记录；假设不满足时使用 Welch/非参数并写进结果；秩亏/样本不足直接失败，不伪造数值；契约字段/文件不全或验证失败时状态只能 partial/failed。详细字段与解释规则见 `references/analysis_plan_schema.md`、`method_selection.md`、`reporting_checklist.md`。

## 好效果

**本环境没有官方 3 个隐藏案例的答案或官方评分，未声称任何正式分数。** 随包的公开 Iris 示例和合成测试是可复跑的实际证据；正式效果以平台在相同输入/工具条件下运行基础 Agent 与本 Skill 的对照为准。

### 实际运行证据

- 公开 Iris 示例：150 行，2 个分析，`status=completed`，`verification_passed=true`。
  - 正态性可接受，但 Levene/Brown-Forsythe 方差齐性 p≈3.1e-8，**不满足等方差 ANOVA 假设**；引擎选择 Welch ANOVA。
  - F≈1828.09，df=(2, 78.07)，p≈2.69e-66；η²≈0.9414（bootstrap 95% CI≈0.9291–0.9557）。
  - 三组 Welch 两两比较 + Holm 校正，报告 raw/调整 p 与 Hedges' g 的 95% CI。
  - 重复行（2 行/一对）仅标记未删除；sepal_width 的 4 个 IQR 异常点仅标记，未影响 petal_length 分析。
- 合成数据逐项通过：三组 ANOVA、相关（Pearson + Holm）、含分类预测变量的 OLS（R²≈0.932，HC3）、配对 t（Cohen's dz≈1.09，95% CI≈0.74–1.60）、列联表及实际 SQLite 查询；含故意注入未知分析类型的组合计划被正确标为 partial，验证不会假装完成。
- 这组结果说明该 Skill 相比“直接套 t/ANOVA”的关键增量：**假设检查驱动方法选择、效应量+CI 同步报告、多重比较校正、失败/不确定性显式记录、报告数字与输出同源。**

### 对照与边界

- 本提交无法运行官方“基础 Agent vs 加载 Skill”的隐藏对照，也不把内部测试冒充官方分数。
- `SUBMISSION.md`、示例和报告中都注明：示例不是正式案例，数据结果不能直接外推为总体结论。
- GitHub 公开链接：[https://github.com/ACCESS-HH/skill](https://github.com/ACCESS-HH/skill)。仓库根目录包含本次作品（入口 `SKILL.md`），未登录 GitHub 也可打开；`GITHUB_URL.txt` 已放在提交包根目录，第一行即该链接。
- 提交文件均为文本，不含账号密码、PAT 或 API Key。
