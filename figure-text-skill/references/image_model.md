# 位图/PDF 的 image-model 工作流

适用：输入是 PNG/JPEG/WebP/PDF，或 SVG 的文字已经转成路径、没有可编辑 `<text>`。这类图不能用
本 Skill 的 SVG 矢量路径可靠改字，必须真正调用运行时提供的**生图/图像编辑模型**（image
generation or image-editing tool）。

> 对 SVG 输入仍可优先用矢量路径；本文件不要求对可编辑 SVG 使用图像模型。若案例明确要求
> 用生图模型产出某张新图，也按本文件流程走。不要用纯文本的“重画一张类似图”代替编辑原图。

## 1. 生成请求

1. `inspect`、`draft-plan`，确认哪个 figure 是位图/外部图、目标语言、目标标签表、字体要求。
2. 先运行一次 `apply`。对未提供 `edited_image` 的外部图，脚本会写：
   - `image_edit_requests.json`：每张图一条请求（source_image、target_language、output_png/
     output_pdf、prompt）。
   - 输出状态为 `partial`，label_check 对未核对的外部图为失败/待核对；这是**中间态**。
3. 读取 prompt，并把原图一并传给图像模型。prompt 由脚本根据标签表生成；也可以把
   **原图** + 下列模板发给模型。

```text
Edit the scientific figure using the attached source image as the strict visual reference.
Replace ONLY the listed text labels. Preserve every other object, color, arrow, line, panel,
symbol, legend, layout, and scientific relationship unchanged.
Do not add, remove, or reinterpret any scientific content. Do not introduce any watermark or
extra language version not requested.
Requested label language version: <en|zh|bilingual>.
...
1. Current: <current text>
   New: <exact target, with separate zh/en lines if bilingual>
...
Use clear, readable typography with sufficient spacing and no overlap/occlusion.
Keep labels inside the figure. Return a high-resolution image matching the original canvas
and aspect ratio exactly.
```

- 如果案例要求字体 family/size：在 prompt 中写明，并要求模型尽量遵循；模型无法精确字体时，
  在核对时判断是否仍可接受、是否需重试/后期处理。
- 标签位置/bbox 可作为定位提示；不要把旧标签位置当成新标签必须精确到像素的硬约束。
- 需要多处修改时，优先让模型一次只改**列出的目标标签**；不要把没列出的标签翻译/重排。
- 图像内文字较小或密集时，考虑先放大/裁剪目标区域编辑再合成，或分区域重试；不要直接
  让模型重画整图。

## 2. 生成后必须做的视觉核对

不能只“保存即完成”。对模型输出与原图逐项比较：

### 目标标签

- [ ] 每个目标标签的拼写、大小写、数字、单位、µ/μ、°C、±、×、上下标、百分号、科学符号与原表
      完全一致；
- [ ] 中文/英文版本严格符合要求；single-language 版本没有残留另一种语言；bilingual 两行都在；
- [ ] 文字顺序、行数、换行、字号和位置合理；未遮挡对象、未重叠、未截断、未越界；
- [ ] 没有新增的标签、水印、说明、翻译或未要求的语言版本；
- [ ] 没有被模型“顺手”改写/删掉科学限定语、单位或数字。

### 非目标图形/关系

- [ ] 所有非目标图形、图标、对象数量、颜色、箭头/线方向、连接关系、图例、坐标轴、面板和布局
      与原图一致；
- [ ] 原图上的非目标文字没有被改写/翻译；
- [ ] 图像尺寸/宽高比/清晰度符合要求，整体构图未变；
- [ ] 背景/边框/科研图形没有被重绘或涂抹；
- [ ] 模型没有添加版权/水印/伪文字。

### 不合格怎么办

- 发现错误文字：不要标记完成；调整 prompt 强调精确文本/限制修改范围，重试。
- 发现非目标图形改变：缩小编辑范围（如区域重绘/遮罩），或回到矢量重建（若是 SVG 可用矢量层锁定）。
- 字体/符号缺失：换用环境可用字体、后处理字体或重新生成；记录限制。
- 图像尺寸/宽高比改变：要求模型按原尺寸输出或后期缩放；如果重采样会影响精度，记录限制。
- 模型无法给出可编辑 SVG/PDF 而案例要求该格式：按 output_contract 处理；不能伪造成矢量；
  在 `limitations` 写明实际生成方式。

## 3. 写回 plan 并重跑

将核对通过的模型输出保存到稳定路径，例如：

```text
/app/work/edited/<figure_id>.png
```

在 plan 的对应 figure 中添加：

```json
{
  "id": "figure",
  "mode": "external",
  "source_image": "/input/figure.png",
  "output_png": "figures/figure_bilingual.png",
  "edited_image": "/app/work/edited/figure.png",
  "visual_verified": true,
  "target_language": "bilingual"
}
```

- `visual_verified: true` 是 Agent 在**实际目视核对后**的声明；不要提前设置。
- 重跑 `apply`。脚本会：
  - 复制/转换 `edited_image` 到输出路径；
  - 对位图输出生成 label_check 记录，`verification_method: "agent_visual_check"`，并记录
    `text_source`；对编辑后的 SVG 则尝试按文本元素核对；
  - 删除旧的 `image_edit_requests.json`（若本次已不需要）；
  - 更新 result.json/verification.json。
- 再运行 `verify` 并再次打开最终图确认。若发现模型额外改动，重复“重试 → 核对 → apply”流程。

## 4. 多个语言版本 / 多张图

- 同一张位图如果案例要求英文版和中文版两个独立文件：两个 figure 条目分别设
  `target_language` 和输出名；不要只用一个双语图代替两个单语版本。
- 多张图：每张图单独请求、核对；不要把所有标签拼在一张图里重画。
- 模型输出如果命名/尺寸/格式不一致，按合同在 plan 中设 `output_png`/`output_pdf`；转换方法
  写入 result 的限制。
- 如果合同要求 PDF/SVG 而模型只返回 PNG，可用运行时工具转换/包装，但必须核对最终文件；
  不把“位图嵌入 SVG”说成“可编辑矢量文本”。

## 5. 不可用或失败时

- 如果运行时没有可用的生图/图像编辑工具：明确向用户/环境报告，不得编造编辑后图片或
  `visual_verified: true`；不要在 result 中声称完成了模型路线。
- 如果模型多次失败：保留最佳候选/原图，说明失败类型；不要伪造标签核对通过。
- 不调用外部 API、不写入任何 API Key/token；仅使用运行环境提供的工具。

## 6. 核对记录

`image_edit_requests.json` 是可复用的请求记录；`result.json` 中会保留：
`image_model.requests_file`（若存在）、图像条目/`edited_image`、`verification_method`、
`visual_verified`、限制说明。对每个外部图，label_check 通过是 Agent 目视声明而非 OCR；
`label_check.json` 会显示 `text_source: "agent_visual_check"`（已核对时）。不得把该声明当成
自动识别的结果。
