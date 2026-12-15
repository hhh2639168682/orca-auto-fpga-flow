# 系统架构

```text
工程师 ── Orca Bot ── 领取动作和登记结果 ── Gate ── SQLite
              │                               ▲
              ├─ 方案、评审、实现、测试、验证   │
              │  Worker → 正式完成回执 ────────┤
              └─ 已授权作业 → Vivado → timing.rpt
```

`SOUL.md` 记录 Bot 的工作方式，`AGENTS.md` 说明工程协作约定，`MEMORY.md` 保存经验。Skills 提供检查步骤，MCP 接入资料与工具。用户可在任务说明里引用器件手册、工程编译清单和既有验收规则。下游 Worker 根据配置拿到基线、方案、评审产物和工作区。

Gate 通过 SQLite 事务登记阶段、领取编号与原事件。重复领取返回原 action。相同事件 ID 和内容返回第一次判定，变更内容的重复 ID 会被拒绝。Orca 正式回执绑定 run、task、dispatch 和 action。每条实验线独立使用数据库，调度使用共享锁，优先服务较久未派工的实验线。

```text
plan → review → candidate → impl → tb → verify → approval → synth → route
       ↳ review_rejected → revise-review → plan                          │
                                          accepted / closed / miss / exhausted
```

候选使用同一 Git 仓库的独立 Worktree。通过评审后，由操作者登记从基线签出的候选工作区。实施提交须继承基线，变更限于允许的路径。测试准备、独立验证和构建绑定实施提交。构建开始前由操作者批准这一轮。

布线结果先查保持时间、脉宽和约束覆盖，再比较全局和目标时钟的 WNS、TNS 及目标失败端点数。达到配置条件时更新 Gate 内的接受基线。合并分支由工程师决定。一次有效布线未达标计一次。每条方法的尝试预算耗尽后，Gate 领取下一种方法或结束。具有同样摘要的报告以及同一基线、方法和提交组合只登记一次。

整点汇报只读数据库，区分已接受基线和本轮候选实测。调度命令通过 Orca 查收已有回执，再按可用并发数派发工作。工具命令和审批来自操作者配置及控制台。
