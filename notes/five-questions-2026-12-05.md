# eval-meta 五问（2026-12-05）

基线：`git rev-parse --short HEAD` = `0a8357e`；`python3 -m pytest tests -q` = **81 passed**（本文件写作时已 85 passed）；
`python3 -m compileall -q eval_meta eval` 通过；`python3 -m eval_meta.cli pipeline` 输出 `"verdict": "WARN", "data_mode": "demo"`。

本轮已落地的三个 commit（全部本地，零 push）：

| commit | 内容 |
|---|---|
| `198ccbd` | rigor：`wilson_ci` 越界不再静默算成 100%；全 touched / 退化子集必须警告；README 补 `trust` 模块与测试口径 |
| `a281551` | perf：rigor 去 numpy、judge 惰性 import → 冷启动 232.3ms → 57.8ms（4.0×） |
| `890a50b` | judge：降秩校准电池不再产出「凭空偏差」，改判 `NOT_ASSESSED` |

---

## ① 性能 ×100

**结论：100× 不成立；拿到的是冷启动 4.0×，瓶颈是 import 而不是算法。**

已做（`a281551`）：
- `eval_meta/rigor.py` 用 numpy 只做 `sqrt/mean/std(ddof=1)`，换成 `math.sqrt` + `statistics.variance/fmean` → `import eval_meta.rigor` 从 94–213ms 降到 25–32ms（3 次实测）。
- `eval_meta/judge.py:21` 的 `import numpy` 移进 `estimate_calibration()`（唯一用 np 的函数）。
- 进程内第一次 `run_pipeline()`：HEAD `[232.3, 3.1, 1.8, 1.5, 1.6]` ms → 本提交 `[57.8, 13.2, 2.6, 2.4, 2.0]` ms；`numpy 被 import? True → False`。

为什么没有 100×（可复算）：
- 单次 pipeline 的纯计算是 **~2ms**（上面 5 次里后 4 次）；`import numpy` 单独 **122.3ms**（`python3 -X importtime -c "import numpy"`），`import eval_meta.cli` **20.9ms**。地板在解释器 + 包导入，不在代码。
- cProfile（`python3 -m cProfile -o /tmp/fq/em.prof -m eval_meta.cli pipeline`）：全流程 0.769s 中 `importlib` 占 0.55s，业务函数没有一个进 top12。
- 真要继续压：把 `cli.py` 的 demo 路径做成一个不自 import 的独立脚本，或让 pipeline 变成常驻进程（启动成本摊销）；两者都不是「算法 ×100」。
- 反过来说：若有人宣称这个项目有 100× 优化空间，最可能被误当热点的是 `reliab.estimate_reliability([True]*50000)`（cli.py:154）——实测它只是 `sum()` 了 5 万个数，不是瓶颈。

## ② 删掉一半代码保留功能

**结论：删一半会砍功能，不做；实测能删的只有 1 个死 API + 3 处重复口径。**

实测：
- 包内 948 条语句（coverage `--source=eval_meta`，tests 跑 74 passed + 10 skipped 时 TOTAL **60%**）；
  `cli.py` 0%（`test_cli.py` 用 subprocess 跑 CLI，coverage 不跟子进程），`reliab.py` 52%、`conform.py` 56%。
- 零引用函数扫描（AST + 全仓文本计数）：只有 **1 个** —— `eval_meta/judge.py:37 total_bias`（只在定义处出现）。
  删它 → 85 passed 不变（本轮未删，按「死代码只提不删」纪律留证据）。
- 三处重复口径（可合并，但要动语义，未做）：
  1. `cli.py:126-137` 的 rigor demo 与 `tests/test_rigor.py` 构造同一条 `i % 3 == 0` 判决序列；
  2. `trust.py` 的 edit 级回归率 vs `tests/test_candidate_regression_basis.py` 钉的 candidate 级回归率——同一指标两种口径，README 只写了前者；
  3. `eval/run_cases.py` 把 README 文本当验收题库（DOC-01 直接 grep `README.md::49 passed + 10 skipped`）。

「删一半」的诚实账：把 7 模块砍成 3 个（conform/rigor/judge）确实能删约 45% 语句，但那是删功能不是删冗余；
本项目的价值恰恰在「每种失效模式一个门」。所以本条判为**不成立**，只列可删项。

## ③ 所有边界与漏洞

**本轮修了 4 个（3 个已提交、1 个同 commit 附带），全部有 RED 反证。**

1. `wilson_ci(11, 10)` 返回 **(1.0, 1.0)**（`rigor.py` 旧 30-37 行）：`p=1.1` → `sqrt` 出 `nan`（RuntimeWarning `invalid value encountered in sqrt`）→ `min(1.0, ...)` 把 nan 变 1.0。
   等于「11/10 的成功率 = 100%」。现在 `k ∉ [0, n]` 抛 `ValueError`（`198ccbd`）。
2. 全部判决被触及规则碰过（`untouched_count=0`）时 `warning=None`，读者只看到 `kappa_touched=1.0`——纯设计产物。
   实测 5 条全 touched → `kappa_touched=1.0, warning=None`。现在给 `no_untouched_decisions`（`198ccbd`）。
3. `_cohens_kappa` 在 `pe==1`（人机判决各自全同）时返回 **1.0**，「全员判错」也是 1.0（`rigor.py:104-105`）。
   现在未触及子集全同时给 `degenerate_untouched_verdicts`（`198ccbd`）。
4. **最严重**：`estimate_calibration` 对降秩设计矩阵不检查秩。四因子全常数的 30 样本电池 rank=1/5，
   旧版返回 `calibrated=True` 且 **`length_bias=3.150`**——lstsq 的最小范数解把截距效应平分给了 length 列，
   `correct()` 会从每个分数里扣掉这 3.150。现在 rank<5 → `calibrated=False, basis="rank_deficient(k/5)"`，
   不产出系数（`890a50b`）。同一 commit 修正了假阴测试 `test_estimator_zero_bias_when_clean`
   （原来只有 length 有方差，rank=2/5，断言四个系数≈0 是空转）。

未修、只记录的（下轮候选）：
- `kappa_touched - kappa_untouched > 0.1` 这个充高阈值是任意常数，没有置信区间/检验；样本 20 时 κ 的标准误可以到 ±0.2。
- `reliab` 的 `meets_target` 要求 `total ≥ ln(0.05)/ln(0.99999) ≈ 299,573`，即五九在 30 万样本以下**永远** NOT met——
  与 README 的「五九需 ~30 万样本」自洽，但 `cli.py:152` demo 用 50,000 样本 + `target 0.99`（三九），
  输出只写 `meets_target` 不写「目标档位」，容易被读成「五九达标」。
- `ledger.recompute(recompute_fn)` 的「独立重算」只是接口：独立性完全由调用方提供，
  模块本身不保证「不是同一个函数再跑一遍」（而 PROGRAM.md §5 的定义正是「别人能重算」）。
- `eval/run_cases.py` 以 README 字符串为题库：改文档就可能改判分（DOC-01 已钉住，但机制是字符串匹配）。

## ④ 假设无限时间，方案重审

现状：8 个模块（README 表 7 个 + P4 `trust`）每个都是一道「门」，但产物是**单点 verdict + 人读 JSON**。
跨模块的一致性没做：rigor 要求「必须报效应量/置信区间」，judge 报四个系数却**没有标准误**；
ledger 说「每个数字有载体」，但证据链本身没有 schema 校验（`Evidence.path` 不检查存在性）。

无限时间下我会这样重排（按杠杆排序）：
1. **统一判决 schema**：`{verdict, 点估计, 不确定性, 最小反例输入, basis}`。现在 8 个模块 8 种 to_dict，
   下游没法比较「哪个门更可信」。判据：任一模块输出能被同一 `gate_report` 渲染。
2. **内建独立重算**：ledger 提供两条实现（如「按 locator 解析」vs「按 value 重放」），不一致即红。
   判据：注入 1 个错数字必须被抓（现在只抓调用方重算的结果）。
3. **校准电池设计检查**：rank 检查已有（`890a50b`），下一步是「每个因子的水平覆盖 + 方差下限」，
   否则满秩但单水平仍不可估。判据：注入 `self_flags` 恒定 → 判 NOT_ASSESSED。
4. **每道门在 CI 上 `--prove-red`**：现在 selftest 是注入式（rigor 5 条、judge 3 条），但 CI 只跑
   `pytest` + `cli selftest`，不跑 8 个模块的 `--selftest`。判据：`make gate` 一条命令串起
   pytest + 8×selftest + run_cases。
5. 反例：**不要**再加模块。本轮两个最严重的洞（κ 边界、降秩）都出在已有门的边界上，
   新增模块只会增加同样未测的边界面积。

## ⑤ 顶级工程师打磨一遍

已完成（本轮）：
- 三个 commit 各自带 RED→GREEN 证据；README 的模块表/测试口径与实测对齐（84 passed 时点，现 85）；
  `eval/run_cases.py` 20/20 保持绿。
- 代码风格：新字段 `JudgeCalibration.basis` 带默认值（向后兼容），错误处理统一用 `ValueError`，
  未引入新依赖（反而少依赖 numpy 一次）。

建议但未做（避免顺手改邻近）：
- `Makefile` 的 `eval` 目标只跑 `pytest tests -q`，不跑 8 个 `--selftest` 与 `run_cases.py`——
  「CI 比本地手动能跑的检查少」是这个项目当前最大的工程风险；建议 `make gate`。
- `pyproject.toml` 无 ruff/mypy 配置；`cli.py` 把 demo 数据与真实路径混在一个函数里（靠 `data_mode` 区分），
  建议拆 `run_demo()` / `run_real()`。
- `tests/test_cli.py` 用 subprocess 跑 CLI（因此 coverage 里 cli.py 是 0%）：可加一条 in-process 的
  `run_pipeline(data_mode="demo")` 断言，让覆盖率反映真实执行。

---

## 待办

| # | 事项 | 判据 | 成本 |
|---|---|---|---|
| 1 | 给 `judge.estimate_calibration` 的四个系数加标准误/CI（用 `(XᵀX)⁻¹σ²` 对角） | 注入已知偏差 0.20，CI 必须覆盖真值；无变异因子必须返回 NOT_ASSESSED | ~40 行 + 2 测试 |
| 2 | `kappa_touched - kappa_untouched > 0.1` 换成带区间的判据（bootstrap 1000 次或 κ 的解析 SE） | 20 样本随机 κ 不再误报充高；有真充高时必须红 | ~30 行 |
| 3 | `ledger` 内建第二条重算路径 | 注入 1 个错数字 → `recompute_mismatch>=1` 且 verdict 非 PASS | ~50 行 |
| 4 | `make gate`：pytest + 8×`--selftest` + `run_cases.py` | 任一门 `--selftest` 红时 `make gate` exit≠0 | Makefile 1 行 |
| 5 | `cli.py` demo 输出标注目标档位（三九/五九），避免 50k 样本被读成五九 | `pipeline` 的 reliab stage 输出含 `target_reliability` 与「NOT MET: n<299,573」 | ~10 行 |
| 6 | 删除 `judge.py:37 total_bias`（唯一零引用 API）或给它加使用点 | 全仓引用计数 >1 或函数消失 | 1 行 |
