# 题图转录实验：先看有没有漏题，再看公式是否抄对

**实验范围：** 主实验评估历史转录流程，VLM 均使用 `transcribe-v1` 和 `reasoning.effort=low`，辅助 Judge 也用 `low`；CPU 无此参数。分数、耗时和成本不代表 Web 配图定位、AI 补全或更高推理强度下的表现。最高档补测单列，不替代主实验成绩。当前默认最高档，复现主实验请显式指定 `--effort low`。见[提示词原文](PROMPTS.md)。

在这组条件下，我会选 **GLM-5.3-Flash（small）+ TeX 规范化**生成待核对草稿。20 图中它没有调用失败，题数全对，按序完全匹配的选项组从 7/12 提升到 11/12。但第 004 图仍漏字、疑似多写矢量符号，不能据此自动入库。CPU 适合不能传图的场景，需人工重新检查分题。完整精度见[机器可读摘要](results/summary.json)。

## 全量结果：20 图，21 题，含 2 张非题图

CPU 在 M1 Pro 上用 4 线程跑 PP-OCRv6 small 检测与识别，输入原图。按行聚合，只有中缝清晰且两侧均有题号才分栏；按题号切块，按连续选项或问句、填空等线索判题。有题一律标 `review`。这是整条流程的基线，不是同分辨率的模型对照。

三个 VLM 固定 `small`（长边上限 768）、推理强度 `low`、`transcribe-v1`、`--interval 6 --raw-tex`。每轮按文件名顺序逐图调用，Sol 与 Astra 两轮时间部分重叠，未控制跨轮并发和服务负载。各组均有 20 个唯一 ID，无缺失或额外行。

| 原始输出 | JSON 合法率 | 有效性宏 F1 | 题数准确率 | 题干相似度 | 关键项召回 | 官方总分 | 按序选项组 |
|---|---:|---:|---:|---:|---:|---:|---:|
| CPU | 1 | .7403 | .70 | .5584 | .6500 | .7297 | 4/12 |
| Flash | 1 | 1 | 1 | .9861 | .8250 | .9622 | 7/12 |
| Sol | 1 | .8039 | .90 | .8692 | .6333 | .8413 | 5/12 |
| Astra | 1 | .8857 | .95 | .9300 | .7083 | .8948 | 6/12 |

官方 `eval.py` 前五项等权，**保留错误行**。限流也能输出结构合法的空题组，Astra 的 015 恰为非题图，官方会算对题数和类别，但业务上不算拒识。末列另按官方文本清洗后逐题比较整组选项及顺序，不进总分。把参考答案的选项全部倒序，官方仍得 1，末列为 0/12；这只是合成探针，不是实测成绩。

| 流程 | ok / review / rejected / error | 非题拒识 | 成功数 | p50 / p95 / 均值（ms） | 估算 USD/图 | 成本覆盖 |
|---|---|---:|---:|---:|---:|---:|
| CPU | 0 / 15 / 5 / 0 | 2/2 | 20 | 1853 / 3177 / 1761.85 | 0.00004894 | 20/20 |
| Flash | 18 / 0 / 2 / 0 | 2/2 | 20 | 2184 / 2978 / 2189.85 | 0.00118980 | 20/20 |
| Sol | 15 / 1 / 2 / 2 | 2/2 | 18 | 4986 / 9032 / 5056.72 | 0.00130433 | 18/20 |
| Astra | 16 / 1 / 1 / 2 | 1/2 | 18 | 6260 / 10636 / 6660.00 | 0.00134589 | 18/20 |

成功指结构和状态一致且无错误，含复核和拒识，不代表抄对。延迟取成功行 `elapsed_ms`，分位数用最近秩，不含图间冷却。CPU 误拒 002、016、020；三个 VLM 无成功响应误拒。Sol 的 006、007 和 Astra 的 014、015 均限流失败。

- CPU 逐图仅计预测和规则，按假设 **0.10 USD/机器小时**折算，不是免费。另计启动 24.414 秒；整批墙钟 59.702 秒，含启动及读写摊至每图 0.00008292 USD。
- VLM 统一按每百万输入/输出 token **1/5 USD**计算已知用量均价，未知不补零，不是账单。仅 Flash 另按 [Z.AI 公开价](https://docs.z.ai/guides/overview/pricing) 0.15/0.50、不计缓存：`(14776×0.15 + 1804×0.50) / 10⁶ / 20 = 0.00015592 USD/图`。无法据此推断其他模型真实价格。以上均不含抽检和人力。

## 控制比较与离线消融

仅对三个 VLM 都成功的 **16 张同图**重算官方 `eval.score`，排除上述四个失败 ID。逐 ID 核对原图 SHA-256、提示词版本和档位相同，模型不同，因此不用要求模型也相同的 `comparable_ids`。三组 JSON、有效性 F1、题数准确率均为 1。

| 原始输出，同图 16 张 | 题干相似度 | 关键项召回 | 官方总分 |
|---|---:|---:|---:|
| Flash | .9841 | .8019 | .9572 |
| Sol | .9586 | .6792 | .9276 |
| Astra | .9742 | .7075 | .9364 |

排除限流后，Flash 与 Astra 的差距从 .0674 缩至 .0208。这个子集只比较有返回的内容，不代表端到端可靠性。

### 诊断：仅补跑首轮 429 失败图

每个模型保留首轮 18 张成功预测，只替换下表中的两张失败图。已逐图核对原图 SHA-256、模型、提示词版本和 `profile` 一致，补跑保留 `--effort low --raw-tex`，改用 `--interval 8`。以下是补齐 20 图后用官方脚本重算的总分：

| 模型 | 替换图号 | 原始输出 | TeX 规范化 |
|---|---|---:|---:|
| Sol | 006、007 | 0.9361819654561649 | 0.9592648095527077 |
| Astra | 014、015 | 0.9438662452222129 | 0.9670724782315361 |

补跑产生了额外用量。这里仅衡量补齐后的内容质量，**不覆盖首轮得分，也不更新首轮耗时、成本或可用性**。

### 离线消融：保留首轮错误行

下面回到 **20 图含错**，只对同一份题干和选项做行内 TeX 单字符上下标加花括号，核对同源追踪号，**新增调用为零**。状态、前三项、原调用耗时及成本不变，不重复计费。

| 原始 → 规范化 | 题干相似度 | 关键项召回 | 官方总分 | 按序选项组 |
|---|---:|---:|---:|---:|
| Flash | .9861 → .9849 | .8250 → .9333 | .9622 → .9837 | 7 → 11 / 12 |
| Sol | .8692 → .8680 | .6333 → .7500 | .8413 → .8644 | 5 → 9 / 12 |
| Astra | .9300 → .9294 | .7083 → .8250 | .8948 → .9180 | 6 → 10 / 12 |

**三组题干相似度都下降了。** 规范化改善的是字符串对齐，不等于看清了更多字符：

- **004**：CPU 把两栏交错拼成 1 题，参考为 2 题。Flash 拆对，但“均匀场”漏“均”。前两项速度平方是否带矢量箭头应放大原图核对，补括号修不了。
- **018**：Flash 四个选项的 `\mu_0` 改为 `\mu_{0}` 就能整组匹配；仍应逐项目视检查分母 2/4、方向里/外及题尾空线。
- **017**：参考用平写数字 `r1`、`r2`，Flash 题干用数值下标；加括号后首题相似度从 .9664 降至 .9412。需对照原图区分排版差异与数字抄错。

用 `gpt-6.2-sol` 对 Flash 规范化结果做 **6 张定向抽检**（已核对预测摘要）：004 得 85、待复核，011、015、016、017、018 各 100。Judge 并非人工金标，**尚未完成人审**。建议先双人对图核对以上三例，再按来源留出多栏、密集公式和非题图盲测；20 图单轮、仅两张负例，不足以估计上线误拒率或尾延迟。

## 最高档补测

`glm-5.3-flash` 使用 `high`，沿用 `transcribe-v1`（非 Web 配图 v2）和 `small`（长边上限 768），开启默认 TeX 规范化。[首轮 20 图](results/flash-high.jsonl) 用 `--interval 4`，9 张因 429 失败，保留失败行得 **62.70 分**。

仅对失败的 9 张[同档重试](results/flash-high-retry.jsonl)，改用 `--interval 9`，全部恢复。补齐后 20 图官方得分 **96.12805937559663 分**，题数全对，关键项召回 84.17%。成功行平均耗时 5193.05 ms，不含先前失败的额外耗时。补齐结果仅用于诊断，不代表端到端表现。旧 `low` 规范化后为 98.37 分；两轮不是严格的对照实验，不能据此认定档位越高越准。

本轮 Web 仅在 004、018、015 做冒烟测试。`gpt-6.3-astra` 和 `gpt-6.2-sol` 用 `ultra` 均在 004 定位到磁场图，GLM `high` 有一次 `invalid_response`。请求最高档不证明后端实际执行的推理强度。

## CPU 版面分析 + OCR：公开集 20 图实跑

[逐图结果](results/layout.jsonl)来自 4 线程 CPU：在原有 PP-OCRv6 small 检测与识别基础上加入 PP-DocLayoutV4，同时调整了分题、配图等规则。历史文字基线仍为 **72.97 分**；新版为 **95.60 分**。这是两套流程的开发期观察，不是单因素对照，不能把差异全部归因于版面模型。

| valid_json_rate | validity_f1 | question_count_acc | stem_similarity | key_term_recall | overall_score |
|---:|---:|---:|---:|---:|---:|
| 1 | 1 | 1 | 0.9714946977 | 0.80833333 | 0.9559656062 |

逐图平均 2683.85 ms，P95 为 4220 ms；启动 3139 ms，整批墙钟 56995 ms。20 页共输出 21 题、17 个配图框，非题图 003、015 均拒识。题数全对不等于转录完整：008 的积分选项混入题干，`options` 为空。

**官方指标不评价整题框或配图框。** 人工对照 `gpt-6.3-astra`（`ultra`）与 `paddle-layout` 的三张双栏页切片，两路每页都拆出两题，配图数量和归属一致：004、017 均为左题 1 图、右题 0 图，011 为左题 2 图、右题 1 图。另核对 011 左题，Web 导出的 785×599 PNG 与按坐标裁剪的原图 RGB 像素逐一相同。这些样例不能证明其他页面的边界或归属正确；无编号的上下两题仍可能合并，复杂共用材料也可能被截断或错分。

## Web 串联验收：逐题回退与解析

[三条实跑记录](results/hybrid.jsonl)只验证流程，不产生新的官方分数。Paddle 先在本地切片，再由 `gpt-6.3-astra`（`ultra`、`full`）逐题转录并生成教学解析（`teach=1`）。004 在阶段间隔为 0 秒和 9 秒的试跑中均遇到 429，本地最终设为 30 秒仍不能避免限流。以下按每百万输入/输出 token 1/5 USD 的情景价估算 VLM 费用。

- **004**：第 1 题转录两次均返回 429，保留本地 OCR，不生成解答；第 2 题独立完成转录和解析，答案为「3 升」。已知输入/输出 1107/570 token，小计 $0.003957；限流请求用量未知，不是整页总价。
- **011**：两题三图，转录和解析共 4 次调用全部成功，输入/输出 4199/1379 token，预估 $0.011094。整页耗时 132.478 秒，含 3 × 30 秒冷却，不能外推。第 1 题把图内温度也抄进了 `stem`，仍需人工核对；生成的解答不是标准答案（GT）。
- **015**：Paddle 在本地拒识非题图，未联网。

## 复现

在仓库根目录用 Python 3.11、uv；准备可信官方数据包，按 [README 的本地 CPU 说明](README.md#本地-cpu文字基线与版面分析--ocr) 创建 `.venv-ocr`、安装依赖并将文字基线的两个模型解压到 `models/`。复现版面分析时另按该节下载版面模型并运行 `layout_ocr.py` 和官方评分命令。按 README 配置支持这三个模型的服务并安全注入凭据。使用新的私有输出目录；在线推理和 Judge 会产生费用。下例逐轮执行，不刻意重造负载重叠；限流和输出可能变化。

```sh
D=./dataset_a_vlm
B=./bench3
mkdir -m 700 "$B"
export VLM_INPUT_USD_PER_M=1 VLM_OUTPUT_USD_PER_M=5
.venv-ocr/bin/python cpu_ocr.py \
  --models models --images "$D/images" --output "$B/cpu.jsonl"
for m in glm-5.3-flash gpt-6.2-sol gpt-6.3-astra; do
  VLM_MODEL=$m uv run infer.py --effort low --images "$D/images" --output "$B/$m.jsonl" \
    --profile small --interval 6 --raw-tex || echo "检查 $m 的错误行，勿删行"
  name=$m; if [ "$m" = glm-5.3-flash ]; then name=flash; fi
  uv run analyze.py --normalize-from "$B/$m.jsonl" --output "$B/$name-norm.jsonl"
done
uv run analyze.py --dataset "$D" --pred "$B"/*.jsonl > "$B/analysis.json"
```

可选 Judge 会发送题图与预测。获授权后按 README 单独设置 `JUDGE_MODEL`（本次为 `gpt-6.2-sol`）、`JUDGE_BASE_URL`，隐藏输入 `JUDGE_API_KEY`，不直接复用转录配置。保留 `VLM_MODEL=glm-5.3-flash`，在同一 Bash 会话中执行：

```bash
(
  [[ "${JUDGE_MODEL:?请指定评测模型}" != "${VLM_MODEL:?请保留转录模型名}" ]] || exit 1
  export VLM_MODEL="$JUDGE_MODEL"
  export VLM_BASE_URL="${JUDGE_BASE_URL:?请指定评测网关}"
  export VLM_API_KEY="${JUDGE_API_KEY:?请预设评测密钥}"
  uv run judge.py --effort low --images "$D/images" \
    --pred "$B/flash-norm.jsonl" --output "$B/judge-flash.jsonl" \
    --ids a_pub_004 a_pub_011 a_pub_015 a_pub_016 a_pub_017 a_pub_018
)
```

`analyze.py` 已逐组调用官方评分。单独复算三模型原始同图分：

```sh
uv run python - "$D" "$B" <<'PY'
import json, runpy, sys
from pathlib import Path
from analyze import analyze
d, b = map(Path, sys.argv[1:])
e = runpy.run_path(str(d / 'eval.py'))
files = [b / (m + '.jsonl') for m in ('glm-5.3-flash', 'gpt-6.2-sol', 'gpt-6.3-astra')]
a = analyze(d, files)
gt = [g for g in map(json.loads, (d / 'ground_truth.jsonl').open()) if g['id'] in a['common_success_ids']]
p = [e['load_predictions'](f) for f in files]
for g in gt:
    meta = [r[g['id']]['meta'] for r in p]
    assert len({m['model'] for m in meta}) == 3
    assert len({(m['image_sha256'], m['prompt_version'], m['profile']) for m in meta}) == 1
for f, r in zip(files, p):
    print(f.stem, len(gt), e['score'](r, gt))
PY
```
