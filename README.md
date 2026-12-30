# 题页 · 录题核对台

[实验报告](REPORT.md) · [统一输出协议 v1 与校验](schema/README.md)

我做了这个核对台，把一张题图转成可核对的录题草稿。左侧放大原图，右侧按阅读顺序逐题核对题干、TeX 和选项，可复制 JSON。最值得看的是：**一页多题有没有漏，选项有没有串到下一题，公式有没有丢负号。**

在 [30 秒演示 demo.mp4](demo.mp4) 的前半段，我实时调用模型识别 004，这张图仍需人工复核。随后我依次点击「离线回放」里的 018、015、004，不再调用模型。

题干和每条选项按 Markdown 预览，`$…$` 行内公式和 `$$…$$` 块级公式由本地 KaTeX 渲染，预览失败时保留原文，不改动 JSON。

一次视觉模型调用同时看版面和文字。先做 OCR 再分题，容易在转成纯文本时丢掉分栏、上下标和选项归属；这次不另搭需要逐段标注验收的流水线。只转录，不答题、不补猜，避免把推断混进原文。结构合法也可能抄错数值，因此不自动入库。

## 免密钥复现：评分与回放

我在仓库里保留了 [Flash 原始预测](results/flash-raw.jsonl)，仅含公开集 20 张图的真实预测，不含原图或标准答案。把附件解压到仓库根目录的 `dataset_a_vlm/`，用 uv 和 Python 3.11 依次执行：

```sh
uv run analyze.py --normalize-from results/flash-raw.jsonl --output dataset_a_vlm/predictions.jsonl
uv run python dataset_a_vlm/eval.py --pred dataset_a_vlm/predictions.jsonl --gt dataset_a_vlm/ground_truth.jsonl
VLM_REPLAY_DIR=./dataset_a_vlm uv run app.py
```

第一步新建 `predictions.jsonl`，不覆盖已有文件。不想写入给定数据目录时，可先将数据包复制到临时目录，再替换上述三条命令中的数据目录路径。规范化后官方总分约为 **0.9837**。

启动时会核对 `predictions.jsonl` 中的唯一 ID 和 `images/<id>.png` 的 SHA-256。打开 <http://127.0.0.1:8765/>，点击「离线回放」下的样例。回放不调用模型，显示的成本按原调用的用量统一估算：每百万 token 输入 1 美元、输出 5 美元。

## 本地启动

主项目用 uv、Python 3.11，入口是 `uv run app.py`。推荐 `glm-5.3-flash`。请把示例地址换成获授权、支持图片输入和 OpenAI 兼容 **Responses SSE** 的网关（以 `/v1` 结尾，程序追加 `/responses`；仅支持 Chat Completions 不够）。在 Bash 中预设密钥，输入时不回显，不把密钥写入命令历史或仓库：

```bash
export VLM_BASE_URL=https://example.com/v1
export VLM_MODEL=glm-5.3-flash
export VLM_INPUT_USD_PER_M=0.15 VLM_OUTPUT_USD_PER_M=0.5
IFS= read -rs -p 'VLM_API_KEY: ' VLM_API_KEY; echo
export VLM_API_KEY
uv run app.py
```

打开 <http://127.0.0.1:8765/>，拖入 PNG、JPEG 或 WebP（最多 10 MiB）。默认「完整 FULL」长边上限 2048 像素；推荐在界面手动选「精简 SMALL」（768 像素）。点击「开始识别」才会发送处理后的图片，请只用获授权的图片。

[Flash 公开价](https://docs.z.ai/guides/overview/pricing)每百万 token 输入 0.15 美元、输出 0.5 美元。报告统一按输入 1、输出 5 美元做情景比较；复现该口径时先执行 `export VLM_INPUT_USD_PER_M=1 VLM_OUTPUT_USD_PER_M=5`。两者都是估算，实际费用以服务商账单为准。缺单价、缺用量或重试后总成本不明时显示「—」，不按零计。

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

本地单测：`uv run python -m unittest discover -s tests`（有 Node.js 时也跑预览测试）。

### CPU 对照

沿用上面的 `D`。单独安装 PaddleOCR，下载并解压两份模型；`--models` 指向两个 `*_infer` 文件夹的共同父目录。推理不调用 VLM，CPU 成本另计。

```sh
uv venv --python 3.11 .venv-ocr
uv pip install --python .venv-ocr/bin/python paddleocr==3.8.0 paddlepaddle==3.3.1
mkdir -p models
curl -fLo models/det.tar https://paddle-model-ecology.bj.bcebos.com/paddlex/official_inference_model/paddle3.0.0/PP-OCRv6_small_det_infer.tar
curl -fLo models/rec.tar https://paddle-model-ecology.bj.bcebos.com/paddlex/official_inference_model/paddle3.0.0/PP-OCRv6_small_rec_infer.tar
tar -xf models/det.tar -C models
tar -xf models/rec.tar -C models
.venv-ocr/bin/python cpu_ocr.py --models models --images "$D/images" --output cpu.jsonl
uv run python "$D/eval.py" --pred cpu.jsonl --gt "$D/ground_truth.jsonl"
```

### Judge 辅助复核（可选）

这是离线批处理，不会自动触发，但执行时**会联网发送题图与预测并产生费用**。仅在获授权后运行。须主动设置与转录不同的 `JUDGE_MODEL`、专用 `JUDGE_BASE_URL`，并按上面的隐藏输入方式预设 `JUDGE_API_KEY`。以下只在子进程中覆盖配置；用真实样本 ID 替换 `--ids` 后的示例，先跑小集。

```bash
(
  [[ "${JUDGE_MODEL:?请指定评测模型}" != "${VLM_MODEL:?请保留转录模型名}" ]] || exit 1
  export VLM_MODEL="$JUDGE_MODEL"
  export VLM_BASE_URL="${JUDGE_BASE_URL:?请指定评测网关}"
  export VLM_API_KEY="${JUDGE_API_KEY:?请预设评测密钥}"
  uv run judge.py --images "$D/images" --pred small.jsonl --output judge.jsonl --ids img01 img02
)
```

`pending` 只标记待人工核对的疑点，Judge 结果不得写入 GT，也不替代官方评分。

## 出错时怎么查

1. 局部不清且模型标疑时为 `review`，对照原图；非题或严重残缺返回空题组时为 `rejected`，建议重拍。断流、非法 JSON、字段异常或超时为 `error`，不采纳半截结果。后两类都可能是零题，不能把服务故障算作正确拒识。
2. 从页面或 `meta.trace_id` 复制追踪号，执行 `grep -F '追踪号' "${VLM_LOG_DIR:-logs}/attempts.jsonl"`。按 `attempt` 看 `http_status`、`error_type` 和 `timeout_reason`。401/403 先核凭据和模型权限；HTTP 200 仍报 `invalid_response`，先确认网关能透传 `response.output_text.delta` 和 `response.completed`。超时看是套接字等待还是总预算耗尽。没记录先看 `meta.log_written` 和目录权限。
3. 默认尝试日志新建权限 `0600`，记录图片摘要、模型、提示词版本、耗时与用量，不写原图、题文、原始响应或密钥。预测文件含正文，须另行保护。收到投诉后，先按追踪号定位版本，经授权取得脱敏样例，人工标出正确题序和易错字符，加入回归集；修复后同时复测同类样例与独立留出集。

## 预算与规模（估算，非实测）

预算降至 1/5，优先压模型调用成本：先去重，再测清晰单题走 small、密集公式保留 full。缩图不等于总价降五倍，输出仍计费；若超支，试更便宜的模型，以漏题和关键符号错误率决定能否替换，不撤校验。

日均 10 万图约 1.16 图/秒。假设每图耗时 10 秒、输入 1500、输出 500 token，均匀到达需约 12 个在途请求、约 14 万 token/分钟，按报告的输入 1、输出 5 美元单价估算约 400 美元/日，未含峰值和重试。当前串行 CLI 无法承载；先核实模型限额，再用有界队列控并发，监测积压和 429。

## AI 使用说明

我从空仓重跑，不复用旧项目。为权衡成本与录题质量，而非只追求分数，我选择了极低成本的 CPU 对照，测试 Sol 和 Astra，增加 Judge 仅辅助找错，并用 Markdown 和 KaTeX 方便人工核对。AI 参与设计、编码、实验与审查。

未沿用 AI 初版的两项做法：逐条正则去编号会误删 `A、C` 这类正文，改为整组选项从 A 连续、样式一致且通过歧义检查才去标；固定等 1 秒可能反复撞限，改为仅首次 429 按数字型 `Retry-After` 等待，缺失或无法解析才回退 1 秒。最多重试一次，两次共用 90 秒总预算；等待超过 30 秒或剩余时间不足就停止。
