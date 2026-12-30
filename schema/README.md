# 题页统一输出协议 v1

每图一个 JSON 对象，批量输出每行一个。引擎把已清洗的 `stem` 和 `options` 交给 `result_contract.build_result`，不让模型生成编号或统计值。`schema_version` 为 `"1.0"`。保留评分字段 `id`、`questions`、`question_count`（数组长度）、`is_valid_question`（数组非空）。旧评分文件和旧回放无需补字段。

## 定位与复核

- `id` 是样本 ID。阅读顺序从 1 开始，例：`id="page7"` 的第二题是 `questions[1]`，`order=2`、`question_id="page7#2"`。这是图内的次序标识，不是跨版本语义 ID；分题变化时同一编号可能指向不同内容。
- 跨行题干仍放在一个 `stem` 字符串中，换行写作 `\n`。公式用 `$TeX$` 原位保留在题干或选项中。配图目前只通过 `meta.image_sha256` 关联原图，不单独输出配图、坐标、题型或答案。
- `options` 按原顺序存正文字符串，`option_labels` 同下标对应，按 A…Z、AA、AB… 派生，仅用于显示和关联，不代表原始标号。无选项时二者都是 `[]`。
- `ok`（完成）、`review`（需复核）都有题；`rejected`（非题或严重残缺）和 `error`（处理失败）都为零题。`notice` 给出提示。仅 `error` 时 `meta.error_type` 为非空错误类型，其他情况为 `null`。预检失败可能尚未配置模型，此时 `model` 可为 `""`。`cost_usd: null` 表示费用未知。

Judge 建议独立存旁表，不回写预测。用 `meta.trace_id` + `meta.image_sha256` + `question_id` + 字段路径（如 `options[1]`）+ 预测摘要（如规范序列化 `questions` 后的 SHA-256）关联，区分复用追踪号和原图的离线消融。

## 校验

[JSON Schema 2020-12](result.schema.json) 描述单行结构。精确题数、顺序、ID 拼接和标签对应关系由标准库函数 `validate_result` 一并校验，失败抛出 `ValueError`。在仓库根目录执行：

```sh
python -c 'import json, sys
from result_contract import validate_result
for line in sys.stdin:
    validate_result(json.loads(line))' < predictions.jsonl
```
