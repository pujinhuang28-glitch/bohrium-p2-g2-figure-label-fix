# 示例（全部为自造示例，不是正式案例结果）

本目录只含文本文件（符合提交包的文本类型限制）；**不含任何正式案例的图稿、输入或结果**。示例数据由本 Skill 作者自造，用于说明输入形态、补录格式与自测覆盖范围。

## 目录

| 路径 | 内容 |
|---|---|
| `sample_case/input/case.json` | 示例案例：英文 2 标签改成中英双语，`output_contract` 5 字段 |
| `sample_case/input/task.md` | 示例任务说明（`输出中英双语版本；中文在上、英文在下。` + 标签表） |
| `sample_case/input/figure.svg` | 示例用文本图稿（SVG 是允许的文本类型；正式案例一般给 PNG/JPEG 原图，本示例用它代替二进制图） |
| `sample_labels_override.json` | 补录文件格式示例（`labels_override.json`，字段说明见 `references/labels-schema.md`） |
| `selftest_results.md` | 三份自造自测数据（常规/边界/缺失异常）的实际运行结果摘要 |

## 在示例上运行 `prepare`

```bash
python /skills/weekly-skill/scripts/g2_skill.py prepare --input examples/sample_case/input --work /tmp/g2demo/work --output /tmp/g2demo/out
```

本机（Python 3.11.16）实跑得到：`case_id=example-label-fix`、`mode=bilingual`、2 个标签均可编辑、主图 `figure.svg (640x400)`、job `bilingual` → 计划输出 `/tmp/g2demo/out/figure_bilingual.svg`、提示词 `/tmp/g2demo/work/prompts/bilingual.md`。`brief.md` 中双语顺序识别为 `['zh', 'en']`（来自 `task.md` 的“中文在上、英文在下”）。

示例只演示 `prepare`；因为本机没有生图模型，示例不附带 `finalize` 的图稿与 `result.json`。完整 `prepare → 合成夹具 → finalize` 的成功/部分成功路径与断言见 `selftest_results.md`（合成夹具是 Pillow 画的测试图，不是生图模型输出）。

## 用补录文件补标签

当 `case.json` 没给出标签、或 `task.md` 只有文字描述时，可把标签写进 `labels_override.json`（结构见 `sample_labels_override.json`），再运行：

```bash
python /skills/weekly-skill/scripts/g2_skill.py prepare --input /input --work /app/work/g2 --output /app/output --labels-file /app/work/g2/labels_override.json
```

同 id/同原文合并覆盖、新 id 追加；字段名可用 `original`、`zh`、`en`、`correct`、`position`、`object`、`basis`、`bbox`、`max_chars`、`max_width_px`、`font` 等（完整别名见 `references/labels-schema.md`）。
