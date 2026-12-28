# ResearchHelper构建与分发

## 一、与OH相同的构建分层

|路径|职责|
|---|---|
|build_current.py|一键本地交付、临时目录、内容寻址校验、原子更新下载|
|release_retention.py、release-retention.json|包后验收通过后直接清理有发布依据的旧安装包和生成副本|
|build_all.py|环境预检、源码冻结、候选构建，独立执行可保留诊断快照|
|source_snapshot.py、package-source-map.json|明确白名单，不按目录扫入私密文件|
|release_contract.py|统一版本与ResearchHelper独立协议|
|shared_payload.py|组装App、Skill和demo共同使用的唯一内核|
|build_progress.py|可见阶段、持续日志、实际耗时与构建进程回收|
|app/build_app.py|自包含Python后端、原生壳、签名和DMG|
|app/macos/|图标、构建工具版本及冻结安装入口|
|app/windows/|WinForms/WebView2原生壳构建、Inno安装器与隔离验收|
|skill/build_skill.py|项目级独立Skill包|
|skill/install_project_skill.py|核验后更新受控项目安装副本，保留恢复路径，未知文件不覆盖|
|skill/SKILL_README.md|随包安装说明|
|demo/build_demo.py、sync_demo.py|离线发布副本生成与受验收约束的同步|
|build_environment.py、build-requirements.lock|只读环境检查及打包依赖锁|

macOS双击根目录build-researchhelper-macos.command，Windows双击build-researchhelper-windows.bat。使用已有Python3.12环境，优先MachineLearning。解释器可显式设置RESEARCHHELPER_PYTHON，并保存为本机.researchhelper/runtime/build-python-path。构建不会建立环境、安装App或全局Skill、调用真实模型或金融数据。macOS先验收临时包，成功后才切换下载目录并更新项目级Skill；本地修改、未知文件和其他发现入口均保留并提示，不改变研究数据。两平台均复制并校验assets/icons的受控图标，常规打包不依赖Node、Playwright或Chrome。图标再生成是单独设计流程，不能在打包时悄悄更换Logo。

Windows使用同OH的.NET SDK 8、WinForms/WebView2与Inno Setup 6.3或更新6.x。原生壳已适配ResearchHelper的JSON就绪协议、独立Store、报告、打印、保存和缩放；不是旧Qt入口。Python与.NET运行时内置，WebView2 Evergreen Runtime为已有安装前提，不冒称已经随包内置。图标从现有已核对的白色圆角方形原图转换，保留十层ICO及SVG来源哈希。

Windows原生依赖仅从已有NuGet缓存恢复，清除远端包源并关闭审计联网。若缓存不完整，先用已有开发环境打开products/app/desktop/windows/ResearchHelper.Windows.csproj，由开发者单独恢复依赖，再重新双击构建；本入口不会静默下载。打包需要现有Inno编译器，可用RESEARCHHELPER_ISCC明确指定。

## 二、同源组装

开发代码分布在core/src/researchhelper与五个modules下。运行时依然采用统一researchhelper命名空间；shared_payload将唯一实现组装成自包含运行包，不复制另一套业务代码。

App的冻结后端从组装的运行包分析依赖，Skill与demo也使用该组装器。App不依赖开发目录、Conda、OptionHelper或共享SDK路径。

从Git检出可构建App、Skill及含内置案例的离线Demo。本机增选的Demo成稿由打包清单逐项登记，完整存在时才纳入本地Demo，源码提交排除这部分材料。

浏览器资源许可也由shared_payload的固定清单组装：App和demo包含Apache ECharts6.0.0与ThinkingOrbs0.3.1，Skill只携带报告图表需要的ECharts许可。完整原LICENSE、NOTICE、d3子组件许可及来源记录保留在根LICENSES；构建不下载、升级或修改图表库。组装前检查全部必需文件，拒绝缺失和源链接，不扫描任意许可文件。App的inventory另并入已有Python依赖许可。

## 三、候选不等于发布

双击入口通过build_current.py调用构建内核。源码快照、编译输出和裸App仅在本次进程拥有的系统临时工作区内生成，成功、失败或主动取消后自动回收。日志和阶段回执保留在result/build-records/时间戳。macOS系统沙盒阻断外网。

macOS每次冻结都使用独立的PyInstaller临时缓存，不写入源码.cache，也不清理共享缓存。验收核对临时源码已移除。Windows构建链不变。

macOS默认采用v3单份交付。先在临时目录验收新DMG和独立Skill，再核对原下载字节并整体切换dist。验收失败保留原下载和当前候选指针。切换时只为本次替换的旧包建立临时回退副本。核验新下载、项目Skill和离线验收回执后，自动删除匹配上版清单的回退包和旧候选demo。项目Skill内容发生变化时，先逐项校验新旧安装目录，再清理本次替换的旧Skill副本。含额外文件、未知目录或本地改动的副本保留。Windows的result/windows-candidate及其使用的同摘要归档独立保留。

result/build-candidates/时间戳保存产品清单、候选回执和demo-delta.zip。项目demo中同路径同摘要的文件直接复用，其余文件按内容摘要去重压缩。同步时按完整清单重建并逐文件校验，差异包不能单独运行。若复用文件丢失或被修改，停止同步，重新打包。打包本身不覆盖项目和桌面两份demo，也不清理任务库和研究报告。

dist是当前macOS安装包的唯一长期存放位置。缺少安装包时，再次双击将重新构建并验收。发现外来文件、链接或原包摘要冲突时保留现场。仍有完整归档的旧版候选继续使用原恢复规则。历史清单、日志和回执用于查验，不代表原包仍可下载。

平台自动匹配本机，不从macOS伪交叉构建Windows。macOS候选产物为App与DMG，Windows为ResearchHelper.exe目录及ResearchHelper-版本-windows-x64-setup.exe，两者都生成同源Skill ZIP和demo。Windows不是macOS沙盒，采用无远端源的构建命令和默认关闭外部研究的临时Store，不能把它写成已经完成操作系统级断网验收。

Windows构建必须通过包内服务检查、Inno临时安装与安装物复检。临时验收不创建快捷方式、卸载注册或正式安装目录。候选未签名，不作SmartScreen或原生视觉验收声明。当前macOS主机无法完成Windows编译、安装或实屏验收，不存在已验收的Windows交付物。

新入口built_local_candidate表示本地下载已更新，published、installed与demos_updated仍为false；不安装App、不覆盖两份展示demo、不联网发布。项目级Skill单独通过project_skill_installation记录实际核验及更新结果，不能由installed字段推断其未安装或已成功。最终回执另列dist_updated及临时目录清理状态。准备回执或构建成功不单独证明目录提交完成，verify_current_build核对保留清单、归档、demo和实际下载字节。

build_all.py独立诊断模式仍生成built_not_published，保留result/build-staging中的快照，不更新交付。旧候选及旧验收记录不改写；诊断构建、当前本地交付和正式发布是不同状态。

macOS依次完成预检、源码冻结、Skill、demo、App与完整性校验。在本地交付前执行三段离线验收，涵盖真实DMG隔离启动、App三类固定案例的两版五格式导出、独立Skill同案例数据一致性及原生打印排版。验收使用合成数据，不读取生产凭据，不调用模型和金融供应商，不包含原生窗口交互。失败时记录具体阶段并以非零状态退出。

预检失败仅留下小型尝试回执与诊断，不复制半套源码、不保存错误环境。主动取消使用cancelled_not_published及130退出码，既有交付不变。macOS构建使用独立进程组回收后代；Windows尝试taskkill及后备回收，尚未经过Windows实机取消验收，不能宣称全部后代进程必然清理。

VERSION统一运行时及包版本。三类产品各自记录相同runtime身份，发行清单绑定平台、架构及三个产品清单；校验时检查版本、内核和平台安装器一致性。不复制OH的Catalog、Capability或业务协议。Skill包中的modules只保留指南，实际运行源码只有平铺内核一份。

后台验收通过RESEARCHHELPER_CANDIDATE_RECEIPT绑定明确候选，通过RESEARCHHELPER_ACCEPTANCE_DIR指定新的记录目录，不按修改时间猜测，不覆盖历史成功记录。macOS运行检查直接启动该候选只读DMG内的后端，并核对挂载源、发布清单与回执身份；不打开原生窗口。

正式安装仍须核验对应清单登记的DMG。demo同步必须匹配同版包与浏览器验收，不能通过放宽旧哈希检查强制覆盖。普通构建不自动同步；通过独立同步入口后，主项目demo与桌面demo接收同一候选发布副本，不另维护研究逻辑。 当前清理策略默认把同步事务备份放在项目的result/demo-sync-recovery，失败时据此回滚；核验完成后只清理该事务已登记的备份。仓库内其他位置及链接路径不接受为恢复目录。旧v1策略及显式仓库外恢复目录继续兼容，不因此修改系统废纸篓。

## 开发入口与测试配置

开发工作区入口位于products/app/backend/development.py，正式原生App继续使用同目录entry.py。根目录不再保留重复的main.py和launcher.py；测试配置归入tests/pytest.ini，仅配置测试路径，不进入App或Skill发布白名单。测试框架配置移动不改变共享内核、生产Store或原生启动方式。

## 当前UI验收入口

- tests/accept_composer_current_alignment.mjs是当前输入专项。使用真实离线服务和临时研究库，保留多行输入、材料、拖放、失败续传及断点恢复断言。等待连接时先确认DOM就绪，再合成输入并释放受控请求，不让输入动作反过来等待被自身挂起的导航。旧accept_composer_alignment.mjs及其失败回执保留，不用于当前通过声明。
- tests/accept_current_icon_parity.py是当前图标入口。重新渲染当前SVG的九档尺寸，核对源码摘要及原生图标外框、透明边界和Dock位图，不依赖旧icon-parity目录。
- packaging/tests/test_icon_outer_parity_offline.py的像素项以历史render.json为输入。只有先核对该记录的源码路径、摘要和九档图像后才可重放，不通过修改历史记录或迁移旧路径让它批准新版本。结构项由当前图标入口复用。
- tests/test_task_rename_icon_parity_offline.py独立核对OH重命名SVG路径、16px视框及RH归档语义；完整任务菜单另由accept_task_menu_alignment.mjs检查。

Python跨层测试使用tests包的模块入口，由tests/__init__.py完成源码路径和测试命名空间初始化。直接文件调用绕过初始化的导入错误，不等于产品构建失败。源码专项、实际DMG、正式启动器、已安装App及Windows实机分别记录，不能互相替代。

## 四、现版与历史记录

- `VERSION`记录当前版本，App、Skill和demo的构建与验收读取同一版本号。
- `dist`提供当次本地候选DMG与Skill ZIP。
- `versions/app`和`versions/skill`用于切换期间回退及兼容旧版归档，不再常驻一套macOS安装包。
- `versions/demo`保存冻结的历史demo。

历史清单和索引不改写，旧安装包按明确退役规则移出仓库，不冒充本次新源码。尚未Apple公证。旧专项发布、Windows脚本和历史验收工具已移入maintenance，不作为当前开发入口。
## 交付目录预检

根一键入口在冻结源码前检查本平台现有下载目录，并在最终提交前重新检查。macOS使用dist，Windows使用result/windows-candidate。遇到未知文件、额外目录或符号链接，原目录保持不变，不启动重构建、不自动清理。开始构建后才会生成当次日志；预检失败直接显示原因。

一次预检列出全部异常项目及其类型，显示完整目录和人工处理方向，不逐个失败后反复重编译。文件名中的换行与制表符转义显示，不能伪装成成功阶段。macOS目录拒绝Windows安装器，Windows目录拒绝DMG；合法旧版本只在新候选提交前保留回滚字节，提交后按项目策略退役。目录路径先检查项目边界及原始路径中的符号链接，不能通过上级路径跳转或链接掩盖越界。交付位置若是普通文件，明确报错而不覆盖。

macOS中唯一的系统元数据例外是普通文件.DS_Store且具有固定Finder格式头。它不计为安装物、不进入发布归档，目录原子切换时复制并核对原字节；回滚同时恢复原文件。只按文件名相似、无格式头、目录或链接均不能例外，Windows仍拒绝此文件。该识别不宣称已解析完整Finder数据库。其他未知文件继续保持原位并阻止构建，不自动清理。

独立验收入口tests/accept_delivery_diagnostics.py仅运行合成目录与受控构建器，保留源码及OH参考哈希、失败记录和回归结果；不编译安装器、不操作真实下载、不调用模型或金融数据。通过这一检查不代表当前dist完整、Windows实机通过或最新UI已进入DMG。


旧交付物清理在包后验收通过后单独限时运行，默认25秒，沿用统一进程组回收。一键构建根据本次候选的回执清理被替换的安装包、Skill安装包和对应的候选demo。需要盘点更早的历史产物时，可单独运行完整清单核对。目录按已核验清单逐项删除。未知文件、变化中的文件以及挂载或被进程占用的交付物保留。中断后回执区分已删除项与剩余项，现版交付保留。当前一键入口采用v3直接清理，旧工具仍支持v1回收策略及显式恢复目录。
