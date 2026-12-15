# FPGA Agent Flow

基于 Orca Bot 的多智能体通用 FPGA 研发框架，覆盖功能开发、缺陷修复、时序优化与资源优化。Agent 分别负责方案、评审、实施、测试与验证，Gate 依据 Git 提交、仿真证据与 Vivado 时序/资源报告推进工作。

[English](README.md)

## 运行 64 位优先级编码器案例

在 Linux 或 WSL 的仓库根目录运行。需要 Python 3.10+、Git 和 Icarus Verilog（Ubuntu 可执行 `sudo apt-get install iverilog`）。

```sh
python3 examples/timing-optimization/run_demo.py
```

将线性优先编码改为 8×8 分组结构，保持输出拍数。脚本提供评审与审批，Gate 实际拦截放宽 XDC 的提交，Icarus 分别验证基线和候选的 76 条用例。**默认时序数据为预设值**。用 `--vivado` 实测时序，或用 `--mock` 跳过 RTL 仿真、仅体验流程。[查看案例、运行模式与日志](examples/timing-optimization/README.md)

## 系统架构

![FPGA Agent Flow 总体架构，连接工程师、Orca Bot、专业 Worker、Gate 和工程工具](docs/figures/architecture.zh-CN.svg)

Bot 负责派工和回执登记，工程师审批构建，Gate 根据 Git 提交、仿真证据和 Vivado 布线报告决定下一步。

<details>
<summary>查看 Bot 与 Gate 交互、时序优化闭环和自动化调度</summary>

![Bot 配置、Worker 派工与 Gate 交互](docs/figures/bot-gate-interaction.zh-CN.svg)

![从方案设计到布线结果判定的时序优化闭环](docs/figures/timing-workflow.zh-CN.svg)

![定时派工、构建接续和整点汇报](docs/figures/automation-flow.zh-CN.svg)

</details>

## 离线体验

在仓库根目录用 Python 3.10+ 和 Git 运行以下命令。

```sh
PYTHONPATH=src python3 examples/offline_demo.py
```

示例在临时目录创建真实 Git 工作树和 SQLite 数据库，用模拟回执展示为何 WNS 改善后仍会因保持时间违例被拒。无需安装 Orca 或 Vivado。`accepted` 表示接受改进，余量仍可为负。`closed` 只代表已配置的检查通过，项目仍需独立签核。

## 快速开始

1. 在 Linux 安装 Python 3.10+、Git 和 Orca，配置一个可用 Agent。
2. 执行 `python3 -m pip install .`，用 `fpga-flow --help` 查看命令。
3. 按场景复制工程配置模板：[时序优化](configs/project.example.json)、[新功能开发（综合签核）](configs/feature-dev.example.json)、[缺陷修复（纯仿真闭环）](configs/bugfix-sim.example.json) 或 [面积/资源优化](configs/area-optimization.example.json)，填写工作区、验收策略及构建命令。
4. 执行 `fpga-flow --config /path/to/project.json init --baseline FULL_COMMIT` 初始化 Gate（需要基线报告对比时附加 `--report baseline.rpt` 及可选 `--utilization-report util.rpt`）。
5. 按[Orca 接入指南](docs/orca-setup.md)配置 Bot，按[工程接入约定](docs/project-integration.md)提供仿真和 Vivado 回执。

各角色可使用同一模型的独立实例。需要多模型评审时，修改配置中 `review` 对应的 Agent 和模型即可。

## 文档

- [架构与工作流](docs/architecture.md)、[通用开发场景与验收策略](docs/workflows.md)
- [角色与交付](docs/multi-agent.md)、[自动化运行](docs/automation.md)、[工程知识接入](docs/knowledge-integration.md)
- [工程接入及异常恢复](docs/project-integration.md)
- [64 位优先级编码器案例](examples/timing-optimization/README.md)
- [并行实验案例](docs/case-study.md)

安装 Icarus Verilog 后，回归会一并检查正确和错误的 RTL。运行 `PYTHONPATH=src python3 -m unittest discover -s tests -v`。工程验收使用接入方的真实仿真和布线结果。
