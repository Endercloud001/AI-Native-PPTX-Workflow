# 每页独立文件契约与 Orca Worktree 共享路径隔离

我们决定将单次任务的所有中间态收敛在 `decks/<project-slug>/`，并将页面生成阶段拆分为每页独立文件（`04_slides/slide_NN.svg`），仅在最终组装 `.pptx` 时单写者合并；同时通过 `orca.yaml` 共享 `.venv` 与 `templates/`。原因是当用户在 Orca 中开启多个 `git worktree` 让不同 Harness 并行生成章节页面时，独立文件能彻底消除合并冲突与共享状态竞争。

## Consequences

- 跨页全局约束（配色、字体栈、页码、章节进度条）必须全部前移固化到 `03_spec.json`，禁止并行画页的 Worker 自行发明全局样式。
