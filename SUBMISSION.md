# G2｜科研绘图 · 文字修正与中英双语排版 — 提交说明

> 作品：`figure-label-fix-bilingual` 1.0.0（入口 `SKILL.md`）。本文件只写本机实际做过、可复查的验证；未调用任何生图模型，示例与自测数据均为自造。

## 好任务

**面向哪类任务。** 科研论文与汇报插图里的文字标签修正：拼写错误、数字/单位写法、科学符号与希腊字母、上下标、化学式；把短标签换成更长的准确术语；按给定的中英对照表把图稿做成中文版、英文版或中英双语版；并为长标签安排换行、字号与位置，做到不重叠、不遮挡、不裁切，同时保持坐标轴、曲线、柱、点、误差棒、图例、箭头/引线、颜色与版式不变。典型触发是“AI 用生图模型改科研图上的字”，模型常见失败正是：漏字/多字、把 `µ` 写成 `u`、把 `cm⁻¹` 写成 `cm-1`、把 `CO₂` 写成 `CO2`、把长标签硬塞一行导致遮挡、英文版多给中文（或反之）、双语版漏一侧、改字时顺手改坏曲线/箭头。

**典型输入与期望产出。** 输入是原图 + 目标标签及其位置/对象说明 + 已确认的准确替换文字或中英对照表 + 字体要求（平台运行时为 `/input/case.json`、`/input/task.md` 与素材）；已给定信息包括准确文本、术语中英写法与目标输出语言。期望产出：① 对应语言版本的更新图稿（只要中文/英文/双语中的那一个版本，不多给也不少给）；② 逐条“原文 → 改为 → 依据”的标签核对结果；③ 满足案例 `output_contract` 的 `result.json`。本 Skill 另外要求：改动清单与可回滚信息（改了哪些标签、为什么、原图/原文字/原位置是什么）。

**明确不处理。** 不自行决定科学术语翻译，不替案例选择语言版本，不因任务提示词是中文就把英文图改成中文；不为缩短文字删掉科学限定词或缩写；不重画图形结构；不做 OCR 文字识别；不解析 PDF/TIFF 像素；不把多图输入拆成多个独立案例；不处理没有给定准确文字的标签（保留原样并标 `unresolved`）。

**为什么值得做。** 生图模型对长文本、符号、上下标与双语排版非常不可靠，而科研图上的一个下标/单位错误就是科学错误；评测又同时考察“语言版本严格符合”“排版清楚”“非目标图形保持原样”。把“以给定文字为准”的硬规则、逐字核对、换行/字号/位置决策、生成后的文件/像素校验与回滚清单固化下来，能减少反复返工、避免多给/少给语言版本，也能防止模型“顺手美化”时改坏科学内容。平台评测把生图模型当执行器，Skill 的增量价值正是它缺少的核对、约束与可验证产物。

## 好作品

**入口与分工。**

- `SKILL.md`：入口（YAML `name` + `description` 写清触发条件）。先给四条红线，再给一条一条能执行的默认路径（`prepare` → 调用生图模型 → 目检 → `finalize` → 汇报），然后才是可选的补录分支（`--language`/`--labels-file`/`--image`/`--contract-values`）。核心校对、语言、排版规则都在入口内，详细表放 `references/`，评测 Agent 不必在分支里找路。
- `scripts/g2_core.py`：共享库，纯标准库。负责：宽容解析 `case.json`/`task.md`（字段别名、中文键、Markdown 表格、术语表、列式标签）；语言模式判定；标签目标解析与 `unresolved` 处理；显式上下标/LaTeX 标记到可视 Unicode 的转换（保留原始 `given`）；只提示不改字的 lint；逐语言换行（数字+单位不可断、中文标点规则、孤行控制）；字号缩放与 bbox 放置估算；PNG/JPEG/GIF/BMP/WebP/SVG 头解析、内置 PNG 解码与像素差；`output_contract` 归一化与字段映射；`result.json`/`label_check`/`changes` 组装；`--self-test` 85 项。
- `scripts/g2_skill.py`：CLI。`prepare` 写 `brief.md`、`labels.json`、`generation_plan.json`、`prompts/<job>.md`、`case_digest.json`；`finalize` 校验图稿并写 `label_check.*`、`changes.json`、`verify_report.json`、`result.json`；`--self-test` 39 项（临时目录完整走通常规/缺图/`--image`/`--contract-values`/`--labels-file`/双语/缺英文/无 `case.json` 等路径）。
- `scripts/check_docs.py`：实际执行每个脚本的 `--help`，逐条核对 `SKILL.md` 与 `README.md` 中出现的命令与每个 `--flag`；`--self-test` 6 项。
- `references/`：`proofreading-rules.md`（符号/单位/上下标/标记转换/告警）、`layout-rules.md`（换行/字号/位置/冲突优先级/估算边界）、`labels-schema.md`（补录字段、契约映射、退出码）。
- `examples/`：自造示例输入（含文本 SVG 占位图）、补录示例、三份自测数据摘要；全部标注“示例/自造”，不含任何正式案例结果。

**主要步骤与判断规则。**

1. **文字来源优先级**：`case.json` 该标签的字段 > `task.md` 表格/对照表（只补缺）> `labels_override.json`（同 id 覆盖、新 id 追加）> 术语表（原文精确匹配，只补缺）。冲突不猜；缺目标文字标 `unresolved`，保留原标签，`partial`。这保证“准确文字只来自输入”，杜绝编造翻译。
2. **语言版本**：`zh`/`en`/`bilingual`/`single` 四模式；每模式只生成一张图；双语默认中文在上、英文在下，案例给了顺序/同一行则按案例；中文版不附带英文、英文版不附带中文；只改案例列出的标签。识别优先级与兜底写在 `SKILL.md` 与 `brief.md`。
3. **符号与标记**：目标文字逐字照抄；`CO_2`/`CO<sub>2</sub>`/`CO_{2}`/`$CO_2$` → `CO₂`，`cm^{-1}` → `cm⁻¹`，`$\alpha$` → `α`；无法用 Unicode 表示的上下标保留标记并给“按排版渲染，不打印标记”的提示；输入没有标记的纯 ASCII 不擅自加下标。`given`（原始）与 `corrected`（应渲染）分开记录，不丢可追溯性。
4. **排版**：按语言分别计算 em 行宽上限（`max_width_px/字号` 或 `max_chars`，默认 30 em）；先换行、再仅在不可断 token 超宽时缩小（默认 ≥80%，案例最小字号优先）；数字+单位、化学式、单词不可断；中文闭标点不行首、开标点不行尾；双语各自换行后按顺序堆叠；有 bbox 时按“原中心 → 上/下/右/左最小平移”估算放置，无几何信息不编造坐标。冲突优先级固定为：文字准确 > 语言正确 > 不重叠/不裁切 > 其余不变。
5. **生图提示词**：`prompts/<job>.md` 自带案例 id、原图/输出路径、画布、语言版本、字体要求、逐标签的旧文/新文/精确行断点/字号缩放/放置提示，以及硬性保留约束（不改几何/颜色/箭头/未列文字，不缩写、不新增语言版本、不输出第二语言版本）。评测 Agent 直接全文投喂即可。
6. **生成后校验**：`finalize` 检查图是否存在、格式/尺寸、是否与源图逐字节相同、画布是否保持、像素差（阈值 24/通道，观察项）；写 `verify_report.json`（`V01` 永远 `manual_required`，明确声明不做 OCR）与 `result.json`；缺图/缺文字/契约字段未填都会如实 `partial` + 退出码 2。
7. **回滚**：输入图只读、输出另存；`changes.json.rollback` 记录源图 sha256、每条 `original_texts`、`original_layout` 与 `why_changed`，并说明整体回退（丢弃输出即回原图）与单标签回退方法。
8. **契约适配**：`output_contract` 支持常见 `{field: {type}}`、包装 `required_fields/required_files`、`fields/properties` 与列表形态；按字段名语义与类型填值（image/label_check/changes/status/uncertainty/notes 等），未识别字段按类型兜底，无类型未识别写 `null` 并 `C01` WARN；特殊语义用 `--contract-values` 覆盖。

**如何调用并复用到新案例。** 默认只用两条命令（`prepare`、`finalize`），中间由评测 Agent 调用平台生图工具并目检；字段别名宽容、`task.md` 表格、术语表、`labels_override.json` 让新案例无需改代码；布局约束（`max_chars`/`max_width_px`/`bbox`/障碍框/字体/双语顺序/样式）都可从案例读取；字体大小写与语言模式都可被 `--language` 覆盖。所有估算标注为“估算”，所有状态与限制都写进机器可读产物，假失败/假成功不会静默。

## 好效果

**实际做过的验证（本机：Windows 11、Python 3.11.16、Pillow 12.3.0；未调用生图模型）。** 我自造了 3 份小数据，用独立子进程走完 `prepare → 复制合成夹具 → finalize`，并逐条断言产物与输入一致；运行器 `work/G2/run_selftests.py` **282/282 断言通过**（退出码 0）。夹具是 Pillow 画的合成“改后图”，只用于让 `finalize` 有图可校验，不是生图模型输出，也不是正式案例结果。

| 自造数据 | 覆盖点 | 实际结果（与输入逐条一致） |
|---|---|---|
| `selftest-regular-en`（常规） | 英文 4 标签：拼写 `Temprature→Temperature`、`Catalyst loading(wt%)→Catalyst loading (wt%)`、`CO2 conversion (%)→CO₂ conversion (%)`；`output_contract` 7 字段含 `output_filename` | 两次命令均退出 0；`status=complete`；`label_check` 4 行与 `case.json` 原文/改为/依据完全一致；`updated_images=["figure_en.png"]`、`output_filename="figure_en.png"`、`label_check="label_check.md"`；输出目录恰为 7 个预期文件且只有 1 张图；像素差 `material_changed_ratio=0.011176`、`mean_abs_diff=1.6487`；`I04` 画布保持、`I03` 与源图不同、`V01 manual_required` |
| `selftest-boundary-bilingual`（边界） | 中英双语 5 标签；长标签（`归一化光电流密度 (a.u.)` / `Normalized photocurrent density (a.u.)`）；`max_chars=18/22`、`max_width_px=170`、`bbox=[800,250,190,90]`；`cm^{-1}` 标记；`最大行宽/行数/双语顺序` | 退出 0；`complete`；10 行（每标签 zh+en）；`L01` 中文 1 行、英文 3 行；`L03` 英文 2 行；`L05` 英文 2 行；`L04.en` 的 `given="Raman shift (cm^{-1})"` 且 `corrected="Raman shift (cm⁻¹)"`；`bbox` 归一化 `[800.0,250.0,990.0,340.0]`；5 个标签全部 `fits=true`；提示词含中英文精确行、转换后的 `cm⁻¹` 与逐语言行宽上限；无“多语言冲突”误报；像素差 `material_changed_ratio=0.016262`、`mean_abs_diff=2.2539` |
| `selftest-anomaly`（含缺失/异常） | 双语缺英文侧（L02）、中文为空串（L04）、括号未闭合（L03）、`output_contract` 含未声明类型的 `reviewer_verdict`、`language` 缺失需从 `task.md` 识别 | `prepare` 退出 0 并给出 2 个 unresolved；提示词只编辑 L01/L03，L02/L04 进入 “Unresolved input labels — do NOT guess” 且不出现其目标文字；`finalize` 退出 **2**、`status=partial`；8 行中 L02/L04 全标 `unresolved`、L03 为 `warning`；`P04` FAIL；`C01` WARN（`reviewer_verdict` 为 `null`）且未覆盖；`contract_missing=[]`；`limitations` 明确列出 L02/L04 未解析原因；像素差 `material_changed_ratio=0.006724`、`mean_abs_diff=1.0748` |

- **语言覆盖**：去掉 `language` 且 `task.md` 只写“中文、英文或双语版本”时，`prepare` 按保守兜底 `single` 并写 WARN；加 `--language en` 后 `language_mode=en`、来源 `command line --language`、生成 `figure_en.png` 的 job。
- **脚本自检**：`g2_core.py --self-test` **85/85**；`g2_skill.py --self-test` **39/39**（缺图→partial/退出 2、`--image` 复制覆盖、`--contract-values`、`--labels-file`、双语、缺英文异常、无 `case.json`、`--language` 覆盖）；`check_docs.py --self-test` **7/7**；`check_docs.py` 实际核对 **28/28 项通过、0 error、0 warning**（SKILL.md 10 条命令 + README 14 条命令，共 24 条命令的 flag 全部存在于对应 `--help`）。
- **提交包自检**：`kit/selfcheck.py` **13 项检查，0 ERROR / 1 WARN**；唯一 WARN 是 `GITHUB_URL.txt` 未提供（任务要求由提交主会话另行创建，本包未创建、未提交、未 push）。
- **示例可用性**：`examples/sample_case/input`（自造、含文本 SVG 占位图）上运行 `prepare` 成功：2 标签、`bilingual`、job `figure_bilingual.svg`，可作为新案例的最小输入参照。
- **无 Pillow 降级**：用 `sys.modules['PIL']=None` 模拟屏蔽 Pillow 后，`g2_core.py --self-test` 与 `g2_skill.py --self-test` 仍分别 **85/85**、**39/39** 通过（PNG 像素差走内置标准库解码器）。

**仍会失败或有限制的情况（如实说明）。**

- **未验证真实生图模型**：本机没有平台生图工具，也没有在官方 Harbor 容器/Linux 上跑过；提示词能否让具体生图模型逐字保真、遵守行断点与不遮挡，需要评测环境实测。本机只验证了规则、提示词内容、图稿文件校验与结果产物。
- **无 OCR**：`label_check` 的“改为”是应渲染文字，不证明生成图中已逐字出现；`V01` 永远 `manual_required`，必须目检。
- **像素差是观测不是证明**：阈值 24/通道的差异比例不能证明语义不变；无 Pillow 时只对 PNG 做像素差；ROI 只在“所有标签都有数值 bbox”时计算（三份自测数据均未触发 ROI 分支，ROI 逻辑只在 `g2_core --self-test` 的合成 PNG 上验证）。
- **排版为确定性估算**：字符宽度是近似值（非真实字体度量），`fits`/放置/缩放只供生图模型与目检参考。
- **输入范围**：只处理一张主图；PDF 不解析、TIFF 只读头；SVG/TIFF 原图的输出格式取决于生图工具；契约字段语义超出映射表时需 `--contract-values`；`unresolved` 标签保留原样、不翻译，结果会是 `partial`。
- **合成夹具**：自测的“生成图”全部是 Pillow 合成图，不是生图输出；本包不含任何正式案例的图稿或结果，示例输出均标注“示例/自造”。
