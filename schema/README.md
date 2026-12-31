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

Web 视觉转录（`transcribe-layout-v4`）和本地 `paddle-layout` 都输出以下定位字段。旧版 `transcribe-figures-v2` 回放只有配图字段，没有整题框。

- `bbox`：整题框，包含题干、小问、选项及配图。无法可靠定位时可为 `null`。
- `figures`：配图数组，无图用 `[]`。例如 `[{"bbox":[100,200,450,600],"caption":"几何图"}]`。每个 `bbox` 只框一幅图及其图号、图注；`caption` 为简短图类，手工框选时为空字符串。

两种框均为 `[左,上,右,下]`，以**整页**左上角为原点，按整页宽、高分别归一化，满足 `0 ≤ 左 < 右 ≤ 1000`、`0 ≤ 上 < 下 ≤ 1000`。JSON 保存坐标，不嵌入裁片。

Web 整页视觉转录的整题框缺失、无效或在多题页占整页面积至少 95% 时置为 `null`；无效配图项单独丢弃。两者均触发 `review`，保留可读文字和其他有效配图。题框大幅重叠、配图明显超出所属题框也会触发复核。

### Web 图文排版

`stem`、`options` 保留原文纯文本和 `$TeX$`，不含配图标记。可选的 `display` 单独保存 Markdown，例如 `{"stem_md":"如图，{{fig:1}}求面积。","options_md":[],"source":"vlm"}`。`source` 为 `vlm`、`paddle` 或 `fallback`（含手调）。

- `options_md` 与选项一一对应。`{{fig:1}}` 指本题 `figures[0]`，不是印刷图号。有效图位要求题干和选项合计每图恰好一次；并排图可连写。图中文字由切片呈现，图外引用仍属正文。
- 预览核对去标记后的文字（忽略空白）、图号和图框。旧回放缺 `display` 或校验失败时，用原文字段，配图附在题干后。Markdown 或公式渲染失败时可按原文显示，不改写原文。

### Web 串联接口

`GET /api/methods` 返回 `hybrid: true` 时可用。`POST /api/hybrid` 的四个查询参数均必填：`profile` 为 `full` 或 `small`，`model` 和 `effort` 从 `models` 和 `efforts[model]` 选取，`teach=0` 仅转录，`teach=1` 加自动解析。请求体为图片原始字节。以下示例会联网计费：

```sh
curl -N -H 'Content-Type: image/png' --data-binary @page.png \
  'http://127.0.0.1:8765/api/hybrid?profile=full&model=glm-5.3-flash&effort=high&teach=1'
```

响应为 UTF-8 NDJSON（`application/x-ndjson`），每行一个对象。`layout` 报告切题开始和题数，`transcribe`、`enrich` 报告逐题进度，例如 `{"stage":"transcribe","order":2,"total":3}`。只取 `stage="done"` 的 `result` 作为整页结果；收到 `stage="error"` 看 `notice`，缺 `done` 即未完成，不能只看 HTTP 200。

- 有题时整页为 `review`，题序和框沿用 Paddle。`transcribe-crop-v1` 使用切片内相对坐标，输出页仍保存整页坐标。每题 `transcription` 含 `source`、`status`、`notice`、`meta`：`vlm` 的 `ok` 或 `review` 更新题干、选项及标签；`paddle` 的 `skipped`（跳过）或 `fallback`（转录失败或题数不为一）保留 OCR。
- `meta.pipeline="hybrid"`，`meta.layout` 保留本地元数据，`meta.calls` 按 `order`、`stage` 记录各次转录和自动解析，转录的 `attempt_usage` 含重试明细。任一调用的用量或费用未知，对应页级合计为 `null`。Web 另以 `usage.current` 汇入本次调用和后续手动补全，`usage.history` 存回放历史，不要与 `meta.calls` 重复累加。

### Web 逐题补全

`enrichment`：独立的 AI 补全结果，含 `status`、`notice`、`answer`、`explanation`、`subject`、`question_type`、`knowledge_points`（数组）、`difficulty`、`difficulty_reason` 和 `meta`。`meta.source` 为 `ai_generated`，追踪号、耗时和费用与转录分开。`ok` 是参考解答，`review` 或 `error` 时答案和解析留空；手动补全失败不替换原结果。补全不改变转录状态。

`enrich-v2` 的 `answer` 和 `explanation` 不含配图标记。成功时另存 `enrichment.display`（`answer_md`、`explanation_md`、`source`）。仅按需引用本题配图，两字段合计每图最多一次；保留有效引用时为 `vlm`，否则为 `fallback`。旧结果或排版校验失败时只显示答案和解析原文，不自动附图。

串联自动解析只发送本题切片和本题内容；手动补全（含重新补全）仍需确认联网发送整页图和本题内容，另行计费。手动修改整题框不影响补全。增删配图或手调放置位置会清除该题已有的 AI 补全结果，并从 JSON 中移除该题的 `enrichment`。`enrichment.meta.question_sha256` 对应生成时的[单题输入](../enrich.py)，不是整页图片摘要。

## 校验

[JSON Schema 2020-12](result.schema.json) 描述单行基础结构。下列校验针对 v1 核心字段，不验证逐题扩展内容。精确题数、顺序、ID 拼接和标签对应关系由标准库函数 `validate_result` 一并校验，失败抛出 `ValueError`。在仓库根目录执行：

```sh
python -c 'import json, sys
from result_contract import validate_result
for line in sys.stdin:
    validate_result(json.loads(line))' < predictions.jsonl
```
