---
name: figure-label-fix-bilingual
description: "科研图片文字标签的校对与中英双语排版（G2）。当任务要求修正科研插图中的错字、数字、单位、希腊字母、上下标，按给定的准确替换文字或中英对照表生成中文/英文/中英双语版本，并为标签安排换行、字号与位置、同时保持原图结构/颜色/指示关系不变时使用；也适用于平台评测的 /input/case.json + /input/task.md + 原图 → /app/output 更新图稿、标签核对结果与 result.json 场景。触发词：科研绘图、文字修正、标签校对、中英双语排版、单位/符号修正、bilingual figure labels、label correction。"
---

# 科研绘图文字修正与中英双语排版（figure-label-fix-bilingual）

你负责把科研图片里的**目标文字标签**改对、排清楚，并严格输出案例要求的语言版本；除此之外，图上的一切保持原样。本 Skill 提供确定性的案例解析、校对规则、换行/字号/位置估算、生图提示词和结果校验；**图片本身由你调用环境里的生图/图像编辑模型生成**。

## 0. 四条红线（任何情况下都不能破）

1. **只改输入明确列出的目标标签。** 其余文字、坐标轴、刻度、曲线、柱、点、误差棒、图例、箭头、引线、色标、颜色、线宽、背景、分辨率、版式一律不动。
2. **目标文字只用案例给定的替换文字/中英对照表，逐字照抄。** 不自行翻译，不缩写，不删科学限定词，不改数字、单位、科学符号、上下标、希腊字母；拿不准就保留原标签并记为限制。
3. **语言版本严格按案例：中文 / 英文 / 中英双语，不多给也不少给。** 每个语言版本单独一张图；案例只要英文就绝不附带中文，只要中文就绝不附带英文；双语顺序按案例，未说明时中文在上、英文在下。
4. **不许假装做过。** 当前环境没有可用的生图模型时，可以完成解析、提示词与校验，并如实产出 `status=partial` 的 `result.json`，但不得声称已经生成图稿或目检通过；没有 OCR 就不得声称文字已自动核对。

## 1. 默认路径（照做，一条一条执行）

输入约定：`/input/case.json`、`/input/task.md`、原图（PNG/JPEG 等）及可能的词表/表格材料；工作目录 `/app/work`；结果目录 `/app/output`。平台已经提供生图/图像编辑工具时直接调用它。

### 第 1 步：解析案例，生成标签台账、排版计划与生图提示词

```bash
python /skills/weekly-skill/scripts/g2_skill.py prepare --input /input --work /app/work/g2 --output /app/output
```

它会写入并打印：

- `/app/work/g2/brief.md`：案例摘要、语言版本、标签一览、警告、下一步；
- `/app/work/g2/labels.json`：每条标签的 `original`、`given`、`corrected`、`lines`、`font`、`basis`、`source_refs` 和问题；
- `/app/work/g2/generation_plan.json`：**每个 job 一条**（通常 1 条，对应唯一的语言版本），含 `input_image`、`output_image`、`prompt_file`；
- `/app/work/g2/prompts/<job_id>.md`：可直接投喂生图模型的完整提示词；
- `/app/work/g2/case_digest.json`：机器可读的完整解析结果。

先读 `brief.md`（以及需要时的 `labels.json`、`prompts/<job_id>.md`）。若 `brief.md` 显示语言版本不对、标签为 0 或缺少目标文字，先按第 4 节补录，不要硬着头皮生成；若 `brief.md` 出现 `Missing previous text (original)` 段且你能从原图读出原文，按 4.2 把 `original` 补进 `labels_override.json` 后重跑 `prepare`（只影响核对表，不会改变目标文字）。

### 第 2 步：调用生图/图像编辑模型生成要求的语言版本

对 `generation_plan.json` 里的每个 job（一般只有 1 个）：

1. 把 `prompts/<job_id>.md` 的**全文**作为提示词，把 job 的 `input_image` 作为要编辑的原图附上；
2. 让模型输出到 job 的 `output_image` 路径（例如 `/app/output/figure_en.png`）；
3. 平台工具若只返回图片字节/临时文件，就把它保存到该 `output_image` 路径；若只能存到别处，记下路径，在第 4 步用 `--image` 指定；
4. **只生成案例要求的语言版本**，不要额外生成中文版/英文版/双语版，也不要生成对比图或预览图；
5. 不要用脚本重画整张图替代生图模型，也不要改动 `/input` 下的原图。

### 第 3 步：目检生成结果（必须做；脚本不做 OCR）

打开生成图与原图逐项核对，任何一项不过就重试：

- [ ] 每个目标标签的每个字符（拼写、大小写、数字、小数点、单位、希腊字母、上下标、`±`、`×`、`−`、`°`、`µ/μ`、`≤/≥`、括号）与 `labels.json` 的 `corrected` / `lines` 完全一致；
- [ ] 语言版本严格正确：中文版无多余英文翻译，英文版无中文，双语版两种语言齐全且顺序正确；
- [ ] 换行与提示词给出的行一致，没有把数字和单位拆开、没有把单词拆断、行尾没有孤立标点；
- [ ] 字号协调，没有被其他标签压住、没有压住数据/图例/箭头、没有被画布边缘裁掉；
- [ ] 除了目标文字所在的笔画区域，坐标轴、刻度标签、曲线、柱、点、误差棒、图例、箭头/引线与其他未列出的文字都保持原样；
- [ ] 没有新增标签、没有遗漏标签、没有水印/额外文字。

不通过时：把具体问题（哪个标签、哪个字符、应该怎样）追加到提示词末尾，重新生成；**最多重试 2 次**。仍不通过时保留最好的一版，但不许谎报成功：把目检与重试情况写入 `/app/work/g2/visual_qa.md`（每行一条，可选）。以 `LIMITATION:` 开头的行会被 `finalize` 并入 `result.json.limitations`，其余行并入 `notes`（`verify_report` 记 `V02`，注明是人工目检、非自动检查）。

### 第 4 步：定稿（校验产物 + 写标签核对结果与 result.json）

```bash
python /skills/weekly-skill/scripts/g2_skill.py finalize --input /input --work /app/work/g2 --output /app/output
```

`finalize` 会：校验生成图是否存在、格式与尺寸是否可读、是否与原图逐字节不同、画布尺寸是否保持，做像素差异观测（有 Pillow 时支持任意常见格式；没有 Pillow 时用内置 PNG 解码器，只对 PNG 做像素差异），然后写出：

- `/app/output/label_check.md`、`label_check.json`、`label_check.csv`：逐条 `原文 → 改为 → 依据`、换行、字号、位置、状态；
- `/app/output/changes.json`：改动清单、每条标签的依据与自动改动类型、**回滚信息**（原图 sha256/原文字/原位置）；
- `/app/output/verify_report.json`：每条检查的 pass/warn/fail/info/skipped/manual_required 与图像差异指标；
- `/app/output/result.json`：`case_id`、`status`、全部 `output_contract` 字段、`limitations`、`checks` 与产物清单。

退出码：`0` 产物齐全且 `status=complete`；`2` 部分完成（缺图、缺目标文字、契约字段未填等，看 `result.json` 的 `limitations` 与 `verify_report.json`）；`1` 用法/致命错误。**不要隐藏非零退出码**：如实向用户说明哪些做成了、哪些没做成。

### 第 5 步：汇报

简短汇报：语言版本、生成图路径、标签改动条数、未解决项、`result.json` 的 `status`，以及哪些部分需要人工目检确认。

## 2. 校对规则（必须遵守）

详细示例见 `references/proofreading-rules.md`。

### 2.1 文字与数字

- 目标文字以输入为准：评测 Agent 明确写入 `labels_override.json` 的字段（补录/覆盖）> `case.json` 中该标签的准确文字 > `task.md` 表格/中英对照表（只补缺失字段）> 术语表（原文精确匹配，只补缺失语言）。输入自相矛盾时不要自行猜测，以案例给定文字为准（`case.json` 优先于表格/术语表），并把冲突写进 `visual_qa.md` 的 `LIMITATION:` 行。
- 逐字保留：大小写、空格、连字符、标点、括号、数字的小数点/正负号/科学计数法、`±`、范围符号、`%`、`‰`、`°`、`µ/μ`。绝不把 `−` 写成 `-`、把 `×` 写成 `x`、把 `µ` 写成 `u`、把 `°` 写成 `o`。
- 数字逐个核对：`25` 不能变 `2.5`，`10⁴` 不能变 `104`，`±` 不能丢；原文没有的数字不能新增。
- 输入没给原文（`original` 为 null）时，可以用视觉读原图后在 `labels_override.json` 里补 `original`，但不要为凑格式编造原文。
- 输入如果写的是纯 ASCII（例如 `CO2`、`cm-1`）而没有任何上下标标记，就按原样渲染；**只有当输入明确用 Unicode 上下标或 `_{}`/`^{}`/`<sub>`/`<sup>`/`$...$` 标记时**，才渲染成对应的上下标/数学排版（脚本已在 `labels.json` 的 `corrected`/`lines` 里给出应渲染的可视形式）。
- 括号必须成对；输入本身括号不平衡时只告警，不擅自删改，目检时确认是否按原样渲染。

### 2.2 单位与科学符号

- 数值与单位之间是否有空格、斜线/负指数写法、`µ` 还是 `μ`、`mL` 还是 `ml`，一律按案例给定，不按自己的习惯“顺手规范”。
- 单位指数、上下标、希腊字母、度数、微米符号等不得丢失或替换成形近字符；字体缺字时换用能覆盖该字符的字体（中文用 CJK 字体），字号字重保持一致，**绝不允许出现方框/豆腐块**。
- 化学式、同位素、电荷、温度、浓度、波长、通量等单位写法和限定词完整保留；不要为了排版缩短而省略。
- 输入若给出 `μg`、`μm` 等，不得降级成 `ug`、`um`。

### 2.3 希腊字母与上下标

- `α β γ δ ε θ λ μ ν π ρ σ τ φ χ ψ ω Δ Σ Ω` 等必须是真正的希腊字母；不得用 `a/B/u/p` 代替。
- 上下标必须是真正的上下标排版（Unicode 上下标或字体上下标特性），不得把 `CO₂` 排成 `CO2`，也不得把 `cm⁻¹` 排成 `cm-1` 或 `cm^{-1}` 字面量。
- 输入用 LaTeX 风格标记时，提示词会注明“按排版渲染，不要打印标记符号”；最终图中不允许出现 `$`、`_{}`、`^{}`、`<sub>`、`<sup>` 字面量。
- 多个上下标/单位拼接（如 `μmol g⁻¹ h⁻¹`）整体保留，换行时不得拆开数字与单位、数值与指数。

### 2.4 语言版本

- 中文版：只渲染案例给定的中文文字；不附带英文翻译（案例给定文字里本身含的单位/符号照抄）。英文版同理，不附带中文。
- 双语版：按案例给定顺序排列；案例未说明时默认中文在上、英文在下（每行一个语言；案例要求同一行时才用分隔符拼一行）。每个列出的标签都必须同时有中英文，缺一侧就视为未解析，**不自行翻译补齐**。
- 只有案例列出的标签参与改动。图上其他标签（哪怕看起来也是中文）没有给定译文就保持原样并记入限制，不要擅自翻译。
- 输入任务提示词是中文，不代表图稿要中文版；以案例的语言要求字段/说明为准。`prepare` 若识别不到或识别冲突，按第 4 节用 `--language` 指定。

### 2.5 依据与“原文→改为”记录

- 每个标签必须有可追溯的依据：输入给出的 `basis`/`reason`/备注优先；没有给就写“输入给定文字（出处）”并注明未提供额外依据，**不编造理由**。
- `label_check.*` 逐条给 `原文 → 改为 → 依据`；双语版每种语言一行；任一必需语言缺目标文字时，该标签整体标 `unresolved`、保留原样，核对表中的每一语言行都标 `unresolved`。
- `change_type` 是对改动幅度的自动归类（拼写/符号局部修正、数字变更、语言版本转换、整条改写等），只作说明，不是依据。

## 3. 排版规则

详细示例见 `references/layout-rules.md`。脚本已经按下列规则算好每条的 `lines`、字号缩放和放置建议，**优先照用**；只有生成图目检发现冲突时才在不改变规则优先级的前提下微调。

### 3.1 换行

- 只在词间空格、中文汉字之间、标点后（如 `;`、`,`、`、`、`，`）换行；**不拆**：数字+单位（`25 °C`、`30 min`）、化学式/变量名、英文单词、缩写、连字符编号（除非单个 token 本身超宽，才允许在 `/ - – — _ , ;` 处断）。
- 中文行首不出现 `，。；：、）》】」』` 等闭标点，行尾不出现 `（《【「『` 等开标点；脚本的贪心换行与末行孤行控制会尽量避免末行过短（对英文虚词孤行不做专门保证，目检时若明显难看可手动调整空格断点）。
- 双语版：每种语言各自换行，再按顺序上下堆叠；不把英文单词或中文词语拆到另一语言的行里。
- 案例没有给宽度限制时默认单行上限约 30 em（约 30 个汉字宽或约 55 个拉丁字符）；超过才在自然断点折行。案例给了 `max_chars`/`max_width_px` 时以案例为准（按语言分别换算）；`bbox` 只用于位置/放置估算，不当硬性行宽。
- 不缩写、不省略、不加连字符断词；宁可换行或缩小一档字号，也不删字。

### 3.2 字号

- 首选案例要求的字体族与字号；案例没给就保持原图中该标签的字号，同一标签内所有行同字号，双语两行同字号（除非案例另有规定）。
- 只有单个不可断 token 超过可用宽度、或给定最小字号限制时才缩小，默认不小于原字号的 80%（或案例给定最小字号）；不得为了“塞进去”把标签缩得比图中其他标签明显小。
- 不放大、不把标签字号统一改成别的层级；不与相邻标签的字号冲突。

### 3.3 位置

- 保持标签原来的锚点/中心与所指对象的关系：原来在对象上方就向上展开，在右侧就向右展开；**不要跳到对象另一侧**，不要移动到别的面板。
- 有边界框/坐标时按 `labels.json` 的 `placement` 估算（`box` 是估计值，允许为避让做最小平移）；没有坐标时以原标签中心为准，远离数据点、曲线、柱、误差棒、图例、箭头与画布边缘。
- 标签带箭头/引线时：箭头端点指向的对象不变，引线随标签移动延长，不删除、不改向、不新增箭头。
- 有冲突时的优先顺序：**(1) 文字准确 > (2) 语言版本正确 > (3) 不重叠/不遮挡/不裁切 > (4) 其余一切保持原样**。绝不以牺牲文字准确性来换取位置或字号。

## 4. 案例读取与补录（可选；默认路径遇到问题时才用）

### 4.1 语言版本识别错或识别不到

重跑 prepare 并显式指定语言（`auto` 为默认；`single` 表示只按输入给定文字修正、不新增语言版本）：

```bash
python /skills/weekly-skill/scripts/g2_skill.py prepare --input /input --work /app/work/g2 --output /app/output --language en
```

把 `en` 换成 `zh`、`bilingual` 或 `single`。重跑会重写 `labels.json`、`generation_plan.json` 与 `prompts/`，之后再重新生成对应语言版本。

### 4.2 标签解析为 0、缺原文、缺语言或需要补充说明

先读 `/input/task.md` 与原图，把标签写入 `/app/work/g2/labels_override.json`，再重跑 prepare：

```bash
python /skills/weekly-skill/scripts/g2_skill.py prepare --input /input --work /app/work/g2 --output /app/output --labels-file /app/work/g2/labels_override.json
```

`labels_override.json` 最小结构（同 id 覆盖/合并，新 id 追加；字段别名与完整说明见 `references/labels-schema.md`）：

```json
{
  "languages": ["en"],
  "labels": [
    {
      "id": "L1",
      "original": "Temprature (°C)",
      "en": "Temperature (°C)",
      "position": "y-axis title",
      "basis": "task.md 第 2 行：拼写错误",
      "bbox": [24, 180, 40, 260]
    }
  ]
}
```

要点：`original` 是图上现有文字（没有可留空）；`en`/`zh` 是案例给定的准确文字；`position`/`object` 写对象或位置；`basis` 写输入给出的依据；`bbox` 是像素坐标 `[x, y, w, h]`（没有就不写）；`max_chars`/`max_width_px` 可选。

### 4.3 生图工具把图存到了别处

直接用 `--image` 指定（可重复一次一个 job；`finalize` 会把它复制到计划的输出路径再校验）：

```bash
python /skills/weekly-skill/scripts/g2_skill.py finalize --input /input --work /app/work/g2 --output /app/output --image en=/app/work/g2/retry.png
```

把 `en` 换成 `zh`/`bilingual`/`single`（或直接写输出文件名对应的 job id）。只有一个 job 时也可以只写路径。

### 4.4 `output_contract` 有特殊字段含义

脚本按字段名语义与类型自动填充；若某个字段语义特殊或你已从 `task.md` 读到明确要求，可写一个 JSON 覆盖顶层字段后重跑 finalize：

```bash
python /skills/weekly-skill/scripts/g2_skill.py finalize --input /input --work /app/work/g2 --output /app/output --contract-values /app/work/g2/contract_values.json
```

```json
{"label_check": "label_check.md", "custom_review_memo": "由 task.md 第 12 行补充说明"}
```

`case_id`、`status`、`skill`、`outputs`、`checks`、`limitations`、`uncertainty`、`notes` 等保留字段不会被该文件覆盖；需要追加限制/说明请写 `work/visual_qa.md`（见第 3 步）。

### 4.5 `prepare` 没识别到 case.json / task.md

只要 `/input` 里有原图和 `task.md`，`prepare` 仍会尝试从 `task.md` 的表格解析标签与语言；用 `--labels-file` 补录即可。不要在缺少案例信息时编造 `case_id`、标签或 `output_contract` 字段；`result.json` 会如实记录 `unspecified-case` 与限制。

## 5. 产物与字段

| 产物 | 说明 |
|---|---|
| `/app/output/<原图名>_<语言>.png`（或合同指定名） | 对应语言版本的更新图稿；无后缀默认 `_en`/`_zh`/`_bilingual`（单文本模式 `_edited`） |
| `label_check.md` / `.json` / `.csv` | 逐条 `原文 → 改为 → 依据`，含每种语言、换行、字号、依据出处、状态与问题 |
| `changes.json` | 改动清单 + 每条依据 + 自动改动类型 + 回滚信息（原图 sha256、原文字、原位置） |
| `verify_report.json` | 每个检查项的 pass/warn/fail/info/skipped/manual_required，生成图元数据与像素差异指标 |
| `result.json` | `case_id` + `status` + 全部 `output_contract` 字段 + `limitations`/`uncertainty`/`notes`/`checks`/`outputs`；`status=complete` 只表示“产物与字段齐全”，**文字外观仍需按第 3 步目检**（`text_verification.automated_ocr=false`） |

`output_contract` 常见字段的映射：图像字段（`updated_images`/`images`/`figures`/`output_images` 等）→ 生成图文件名；`label_check`/`label_audit`/`text_corrections` 等 → 行数组（array/object）或 `label_check.md` 路径（string）；`changes*` → `changes.json`；`uncertainty`/`limitations` → 限制列表；`notes` → 说明列表；`status` → 状态；`code*` → `[]`（运行时不额外生成代码文件）；未识别字段按类型兜底（array → `[]`，string → 摘要，boolean → `false`，number → `0`，object → 说明对象），未声明类型且无法识别的字段为 `null` 并在检查 `C01` 记 WARN；用 `--contract-values` 可覆盖。

## 6. 失败与降级

- **没有生图模型/生图失败**：`prepare` 仍会给出提示词与计划；不要伪造图稿。`finalize` 会在缺图时给 `status=partial`、退出码 2，并在 `limitations` 写明缺哪张图。
- **缺 Pillow**：所有核心功能（解析、规则、PNG 头/像素解码、diff）只用标准库；JPEG/WebP 等非 PNG 的像素差异在无 Pillow 时跳过并写明原因。不安装、不联网、不调用外部 API。
- **标签缺目标文字/缺一种语言**：该标签不进入提示词的改动清单，保留原样，`label_check` 标 `unresolved`，`status=partial`；绝不猜译文。
- **输入图缺失/不是可处理格式**：提示词仍可生成，但图稿校验会失败并在限制中说明；SVG/TIFF/PDF 等素材本 Skill 不负责栅格化（SVG/TIFF 可读尺寸与文件头，PDF 不解析），输出格式由平台生图工具能力决定。
- **任务预算**：默认路径只需 1 次 `prepare`、1 次生图（每个语言版本 1 次，通常 1 次）、1 次 `finalize`；重试目检最多 2 次。不要无休止地重复生成。
- **不要声称**：不要写“已用某软件验证兼容”“已 OCR 核对”“已达到某分数”——本 Skill 只做它真正跑过的检查。

## 7. 自检与维护命令（可选）

```bash
python /skills/weekly-skill/scripts/g2_skill.py --self-test
python /skills/weekly-skill/scripts/g2_skill.py --version
python /skills/weekly-skill/scripts/g2_core.py --self-test
python /skills/weekly-skill/scripts/check_docs.py
```

`--self-test` 只在临时目录里跑，不读写 `/input`、`/app/output`；`check_docs.py` 核对本文件与 README 中出现的每条命令/参数是否真实存在于对应脚本的 `--help`。

## 8. 参考文件

- `references/proofreading-rules.md`：拼写、数字、单位、科学符号、希腊字母、上下标、标记转换与告警含义；
- `references/layout-rules.md`：换行、字号、位置、双语顺序/样式、估算与冲突优先级；
- `references/labels-schema.md`：`labels_override.json` 全字段别名、bbox/约束、输出契约与常见失败处理；
- `examples/`：自造示例（常规/中英双语长标签/缺失异常各一份），均标注“示例”，不是正式案例结果。
