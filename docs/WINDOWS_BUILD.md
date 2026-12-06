# ResearchHelper双平台构建

## 一、入口与产物

|系统|双击入口|候选产物|
|---|---|---|
|Apple Silicon macOS|build-researchhelper-macos.command|ResearchHelper.app、arm64.dmg、Skill ZIP、demo|
|Windows x64|build-researchhelper-windows.bat|ResearchHelper.exe目录、windows-x64-setup.exe、Skill ZIP、demo|

两者都通过packaging/build_current.py进入同一冻结构建内核，再按本机系统调用独立构建器。macOS更新dist，Windows隔离更新result/windows-candidate；旧包按版本和完整哈希保留，临时源码及编译缓存自动清理。不跨系统伪造安装包，不安装App或同步保留的demo。

## 二、Windows准备

使用已有64位Python3.12环境，优先MachineLearning。入口提供现有解释器选择，记住本机路径，不创建新环境。安装包不依赖用户的Python或Conda目录。

构建依赖为core/requirements.lock、packaging/build-requirements.lock与packaging/app/windows/requirements.lock。后者单列Tinyshare字节码使用的[WMI](https://pypi.org/project/WMI/1.5.1/)及[pywin32](https://pypi.org/project/pywin32/311/)依赖，不套用macOS的WMI排除项。

已有.NET SDK 8和Inno Setup 6.3或更新6.x。WebView2 SDK固定为1.0.3485.44。原生壳采用OH同系列WinForms/WebView2，已改用ResearchHelper的就绪消息、账户、回环服务、独立Store与报告路径，不调用OH。

原生.NET运行时内置。WebView2 Evergreen Runtime是Windows用户机的前提，尚未随安装包内置；缺少时原生壳明确提示，遵循[微软的运行时分发说明](https://learn.microsoft.com/en-us/microsoft-edge/webview2/concepts/distribution)。

NuGet恢复仅允许已有缓存，不设远端源，不清空缓存或自动下载。缓存机制见[微软NuGet说明](https://learn.microsoft.com/en-us/nuget/consume-packages/managing-the-global-packages-and-cache-folders)。缺少缓存时，由开发者使用现有开发工具打开ResearchHelper.Windows.csproj单独准备依赖，再双击构建。

## 三、权限与验收

截至2026年12月3日，本机已通过Windows x64原生壳交叉编译，当前交付目录中没有Windows安装包。本机未发现可用的Windows宿主，需在Windows x64上运行一键构建，再验证安装、WebView2窗口、两版报告的预览与原生保存，以及退出重开后的档案恢复。[交叉编译回执](../result/acceptance/windows-runtime-preflight-20261203/receipt.json)

2026年12月4日补齐Windows候选包的标准报告、详细报告和共享渲染资源。专项测试从Windows构建器准备的资源目录生成两版HTML，并验证精确的资源白名单。18项双平台离线检查通过，Windows安装和窗口操作仍待实机验收。

正常用户安装目录为LocalAppData/Programs/ResearchHelper，不要求管理员权限。数据使用LocalAppData/ResearchHelper/research-v1，构建解释器选择只放项目.researchhelper/runtime。两者均不共享OH目录、凭据或生产库。

Windows原生验收可用进程级RESEARCHHELPER_STORE指定独立的绝对路径。该次启动的SQLite档案和WebView2配置都写入同一测试目录，界面重开可继续使用该目录。新版壳已通过x64交叉编译和6项路径行为检查。[隔离路径验收](../result/acceptance/windows-isolated-profile-z87qbyq8/receipt.json)

安装验收从临时工作目录运行已安装的ResearchHelper.exe，读取WebView2版本，核对内置服务、隔离研究档案和浏览器资料目录的实际启动配置。隔离目录包含中文和空格。该探测复用原生窗口的路径解析，并在创建档案前退出。结果写入windows-app-manifest.json的installed_launch字段。含此检查的Windows x64壳已交叉编译，0警告、0错误，安装流程仍待Windows实机验证。[编译回执](../result/acceptance/windows-installed-launch-compile-w32y58_s/receipt.json)

构建需要检查包内后端、离线案例、默认账户与临时安装物。临时安装不创建快捷方式、卸载注册或启动原生窗口。安装器未签名；代码或离线单元测试通过，不代表Windows编译、安装、SmartScreen或原生界面通过。

2026年12月1日，在macOS上使用隔离的.NET 8 SDK和本地缓存的WebView2依赖完成当前0.1.0原生壳的Windows x64交叉编译，0警告、0错误。35项离线检查覆盖导航、版本绑定和打印回执。Windows安装包、WebView2实机和系统打印对话框仍待验收。实机验收应从标准报告、详细报告及自选图表分别发起打印，确认预览正文和图表对应所选版本。[本轮交叉编译](../result/acceptance/windows-shell-current-_x57sqa1/windows-compile.json) [历史打印专项](../result/acceptance/windows-report-print-20261112/verification.json)

2026年12月2日补齐工作台页面恢复。主页面加载失败或主渲染进程退出时可原位重开，WebView2主进程退出或渲染进程失去响应时重建控件。研究服务仍在运行时沿用原进程，恢复后继续使用原档案和浏览器资料目录。旧导航完成事件无权清除恢复状态。当前Windows x64原生壳交叉编译为0警告、0错误，45项规则测试通过。Windows安装、WebView2实际故障恢复和系统打印仍待实机验收。[编译回执](../result/acceptance/windows-workbench-recovery-m3bb5j8r/cross-compile.json) [规则检查](../result/acceptance/windows-workbench-recovery-m3bb5j8r/portable-verification.json)

2026年12月3日修复Windows导出时的关闭流程。确认保存后由后台执行写入和核对，关闭请求等本次写入完成。成功时继续退出，失败时保留窗口并显示错误。Windows x64原生壳交叉编译为0警告、0错误。12项便携运行检查覆盖延迟写入、重复关闭、准确回读、文件替换失败和再次保存。Windows安装器和系统窗口仍需实机验收。 [交叉编译与写入回执](../result/acceptance/windows-export-lifecycle-wrizluhn/receipt.json)

候选复核读取安装探针记录的WebView2版本、内置后端和隔离档案路径。后端正常退出后，用同一档案启动新进程，逐项核对三类任务的状态、报告版本、内容摘要、用量和三份HTML。两版HTML还须分别匹配该任务导出的标准版和详细版。23项测试与22项子测试通过，缺失或错绑的回执会使复核失败。已用macOS签名包内置后端核对三类任务冷重开和30份导出，Windows路径探针使用模拟输入。Windows安装器、WebView2窗口、原生保存和系统打印仍待实机验收。[候选复核回执](../result/acceptance/windows-receipt-binding-5cp67r3j/receipt.json)

冷重开探针在重启前后分别将原始HTML与交付记录中的SHA-256比对。标准版与详细版继续分别对照实际导出，重新排版可以产生不同文件摘要。Windows专项通过24项测试和22项子测试，本机交付覆盖macOS及可移植的验收规则。 [当前版本复核](CURRENT_VERSION.md)

2026年10月12日新增OH源码对照，14个共用方法和基础配置一致，30项离线检查通过windows-source-z999qu0s，绑定170732-659716候选。未修改生产C#，不把源码对照提升为Windows编译或安装通过。当轮记录的Windows差异详见[Windows壳对齐记录](OH_ALIGNMENT_STATUS.md)。
