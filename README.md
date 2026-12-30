# 题页 · 录题核对台

[演示视频](demo.mp4) · [实验报告](REPORT.md) · [提示词原文与输入](PROMPTS.md) · [输出协议与校验](schema/README.md)

把一张题图转成可核对的录题草稿。左侧放大原图，右侧按阅读顺序逐题核对：**一页多题有没有漏，配图和选项有没有串题，公式有没有丢负号。** 题干、选项和解析支持 Markdown 与本地 KaTeX 预览，渲染不改变 JSON。

[演示视频](demo.mp4) 前段实录上传 004，用 `gpt-6.3-astra`（`ultra`）定位磁场图，再单独补全第二题（数学），展示答案「3 升」、考点和难度。后段依次回放 018、015、004。视频删减了部分等待时间，界面费用按每百万输入/输出 token 1/5 USD 的情景价估算。

## 核对流程

1. **转录原题。** Web 视觉模型一次读取整页文字和版面，按题定位配图，不解答、不补猜。CLI 仍只转录题干和选项，不生成答案。
2. **核对配图。** 看图号、箭头和边界是否完整。漏图可点「框选配图」在原图上拖选；框错可删除后重选。裁片可下载 PNG。可复制的 Web JSON 中，每题可选的 `figures` 保存相对整页的 0–1000 坐标。
3. **按需补全。** 点「补答案与解析」并确认后，才会另行联网发送**整页图片和当前题目内容**，单独计费。答案、分步解析、学科、题型、考点和难度是 AI 生成的参考信息，写入该题可选的 `enrichment`，不改写转录。改动配图会清除该题已有的 AI 补全结果及 JSON 中的 `enrichment`，如需解答请重新补全并核对。不要自动入库。

## 免密钥回放与评分

将附件解压到仓库根目录的 `dataset_a_vlm/`，使用 uv 和 Python 3.11。以下两种回放任选其一。启动后打开 <http://127.0.0.1:8765/>，点击「离线回放」下的样例。程序会核对 `predictions.jsonl` 中的唯一 ID 和 `images/<id>.png` 的 SHA-256。回放本身不调用模型，费用是原调用的估算值。

### 核对台：3 条带图回放

[核对台记录](results/desk.jsonl) 包含 3 条真实配图坐标记录及 004 的参考解答。将附件的 `images` 复制到新建的空目录，与旧实验文件分开：

```sh
R=$(mktemp -d)
cp -R dataset_a_vlm/images "$R/images"
cp results/desk.jsonl "$R/predictions.jsonl"
VLM_REPLAY_DIR="$R" uv run app.py
```

查看已存解答、手工框选和下载裁图都无需密钥。要对回放题目新做或重做 AI 补全，需先配置下方付费模型服务，并在页面确认联网。

### 原始实验：20 图评分与回放

[Flash 原始预测](results/flash-raw.jsonl) 只含公开集 20 张图的真实转录，不含原图或标准答案。以下命令在本地规范化 TeX、评分并回放：

```sh
uv run analyze.py --normalize-from results/flash-raw.jsonl --output dataset_a_vlm/predictions.jsonl
uv run python dataset_a_vlm/eval.py --pred dataset_a_vlm/predictions.jsonl --gt dataset_a_vlm/ground_truth.jsonl
VLM_REPLAY_DIR=./dataset_a_vlm uv run app.py
```

第一步新建 `predictions.jsonl`，不覆盖已有文件。不想写入给定数据目录时，可先将数据包复制到临时目录，再替换上述三条命令中的数据目录路径。规范化后官方总分约为 **0.9837**。这是 `transcribe-v1`、`low` 的历史结果，不代表当前 Web 配图、补全或高推理强度的表现。

## 本地启动

主项目用 uv、Python 3.11，入口是 `uv run app.py`。推荐 `glm-5.3-flash`。请把示例地址换成获授权、支持图片输入和 OpenAI 兼容 **Responses SSE** 的网关（以 `/v1` 结尾，程序追加 `/responses`；仅支持 Chat Completions 不够）。在 Bash 中预设密钥，输入时不回显，不把密钥写入命令历史或仓库：

```bash
export VLM_BASE_URL=https://example.com/v1
export VLM_MODEL=glm-5.3-flash
export VLM_MODELS=gpt-6.3-astra,gpt-6.2-sol
export VLM_INPUT_USD_PER_M=0.15 VLM_OUTPUT_USD_PER_M=0.5
IFS= read -rs -p 'VLM_API_KEY: ' VLM_API_KEY; echo
export VLM_API_KEY
uv run app.py
```

`VLM_MODEL` 是默认模型和计价基准；`VLM_MODELS` 是逗号分隔的 Web 可选模型白名单，默认模型自动加入。只填网关允许使用的模型。打开 <http://127.0.0.1:8765/>，拖入 PNG、JPEG 或 WebP（最多 10 MiB）。点击「开始识别」会将处理后的图片发给所选视觉模型并产生费用，请只用获授权的图片。

- **分辨率**：视觉转录默认「完整 FULL」（长边上限 2048 像素），「精简 SMALL」上限 768 像素。逐题补全固定用 FULL。
- **思考强度**：默认使用本项目为各模型设置的最高 `reasoning.effort`。`gpt-6.3-astra` 和 `gpt-6.2-sol` 为 `ultra`，`glm-5.3-flash` 及其他模型为 `high`。Web 可调低；`infer.py` 和 `judge.py` 可用 `--effort` 指定。CPU 识别无推理强度。
- **费用**：实时转录与补全分别统计。仅对 `VLM_MODEL` 按 `VLM_INPUT_USD_PER_M`、`VLM_OUTPUT_USD_PER_M` 估算每百万输入、输出 token 的费用。示例采用 [Flash 公开价](https://docs.z.ai/guides/overview/pricing) 0.15/0.50 美元；复现报告的统一假设时先执行 `export VLM_INPUT_USD_PER_M=1 VLM_OUTPUT_USD_PER_M=5`。切换到非基准模型、缺单价或总用量不明时显示「—」，不是免费。实际费用以服务商账单为准。

## 批量复现与评分

在仓库根目录执行，`D` 指向可信的官方数据包。下例沿用历史 `transcribe-v1`、`low`，固定图间冷却 6 秒，关闭 TeX 上下标规范化，仅切换分辨率。实时推理会产生费用；输出文件必须不存在。

```sh
D=./dataset_a_vlm
for p in small full; do
  uv run infer.py --effort low --images "$D/images" --output "$p.jsonl" \
    --profile "$p" --interval 6 --raw-tex &&
  uv run python "$D/eval.py" --pred "$p.jsonl" --gt "$D/ground_truth.jsonl"
done
uv run analyze.py --dataset "$D" --pred small.jsonl full.jsonl
```

CLI 不递归，每图一行，以去扩展名的文件名为 ID。顶层 `is_valid_question`、`question_count` 由 `questions` 派生；每题含 `stem` 和不带编号的 `options`，无选项时为 `[]`。转录或写日志失败会返回非零；此时检查输出，仍应对完整文件运行上面的官方评分命令，不删失败行。

官方脚本与五项等权评分不改。关键项都在，选项顺序却可能全错。`analyze.py` 另查选项整组按序匹配率、漏题、耗时 P95 和成本覆盖率；反转参考选项只是合成探针，不是预测。受控对比和离线消融见实验报告。公开集仅 20 图，逐图调规则很容易过拟合；推广前需按来源隔离新样本，分层复核手写、多栏和密集公式。

本地单测：`uv run python -m unittest discover -s tests`（有 Node.js 时也跑预览测试）。

### CPU 对照

单独安装 PaddleOCR，下载并解压两份模型。Web 的 `PADDLE_MODELS_DIR` 和 CLI 的 `--models` 都指向两个 `*_infer` 文件夹的共同父目录。CPU 识别不调用 VLM，机器成本另计。

```sh
uv venv --python 3.11 .venv-ocr
uv pip install --python .venv-ocr/bin/python paddleocr==3.8.0 paddlepaddle==3.3.1
mkdir -p models
curl -fLo models/det.tar https://paddle-model-ecology.bj.bcebos.com/paddlex/official_inference_model/paddle3.0.0/PP-OCRv6_small_det_infer.tar
curl -fLo models/rec.tar https://paddle-model-ecology.bj.bcebos.com/paddlex/official_inference_model/paddle3.0.0/PP-OCRv6_small_rec_infer.tar
tar -xf models/det.tar -C models
tar -xf models/rec.tar -C models
```

要在 Web 选择「PaddleOCR · CPU」，用安装了 Paddle 的解释器启动：

```sh
PADDLE_MODELS_DIR=./models .venv-ocr/bin/python app.py
```

CPU 只做本地识别。若另配了视觉模型，CPU 识别后的 AI 补全仍用默认视觉模型的最高档，须确认联网，另行计费。要复现 CPU 批量对照，执行：

```sh
D=./dataset_a_vlm
.venv-ocr/bin/python cpu_ocr.py --models models --images "$D/images" --output cpu.jsonl
uv run python "$D/eval.py" --pred cpu.jsonl --gt "$D/ground_truth.jsonl"
```

### Judge 辅助复核（可选）

这是独立批处理，不会自动触发，但执行时**会联网发送题图与预测并产生费用**。仅在获授权后运行。须主动设置与转录不同的 `JUDGE_MODEL`、专用 `JUDGE_BASE_URL`，并按上面的隐藏输入方式预设 `JUDGE_API_KEY`。以下只在子进程中覆盖配置；用真实样本 ID 替换 `--ids` 后的示例，先跑小集。

```bash
(
  [[ "${JUDGE_MODEL:?请指定评测模型}" != "${VLM_MODEL:?请保留转录模型名}" ]] || exit 1
  export VLM_MODEL="$JUDGE_MODEL"
  export VLM_BASE_URL="${JUDGE_BASE_URL:?请指定评测网关}"
  export VLM_API_KEY="${JUDGE_API_KEY:?请预设评测密钥}"
  uv run judge.py --effort low --images "$D/images" --pred small.jsonl --output judge.jsonl --ids img01 img02
)
```

`pending` 只标记待人工核对的疑点，Judge 结果不得写入 GT，也不替代官方评分。

## 出错时怎么查

1. 局部不清且模型标疑时为 `review`，对照原图；非题或严重残缺返回空题组时为 `rejected`，建议重拍。无效配图框会被丢弃并标记复核，保留可读文字。断流、非法 JSON、关键字段异常或超时为 `error`，不采纳半截结果。后两类都可能是零题，不能把服务故障算作正确拒识。
2. 从页面或 `meta.trace_id` 复制追踪号，执行 `grep -F '追踪号' "${VLM_LOG_DIR:-logs}/attempts.jsonl"`。按 `attempt` 看 `http_status`、`error_type` 和 `timeout_reason`。401/403 先核凭据和模型权限；HTTP 200 仍报 `invalid_response`，先确认网关能透传 `response.output_text.delta` 和 `response.completed`。超时看是套接字等待还是总预算耗尽。没记录先看 `meta.log_written` 和目录权限。
3. 默认尝试日志新建权限 `0600`，记录图片摘要、模型、提示词版本、耗时与用量，不写原图、题文、原始响应或密钥。预测文件含正文，须另行保护。收到投诉后，先按追踪号定位版本，经授权取得脱敏样例，人工标出正确题序和易错字符，加入回归集；修复后同时复测同类样例与独立留出集。

## 预算与规模（估算，非实测）

预算降至 1/5，优先压模型调用成本：先去重，再测清晰单题走 small、密集公式保留 full。缩图不等于总价降五倍，输出仍计费；若超支，试更便宜的模型，以漏题和关键符号错误率决定能否替换，不撤校验。

日均 10 万图约 1.16 图/秒。假设每图耗时 10 秒、输入 1500、输出 500 token，均匀到达需约 12 个在途请求、约 14 万 token/分钟，按报告的输入 1、输出 5 美元单价估算约 400 美元/日，未含峰值和重试。当前串行 CLI 无法承载；先核实模型限额，再用有界队列控并发，监测积压和 429。

## AI 使用说明

我从空仓重跑，不复用旧项目。为权衡成本与录题质量，而非只追求分数，我选择了极低成本的 CPU 对照，测试 Sol 和 Astra，增加 Judge 仅辅助找错，并用 Markdown 和 KaTeX 方便人工核对。AI 参与设计、编码、实验与审查。

未沿用 AI 初版的两项做法：逐条正则去编号会误删 `A、C` 这类正文，改为整组选项从 A 连续、样式一致且通过歧义检查才去标；转录时固定等 1 秒可能反复撞限，改为仅首次 429 按数字型 `Retry-After` 等待，缺失或无法解析才回退 1 秒。最多重试一次，两次共用 90 秒总预算；等待超过 30 秒或剩余时间不足就停止。
