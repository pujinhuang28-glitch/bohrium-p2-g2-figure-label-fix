# 校对规则（proofreading rules）

本文件补充 `SKILL.md` 第 2 节，解释本 Skill 如何把“给定正确文字”变成可渲染、可核对的形式，以及哪些告警只是提示、**绝不改写案例文字**。

## 1. 权威来源与优先级

1. `labels_override.json`（评测 Agent 读 `task.md`/原图后**明确补录或覆盖**的字段；同 id 覆盖、新 id 追加）；
2. `case.json` 中针对**该标签**的准确文字字段（`correct` / `replacement` / `zh` / `en` / `bilingual` 等）；
3. `task.md` 的标签表格或中英对照表（只补缺失字段；同 id / 同原文匹配，不覆盖已有值）；
4. 术语表（`glossary`/`terms`/`translations`）只在标签缺该语言文字时补齐，**按原文精确匹配**，绝不做模糊翻译。

`labels_override.json` 也是评测 Agent 的显式输入，因此它的优先级高于自动解析；自动解析内部是 `case.json` 高于 `task.md`/术语表。若你发现输入自相矛盾，以案例给定文字为准，并把冲突写入 `visual_qa.md` 的 `LIMITATION:` 行（`finalize` 会并入 `result.json.limitations`）。

找不到某语言的准确文字时：该标签标 `unresolved`（核对表每一语言行都标 `unresolved`），**保留原样**，不翻译、不猜测，`result.json` 记 `partial` 并在 `limitations` 写明。

## 2. 必须逐字保留的内容

| 类别 | 规则 | 反例（禁止） |
|---|---|---|
| 大小写与拼写 | 按输入逐字；`Temprature` → `Temperature` 这类修正是输入给的，模型不得再“顺手改”别的词 | 把 `Faradaic` 自动改成 `Faraday` |
| 数字 | 小数点、正负号、前导零、科学计数法、百分数、范围、`±` 全部保留，逐位核对 | `25 ± 2 °C` → `25 2 °C`；`10⁴` → `104` |
| 单位 | 数值与单位之间有无空格、`µ`/`μ`、`mL`/`ml`、`cm⁻¹`/`cm-1` 写法，全按输入 | 把 `µmol` 写成 `umol`；把 `wt%` 写成 `%` |
| 标点与括号 | 括号必须成对；冒号/逗号全半角按输入；不得删末尾括号或百分号 | `产率 (mol%` 不得擅自补 `)`，只在告警中提示 |
| 科学符号 | `°C`、`±`、`×`、`−`（U+2212）、`≤`、`≥`、`≈`、`µ`、`μ`、`‰`、`·` 保持原码位 | `×`→`x`、`−`→`-`、`°`→`o`、`µ`→`u` |
| 希腊字母 | `α β γ δ ε ζ η θ ι κ λ μ ν ξ π ρ σ τ υ φ χ ψ ω` 与 `Γ Δ Θ Λ Ξ Π Σ Φ Ψ Ω` 使用真希腊字母 | `α`→`a`、`β`→`B`、`μ`→`u`、`Δ`→`D` |
| 上下标 | 输入若用上下标标记，渲染为真正的上下标排版；输入若写纯 ASCII（如 `CO2`），则按原样渲染，不擅自加下标 | `CO₂` 被排成 `CO2`；`cm⁻¹` 被排成 `cm-1`；把 `_{}`/`^{}` 打印成字面量 |
| 限定词 | 不缩写、不省略、不新增“归一化/相对/标准”等限定词 | `Normalized photocurrent density (a.u.)` → `Photocurrent (a.u.)` |

## 3. 标记到可视形式的转换（`convert_markup`）

脚本只把**显式标记**转成可视 Unicode；`labels.json` 同时保留：

- `given`：案例输入的原始字符串（逐字，未改动）；
- `corrected`（= `display`）：应渲染的可视形式；
- `markup.hints`：无法用 Unicode 完整表示的上下标提示（图片模型按排版渲染，不打印标记字符）；
- `issues.markup_converted`：说明转换了什么。

| 输入写法（`given`） | 可视形式（`corrected`） | 说明 |
|---|---|---|
| `CO_2`、`CO_{2}`、`CO<sub>2</sub>`、`$CO_2$` | `CO₂` | 下标数字有 Unicode 映射 |
| `cm^{-1}`、`cm^-1`、`cm$^{-1}$` | `cm⁻¹` | 上标负号/数字有 Unicode 映射 |
| `X_{max}` | `Xₘₐₓ` | 小写字母可映射则转换 |
| `X_{AB}`、`X_{maxq}` | 保留 `_{...}` 并给提示 | 字符无完整映射时不强行转换 |
| `$\alpha$-Fe`、`$\mu$m`、`$25\ ^\circ$C` | `α-Fe`、`μm`、`25 °C` | 常见 LaTeX 命令转 Unicode |
| `$\mathrm{CO_2}$`、`$\text{Yield}$` | `CO₂`、`Yield` | 去掉 `\mathrm`/`\text` 外壳 |
| `$\frac{a}{b}$` | `a/b` | 简单分式 |
| `$\sqrt{x}$` | `√(x)` | 简单根式 |
| `$\Delta E$`、`$10^{-3}$` | `ΔE`、`10⁻³` | 希腊字母与上下标 |

无法转换的 LaTeX 命令会保留并给出提示（例如 `\rightleftharpoons` 有映射，而 `\unknowncmd` 会提示按数学符号渲染、不得照抄命令名）。最终图中**不允许出现** `$`、`_{}`、`^{}`、`<sub>`、`<sup>` 等字面量。

## 4. 告警代码（`labels.json` / `label_check.json` 的 `issues`）

所有告警都只是**建议性检查**，`finalize` 不会因此修改任何目标文字；只有 `error` 会让标签变成 `unresolved`（保留原样）。

| code | 级别 | 含义 | 建议处理 |
|---|---|---|---|
| `missing_target_zh` / `missing_target_en` / `missing_target` | error | 所需语言的准确文字缺失 | 保留原标签；把缺失写进限制，不要翻译补齐 |
| `empty_target` | error | 目标文字为空串 | 同上 |
| `control_char` | error | 目标文字含 U+0000–U+001F 控制字符 | 输入异常；保留原标签并报告，不猜测 |
| `replacement_char` | error | 含 U+FFFD 编码替换字符 | 输入异常；报告 |
| `bracket_unbalanced` | warn | 圆/方/花/全角/引号括号数量不匹配 | 目检确认是否按给定文字原样渲染；不擅自补/删 |
| `double_space` | warn | 目标文字中间有连续空格 | 案例给定时按给定渲染；仅提示 |
| `edge_whitespace` | warn | 目标文字首尾有空白 | 空白不计入可打印文字 |
| `explicit_newline` | info | 目标文字本身含换行 | 视为作者指定的硬换行，保留 |
| `markup_converted` | info | 显式标记已转可视形式 / 仍需排版提示 | 按 `corrected` 与 `lines` 渲染，不打印标记 |
| `unit_space_advisory` | info | 数字与常见单位之间缺空格（如 `5mg`） | 仅 SI 风格建议；**不得改案例给定文字** |
| `micro_sign_advisory` | info | 出现 `ug`，可能是 `μg` 的笔误 | 仅建议；不自动改 |
| `cjk_in_english` | warn | 英文版目标文字含中日韩字符 | 核对案例是否确实如此；不擅自翻译 |
| `original_missing` | info | 输入未给原文 | 可用视觉读原图后补录 `original`；不要编造 |
| `layout_overflow` | warn | 即使缩到最小字号，不可断 token 仍超宽 | 目检时允许轻微超宽或按提示放宽约束，不删字 |
| `layout_collision` | warn | 估算文本块在尝试平移后仍与显式障碍/其他标签框重叠 | 目检时手动调整位置，保持对象关系 |
| `layout_shift` | info | 估算为避让做了平移 | 按提示的位置微调 |

## 5. “原文 → 改为 → 依据”怎么来

- `original`：`case.json`/表格/补录里的原文；没有就为 `null`，并在 `label_check.md` 显示“（输入未给出原文）”。
- `corrected`：`display`（见第 3 节）；缺目标文字为 `null` 且状态 `unresolved`。
- `basis`：输入给的 `basis`/`reason`/`source`/备注；否则写“输入给定文字（出处字段/文件行号）；输入未提供额外文字依据”。**永不编造理由**。
- `source_refs`：JSON 指针或 `task.md#L行号`，可回溯。
- `change_type`（自动归类，启发式，仅说明）：未改动 / 大小写空白规范化 / 上下标符号修正 / 数字编号变更 / 语言版本转换 / 拼写符号局部修正（编辑距离）/ 单位符号写法修正 / 整条改写 / 未解析 / 原文缺失。

## 6. 典型错误与正确做法

1. **拼写**：`Temprature (°C)` → `Temperature (°C)`。只改给定文字；周围标签不动。
2. **空格**：`Catalyst loading(wt%)` → `Catalyst loading (wt%)`，不要顺带把 `wt%` 改成 `wt %`。
3. **化学式下标**：输入若给 `CO₂`（或 `CO_{2}`）→ 渲染 `CO₂`；输入若就是 `CO2` 且没有任何标记 → 渲染 `CO2`，不擅自加下标。
4. **单位上标**：`Raman shift (cm^{-1})` → 渲染 `Raman shift (cm⁻¹)`；不得输出 `cm^{-1}` 字面量。
5. **希腊字母**：`α-Fe`、`ΔG`、`λ_ex`（`λₑₓ`）按给定；不得写成 `a-Fe`、`DG`、`Aex`。
6. **数字**：`87.5%` 不得变 `87.5 %` 或 `87,5%`（除非案例如此给定）；`25 ± 0.5 °C` 的 `±` 与数字必须齐全。
7. **语言版本**：英文版不得为了“更好懂”而加上中文；双语版缺一侧就标 `unresolved`，绝不自己翻译。
8. **长标签**：只换行/缩小（在规则内），不删限定词；不把 `Normalized` 缩成 `Norm.`。
