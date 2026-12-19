# figure-label-fix-bilingual — 科研绘图文字修正与中英双语排版（G2）

- 版本：`1.0.0`
- 入口：`SKILL.md`（YAML frontmatter：`name` + `description`）
- 适用：科研图片文字标签的校对（拼写、数字、单位、科学符号、希腊字母、上下标）与按案例给定中英对照表制作中文/英文/中英双语版本，并要求除目标文字外结构、颜色与指示关系保持不变。
- 不适用：自行翻译未给定术语、自行决定语言版本、重画整张图、图片 OCR、无中生有补标签。
- 运行时输入：`/input/case.json`、`/input/task.md`、原图；产物：`/app/output`（图稿 + `label_check.*` + `changes.json` + `verify_report.json` + `result.json`）。

本 Skill **不内置生图模型**：它负责把案例解析成确定的标签台账、校对与排版计划、可直接投喂生图/图像编辑模型的提示词，以及生成后的校验与结果契约；图稿由评测环境里的生图工具按提示词生成（本机验证未调用任何生图模型，详见第 8 节）。

## 1. 目录结构

| 路径 | 作用 |
|---|---|
| `SKILL.md` | 入口：四条红线、默认路径、校对/排版规则摘要、补录分支、产物字段、降级策略 |
| `SUBMISSION.md` | 提交说明：好任务 / 好作品 / 好效果（只写实际做过的验证） |
| `README.md` | 本文件：设计、输入输出、命令、字段、自测与限制 |
| `scripts/g2_core.py` | 共享库（纯标准库）：案例解析与归一化、标记转换、告警、换行/字号/位置估算、PNG 解码与像素差、输出契约映射、`--self-test`（85 项） |
| `scripts/g2_skill.py` | CLI：`prepare` / `finalize` / `--self-test`（39 项）/ `--version` |
| `scripts/check_docs.py` | 文档一致性：SKILL.md/README.md 中每条命令与每个 `--flag` 必须存在于对应脚本 `--help`；`--self-test`（7 项，含真实文档核对） |
| `references/proofreading-rules.md` | 校对规则与告警代码、标记转换表、"原文→改为→依据" 规则 |
| `references/layout-rules.md` | 换行、字号、位置、双语样式、冲突优先级与估算边界 |
| `references/labels-schema.md` | 输入字段别名、`labels_override.json`、`output_contract` 映射、退出码 |
| `examples/` | 自造示例（示例输入、补录示例、自测结果摘要）；全部标注“示例/自造”，不是正式案例结果 |
| `LICENSE` | MIT |

## 2. 默认流程（最小路径）

评测 Agent 只需按顺序执行两条命令（中间由它调用平台的生图/图像编辑工具）：

```bash
python /skills/weekly-skill/scripts/g2_skill.py prepare --input /input --work /app/work/g2 --output /app/output
python /skills/weekly-skill/scripts/g2_skill.py finalize --input /input --work /app/work/g2 --output /app/output
```

1. `prepare` 读取 `/input/case.json`、`/input/task.md`、主图与词表，写：
   - `/app/work/g2/brief.md`：案例摘要（case_id、语言版本、标签表、警告、下一步）；
   - `labels.json`：每条标签的 `original`、`given`、`corrected`、`lines`、`font`、`basis`、`source_refs`、`issues`、`status`；
   - `generation_plan.json`：每个 job（通常 1 个，对应唯一语言版本）的 `input_image`、`output_image`、`prompt_file`；
   - `prompts/<job_id>.md`：可直接使用的完整生图提示词；
   - `case_digest.json`：机器可读的完整解析（`finalize` 依赖它，重跑 `prepare` 会刷新）。
2. 评测 Agent 对每个 job 把提示词全文 + 原图交给生图/图像编辑模型，保存到 `output_image`。
3. 评测 Agent 按 `SKILL.md` 第 3 步目检（脚本不做 OCR）；可选的目检/重试记录写到 `/app/work/g2/visual_qa.md`，以 `LIMITATION:` 开头的行并入 `result.json.limitations`，其余行并入 `notes`，`verify_report` 记 `V02`（人工目检）。
4. `finalize` 校验图稿并写 `label_check.md/json/csv`、`changes.json`、`verify_report.json`、`result.json`。
   退出码：`0` = `status=complete`；`2` = `status=partial`（看 `result.json.limitations` / `verify_report.json`）；`1` = 用法或致命错误。

没有生图模型 / 生图失败时：`prepare` 仍会产出提示词与计划；`finalize` 把缺失的图写进 `limitations`、`status=partial`、退出码 2——不会伪造图稿。

## 3. 输入与补录

### 3.1 输入

- `case.json`：`case_id`、语言（`language`/`languages`/`target_language` 等）、标签列表（`labels`/`target_labels`/…）、可选术语表、字体要求、行宽/位置约束、`output_contract`。完整别名见 `references/labels-schema.md`。
- `task.md`：支持明确语言语句（`输出语言：英文`、`输出中英双语版本`、`English only`、`Produce a bilingual version` 等；`中文、英文或双语版本` 这类选项罗列会被忽略）以及 Markdown 标签表/术语表（列名支持 `编号/原文/改为/中文/英文/位置/对象/依据` 等）。
- 图像：`.png .jpg .jpeg .webp .bmp .gif .tif .tiff .svg`；只处理一张主图（优先被引用/命名含 `figure|fig|image|plot|original|input|原图` 的），其余记入 warnings。

语言模式：`zh` / `en` / `bilingual` / `single`。优先级：`--language` > `case.json` 语言字段 > `labels_override.json.languages` > `task.md` 明确语句 > 从标签字段推断 > `single` 兜底；推断与兜底都会写 WARN，并在 `brief.md` 中说明。

### 3.2 补录（解析不到/缺原文/缺一侧语言时）

`SKILL.md` 第 4 节给出完整说明。最小用法：

```bash
python /skills/weekly-skill/scripts/g2_skill.py prepare --input /input --work /app/work/g2 --output /app/output --labels-file /app/work/g2/labels_override.json
```

`labels_override.json` 支持 `{"languages": [...], "labels": [...]}`（或数组、`{id: {...}}`、列式 `{original: [...], en: [...]}`），同 id/同原文合并覆盖、新 id 追加；字段别名宽容，示例见 `examples/sample_labels_override.json` 与 `references/labels-schema.md`。

### 3.3 其他覆盖参数

```bash
python /skills/weekly-skill/scripts/g2_skill.py prepare --input /input --work /app/work/g2 --output /app/output --language en
python /skills/weekly-skill/scripts/g2_skill.py finalize --input /input --work /app/work/g2 --output /app/output --image en=/app/work/g2/retry.png
python /skills/weekly-skill/scripts/g2_skill.py finalize --input /input --work /app/work/g2 --output /app/output --contract-values /app/work/g2/contract_values.json
```

- `--language`：`auto|zh|en|bilingual|single`，只在自动识别错/识别不到时用。
- `--image`：`LANG=PATH`（可重复；单 job 时可直接写路径）；`finalize` 会把文件复制到计划输出路径再校验。
- `--contract-values`：JSON 对象，覆盖/追加 `result.json` 顶层字段（特殊契约语义）。`case_id`、`status`、`skill`、`outputs`、`checks` 等保留字段不被覆盖。

## 4. 输出与字段

| 产物 | 说明 |
|---|---|
| `<原图名>_<语言>.<ext>` | 生成图；语言后缀 `_zh`/`_en`/`_bilingual`（`single` 用 `_edited`）；若案例/契约给出输出文件名则优先使用（`output_filename` 等） |
| `label_check.md` / `.json` / `.csv` | 逐条 `原文 → 改为 → 依据`；中文/英文/双语（每语言一行，或整块双语一行）；含 `lines`、`font`、`font_scale`、`basis`、`source_refs`、`status`、`issues` |
| `changes.json` | 改动清单（每条语言行）、`change_type` 自动归类、`per_label` 汇总、`rollback`（原图 sha256、原文字、原位置、`why_changed`） |
| `verify_report.json` | 17 条检查（`P01..P04`、`L01..L02`、`I01..I06`、`V01`、`E01`、`C01..C03`；有 `work/visual_qa.md` 时追加 `V02`）、图像元数据与像素差指标、`text_verification.automated_ocr=false` |
| `result.json` | `case_id`、`status`、`status_note`、`language_mode`、`languages`、全部 `output_contract` 字段、`outputs`、`label_summary`、`checks`、`limitations`、`uncertainty`、`notes`、`contract_fill`、`contract_missing`、`source_figures`、`artifacts`、`environment` |

`status` 语义：`complete` 只表示**产物与契约字段齐全**并且目标文字/语言解析完整；`partial` 表示缺图、缺目标文字（`unresolved`）、契约必需字段未填、无 job 等。**文字外观是否逐字正确需按 `SKILL.md` 第 3 步目检**（脚本没有 OCR，`text_verification.automated_ocr=false`）。

`output_contract` 的字段名映射（`*image*`/`*label*check*`/`*changes*`/`*uncertainty*`/`*notes*`/`*status*`/`*prompt*` 等）与兜底规则完整列在 `references/labels-schema.md` 第 5 节；未声明类型且无法识别的字段写 `null` 并在 `C01` 记 WARN（不视为缺失）；声明了类型的必需字段为 `null` 才记 FAIL。

## 5. 规则摘要

- **校对**（详见 `references/proofreading-rules.md`）：目标文字逐字来自输入；不自行翻译/缩写/删限定词/改数字/改单位/改符号；`CO_2`、`cm^{-1}`、`$\\alpha$`、`<sub>` 等显式标记转成可视 Unicode，`given` 仍保留原始写法；输入没有标记的纯 ASCII 不擅自加下标；告警只提示不改字；缺目标文字标 `unresolved` 并保留原样。
- **语言版本**（`SKILL.md` 第 2.4 节）：中文版不附带英文、英文版不附带中文、双语版两种齐全；双语顺序按案例，默认中文在上、英文在下；只改案例列出的标签，未列出的标签不翻译。
- **排版**（详见 `references/layout-rules.md`）：空格/中文/标点优先断行；数字+单位、化学式、英文单词不可断；中文闭标点不行首、开标点不行尾；默认 30 em 上限，案例的 `max_chars`/`max_width_px` 优先（按语言分别换算）；`bbox` 只用于放置估算；先换行、后按需缩小（默认不低于 80%，案例最小字号优先）；保持锚点、远离所指对象、不遮挡；有 bbox/障碍框时估算放置（上/下/右/左平移）；无几何信息不编造坐标；优先级：文字准确 > 语言正确 > 不重叠/不裁切 > 其余不变。
- **改动与回滚**：`changes.json` 记录每个标签的 `original`、目标、`basis`、自动改动类型与生成图；`rollback` 记录原图 sha256、每条标签原文字与原位置。输入图只读、输出另存，删除输出即回到原图；单标签回退按 `original_texts` 在原图原位重生成，不改原图与其他标签。

## 6. 依赖与降级

- 核心代码**只用 Python 标准库**（实测 3.11.16；无网络、无外部 API、无绝对路径硬编码依赖）。
- Pillow 可选：存在时用于任意常见格式的像素差；缺失时 PNG 用内置 zlib 解码器（8-bit、非交错、灰度/灰度+α/RGB/RGBA/调色板），其它格式仍可读文件头与尺寸，像素差跳过并在 `limitations` 写明原因。
- 图像尺寸解析：PNG/JPEG/GIF/BMP/WebP/SVG 用标准库解析（TIFF 仅登记格式）；无法解析尺寸时 `I02` 记 WARN 而不是崩溃。
- 缺 `case.json`：从 `task.md` 表格/语言语句或 `labels_override.json` 继续；给 `case_id=unspecified-case` 并写警告。
- 缺目标文字/缺一种语言：该标签保留原样、`label_check` 标 `unresolved`、`P04` FAIL、`status=partial`；不猜译文。
- 缺输出图：`I01` FAIL、`status=partial`、退出码 2。
- 多图输入：只处理主图，其余列在 warnings 与 `brief.md`；SVG/TIFF/PDF 等素材本 Skill 不渲染，输出格式取决于生图工具。

## 7. 命令参考

`g2_skill.py`：

| 子命令 | 参数 |
|---|---|
| `prepare` | `--input`（默认 `/input`）、`--work`（默认 `/app/work/g2`）、`--output`（默认 `/app/output`）、`--language`（`auto|zh|en|bilingual|single`，默认 `auto`）、`--labels-file` |
| `finalize` | `--input`、`--work`、`--output`、`--image`（`LANG=PATH`，可重复）、`--contract-values` |
| 顶层 | `--version`、`--self-test`、`--help` |

`g2_core.py`：`--version`、`--self-test`；`check_docs.py`：`--root`、`--json`、`--self-test`、`--version`。

脚本自带自检与文档核对：

```bash
python /skills/weekly-skill/scripts/g2_skill.py --self-test
python /skills/weekly-skill/scripts/g2_core.py --self-test
python /skills/weekly-skill/scripts/check_docs.py
python /skills/weekly-skill/scripts/check_docs.py --json
```

## 8. 本机验证记录（只写实际跑过的）

环境：Windows 11、Hermes venv Python 3.11.16、Pillow 12.3.0、fontTools（仅自测造图脚本用）。**未调用任何生图模型**；3 份自造数据的“生成图”是本地用 Pillow 画的合成夹具（只用于让 `finalize` 有图可校验），不是生图输出，也不是正式案例结果。

| 自造数据 | 内容 | 实际结果 |
|---|---|---|
| 常规 `selftest-regular-en` | 英文 4 标签：拼写、括号前空格、CO₂ 下标 | `prepare`/`finalize` 均退出 0，`status=complete`，4 行；`label_check` 与输入逐条一致；`updated_images=["figure_en.png"]`；`output_filename="figure_en.png"`；像素差 `material_changed_ratio=0.011176` |
| 边界 `selftest-boundary-bilingual` | 中英双语 5 标签；长标签换行；`max_chars`、`max_width_px`、`bbox`；`cm^{-1}` 标记 | 退出 0，`complete`，10 行；`L01` 中文 1 行 + 英文 3 行；`L05` 英文 2 行；`bbox` 归一化为 `[800,250,990,340]`；`L04.en` `given="Raman shift (cm^{-1})"` → `corrected="Raman shift (cm⁻¹)"`；`material_changed_ratio=0.016262` |
| 异常 `selftest-anomaly` | 缺英文侧、空中文、括号未闭合、未声明类型的契约字段 `reviewer_verdict` | 退出 2，`partial`，8 行；`L02`/`L04` 为 `unresolved`（保留原样、不编造译文）；`P04` FAIL；`C01` WARN（`reviewer_verdict` 为 `null`）；`reviewer_verdict` 未被覆盖；`material_changed_ratio=0.006724` |

- 语言覆盖测试：去掉 `language` 且 `task.md` 只写“中文、英文或双语版本”时，`prepare` 按保守兜底 `single`；加 `--language en` 后变为 `en` 并生成 `figure_en.png` 的 job。
- `run_selftests.py`：**282/282 断言通过**（含 3 份数据全流程、语言覆盖、三个脚本 `--self-test`、`check_docs`、`kit/selfcheck.py`）。
- 脚本 `--self-test`：`g2_core.py` **85/85**；`g2_skill.py` **39/39**（含缺图、`--image`、`--contract-values`、`--labels-file`、双语、缺英文异常、无 `case.json` 兜底）；`check_docs.py` **7/7**（含真实文档核对）；`check_docs.py` 实际核对 **28/28 项通过、0 error、0 warning**（SKILL.md 10 条命令 + README 命令的 flag 全部存在于对应 `--help`）。
- **无 Pillow 降级**：以 `sys.modules['PIL']=None` 屏蔽 Pillow 后重跑 `g2_core.py --self-test` 与 `g2_skill.py --self-test`，仍分别 **85/85**、**39/39** 通过（PNG 解码与像素差走内置标准库路径，JPEG/WebP 等像素差跳过）。
- `kit/selfcheck.py`：13 项检查，**0 ERROR / 1 WARN**（唯一 WARN 为 `GITHUB_URL.txt` 未提供，按题面要求由提交主会话另行创建；本包未创建）。

## 9. 已知限制与保守取舍

1. **没有生图模型/没有平台容器实测**：本机没有 Harbor 环境的生图工具与 Linux 容器；提示词对真实生图模型的效果（字符保真、版式遵循）未在本机验证，需要评测环境实测。
2. **脚本不做 OCR**：`label_check` 的 `改为` 是“应渲染文字”，不证明生成图里真的逐字呈现；`verify_report` 的 `V01` 永远 `manual_required`，必须按 `SKILL.md` 第 3 步目检。可选的 `work/visual_qa.md`（`LIMITATION:` 行并入 `limitations`，其余并入 `notes`，`V02` 标 manual QA）只是人工记录，不是自动检查。
3. **像素差只是观测**：`I05`/`I06` 给的是阈值 24/通道的差异比例，不是语义保持证明；无 Pillow 时只对 PNG 做像素差；ROI 只覆盖“所有标签都有数值 bbox”的情况。真实生图模型往往会轻微改动全图，`I06` 只 WARN/INFO，不据此判失败。
4. **排版是估算**：字宽是保守近似（不是真实字体度量）；`fits`/`bbox` 放置/缩放比例只供生图模型与目检参考；实际字体、字距、渲染引擎可能不同。
5. **只处理一张主图**：多图输入只编辑主图并在 warnings/limitations 列明；不处理多面板分别给不同标签集的拆分。
6. **不解析 PDF/TIFF 像素**：PDF 不在图像扩展名内；TIFF 只登记格式与文件头，不做像素差。SVG/TIFF 原图的输出格式取决于生图工具。
7. **契约字段是启发式映射**：若隐藏案例的 `output_contract` 字段语义超出第 5 节表，请用 `--contract-values` 覆盖；未声明类型且未识别的字段会写 `null` 并记 WARN，不视为缺失。
8. **语言自动识别**：`task.md` 仅识别明确语句；选项罗列/泛泛提及不会当要求。识别不到时按标签字段推断，再不行用 `single` 兜底并写 WARN；可用 `--language` 显式覆盖。
9. **本地验证的合成夹具不是生图输出**：`examples/` 与 `work/G2/selftest_data/` 的 `generated/*.png` 均为 Pillow 合成图；它们只用于验证 `finalize` 的缺图/产物一致性/像素差逻辑。
10. **`single` 模式的语言语义**：无法判定目标语言时只按输入给定文字修正、不新增语言版本；若任务其实要求特定语言版本，请用 `--language` 指定。

## 10. 维护与许可

- 修改 `SKILL.md`/`README.md` 的命令或参数后运行 `python /skills/weekly-skill/scripts/check_docs.py`；它会实际执行各脚本 `--help` 做逐字比对。
- 修改规则/脚本后运行三个 `--self-test` 与 `work/G2/run_selftests.py`（在包外）。
- 许可：MIT（见 `LICENSE`）。
