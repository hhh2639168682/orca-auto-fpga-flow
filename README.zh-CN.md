# FPGA Agent Flow

基于 Orca Bot 的多智能体 FPGA 研发框架。首版以时序优化为例。Agent 分别负责方案、评审、实施和验证，Gate 依据 Git 提交、仿真结果和 Vivado 报告推进工作。

[English](README.md)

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
3. 复制[工程配置模板](configs/project.example.json)，填写工作区、目标时钟及实际构建命令。由接入方提供 RTL、测试台、约束和 Vivado 环境。
4. 把已核对版本的布线基线报告放入工程配置指定的产物目录。执行 `fpga-flow --config /path/to/project.json init --baseline FULL_COMMIT --report baseline.rpt`。
5. 按[Orca 接入指南](docs/orca-setup.md)配置 Bot，按[工程接入约定](docs/project-integration.md)提供仿真和 Vivado 回执。

各角色可使用同一模型的独立实例。需要多模型评审时，修改配置中 `review` 对应的 Agent 和模型即可。

## 文档

- [架构与工作流](docs/architecture.md)
- [角色与交付](docs/multi-agent.md)、[自动化运行](docs/automation.md)、[工程知识接入](docs/knowledge-integration.md)
- [工程接入及异常恢复](docs/project-integration.md)
- [同拍时序优化练习](examples/timing-optimization/README.md)
- [并行实验案例](docs/case-study.md)

控制层回归使用人工构造的报告和回执，执行 `PYTHONPATH=src python3 -m unittest discover -s tests -v`。工程验收使用接入方的真实仿真和布线结果。
