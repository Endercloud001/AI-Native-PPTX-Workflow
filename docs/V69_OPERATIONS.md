# V6.9 修改成稿与移交复盘材料

先交付通过封印检查的 `06_output/deck.pptx`，再提供原项目位置、来源及未核对范围。工作流保留工程和历史证据。清理命令的 `--apply` 会使当前 QA 失效。

## 返工前

以下命令从仓库根目录单独执行。先把 `$d` 设为已授权的项目路径，`$py` 指向 `.venv\Scripts\python.exe`。查看上一条命令的退出码和完整返回，再进行下一步。

```powershell
& $py -B scripts/recover_delivery.py $d --json
& $py -B scripts/project_artifacts.py inventory $d --purpose revision --json
```

查询只读。盘点报告中 `references` 按素材路径列出原页，`impact` 与最近归档对比，提供失效步骤的预估。真正的审批有效性由原审批绑定和恢复检查判定。样页、共享素材和全局样式变化需核查 Gate 2。事实、来源和职责变化回到 Gate 1。单独改非样稿页排版且两道审批仍有效时，从全稿构建开始。不得重做未变来源和素材。重新渲染后全页独审，包含像素未变的页。

新签收的 1.3 成稿在 `06_output/review/versions/` 保存按 render ID 命名的索引及内容副本。`objects/<sha256>` 独立于工作文件，按索引中的相对路径恢复到空目录，重算摘要后检查审批绑定。旧签收若只剩摘要，应报告缺件。用户另存修改稿时先执行下列命令，保存副本并对比 OOXML 部件。

```powershell
& $py -B scripts/project_artifacts.py preserve-edit $d --pptx $edited --json
```

查看 `changed_parts` 中的 slide、notesSlide、media 和关系文件。按页与对象核对用户手改和工程输入，再逐项回填文本、位置或图形。冲突时保留两版。只有 PPTX 的场景保留用户原件，从原生对象及备注重新整理材料，创建新身份并重新审批。跨路径迁移时只把历史凭据作为原工程证据，避免用空的 `01_sources/templates/` 遮蔽模板库。

## 复盘

测试执行器在首个操作前分配唯一 `$runId`，依次使用下列入口。正常生产无须启用。审批展示后立即停机，恢复后再继续。进程终止时可直接导出现有材料，不用先运行 finish。

```powershell
& $py -B scripts/project_artifacts.py begin $d --run-id $runId --json
# 在本轮实际测试结束后执行
& $py -B scripts/project_artifacts.py finish $d --run-id $runId --json
& $py -B scripts/project_artifacts.py export $d --purpose retro --run-id $runId --out $bundle --json
& $py -B scripts/project_artifacts.py verify $bundle --expected-sha256 $manifestDigest --json
```

目标必须是项目外的新目录。将 export 返回的 `manifest_sha256` 独立保存在交接记录中，作为 `$manifestDigest`。仅执行 verify 无法检出文件和清单项同时被删除。完整性、运行状态、取证缺口和验签各自判断。复盘目录内的轮次文件按摘要引用对象，`baseline.json` 对应本轮以前的状态。历史项目没有运行标记时，盘点并单独列明可核对的事件范围，不能回填新运行 ID。

返工交接用 `export --purpose revision`，检查 `excluded` 和 `evidence_gaps`。已知敏感文件与可疑文本排除在收集范围之外。外部签名信箱、宿主会话数据库、未选中的临时文件和运行时凭据不随包移交。二进制原始材料仍可能包含个人信息，导出目录仅用于授权范围内的本地移交。

## 中断处置

- `LOCK_TIMEOUT` 表示等待预算耗尽。核查操作与持锁任务后再试，保留锁文件。过期构建重新登记。
- 评分中断保留 `score-intent.json`。使用原 render、原 review 文件与原 status 重新执行 `render_qa.py --record-review`。第三种文件值、目标集变化或绑定变化均需先排查现场，不手填封印。
- 宿主日志收件与历史比对见 [独审指引](../references/critic-dispatch.md)。dsh 解码使用可选的 `zstandard`。没有解码器时显式标记转录。已确认的污染需要新独审，原发现仍须处理。
- 回退软件前停止写入并保存完整工程。启用 host-v1 或 reference_export 的工程需识别对应契约的读取器。已有 blobs 索引须连同原件保留。撤销代码不会转换历史档案。
