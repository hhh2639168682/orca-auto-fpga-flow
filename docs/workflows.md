# 通用 FPGA 开发场景与工作流

FPGA Agent Flow 的 Gate 状态机不仅适用于时序优化，也适用于新功能开发、缺陷修复、独立验证以及资源（面积）优化。通过配置中的 `workflow`、`acceptance` 和按角色划分的 `allowed_paths`，同一套防幻觉与强证据门禁可适配多种研发场景。

## 工作流档位 (`workflow`)

| `workflow` | 阶段流水线 | 典型用途 | 初始化基线报告 |
| --- | --- | --- | --- |
| `sim` | `plan → review → candidate → impl → tb → verify` | 缺陷修复、协议迭代、RTL 与测试台联调 | 不需要 `--report` |
| `synth` | `... → verify → approval → synth` | 新模块开发、可综合性与资源/综合时序签核 | 仅在禁止时序/资源回退时需要 |
| `route`（默认） | `... → verify → approval → synth → route` | 时序收敛、面积优化、器件移植与布线签核 | 时序优化或相对优化时需要 |

未显式指定 `workflow` 和 `acceptance` 时，默认按 `workflow: "route"` + `acceptance.kind: "timing"` 运行，与原有配置完全兼容。

## 可插拔验收策略 (`acceptance`)

| `acceptance.kind` | 适用 `workflow` | 验收内容 | 示例配置 |
| --- | --- | --- | --- |
| `timing` | `synth` / `route` | 全局与目标时钟 WNS/TNS/失败端点、Hold、Pulse Width、未约束端点与最小增益 | [project.example.json](../configs/project.example.json) |
| `verification` | `sim` | 全部计划仿真用例通过、日志 SHA-256 与通过标记一致、满足 `min_cases` | [bugfix-sim.example.json](../configs/bugfix-sim.example.json) |
| `signoff` | `synth` / `route` | 综合/布线状态、Hold/脉宽/约束覆盖、可选 `min_wns_ns`、可选防回退与资源上限（`max_luts`/`max_ffs`/`max_bram`/`max_dsp`） | [feature-dev.example.json](../configs/feature-dev.example.json) |
| `utilization` | `synth` / `route` | 解析 Vivado `report_utilization`（兼容 7-Series `Slice` 与 UltraScale `CLB` 表），检验资源降幅（`min_reduction` / `min_reduction_pct`）或 `target_max`，默认同步开启时序与 Hold 红线防止以时序换面积 | [area-optimization.example.json](../configs/area-optimization.example.json) |

## 按角色隔离改动范围 (`allowed_paths`)

- **列表写法**（原有默认）：`"allowed_paths": ["rtl/"]`，仅允许 `impl` 修改列表内路径，`tb` 保持候选提交不变。
- **按角色映射**（适合新功能与 Bugfix）：

```json
"allowed_paths": {
  "impl": ["rtl/"],
  "tb": ["tb/"]
}
```

使用映射写法时：
- `impl` 只能提交 `rtl/` 范围内的改动，无法修改测试台或约束文件；
- `tb` 可在 `impl` 提交之上仅向 `tb/` 追加测试台提交（无法触碰 `rtl/`），并将更新后的候选提交交给 `verify`；
- `verify` 阶段继续锁死候选提交不变，确保实现与验证双方互相隔离。

## 资源报告接入 (`report_utilization`)

当验收策略需要检查资源上限或优化资源时：
- 初始化基线可传 `--utilization-report <相对路径>`（或将 `report_utilization` 内容合并在同一报告文件中）。
- `run-build` 会自动向构建脚本注入环境变量 `FPGA_FLOW_UTILIZATION_REPORT`。若脚本向该路径写入非空 Vivado `report_utilization` 输出，Gate 会自动校验其 SHA-256 并登记。
