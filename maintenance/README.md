# 开发维护

本目录只保留现用维护工具及其安全检查，不保存旧产品源码或按次积累的迁移脚本。

|入口|用途|
|---|---|
|candidate_acceptance.py|核对候选、包内资源和版本身份|
|tidy_development_workspace.py|识别并回收可再生构建副本|
|compact_acceptance.py|压缩已关闭验收的重复数据，保留可复核原件|
|retire_closed_test_stores.py|清理已关闭且明确归属测试的Store|
|retire_duplicate_skill_archive.py、retire_empty_skill_duplicates.py|处理已识别的重复安装物|
|install_from_verified_package.py|核对既有安装后更新App|
|retire_release_metadata.py|核对已完成的本机升级，清理对应的App、Skill和两份Demo旧副本及空归档中的版本描述|

其他保留工具由现用测试或交付流程引用。App启动不依赖本目录；候选验证通过显式入口读取这里的核验器。

已关闭的验收导出中，只有任务内的报告可逐字节还原原件时，才以report-storage.json记录还原方式。读取时核对任务和报告的SHA-256。内容或排版字节不同的报告独立保留为report.json.gz。

正式构建、安装、demo同步和交付保留策略分别在packaging/build_current.py、packaging/app/macos/install_app.py、packaging/demo/sync_demo.py及packaging/release_retention.py维护，不另建第二套打包流程。

本地交付验收通过后，将本次候选、App安装和双Demo同步的三份回执路径交给同一入口finish_local_upgrade。默认只核对范围，apply=True时按项目保留策略执行。仅构建或仅安装时保留回退副本。旧App按实际上次安装的清单核对，旧Skill和Demo按前一发布清单核对。项目文件变化、占用、未下载的云端文件或额外内容都会中止清理。清理回执保存在result/maintenance/upgrade-closeout。

项目Skill被同步工具改名后，只有原入口仍指向正确位置、原目录缺失，且唯一的编号目录与当前验收清单逐项匹配时，才会列入恢复计划。执行时原位改回目录名，独立记录恢复操作。目标已占用、存在用户修改或多个副本时保留原状。

同步后再次运行同一入口也会检查dist中新出现的编号副本。仅在同名正式包与当前构建一致、副本与本次或更早的已验收发布记录逐字节一致时，才清除核准的副本。文件发生变化或存在未识别内容时保留原件。编号副本的独立回执保存在result/maintenance/generated-download-copies。

两份demo出现编号副本时，finish_local_upgrade会核对当前文件和已通过验收的历史发布清单，并分别检查所在仓库的Git索引。只移除同名原文件仍在、历史内容完全一致且未被跟踪的生成副本。历史报告、用户改动、链接和未下载的文件均保留。旧版本目录只剩artifact.json时，须先核对目录摘要和元数据，不更改系统文件属性。

清理先生成具体清单，再核对归属、依赖和文件哈希。数据、凭据、活动任务、现版交付与仍被测试使用的样本保留；不以失败状态为理由删除研究依据，不修改既有验收回执。清理记录只保留一份范围及恢复映射，不在开发仓库复制整套备份。
