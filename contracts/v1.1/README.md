# 1.1 契约与发布登记

三个 `*.schema.json` 与实测工具在同一候选提交中冻结。单独存在这些文件不会开放迁移。发布时保留两个提交。

1. 在候选版本上完成 #37 的真实双门联验，核对下表各项证据。任一项缺失、失败或只模拟了真人批准，均停止登记。
2. 在后续提交中加入本目录的 `release.json`。维护者对联验记录负责。执行迁移的 CLI 从当前检出目录与 Git 提交读取记录，不从项目、环境变量或命令行接收放行参数。

登记文件仅含 `schema_version`（字符串 `1.1`）、`tool_revision`（实测候选提交的 40 位小写完整编号）、`status`（`passed`）和 `verification` 四个字段。`verification` 中每个键对应一个对象，含 `status`（`passed`）和 `evidence`（非空字符串，记录可核实的结果、批次编号或证据位置）。不重复字段，不把测试夹具写入发布记录。

| 必填键 | 记录内容 |
| --- | --- |
| `batch_01`、`batch_02`、`batch_03` | 各批 CLI 正反例、原缺陷复现、选中用例与回归结果 |
| `full_suite`、`skill_mirrors` | 完整测试结果、三份入口逐字节比对与行数 |
| `gate_1`、`gate_2` | 同一演练的逐页大纲、选定样稿与最难读页，分别展示、停下并收到真人明确批准的记录 |
| `pilot_review`、`final_review` | 样稿与全稿各自的真实宿主、渲染批次、独审、主控复看和纠错复审 |
| `final_validation`、`native_edit` | 终稿项目校验、图证与原页对应关系、实际编辑文字和图形的记录 |
| `manual_layout`、`density` | 人工选版保留两门与独审、授权限制实图可读、密度提示复看裁决 |
| `required_claim`、`local_contrast`、`fm_04` | 漏必留项、缺局部裁决、确认对比度缺陷分别受阻 |
| `wrong_package`、`stale_review`、`small_body` | 错包、旧审复用、正文缩小越限分别受阻 |

工具与契约变动后，用包含登记记录的对应发布提交或标签执行[迁移和回退](../../references/migration.md)。批次清单记录实测工具编号，原始快照内的历史 QA 只供追溯。
