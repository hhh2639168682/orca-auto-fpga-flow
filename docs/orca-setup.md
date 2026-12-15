# Orca Bot 接入

1. 在 Orca 创建试用 Bot，并添加用户的基线及候选工作区。选择本机执行。将 [SOUL 模板](../bot/SOUL.md.example)和[记忆模板](../bot/MEMORY.md.example)填入对应文件。把[工程协作说明](../bot/AGENTS.md.example)里的适用要求并入工程的 `AGENTS.md`。
2. 为各角色选择 Agent。配置中的 `agent` 使用 Orca Agent ID。`model` 和 `effort` 可选，工作区中配置的默认模型可以跑完整流程。
3. 在 Bot 自己的聊天试跑 `fpga-flow --config /absolute/path/project.json orca-tick --lock /absolute/path/shared/dispatch.lock`。多个项目重复传 `--config` 且共用同一份配置集合与锁。默认上限为 4 个 Worker。所有路径应在 Bot 和 Worker 所用的同一台 Linux 主机上可访问。
4. 在 Orca 为 Bot 配置 `*/15 * * * *` 自动任务。预检运行同一组配置的 `precheck`，提示执行步骤 3 的命令。收到 Orca Worker 完成事件时也运行该命令。它查询原 Run 的正式回执，登记已完成工作，然后领取下一动作。
5. 为整点配置 `0 * * * *`，提示运行同一组配置的 `hourly-report`，将结果汇总到 Bot Home。空的候选 WNS 显示为“待测”。候选准备、构建授权和需要恢复的动作交由工程师处理。
6. 可选的 `orca_item` 指定本 Bot 已有事项编号。预设适配器读取 `ORCA_CLI_COMMAND`，未设置时使用 Linux 安装的 `orca-ide`。可用 Orca 的 `orchestration worker-start --help` 和 `orchestration inbox --help` 核对安装版支持的参数。

派工把任务说明与 `launch.json` 保存到 `artifacts/worker/<action_id>/`。Worker 先写所需工程证据及同目录的 `result.json`，再用 Orca 提供的正式完成方式交接。收件箱消息类型、Run、任务和派发身份均须匹配。任务启动超时或进程中断时，先按[恢复流程](project-integration.md#恢复)对账。
