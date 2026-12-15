# 用户工程接入

## 配置和状态

复制项目配置，选择同一个 Git 仓库的干净基线和候选工作区。各实验线单独配置数据库及产物目录。相对配置路径按 JSON 所在目录解析。`flow_id` 标识同一组器件、工具版本、约束与策略。改变这些条件时建立新的基线与状态库。接入方负责核对基线报告确实来自传入提交和该构建配置。

配置中 `allowed_paths` 可填完整的 Git 相对文件路径或目录前缀列表（如 `["rtl/"]`，仅作用于 `impl`），也可写为按角色映射 `{"impl": ["rtl/"], "tb": ["tb/"]}`，允许 `tb` 在 `impl` 提交之上仅修改测试台目录。请在独立开发工作区接入项目，按团队规定授予 Worker 的读写权限。Gate 会在交付时检查提交范围，独立验证阶段保持候选提交固定。

下面的命令均通过 `fpga-flow --config /path/project.json <命令>` 调用。变更状态的登记采用唯一事件 ID，保留同一文件可重复提交。

- `init --baseline <完整提交> [--report <相对路径>] [--utilization-report <相对路径>]` 初始化基线；`sim` 工作流无需 `--report`。
- `status` 查看 SQLite 中的状态。`should-tick` 检查是否有可自动派发的 Worker。
- `next-action` 返回 action 和原始工作版本。有正在处理的动作时返回相同编号及重放标志。
- 阶段为 `candidate` 时，操作者把候选工作区签出至当前基线，再用 `next-action` 取得编号，用 `candidate-created --action-id ID --event-id ID` 登记。
- 阶段为 `approval` 时，操作者取得 action 后执行 `apply-decision approve --action-id ID --event-id ID`。拒绝使用 `decline`。
- `next-round --event-id ID` 从 `accepted` 或 `miss` 开始下一轮。先让基线工作区与 Gate 接受的提交一致。

## 仿真交付

Worker 产物 `worker/<action_id>/result.json` 至少包含 `artifact` 与 `candidate`。评审另填 `verdict`。路径相对于产物根目录，实施交付填写完整 Git 提交。方案及评审阶段的 candidate 可填 null。验证阶段的 artifact 指向验证记录，包含：

```json
{
  "action_id": "ACTION_FROM_GATE",
  "baseline": "FULL_BASELINE_COMMIT",
  "candidate": "FULL_CANDIDATE_COMMIT",
  "flow_id": "my-fpga",
  "exit_code": 0,
  "cases": {"planned": 12, "passed": 12, "failed": 0, "skipped": 0},
  "log": "verification/simulator.log",
  "log_sha256": "SHA256_OF_THE_LOG"
}
```

由接入团队的验证脚本运行 XSim 等实际模拟器，根据退出码、用例计数和断言结果生成记录。通过标记必须是日志中的独立一行，与 `simulation_pass_marker` 相同。`record-worker FILE` 也可导入已核对的正式回执。文件包含 `event_id`、`action_id`、`stage`、`task_id`、`dispatch_id`、`run_id`、`outcome`（done/failed）以及上文的交付字段。手工登记 Orca 派工使用 `register-dispatch --action-id ID --task-id ID --dispatch-id ID --run-id ID`。

## 验收范围与信任边界

`accepted` 表示满足增益与回退检查，WNS 仍可为负。`closed` 表示通过已配置的布线检查。当前只读取 `check_timing` 中的 `unconstrained_internal_endpoints`，还需独立核对时钟定义、I/O 约束、时序例外和项目签核规则。仿真结果由接入方生成，Gate 校验记录及日志的一致性。附条件通过的评审由操作者核对条件是否落实。

领取审批时 Gate 记录两阶段的命令参数。批准和本地 `run-build` 会检查命令是否一致。脚本内容、运行环境及外部调度器由接入方管控。旧版已领取且尚未批准的审批缺少命令快照，核对后用 `recover` 重新领取。已批准的旧版任务应先沿用旧版完成，再切换版本。若批准后命令误改，恢复已批准的配置。需要换命令时使用新实验库并重新审批。

## Vivado 作业

将团队已有的综合和实现包装器填入 `commands.synth` 和 `commands.route`。每个命令是由操作者配置的参数数组。使用 `run-build --lock /absolute/shared-vivado.lock` 执行当前可运行的一个阶段。由 Bot 或运维通过现有后台作业管理方式运行该命令，保持执行与聊天会话独立。第二个阶段等综合报告登记后才可启动。同一主机上共享 EDA 资源的项目使用同一个锁路径。

包装器在指定工作区执行，输出放到 `FPGA_FLOW_OUTPUT`。环境提供 `FPGA_FLOW_STAGE`、`FPGA_FLOW_ACTION_ID`、`FPGA_FLOW_JOB_ID`、`FPGA_FLOW_BASELINE`、`FPGA_FLOW_CANDIDATE`、`FPGA_FLOW_WORKTREE`、`FPGA_FLOW_TIMING_REPORT`、`FPGA_FLOW_UTILIZATION_REPORT`。布线另可用 `FPGA_FLOW_SYNTH_REPORT` 定位上一阶段产物目录。综合输出设计状态为 Synthesized 的 timing summary；布线输出 Routed 状态的完整 `report_timing_summary`，包括目标时钟和 `check_timing` 的 unconstrained_internal_endpoints 统计。若策略检查资源，向 `FPGA_FLOW_UTILIZATION_REPORT` 写入 Vivado `report_utilization` 输出。以实际工具退出码结束包装器。脚本应从绑定的提交和既定约束构建。

使用自己的作业托管器时，先通过 `register-build --action-id ID --job-id ID` 绑定动作。结束后通过 `record-report FILE` 登记作业。`FILE` 包含 `event_id`、`action_id`、`job_id`、`stage`、`candidate`、`flow_id`、`exit_code`。成功时还须有 `report`（产物根目录相对路径）和 `report_sha256`。

## 恢复

- 派工返回不确定时，从动作目录的 `launch.json` 和 Orca 原 Run 查任务。发现原任务后用 `register-dispatch` 补登记，再运行 `orca-sync`。Worker 文件单独出现时先等正式回执。
- 作业结束但进程来不及写 Gate 时，检查实际构建日志。若动作目录已有 `receipt.json`，用 `record-report` 重交。
- 原任务确认已经停止或确认从未启动、且没有可用回执时，运行 `recover --action-id ID --event-id ID --reason "对账记录"`。Gate 释放原领取，新任务取得新编号。
- 评审驳回后用 `revise-review`。需要复审时用 `request-review`。已登记失败的验证和构建分别用 `reopen-verify`、`reopen-build`，并提供唯一事件 ID。
