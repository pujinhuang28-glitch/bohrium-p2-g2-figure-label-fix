# 输入、补录与结果契约参考（labels & contract schema）

本文件补充 `SKILL.md` 第 4、5 节，说明 `case.json` / `labels_override.json` / `output_contract` 的容忍字段与兜底行为。

## 1. 输入目录

`prepare` 会扫描 `--input` 目录（默认 `/input`）下的所有文件：

- `case.json`：首选；不存在时尝试根目录下带 `case_id` / `labels` / `output_contract` 键的其它 `*.json`；
- `task.md`：首选；不存在时取第一个 `*.md`；
- 图像：扩展名 `.png .jpg .jpeg .webp .bmp .gif .tif .tiff .svg`。主图选择顺序：被 `case.json`/`task.md` 明确引用的文件名 > 名字含 `figure/fig/image/plot/original/input/原图` > 格式与路径更浅者；**只处理一张主图**，其余列在 `warnings` 与 `brief.md` 的 “other input images (not processed)” 里，不参与编辑；
- 其它文件（`resources.yaml`、CSV 等）仅登记在 `case_digest.json` 的 `input_files`，不解析。

## 2. `case.json` 的容忍字段（不区分大小写，忽略空格/下划线/连字符）

| 语义 | 常见键名 |
|---|---|
| `case_id` | `case_id`、`id`、`case`、`编号`、`案例编号` |
| 语言 | `language`、`target_language`、`output_language`、`languages`、`required_languages`、`language_version`、`lang`、`locale`、`输出语言`、`目标语言`、`语言版本` |
| 标签列表 | `labels`、`target_labels`、`corrections`、`edits`、`items`、`annotations`、`text_items`、`标签`、`目标标签`、`标签表` |
| 术语表 | `glossary`、`terms`、`translations`、`bilingual_table`、`term_table`、`dictionary`、`mapping`、`pairs`、`术语表`、`中英对照表` |
| 字体 | `font`、`fonts`、`font_family`、`font_requirements`、`typography`、`字体`、`字体要求` |
| 行宽 | `max_width`、`max_width_px`、`max_line_width`、`max_chars`、`max_chars_per_line`、`max_line_chars`、`最大宽度`、`每行字数` |
| 双语顺序 | `bilingual_order`、`language_order`、`order`、`双语顺序` |
| 双语样式 | `bilingual_style`、`bilingual_format`、`separator`、`inline`/`two_line`、`同一行`、`两行` |
| 障碍框 | `obstacles`、`avoid`、`avoid_regions`、`避让区域` |
| 输出契约 | `output_contract`、`contract`、`输出契约` |

语言值可写 `zh`/`cn`/`chinese`/`中文`、`en`/`english`/`英文`、`bilingual`/`双语`/`中英`、`zh-en`；`task.md` 中的 `输出语言：英文`、`请输出中英双语版本`、`English only`、`Produce a bilingual version` 等也会被识别（`输出中文、英文或双语版本` 这类“选项罗列”会被忽略并视为未指定）。

### 标签条目字段

| 语义 | 接受键名（示例） | 说明 |
|---|---|---|
| id | `id`、`label_id`、`no`、`编号` | 缺省自动分配 `L01`…；重复 id 会自动加后缀 |
| 原文 | `original`、`old`、`before`、`wrong`、`error`、`current`、`原文`、`错误文字` | 原图上现有文字；缺省为 `null`（不编造） |
| 直接目标 | `correct`、`replacement`、`to`、`target`、`new`、`fixed`、`改为`、`正确文字` | 单语言或单文本模式的准确文字 |
| 中文/英文 | `zh`/`cn`/`chinese`/`中文`、`en`/`eng`/`english`/`英文` | 双语版两列 |
| 语言映射 | `translations: {"zh": ..., "en": ...}`、`bilingual: [...]`、`text: {...}`、`pairs: [zh, en]` | 列表按“含汉字者=zh”判定；否则按 `[zh, en]` 顺序 |
| 合并双语 | `combined`/`bilingual`/`both` + 字符串（可含 `\n`） | 整块渲染，不拆分 |
| 依据 | `basis`、`reason`、`source`、`evidence`、`note`、`依据`、`来源` | 进入 `label_check.basis` |
| 位置 | `position`、`location`、`region`、`坐标`、`位置`（字符串或 bbox） | 任意文本或 `{x,y,w,h}` |
| 对象 | `object`、`attached_to`、`points_to`、`target_object`、`对象`、`指向` | 与位置一起进入提示词 |
| 位置框 | `bbox`、`box`、`rect`、`bounds`（或位置字段本身是坐标） | 归一化为 `[x0,y0,x1,y1]`；缺省不估算坐标 |
| 行宽约束 | `max_width_px`、`max_width`、`max_chars`、`max_chars_per_line` | 字符串如 `"240px"` 也能解析 |
| 字号 | `font`、`font_family`、`font_size`、`size`、`字号`、`字体` | 标签级覆盖全局 |
| 最小字号 | `min_font`、`min_font_size`、`最小字号` | 缩放不低于该值（或原字号 80%） |

`bbox` 数值解释：

- 列表/字符串 `[x, y, w, h]`（字符串取前 4 个数）；
- 字典 `{x, y, w, h}`、`{x, y, width, height}`、`{x0, y0, x1, y1}`、`{left, top, right, bottom}`；
- 只接受正宽高；缺省或不可解析时不估算坐标（不报错）。

### 术语表

- 字典 `{原文词: "译文"}`、`{原文词: {"zh": ..., "en": ...}}`、`{原文词: [zh, en]}`；
- 列表 `[{"term"/"original"/"source": ..., "zh": ..., "en": ...}, ...]` 或 `[[zh, en], ...]`、`"a = b"`；
- 只按**原文精确匹配**（忽略首尾空白/大小写/连续空白差异）补齐缺失语言；匹配不上不猜测。

## 3. 语言模式与目标解析

| `--language` | 需要的目标 | 目标解析 |
|---|---|---|
| `zh` | `zh` | `zh` 字段 > 直接目标 > 术语表；缺则 unresolved |
| `en` | `en` | `en` 字段 > 直接目标 > 术语表；缺则 unresolved |
| `bilingual` | `zh` 和 `en` | 两字段齐全；只有一个显式语言 + 一个通用直接目标时，直接目标补缺的那一侧并在 `notes` 说明；否则缺侧 unresolved；`combined` 整块亦可 |
| `single` | 单一文本 | 直接目标 > `zh`/`en`（优先 zh）> 术语表；不新增语言版本；语言模式无法判定时的保守兜底 |
| `auto`（默认） | 自动判定 | 优先级：`--language` > `case.json` 语言字段 > `labels_override.json` 的 `languages` > `task.md` 明确语句 > 从标签字段推断（中英齐全→bilingual；仅一种→该语言；有直接目标→single）> `single` 兜底；推断/兜底都会写 WARN |

## 4. `labels_override.json`

最小示例：

```json
{
  "languages": ["en"],
  "labels": [
    {
      "id": "L1",
      "original": "Temprature (°C)",
      "en": "Temperature (°C)",
      "position": "y-axis title, vertical center",
      "object": "y-axis",
      "basis": "task.md 第 2 行：拼写错误",
      "bbox": [24, 180, 40, 260],
      "max_chars": 18
    }
  ]
}
```

- 顶层可为数组，或含 `labels` 的对象；`labels` 也可是 `{id: {...}}` 映射或列式 `{original: [...], en: [...], zh: [...]}`；
- 同 id 或同 `original` 的条目**覆盖**已解析标签的对应字段；新 id 追加；
- 可用 `languages` 覆盖语言模式（优先级低于 `--language` 与 `case.json` 语言字段）；
- 引用 `task.md` 的条目可把 `"source"`/`"basis"` 写为 `"task.md#L12"` 或直接写自然语言说明。

## 5. `output_contract` 归一化与字段映射

支持形态：

```json
{"updated_images": {"type": "array"}, "label_check": {"type": "string"}, "status": {"type": "string"}}
```

或包装形态 `{"required_fields": [...], "required_files": ["figure_en.png"]}`、`{"fields": {...}}`、`{"properties": {...}, "required": [...]}`、列表 `["field", ...]` 或 `[{"name": "field", "type": "..."}]`。类型：`string`、`array`、`object`、`boolean`、`number`、`integer`。

| 字段名特征 | 值 |
|---|---|
| `case_id` / `id` / `编号` | `case_id` |
| `status` | `complete` / `partial` |
| `language*` / `locale*` | 模式或语言列表（按类型） |
| `*image*` / `*figure*` / `*fig*` / `*picture*` / `*plot*` / `*artwork*` / `*img*`（非 prompt/count/language） | 生成图相对路径（array→列表，string→单张或列表，object→按语言映射）；含 `count`/`num`→数量 |
| `*label*`/`*text*`/`*annotation*` 且含 `check`/`audit`/`proof`/`table`/`list`/`record`/`review`/`correction`/`核对`/`清单`，或 `label_check`/`label_audit`/`text_corrections` | array→行记录数组；object→`{case_id, languages, items, summary}`；string→`label_check.md` 路径；number→行数；boolean→`true` |
| `*change*` / `*diff*` / `*modif*` / `*rollback*` | array→`changes` 列表；object→完整 `changes.json` 对象；string→`changes.json`；number→条数 |
| `prompt*` | 提示词文件绝对路径列表 |
| `*verify*` / `*qa*` / `*report*` / `*audit*` / `*preflight*`（非 label） | `verify_report.json` 路径或对象 |
| `uncertainty` / `limitation*` / `caveat` / `risk` | 限制列表（与 `limitations` 相同） |
| `notes` / `note` / `remark` / `comment` / `memo` | 说明列表 |
| `summary` / `description` / `abstract` / `caption` | 一句话摘要 |
| `font*` / `typography*` / `字体` | 字体要求对象 |
| `layout*` / `wrap*` / `placement*` / `排版` | 排版配置对象 |
| `environment` / `runtime` / `env` / `python` | 环境探测对象 |
| `timestamp` / `time` / `date` / `generated` / `created` | UTC 时间戳 |
| `skill` / `tool` / `generator` / `model` | `figure-label-fix-bilingual 1.0.0` |
| `code*` / `script*` | `[]`（运行时不额外生成代码文件） |
| `*output*` / `*artifact*` / `*deliverable*` / `*file*` / `*path*`（未命中以上） | array→产物相对路径列表；object→`{artifacts, result}`；string→`result.json`；`output_filename`/`output_file`/`output_path`→生成图文件名 |
| `*count*` / `*number_of*` / `num*` | 对应对象数量 |
| 未识别且声明了类型 | array→`[]`；object→`{"note": "unrecognized contract field; see artifacts", "artifacts": [...]}`；string→摘要；boolean→`false`；number→`0` |
| 未识别且未声明类型 | `null`，`C01` 记 WARN（不视为缺失） |

- 声明的必需字段若仍为 `null`（仅限声明了类型的字段）→ `C01` FAIL，`status=partial`；
- `contract.file_patterns`（来自 `output_contract` 中 file/path/pattern 类键的值）会在输出目录按字面/glob 核对 → `C02`；缺失则 FAIL；
- 特殊语义用 `--contract-values FILE`：JSON 对象，覆盖/追加顶层字段（优先级最高；覆盖 `label_check` 等字段时按给定值写入 `result.json`，但 `case_id`、`status`、`skill`、`outputs`、`checks` 等保留字段不被覆盖）。`uncertainty`/`notes` 等保留字段由脚本统一生成，若需追加说明请用 `work/visual_qa.md` 或写入 `limitations` 无法覆盖时在评测回复中说明。

## 6. 产物文件清单（`/app/output`）

| 文件 | 生成时机 | 内容 |
|---|---|---|
| `<原图名>_<语言>.<ext>`（或契约指定名） | 评测 Agent 调用生图模型后 | 对应语言版本图稿 |
| `label_check.md` / `.json` / `.csv` | `finalize` | 逐条 `原文 → 改为 → 依据`，每语言一行；含换行/字号/状态/问题/出处 |
| `changes.json` | `finalize` | 改动清单、依据、自动归类、回滚信息（原图 sha256、原文字、原位置） |
| `verify_report.json` | `finalize` | 每条检查（pass/warn/fail/info/skipped/manual_required）、图像元数据、像素差异、环境 |
| `result.json` | `finalize` | `case_id`、`status`、语言、全部 `output_contract` 字段、`limitations`/`uncertainty`/`notes`/`checks`/`outputs`/`contract_fill` 等 |

## 7. 退出码与兜底

- `prepare`：输入目录不存在 → 1；`labels_override.json` 非法 → 1；其它情况（缺 `case.json`、语言推断、标签为 0、图像缺失、多图只取主图）→ 0 并把原因写进 `brief.md` 与 `warnings`。
- `finalize`：`complete` → 0；`partial`（缺图、缺目标文字、契约字段未填、无 job 等）→ 2；无法读取工作文件/参数错误 → 1。
- 缺少 Pillow：PNG 头/像素差用标准库；JPEG/WebP/BMP/GIF/SVG 头信息仍可解析尺寸（SVG/JPEG/WebP/BMP/GIF），但非 PNG 像素差跳过并写 `limitations`；不会崩溃。
- 编码：所有读写 UTF-8；Windows 下 stdout 自动切 UTF-8（`reconfigure`），`case.json` 兼容 UTF-8 BOM。
- 不联网、不写 `--input` 目录、不覆盖原图；`finalize` 只写 `--output` 目录。
- 人工目检记录（可选）：`/app/work/g2/visual_qa.md` 每行一条；`LIMITATION:` 前缀的行并入 `result.json.limitations`，其余行并入 `notes`，`verify_report.json` 增加 `V02`（`info`，注明 manual QA）。它不是自动检查，不能替代 `V01` 的目检要求。
