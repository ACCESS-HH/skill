# 提交说明 — 统计分析与结果解读（v1.1.0）

## 好任务

科研数据最终要回答的是“有没有差异、差异多大、这个结论有多确定、能不能写进报告”，而不只是一串 p 值。现实中常见的问题是：缺失被当成 0、重复记录被当新样本、异常值被无说明删除、三组数据套两样本 t 检验、正态性和方差齐性从不检查、只报 p 不报效应量与置信区间、多重比较不校正，以及代码/软件版本不可复跑。

本题把三套公开科研数据（Concrete 1030、Iris 150 Bezdek 校正版、Wine 178）和实际 SQLite 数据库作为固定案例，要求的是可复核的分析结果和解释。值得做的原因是：正确选择方法、区分统计显著与实际意义、保留完整证据，能直接减少科研人员对分析结果的返工与误读；这不是“多写几行脚本”，而是把统计判断变成可检查的流程。

## 好作品

本提交提供一个可被 Agent 加载的 Skill（入口 `SKILL.md`），以及一个可执行的统计工作台 `scripts/stats_analysis.py`（pandas/numpy；SciPy 可选，无 SciPy 时使用内置分布与明确标注的回退）。

**工作流：**

1. `inspect` 读取 `/input/case.json`、`task.md`、数据字典、CSV/JSON/Excel/SQLite 结构，写 `case_profile.json`；标出接口示例/元数据/被题面引用的来源，并给出 `recommended_source`。
2. 按实际案例写 `analysis_plan.json`：真实数据来源、缺失/重复/异常策略、分析列表、方法、α、校正、单位、case 级解释和输出契约。
3. `run` 执行描述统计、组间/配对比较、相关、回归、列联表；内置正态性/方差齐性检查、方法选择、效应量、95% CI、多重比较、图与审计。
4. `verify` 重新核对 p 范围、CI 覆盖、文件/哈希、契约字段/文件、契约文件别名和篡改。

**v1.1.0 的主要改进：**

- **来源安全**：`synthetic-public-interface` 等接口示例、元数据文件不会被自动推荐为案例数据；真实 CSV/JSON/SQLite 由题面引用和被引用标记优先。
- **契约完整性与适配**：递归提取必需字段/文件；支持独立 JSON 契约（`output_contract_path` 或自动识别唯一的 `*contract*.json`）；对 `cleaned.csv`、`assumptions.csv`、`stats.csv`、`descriptives.csv` 等明显同义文件名生成显式副本并记录哈希；`verify` 重查字段/文件/别名。
- **描述统计完整**：新增 `descriptive_statistics.csv`（总体与分组的 n、均值、SD、SE、均值 CI、中位数、Q1/Q3/IQR、极值、偏度、峰度、单位）；报告逐组展示。
- **效应量与 CI 更完整**：补充 Mann-Whitney rank-biserial、matched-pairs Wilcoxon rank-biserial、Kruskal-Wallis ε²、Cramér's V 的固定 seed bootstrap 95% CI；非参数中位数差也给出 CI。
- **解释接口**：plan 可用 `units`、`analyst_notes` 与 analysis 级 `interpretation_note` 写入单位和 case 级实际意义，同时保留自动统计结果与分析师注记的边界。
- **随包自检**：`tests/selftest.py` 以合成数据实际覆盖运行/验证、契约别名、描述统计表、非参数 CI、SQLite、接口示例过滤、来源推荐和篡改复核。

**支持：**

- `describe`：n、mean/SD/SE、mean 95% CI、median、Q1/Q3、IQR、min/max、skew、kurtosis；分组 numeric 与 categorical 统计。
- `compare`：独立/配对；Student/Welch t、Mann-Whitney、ANOVA/Welch ANOVA、Kruskal-Wallis、paired t/Wilcoxon；Hedges' g、Cohen's dz、η²、ω²、ε²、rank-biserial、matched-pairs rank-biserial 及 CI；事后 raw/调整 p、效应量与估计值 CI。
- `correlate`：Pearson/Spearman、n、95% CI、raw/调整 p、两方法对照。
- `regress`：OLS、系数/标准化系数、t/p/95% CI、R²/adj R²、整体 F、VIF、Breusch-Pagan、残差正态、Cook's D，可选 HC3。
- `crosstab`：χ²、期望频数、Cramér's V + bootstrap CI、Fisher exact、OR/CI。

**安全边界：** 不插补缺失；默认不删除异常/重复，只标记并记录；假设不满足时使用 Welch/非参数并写进结果；秩亏/样本不足直接失败，不伪造数值；契约字段/文件不全或验证失败时状态只能 partial/failed。引擎不实现 Tukey/Games-Howell/Dunn 事后校正，若题面明确要求，Agent 需在引擎外补算并说明。详细字段与解释规则见 `references/analysis_plan_schema.md`、`method_selection.md`、`reporting_checklist.md`。

## 好效果

**本环境没有官方 3 个隐藏案例的答案或官方评分，未声称任何正式分数。** 以下均为本地可复跑的公开数据/合成数据证据，以及独立统计库复算，不等于官方基础 Agent 对照或官方评分。

### 实际运行证据

- **随包自检**：`python3 tests/selftest.py` → **26/26 通过**；覆盖契约别名、外部 `output-contract.json` 自动识别、描述统计表、非参数 CI、SQLite、来源推荐和 `verify` 篡改检测。
- **公开 Iris 示例**（包内 `examples/`，150 行，2 个分析）：`status=completed`，`verification_passed=true`。
  - 正态性可接受，但 Levene/Brown-Forsythe 方差齐性 p≈3.1e-8，选择 **Welch ANOVA**；F≈1828.09，df=(2, 78.07)，p≈2.69e-66；η²≈0.9414（bootstrap 95% CI≈0.9291–0.9557）。
  - 三组 Welch 两两比较 + Holm 校正；重复行（2 行/一对）仅标记未删除；sepal_width 的 4 个 IQR 异常点仅标记。
  - 示例的 `descriptive_statistics.csv` 和报告现已逐组显示 n、均值、SD、分位数、均值 CI、偏度/峰度及单位；单位/实践含义演示写入 `plan.units`/`analyst_notes`。
- **公开 Concrete 本地冒烟**（本地 UCI 1030 行副本，不随包提交）：8 个混合/龄期变量 OLS 预测强度，R²=0.61546，adj R²=0.61245，F(8,1021)=204.269，p≈6.76e-206；与 NumPy 直接最小二乘复算的系数最大差≈1.0e-10、SE 最大差≈1.4e-17。
- **公开 Wine 本地冒烟**（178 行）：按 cultivar 比较 alcohol，ANOVA F(2,175)=135.078，p≈3.32e-36，η²=0.6069（bootstrap 95% CI 0.5272–0.6920）；与 SciPy `f_oneway` 一致。
- **SQLite 本地冒烟**：从 SQLite 查询 Wine 并做 cultivar × alcohol band 列联表，χ²=124.441，df=4，p≈6.01e-26，Cramér's V=0.5912（bootstrap 95% CI 0.5228–0.6681）；与 SciPy 独立卡方结果一致。
- **非参数/配对/契约测试**：Kruskal-Wallis（Iris ε²≈0.8752，bootstrap CI≈0.8566–0.8891）、Mann-Whitney rank-biserial CI、matched-pairs Wilcoxon CI、列联表 Cramér's V CI 均实际运行通过；`cleaned.csv`/`stats.csv` 合同别名与篡改复核通过。
- 这说明相对“直接套 t/ANOVA”的增量：**假设检查驱动方法选择、效应量+CI 同步（含非参数与分类）、多重比较校正、失败/不确定性显式记录、来源与契约可追溯、报告数字与输出同源。**

### 对照与边界

- 本提交无法运行官方“基础 Agent vs 加载 Skill”的隐藏对照，也不把内部测试、SciPy/NumPy 复算或本地公开数据测试冒充官方分数。
- `SUBMISSION.md`、示例和报告中均注明：示例不是正式案例，数据结果不能直接外推为总体结论；本地 UCI 冒烟数据不放入提交 Skill。
- GitHub 公开链接：[https://github.com/ACCESS-HH/skill/tree/main/statistical-analysis-skill](https://github.com/ACCESS-HH/skill/tree/main/statistical-analysis-skill)。仓库包含多个作品，本链接直接指向本题作品目录；目录根含 `SKILL.md`。`GITHUB_URL.txt` 第一行即该链接。已在未登录 GitHub 的全新浏览器会话（独立 Edge 配置）中验证该目录可打开（HTTP 200），可见 `SKILL.md`、`README.md`、`SUBMISSION.md`、`scripts/stats_analysis.py` 等文件。
- 提交文件均为文本，不含账号密码、PAT 或 API Key。
