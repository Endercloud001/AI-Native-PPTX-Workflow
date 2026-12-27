# V6 履约核验

`python scripts/fulfillment.py DECK` 复核当前全稿，输出门 1 快照、上次展示分母、页对数 pairs、职责数 duties 和未兑现的原页 missing。页对按必需职责 ID 和目标原页去重。整项职责的全部目标页都须有贡献且通过独立对照。没有承诺时两项为 null。此命令单独报告模板兑现，最终交付还须通过严格 QA 与 recover_delivery.py。

构建拒绝可证明的隐藏、重复底、错库、错页、断链等缺口。需人看图的项目可以生成候验包。每个非零目标在全稿对照事件中逐项核对特征。对含 prediction_answers 的页，独审对照行还须提交 playback，包含播放宿主、当前包摘要、原页、首帧及揭示图的相对路径、摘要和毫秒时刻、两者之间的 click_ms、独审确认的 first_answer_visible=false 和 revealed_together=true。静态终图不能替代播放观察。仅由本轮独审确认，命令自身不推断图义。

`python -m pytest tests/test_v6_coverage.py -q --basetemp .cache/coverage` 复跑六页。首轮签名测试消息故意留下第 3、4、5 页特征缺口，得到 3/6、2/3，拒绝签收。新包复验得到 6/6、3/3。测试的上游消息和时序帧是隔离夹具，即使设 V6_TEST_HOST=1，只有实际导出的页面和原版截图属于宿主证据。实机播放与独立目检另列。
