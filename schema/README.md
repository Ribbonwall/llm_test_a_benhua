# 题页统一输出协议 v1

每图一个 JSON 对象，批量输出每行一个。引擎把已清洗的 `stem` 和 `options` 交给 `result_contract.build_result`，不让模型生成编号或统计值。`schema_version` 为 `"1.0"`。保留评分字段 `id`、`questions`、`question_count`（数组长度）、`is_valid_question`（数组非空）。旧评分文件和旧回放无需补字段。

## 定位与复核

- `id` 是样本 ID。阅读顺序从 1 开始，例：`id="page7"` 的第二题是 `questions[1]`，`order=2`、`question_id="page7#2"`。这是图内的次序标识，不是跨版本语义 ID；分题变化时同一编号可能指向不同内容。
- 跨行题干仍放在一个 `stem` 字符串中，换行写作 `\n`。公式用 `$TeX$` 原位保留在题干或选项中。`meta.image_sha256` 关联整张原图。CLI 只转录，不补答案。
- `options` 按原顺序存正文字符串，`option_labels` 同下标对应，按 A…Z、AA、AB… 派生，仅用于显示和关联，不代表原始标号。无选项时二者都是 `[]`。
- `ok`（完成）、`review`（需复核）都有题；`rejected`（非题或严重残缺）和 `error`（处理失败）都为零题。`notice` 给出提示。仅 `error` 时 `meta.error_type` 为非空错误类型，其他情况为 `null`。预检失败可能尚未配置模型，此时 `model` 可为 `""`。`cost_usd: null` 表示费用未知。

Judge 建议独立存旁表，不回写预测。用 `meta.trace_id` + `meta.image_sha256` + `question_id` + 字段路径（如 `options[1]`）+ 预测摘要（如规范序列化 `questions` 后的 SHA-256）关联，区分复用追踪号和原图的离线消融。

## 逐题扩展（选填）

`questions[i]` 可附加以下字段，均不参与题数或有效性计算。`schema_version` 指输出协议版本，不是[提示词版本](../PROMPTS.md)。

Web 视觉转录（`transcribe-layout-v3`）和本地 `paddle-layout` 都输出以下定位字段。旧版 `transcribe-figures-v2` 回放只有配图字段，没有整题框。

- `bbox`：整题框，包含题干、小问、选项及配图。无法可靠定位时可为 `null`。
- `figures`：配图数组，无图用 `[]`。例如 `[{"bbox":[100,200,450,600],"caption":"几何图"}]`。每个 `bbox` 只框一幅图及其图号、图注；`caption` 为简短图类，手工框选时为空字符串。

两种框均为 `[左,上,右,下]`，以**整页**左上角为原点，按整页宽、高分别归一化，满足 `0 ≤ 左 < 右 ≤ 1000`、`0 ≤ 上 < 下 ≤ 1000`。JSON 保存坐标，不嵌入裁片。

Web v3 整题框缺失、无效或在多题页占整页面积至少 95% 时置为 `null`；无效配图项单独丢弃。两者均触发 `review`，保留可读文字和其他有效配图。题框大幅重叠、配图明显超出所属题框也会触发复核。

### Web 逐题补全

`enrichment`：独立的 AI 补全结果，含 `status`、`notice`、`answer`、`explanation`、`subject`、`question_type`、`knowledge_points`（数组）、`difficulty`、`difficulty_reason` 和 `meta`。`meta.source` 为 `ai_generated`，追踪号、耗时和费用与转录分开。`ok` 是参考解答，`review` 时答案和解析留空；补全失败不替换原结果，也不改变页面转录状态。

补全需确认联网发送整页图和本题内容，另行计费。整题框只用于本地定位和切片，修改它不影响补全。增删配图会清除该题已有的 AI 补全结果，并从 JSON 中移除该题的 `enrichment`。`enrichment.meta.question_sha256` 对应生成时的[单题输入](../enrich.py)，不是整页图片摘要。

## 校验

[JSON Schema 2020-12](result.schema.json) 描述单行基础结构。下列校验针对 v1 核心字段，不验证逐题扩展内容。精确题数、顺序、ID 拼接和标签对应关系由标准库函数 `validate_result` 一并校验，失败抛出 `ValueError`。在仓库根目录执行：

```sh
python -c 'import json, sys
from result_contract import validate_result
for line in sys.stdin:
    validate_result(json.loads(line))' < predictions.jsonl
```
