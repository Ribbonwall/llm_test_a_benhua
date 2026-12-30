# 题页 · 录题核对台

[30秒演示](demo.mp4) · [实验报告](REPORT.md) · [统一输出协议 v1 与校验](schema/README.md)

把一张题图转成可核对的录题草稿。左侧放大原图，右侧按阅读顺序逐题核对题干、TeX 和选项，可复制 JSON。最值得看的是：**一页多题有没有漏，选项有没有串到下一题，公式有没有丢负号。**

题干和每条选项按 Markdown 预览，`$…$` 行内公式和 `$$…$$` 块级公式由本地 KaTeX 渲染，预览失败时保留原文，不改动 JSON。

一次视觉模型调用同时看版面和文字。先做 OCR 再分题，容易在转成纯文本时丢掉分栏、上下标和选项归属；这次不另搭需要逐段标注验收的流水线。只转录，不答题、不补猜，避免把推断混进原文。结构合法也可能抄错数值，因此不自动入库。

## 本地启动

需要 uv、Python 3.11。实时识别需支持图片输入和 OpenAI 兼容 **Responses SSE** 的模型服务，只有 Chat Completions 不够。服务端会在地址后追加 `/responses`。在同一终端安全注入 `VLM_API_KEY`，不要写进仓库，再替换下列地址和模型名：

```sh
export VLM_BASE_URL=https://example.com/v1
export VLM_MODEL=your-vision-model
export VLM_INPUT_USD_PER_M=1 VLM_OUTPUT_USD_PER_M=5
uv run app.py
```

打开 <http://127.0.0.1:8765/>，拖入 PNG、JPEG 或 WebP（最多 10 MiB）。点击「开始识别」才会把处理后的图片发往模型服务，请只用获授权的图片。默认 full 长边上限 2048 像素，small 为 768。以上单价假设每百万输入、输出 token 分别为 1、5 美元，**不是厂商报价**。缺单价、缺用量或重试后总成本不明时显示「—」，不按零计。

只看已有结果可免密钥启动：

```sh
VLM_REPLAY_DIR=.../目录 uv run app.py
```

该目录须含 `images/<id>.png` 和本项目生成的 `predictions.jsonl`。启动时核对唯一 ID 与原图 SHA-256；点击「离线回放」下的样例不调用模型。

## 批量复现与评分

在仓库根目录执行，`D` 指向可信的官方数据包。下例固定图间冷却 6 秒，关闭 TeX 上下标规范化，仅切换分辨率。实时推理会产生费用；输出文件必须不存在。

```sh
D=./dataset_a_vlm
for p in small full; do
  uv run infer.py --images "$D/images" --output "$p.jsonl" \
    --profile "$p" --interval 6 --raw-tex &&
  uv run python "$D/eval.py" --pred "$p.jsonl" --gt "$D/ground_truth.jsonl"
done
uv run analyze.py --dataset "$D" --pred small.jsonl full.jsonl
```

CLI 不递归，每图一行，以去扩展名的文件名为 ID。顶层 `is_valid_question`、`question_count` 由 `questions` 派生；每题含 `stem` 和不带编号的 `options`，无选项时为 `[]`。转录或写日志失败会返回非零；此时检查输出，仍应对完整文件运行上面的官方评分命令，不删失败行。

官方脚本与五项等权评分不改。关键项都在，选项顺序却可能全错。`analyze.py` 另查选项整组按序匹配率、漏题、耗时 P95 和成本覆盖率；反转参考选项只是合成探针，不是预测。受控对比和离线消融见实验报告。公开集仅 20 图，逐图调规则很容易过拟合；推广前需按来源隔离新样本，分层复核手写、多栏和密集公式。

## 出错时怎么查

1. 局部不清且模型标疑时为 `review`，对照原图；非题或严重残缺返回空题组时为 `rejected`，建议重拍。断流、非法 JSON、字段异常或超时为 `error`，不采纳半截结果。后两类都可能是零题，不能把服务故障算作正确拒识。
2. 从页面或 `meta.trace_id` 复制追踪号，执行 `grep -F '追踪号' "${VLM_LOG_DIR:-logs}/attempts.jsonl"`。按 `attempt` 看 `http_status`、`error_type` 和 `timeout_reason`。401/403 先核凭据和模型权限；HTTP 200 仍报 `invalid_response`，先确认网关能透传 `response.output_text.delta` 和 `response.completed`。超时看是套接字等待还是总预算耗尽。没记录先看 `meta.log_written` 和目录权限。
3. 默认尝试日志新建权限 `0600`，记录图片摘要、模型、提示词版本、耗时与用量，不写原图、题文、原始响应或密钥。预测文件含正文，须另行保护。收到投诉后，先按追踪号定位版本，经授权取得脱敏样例，人工标出正确题序和易错字符，加入回归集；修复后同时复测同类样例与独立留出集。

## 预算与规模（估算，非实测）

预算降至 1/5，优先压模型调用成本：先去重，再测清晰单题走 small、密集公式保留 full。缩图不等于总价降五倍，输出仍计费；若超支，试更便宜的模型，以漏题和关键符号错误率决定能否替换，不撤校验。

日均 10 万图约 1.16 图/秒。假设每图耗时 10 秒、输入 1500、输出 500 token，均匀到达需约 12 个在途请求、约 14 万 token/分钟，按上述单价约 400 美元/日，未含峰值和重试。当前串行 CLI 无法承载；先核实模型限额，再用有界队列控并发，监测积压和 429。

## AI 使用说明

候选人明确要求从空仓重新跑，不复用旧项目。AI 参与设计、编码、实验与审查。未沿用 AI 初版的两项做法：逐条正则去编号会误删 `A、C` 这类正文，改为整组选项从 A 连续、样式一致且通过歧义检查才去标；固定等 1 秒可能反复撞限，改为仅首次 429 按数字型 `Retry-After` 等待，缺失或无法解析才回退 1 秒。最多重试一次，两次共用 90 秒总预算；等待超过 30 秒或剩余时间不足就停止。
