# 题页 · 录题核对台 · [串联演示](hybrid.mp4)

[演示视频](demo.mp4) · [实验报告](REPORT.md) · [提示词原文与输入](PROMPTS.md) · [输出协议与校验](schema/README.md)

把一张题图转成可核对的录题草稿。左侧放大原图，右侧按阅读顺序逐题核对：**一页多题有没有漏，配图和选项有没有串题，公式有没有丢负号。** 题干和选项保留纯文本与 `$TeX$`，另用 `display` 存 Markdown 排版。预览用本地 KaTeX 和原图切片还原图文阅读顺序，不做像素级复刻。

**历史串联演示（30 秒，`transcribe-v1` + `enrich-v1`）**：前段真实上传 004，第 1 题遇 429 回退到本地 OCR，第 2 题独立完成转录和解析，等待时间已剪短。后段离线回放 011，展示两题三图、教学解析和历史账单估算。

[原版 30 秒演示](demo.mp4)（删减了部分等待时间，未展示串联模式）：

1. **本地实跑**：上传 011，用 CPU 版面分析 + OCR 自动拆成两题，切换查看配图与整题切片，对照原图高亮区域。
2. **离线回放，再联网补全**：切回 `gpt-6.3-astra`（`ultra`），回放 004 的 `transcribe-layout-v3` 转录结果。现场联网补全第 2 题（数学），查看答案「3 升」、难度和 JSON。
3. **拒识回放**：查看非题图 015 的拒识结果。

## 核对流程

1. **转录原题。** Web 默认的整页视觉转录（`transcribe-layout-v5`）一次读取整页，按阅读顺序分题、定位整题和题内配图，不解答、不补猜。`infer.py` 仍只转录题干和选项。
2. **逐题核对。** 一页多题时，点击导航数字跳到对应题卡，原图同步显示已有题框。点卡片上的「第 N 题」可定位原图，无框时展开「整题切片」补框。检查切片是否包含全部小问、选项和配图，必要时重新框选。
3. **核对配图。** `{{fig:1}}` 指本题第一张配图，可在题干或选项中显示。Web 视觉转录要求图内数值、文字留在真实切片里，不重复抄入正文；图外引用照录。因此只看纯文本可能缺条件，请对照原图检查裁边和归属。旧回放无排版或定位校验失败时，配图集中显示在题干后。
4. **手调位置。** 展开「配图管理」，可在原图上框选补图、删除错图，或把图移到题干前、题干后或指定选项。手调同步更新 JSON；配图和整题切片均可下载 PNG。
5. **手动补全。** 点「补答案与解析」或「重新补全」并确认后，即使是串联模式，也会另行联网发送**整页图片和当前题目内容**，单独计费。答案、分步解析、学科、题型、考点和难度是 AI 生成的参考信息，写入该题可选的 `enrichment`，不改写转录。`enrich-v2` 可在答案或解析中按需复用本题配图。改整题框不影响补全；增删或移动配图会清除该题的 `enrichment`，需重新补全并核对。不要自动入库。

## 免密钥回放与评分

将附件解压到仓库根目录的 `dataset_a_vlm/`，使用 uv 和 Python 3.11。以下回放任选其一。启动后打开 <http://127.0.0.1:8765/>，点击「离线回放」下的样例。程序会核对 `predictions.jsonl` 中的唯一 ID 和 `images/<id>.png` 的 SHA-256。回放本身不调用模型，若有费用，显示的是原调用的估算值。

### 核对台：串联、CPU 切题或旧版视觉回放

[当前回放](results/display.jsonl)：011 看两题三图与解析，018 看公式选项。两页均为 `gpt-6.3-astra`（`full`、`high`）串联结果，018 取首次限流后的独立补跑。另含 CPU 切题 004、017 和非题拒识 015。按下方命令复制原图和回放文件，无需安装 Paddle。

[历史串联记录](results/hybrid.jsonl) 含 004、011、015 三条真实结果，样本 ID 已映射回公开图名（如 `a_pub_004.png` 对应 `a_pub_004`）。

[CPU 切题示例](results/layout.jsonl) 可回放版面分析 + OCR 的结果，无需安装 Paddle。[旧版记录](results/desk.jsonl) 仍为 `transcribe-figures-v2`，不是视频中的 v3 回放文件。它含 004、018 的配图、004 的参考解答和 015 的拒识结果，没有整题框。

```sh
R=$(mktemp -d)
cp -R dataset_a_vlm/images "$R/images"
# 其他回放可将 display.jsonl 换为 hybrid.jsonl、layout.jsonl 或 desk.jsonl
cp results/display.jsonl "$R/predictions.jsonl"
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

第一步新建 `predictions.jsonl`，不覆盖已有文件。不想写入给定数据目录时，可先将数据包复制到临时目录，再替换上述三条命令中的数据目录路径。规范化后官方总分约为 **0.9837**。这是 `transcribe-v1`、`low` 的历史结果，不代表当前 Web 排版、CPU 切题、配图、补全或高推理强度的表现。

## 本地启动

主项目用 uv、Python 3.11，入口是 `uv run app.py`。串联展示推荐 `gpt-6.3-astra`（`full`、`high`），批量纯转录可用下例的 `glm-5.3-flash`。请把示例地址换成获授权、支持图片输入和 OpenAI 兼容 **Responses SSE** 的网关（以 `/v1` 结尾，程序追加 `/responses`；仅支持 Chat Completions 不够）。在 Bash 中预设密钥，输入时不回显，不把密钥写入命令历史或仓库：

```bash
export VLM_BASE_URL=https://example.com/v1
export VLM_MODEL=glm-5.3-flash
export VLM_MODELS=gpt-6.3-astra,gpt-6.2-sol
export VLM_INPUT_USD_PER_M=0.15 VLM_OUTPUT_USD_PER_M=0.5
IFS= read -rs -p 'VLM_API_KEY: ' VLM_API_KEY; echo
export VLM_API_KEY
uv run app.py
```

`VLM_MODEL` 是默认模型；`VLM_MODELS` 是逗号分隔的 Web 可选模型白名单，默认模型自动加入。只填网关允许使用的模型。打开 <http://127.0.0.1:8765/>，拖入 PNG、JPEG 或 WebP（最多 10 MiB）。使用视觉模型识别会联网发送处理后的图片并产生费用，请只用获授权的图片。

- **分辨率**：视觉转录默认「完整 FULL」（长边上限 2048 像素），「精简 SMALL」上限 768 像素。逐题补全固定用 FULL。
- **思考强度**：Web 选用 `gpt-6.3-astra` 时默认 `high`，仍可手调 `ultra`；`gpt-6.2-sol` 默认 `ultra`，其余视觉模型默认 `high`。`infer.py` 和 `judge.py` 仍默认各模型最高档（Astra、Sol 为 `ultra`，其余 `high`），可用 `--effort` 指定。CPU 识别无推理强度。

### Web 串联：Paddle 切题 → VLM

先配置上面的联网 VLM，再按下方「本地 CPU」安装 Paddle 和检测、识别、版面三个模型，设置 `PADDLE_MODELS_DIR` 并用 Paddle 环境启动。选择视觉模型，勾选「Paddle 切题 → VLM」（默认关闭），确认后本地切题，按题串行发送切片，逐题计费。**「自动逐题教学解析」默认勾选，另计费**；只要转录就取消勾选。当前串联使用 `transcribe-crop-v2` 和可选的 `enrich-v2`。`display.jsonl` 中的串联样例仍为 `transcribe-crop-v1` 和 `enrich-v2`。

- 本地切题数**超过 12 题**时整页不联网，请分批上传。题框无效、与其他题框重叠或裁片覆盖整页时跳过该题，保留本地 OCR。切片仍可能带入邻题内容，请核对边界。
- 每张切片须恰好转录出一题，否则保留 OCR。仅转录为 `ok` 且配图框有效、未越界时，才用该切片另行生成解析。答案只写入 `enrichment`，不改题干、选项或框。见[串联接口与字段](schema/README.md#web-串联接口)。
- `VLM_HYBRID_GAP_SECONDS` 控制串联转录与解析阶段之间的冷却（0–30 秒，可用小数，默认 0；本地最终验收设为 `30`）。它不改变转录遇 429 最多重试一次的规则；解析不自动重试。

### 按模型估价

启动前可设置 `VLM_PRICES_JSON`，键为完整模型名，`input`、`output` 均为非负数，单位为美元/百万 token。下例仅为**情景价，不是账单**：

```bash
export VLM_PRICES_JSON='{"glm-5.3-flash":{"input":0.15,"output":0.5},"gpt-6.3-astra":{"input":1,"output":5}}'
```

匹配项优先。未设置或有效表中未列出该模型时，仅默认模型可用 `VLM_INPUT_USD_PER_M`、`VLM_OUTPUT_USD_PER_M` 兜底（复现报告的统一假设用 1 和 5）。价格表格式错误或有重复键时整表失效，不兜底。

「本次」只累计一次识别及其后续补全，不跨页或跨次识别；回放历史单列。调用次数含重试，缺单价或用量时对应项显示「未知」或已知小计加「部分未知」，不代表免费。串联中断也可能已计费，请先核实再重试。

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

`infer.py` 不递归，每图一行，以去扩展名的文件名为 ID。顶层 `is_valid_question`、`question_count` 由 `questions` 派生；每题含 `stem` 和不带编号的 `options`，无选项时为 `[]`。转录或写日志失败会返回非零；此时检查输出，仍应对完整文件运行上面的官方评分命令，不删失败行。

官方脚本与五项等权评分不改。关键项都在，选项顺序却可能全错。`analyze.py` 另查选项整组按序匹配率、漏题、耗时 P95 和成本覆盖率；反转参考选项只是合成探针，不是预测。受控对比和离线消融见实验报告。公开集仅 20 图，逐图调规则很容易过拟合；推广前需按来源隔离新样本，分层复核手写、多栏和密集公式。

本地单测：`uv run python -m unittest discover -s tests`（有 Node.js 时也跑预览测试）。

### 本地 CPU：文字基线与版面分析 + OCR

单独安装 PaddleOCR，先下载并解压两种模式共用的检测和识别模型。Web 的 `PADDLE_MODELS_DIR` 和 CLI 的 `--models` 都指向各 `*_infer` 文件夹的共同父目录。CPU 识别不调用 VLM，机器成本另计。

```sh
uv venv --python 3.11 .venv-ocr
uv pip install --python .venv-ocr/bin/python paddleocr==3.8.0 paddlepaddle==3.3.1
mkdir -p models
curl -fLo models/det.tar https://paddle-model-ecology.bj.bcebos.com/paddlex/official_inference_model/paddle3.0.0/PP-OCRv6_small_det_infer.tar
curl -fLo models/rec.tar https://paddle-model-ecology.bj.bcebos.com/paddlex/official_inference_model/paddle3.0.0/PP-OCRv6_small_rec_infer.tar
tar -xf models/det.tar -C models
tar -xf models/rec.tar -C models
```

装好这两个模型即可使用「Paddle · 文字基线」。要在 Web 选择「Paddle · 版面分析 + OCR」（`paddle-layout`），还需下载版面模型（约 131 MiB），确保 `PP-DocLayoutV4_infer` 与上述两个模型目录并列：

```sh
curl -fLo models/layout.tar https://paddle-model-ecology.bj.bcebos.com/paddlex/official_inference_model/paddle3.0.0/PP-DocLayoutV4_infer.tar
tar -xf models/layout.tar -C models
```

版面模式结合版面检测和一次整页 OCR，按分栏、题号等规则切题并关联配图。有题时一律标为 `review`，请核对漏题、边界和配图归属。用安装了 Paddle 的解释器启动 Web：

```sh
PADDLE_MODELS_DIR=./models .venv-ocr/bin/python app.py
```

CPU 只做本地识别。若另配了视觉模型，CPU 识别后的 AI 补全使用默认视觉模型及其 Web 默认强度，须确认联网，另行计费。批量运行时按已安装的模型选择命令，输出文件须为新文件：

```sh
D=./dataset_a_vlm
# 版面分析 + OCR（含整题框与配图）
.venv-ocr/bin/python layout_ocr.py --models models --images "$D/images" --output layout.jsonl
uv run python "$D/eval.py" --pred layout.jsonl --gt "$D/ground_truth.jsonl"
# 文字基线与原始评分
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
2. 从页面或 `meta.trace_id` 复制追踪号（串联逐题请求查 `meta.calls` 中的 `trace_id`），执行 `grep -F '追踪号' "${VLM_LOG_DIR:-logs}/attempts.jsonl"`。按 `attempt` 看 `http_status`、`error_type` 和 `timeout_reason`。401/403 先核凭据和模型权限；HTTP 200 仍报 `invalid_response`，先确认网关能透传 `response.output_text.delta` 和 `response.completed`。超时看是套接字等待还是总预算耗尽。没记录先看 `meta.log_written` 和目录权限。
3. 默认尝试日志新建权限 `0600`，记录图片摘要、模型、提示词版本、耗时与用量，不写原图、题文、原始响应或密钥。预测文件含正文，须另行保护。收到投诉后，先按追踪号定位版本，经授权取得脱敏样例，人工标出正确题序和易错字符，加入回归集；修复后同时复测同类样例与独立留出集。

## 预算与规模（估算，非实测）

预算降至 1/5，优先压模型调用成本：先去重，再测清晰单题走 small、密集公式保留 full。缩图不等于总价降五倍，输出仍计费；若超支，试更便宜的模型，以漏题和关键符号错误率决定能否替换，不撤校验。

日均 10 万图约 1.16 图/秒。假设每图耗时 10 秒、输入 1500、输出 500 token，均匀到达需约 12 个在途请求、约 14 万 token/分钟，按报告的输入 1、输出 5 美元单价估算约 400 美元/日，未含峰值和重试。当前串行 CLI 无法承载；先核实模型限额，再用有界队列控并发，监测积压和 429。

## AI 使用说明

我从空仓重跑，不复用旧项目。为权衡成本与录题质量，而非只追求分数，我选择了极低成本的 CPU 对照，测试 Sol 和 Astra，增加 Judge 仅辅助找错，并用 Markdown 和 KaTeX 方便人工核对。AI 参与设计、编码、实验与审查。

未沿用 AI 初版的两项做法：逐条正则去编号会误删 `A、C` 这类正文，改为整组选项从 A 连续、样式一致且通过歧义检查才去标；转录时固定等 1 秒可能反复撞限，改为仅首次 429 按数字型 `Retry-After` 等待，缺失或无法解析才回退 1 秒。最多重试一次，两次共用 90 秒总预算；等待超过 30 秒或剩余时间不足就停止。
