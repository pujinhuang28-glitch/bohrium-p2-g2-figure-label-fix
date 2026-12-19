# 自造自测数据结果摘要（示例 / 自造，不是正式案例结果）

> 环境：Windows 11、Python 3.11.16、Pillow 12.3.0。**未调用任何生图模型。** 三份数据的“生成图”是 Pillow 画的合成夹具，只用于验证 `finalize` 的图稿校验与结果产物；不是生图模型输出，也不是任何正式案例的结果。运行器与数据在作品仓库的 `work/G2/` 下（不属于提交包）。

## 数据与结果

| 数据 | 覆盖 | `prepare`/`finalize` 退出码 | `status` | `label_check` 行数 | 关键观察 |
|---|---|---|---|---|---|
| 常规（英文 4 标签） | 拼写、括号前空格、CO₂ 下标；`output_contract` 7 字段（含 `output_filename`） | 0 / 0 | `complete` | 4 | 行内容与 `case.json` 原文/改为/依据逐条一致；`updated_images=["figure_en.png"]`；只生成 1 张图；像素差 `material_changed_ratio=0.011176` |
| 边界（中英双语 5 标签） | 长标签换行、`max_chars`、`max_width_px`、`bbox`、`cm^{-1}` 标记、每语言行宽上限 | 0 / 0 | `complete` | 10 | `L01` 中文 1 行/英文 3 行；`L05` 英文 2 行；`L04.en` `given="Raman shift (cm^{-1})"` → `corrected="Raman shift (cm⁻¹)"`；`bbox` 归一化 `[800,250,990,340]`；全部 `fits=true`；像素差 `material_changed_ratio=0.016262` |
| 缺失/异常（双语缺英文、空中文、括号未闭合、未声明类型契约字段） | `unresolved` 保留原样、不猜译文；`partial` 与退出码 2；契约字段兜底 | 0 / **2** | `partial` | 8 | `L02`/`L04` 为 `unresolved`；提示词只编辑 `L01`/`L03`；`P04` FAIL；`C01` WARN（`reviewer_verdict` 为 `null`）；`contract_missing=[]`；`limitations` 列出未解析原因；像素差 `material_changed_ratio=0.006724` |

## 断言与自检

- `run_selftests.py`：**282/282 断言通过**，覆盖 3 份数据全流程、语言覆盖（`single` 兜底 + `--language en` 覆盖）、三个脚本 `--self-test`、`check_docs` 与 `kit/selfcheck.py`。
- `g2_core.py --self-test`：**85/85**；`g2_skill.py --self-test`：**39/39**；`check_docs.py --self-test`：**7/7**。
- `check_docs.py`（实际执行各脚本 `--help` 核对文档命令/参数）：**28/28 项通过，0 error、0 warning**。
- `kit/selfcheck.py`：13 项检查，**0 ERROR / 1 WARN**（唯一 WARN：`GITHUB_URL.txt` 未提供，按任务要求留给提交主会话，本包未创建）。
- 无 Pillow 降级：屏蔽 `PIL` 导入后，`g2_core.py --self-test` 仍 **85/85**、`g2_skill.py --self-test` 仍 **39/39** 通过（PNG 解码与像素差走标准库）。

## 没有验证的部分

- 真实生图模型的生成效果（本机没有生图工具，未在 Harbor 容器/Linux 实测）；
- 渲染文字的 OCR 核对（脚本不做 OCR，`V01` 为 `manual_required`）；
- 非 PNG 在无 Pillow 时的像素差（按设计跳过并写入 `limitations`）；
- ROI 像素差在真实数据上的表现（三份数据的标签未全部带数值 `bbox`；该分支只在 `g2_core --self-test` 的合成 PNG 上验证）。
