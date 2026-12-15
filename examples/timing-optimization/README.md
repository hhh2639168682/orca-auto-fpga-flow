# 64-bit priority encoder · 64 位优先级编码器

The lowest asserted bit wins. Replace a linear scan with eight local encoders and a group selector while keeping the same output register. The demo runs the real CLI, Git worktrees, SQLite Gate and build runner. A script supplies the review decisions, approval and candidate RTL. No Orca account is required.

基线从 64 路请求中选出最低有效位。候选先在 8 个组内并行编码，再选择优先级最高的组。两版编码器的输出都保留原来的一拍延迟。脚本提供预设的评审意见、审批与候选代码，实际执行 CLI、Git 工作树、SQLite 状态机和构建检查。

## Run on Linux or WSL · 运行方式

From the repository root, use Python 3.10+ and Git. On Ubuntu, install Icarus Verilog with `sudo apt-get install iverilog`.

| Command · 仓库根目录执行 | Functional evidence · 功能证据 | Timing · 时序 |
| --- | --- | --- |
| `python3 examples/timing-optimization/run_demo.py` | Icarus Verilog, 76 cases per revision | Synthetic · 预设报告 |
| `python3 examples/timing-optimization/run_demo.py --mock` | Fixed file checks only · 仅核对样例文件 | Synthetic · 预设报告 |
| `python3 examples/timing-optimization/run_demo.py --vivado` | Icarus Verilog, 76 cases per revision | Vivado batch · 实际运行综合与布线 |

**The −0.820 ns and +0.285 ns values are fixed test inputs.** Only `--vivado` measures timing. A measured candidate can miss the target. The FPGA tools and a suitable license must be available in your shell. To select another supported part, set `FPGA_FLOW_PART` before running. The default is `xc7a100tcsg324-1`.

**−0.820 ns 和 +0.285 ns 是演示数据。** 只有 `--vivado` 读取实际综合和布线结果，是否收敛由具体器件、工具版本和实现结果决定。请在运行前配置 Vivado 环境及相应许可证。默认器件为 `xc7a100tcsg324-1`，可用环境变量 `FPGA_FLOW_PART` 指定其他器件。

## What to inspect · 看什么

1. **Review** · The script rejects a pipeline stage that would change latency, then approves the grouped design. 预设评审先驳回额外打拍方案，再通过同拍分组方案。
2. **Scope** · The Gate rejects a commit relaxing the clock from 3.333 ns to 10 ns. It allows only [the encoder RTL](project/rtl/prio_encoder64.v) to change. 实际验证修改 XDC 的提交会被拒绝。
3. **Verification** · The [testbench](project/tb/tb_prio_encoder64.v) checks reset, idle, all 64 single-bit requests and selected priority ties on both the baseline and the [candidate](candidates/prio_encoder64_grouped.v). 真实仿真分别运行 76 条定向用例，覆盖复位、空闲、单请求、跨组竞争和连续输入。用例通过不代表形式等价证明。
4. **Build** · Synthesis alone cannot promote a candidate. The Gate compares the routed reports. `accepted` allows negative slack, `closed` means the configured checks passed, and `miss` keeps the original baseline. 只有布线结果能更新基线。未达标时分别显示候选实测值和已接受的基线。
5. **Replay** · Reusing the same receipt is idempotent. Changing its contents under the same event ID fails. 验证回执重放和内容冲突检查。

## Keep the evidence · 保留证据

Choose a new directory. By default the temporary working directory is removed at exit. 指定一个尚不存在的目录，运行结束后可查看日志和 Gate 状态。

```sh
python3 examples/timing-optimization/run_demo.py --workdir ./encoder-run
cat ./encoder-run/artifacts/verification/sim.log
PYTHONPATH=src python3 -m fpga_agent_flow.cli --config ./encoder-run/project.json hourly-report
```

For Vivado, [timing_top.v](project/rtl/timing_top.v) adds the same input registers around each encoder to expose a register-to-register path. This harness adds one input stage to the measurement top only. The clock-only [XDC](project/constraints/user_clk.xdc) targets the internal benchmark. Check board I/O delays, reset timing and exceptions separately before project sign-off.

Vivado 用相同的顶层包装模块给两版编码器增加输入寄存器，以比较寄存器之间的路径。额外输入级只用于时序测量。示例的 300 MHz 时钟约束用于内部路径比较，实际板级工程还需核对 I/O 延迟、复位约束和时序例外。

[Project integration · 自有工程接入](../../docs/project-integration.md)
