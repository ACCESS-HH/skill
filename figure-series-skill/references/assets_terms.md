# 素材复用、术语替换与内容保持

本文件说明“素材对应关系”“术语表”“原有内容保持”这三件事的机制和边界。

## 1. 素材映射（assets_map.json）

脚本接受常见的对象 → 素材写法：

```json
{
  "sample_tube": "assets/sample_tube.svg",
  "incubator": "assets/incubator.svg",
  "plate_reader": "assets/plate_reader.svg"
}
```

也接受对象值：

```json
{
  "sample_tube": {"path": "assets/sample_tube.svg"},
  "incubator": {"asset": "incubator.svg"}
}
```

或列表：

```json
[
  {"object": "sample_tube", "asset": "assets/sample_tube.svg"},
  {"object": "incubator", "asset": "assets/incubator.svg"}
]
```

也可接受按图/按素材嵌套的结构（如 `{"series_a": {"sample_tube": {"asset": "sample_tube.svg"}}}`）；
脚本会递归找到对象 → 素材映射，并用所有素材引用来做文件分类。

**素材可以放在系列图同一目录**。官方输入可能例如 `inputs/series/{sample_tube.svg,incubator.svg,
plate_reader.svg}` 与 `series_a.svg`、`series_b.svg` 并列。发现逻辑会优先把 stem 含 `series` 的 SVG 当作
系列图、将 `assets_map` 引用/映射到的 SVG 当作素材；`asset_files` 与 `series_paths` 是分开的。
如果自定义命名不符合这一约定，`case_profile.json.series_detection` 会给出分类依据，应在 plan 中显式
检查/调整，避免把素材当成需要统一的另一张图。

`assets_map.json` 的值按以下顺序解析：映射文件所在目录 → `case.json` 所在目录；如果只给文件名或
素材名，会再按 basename/stem 在发现的素材文件中匹配。`case_profile.json` 与 `asset_map.json` 会记录
解析后的真实路径、存在性和被哪些图使用（`used_in`）。

**素材身份必须真实**：使用案例给定素材 SVG，不要把自绘形状冒名顶替；不要把素材只登记在
`asset_map.json` 而不放进图稿（除非案例明确只是要求提供可用映射）。如果素材文件缺失，记录
`missing`，不要静默跳过。

## 2. 在已有图上复用素材（restyle + 替换）

### 2.1 自动匹配

`draft-plan` 在图稿条目上默认设置：

```json
"use_assets": "matching"
```

含义：对 `assets_map` 中每个素材键，在图中寻找 id/class/data-object 等与键匹配的对象；若存在则
用素材替换其“图形部分”，保留：

- 该对象组里的文字标签（`<text>`/`<tspan>`）；
- 对象组的位置/变换；
- 对象与箭头/其他对象的相对位置和方向；
- 原有的分组 id 与可编辑结构。

若希望只替换部分对象：

```json
"use_assets": ["sample_tube", "incubator"]
```

若不需要素材替换：

```json
"use_assets": false
```

**默认值需要审阅**：`matching` 是起点。任务若只是统一风格、不要求替换对象，请改为 `false`；
任务若要求“用给定素材替换某个特定对象”，请显式写 `replace_assets`，不要依赖名字恰好匹配。

### 2.2 显式映射

对象 id 与素材键不同时：

```json
{
  "id": "series_b",
  "mode": "restyle",
  "input": "inputs/series/series_b.svg",
  "replace_assets": {"old_object_id": "sample_tube"},
  "output_svg": "figures/series_b.svg"
}
```

也支持列表形式：

```json
"replace_assets": [
  {"object": "old_object_id", "asset": "sample_tube"}
]
```

`replace_objects` 是别名。

### 2.3 替换如何工作 / 边界

- 仅替换对象/分组中的图形叶子（`rect/circle/ellipse/line/polyline/polygon/path/image/use`），
  保留文本、标题与对象组内的非图形节点。
- 优先按 id/class/data-object 匹配（也解析 SVG `<style>` 中的 class 选择器）；如果对象组没有稳定
  id/class，则回退到“组内标签归一化后等于素材键”（如 `Sample Tube` ↔ `sample_tube`），选中最近的
  祖先组并为其补 `id`/`data-object`。替换记录的 `match` 字段会标明 `id_or_class` 或 `label_ancestor`，
  不要把 `bbox_unavailable` 或未匹配的对象当作已替换。
- 用图形叶子的近似包围盒定位嵌套素材 SVG；支持基本 `transform`（translate/scale/rotate/matrix/
  skew）；路径按贝塞尔/折线近似求包围盒。
- 素材会先去掉全画布背景矩形，再以嵌套 `<svg viewBox ... preserveAspectRatio="xMidYMid meet">`
  嵌入，因此**仍是矢量、可编辑**；素材内部 id 会加前缀避免同一页多次使用时冲突。
- 如果找不到稳定对象 id、没有可计算包围盒、或对象是非分组单形状且无法替换，会记录
  `bbox_unavailable`/缺失；此时不要假装已替换：改用 `compose` 或图像工具，并在结果中写明。
- 替换后标签/箭头会保持在原坐标；如果素材宽高比与旧对象差异大导致视觉空隙，优先保持原有内容
  与布局，必要时用 `compose` 重新编排新增图，或把对象/素材映射显式写清后让任务确认真实需求。

## 3. 用素材新增图（compose）

当任务要求新增一张图，或需要按指定对象/素材/顺序重排一张图时，用 `compose`。
如果输入中没有该新图文件、但 `output_contract.required_files` 要求它，`draft-plan` 会先加一个
`mode: "image"` 的必需新图占位（`auto_planned: true`）。能把新图用给定素材和指定顺序组成时，把该
占位替换为 `compose`；确实需要新绘制时，保留 `image` 并按 `references/image_model.md` 的请求文件
调用图像工具。不要静默删除必需的输出图。

`compose` 例子：

```json
{
  "id": "series_c",
  "mode": "compose",
  "title": "Lab workflow: sample preparation",
  "caption": "Series C — composed from the reusable asset relation",
  "layout": {
    "type": "row",
    "canvas": [1100, 640],
    "connect_sequence": true,
    "margin": 80,
    "gap": 90,
    "node_height": 260,
    "top": 180,
    "bottom": 110
  },
  "objects": [
    {"id": "sample_tube", "asset": "sample_tube", "label": "Sample Tube"},
    {"id": "incubator", "asset": "incubator", "label": "Incubator"},
    {"id": "plate_reader", "asset": "plate_reader", "label": "Microplate reader"}
  ],
  "output_svg": "figures/series_c.svg",
  "output_png": "figures/series_c.png"
}
```

- 标题/图注、对象、边、朝向与顺序都属于科学内容，必须来自任务描述，不得自行编造。
- 箭头：写了 `edges` 就按 `edges`；没有 `edges` 且 `connect_sequence: true` 时才按顺序连接。
  任务没有流程关系时不要加箭头。
- 标签：每个对象的 `label` 会作为 `<text>` 输出，可编辑；术语映射会应用。
- 素材：`asset` 可为素材键、文件名、路径；素材通过嵌套 SVG 嵌入，保持矢量可编辑。
- 对象数量：`objects` 数量就是图上的节点数；不要为了构图删减/重复对象，除非任务明确允许。
- 节点卡片：`box: true` 会在对象后加圆角卡片（适合无素材/文字节点）；有素材时默认不加。
- 画布方向：`row`（横向）、`column`（纵向）、`grid`（矩阵）。若任务指定左到右/上到下/
  面板顺序，用对应类型并保证 `objects` 顺序一致。

## 4. 术语表（terms.csv）

`terms.csv` 常见形式：

```csv
from,to,note
"PBS wash","PBS rinse","standardize wash terminology"
"Plate Reader","Microplate reader","canonical instrument name"
```

- 列名会识别 `from/source/old/incorrect/wrong/variant/term/before/...` 与
  `to/target/new/correct/canonical/replacement/after/...`；无表头时按前两列作为旧/新词。
- 若列名无法判断是替换表（例如更像是术语释义表），脚本不会盲改；此时在 plan 的 `terms_map`
  中显式给出 `{"旧词": "新词"}`，或让 Agent 逐条核对任务。
- 替换会应用到图稿中文本节点、`aria-label`/`data-label`/`title` 属性及 compose 生成的标签；
  不会改 `style`/`script` 内容。
- 记录在 `terms_applied.json` 的 `mapping` 与 `usage`（实际替换次数）。
- **语义保持**：术语替换要任务明确授权。不要为了让标签更短/更整齐而擅自改科学术语、单位、
  基因名、物种名、数字或符号；任务没有要求时 `terms.csv` 也不应被过度解释。
- 术语替换只是标签层改动，不改变对象/节点数量与布局方向；若新词更长造成重叠，优先调整
  `compose` 布局或适度加宽画布（需符合任务），不要删减内容。

## 5. 内容保持检查

`restyle` 图会记录 `content_preserved`：

- `texts_expected_after_terms`：输入文本应用 terms 映射后的期望值；
- `texts_after`：输出文本；
- `text_multiset_equal_after_terms`：多重集合是否一致；
- `viewBox_preserved`：画布 viewBox 是否保持；
- `content_ok`：以上两项是否同时通过。

`verify` 会把 `figure:<id>:content` 纳入检查。任何 `false` 都必须调查：是术语映射、标签拆分、
字体/转曲、或错误的文本替换；不要直接忽视。特别注意：

- 不要把科学文本转成路径/位图以“避免字体问题”——那会破坏可编辑性和术语可替换性；
- 标签所在的 `<tspan>` 拆分可能导致跨节点术语无法匹配，必要时在 plan 中调整或手工修复；
- 对象数量、箭头方向和画布朝向需通过视觉检查确认，脚本的文字/颜色检查不能替代。
