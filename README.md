# 预约窗口管理助手 v5.9.2（技术说明）

Windows 桌面程序：用本机 Edge 登录状态同时管理 4 / 6 / 8 / 9 个预约窗口，
在指定北京时间对所有窗口同步点击一次。
一键填写模式到点自动点击进入按钮一次，再填姓名/身份证号/手机号，不点提交，由本人点击提交。
程序不绕过验证码/短信/身份核验；定时点击是真实点击，可能直接提交预约。

## v5.9.2 修复\n\n- 修复 75% 页面缩放时预览红点位置错位（CSS zoom 影响 fixed 元素的 left/top）；实际点击坐标不变。\n\n## v5.9.1 修复\n\n- 修复内部滚动后截图截到页面顶部造成的取点错位：截图改为直接截当前视口（不传 clip）。\n\n## v5.9.0 新功能\n\n- 一键填写自动选工行网点：省/市/区县/网点四层，按预约设置里的当前值（默认 辽宁省/葫芦岛市/连山区/中央路支行）级联选择。\n- 自动选兑换日期首日（首个可选日期）、预约数量 10。\n- 预约设置新增“工行自动选网点”一行：省/市/区县/网点/预约数量。\n\n## v5.8.5 修复\n\n- 工行实际滚动容器是 div.main（overflow-y:auto），不是 window；旧 window.scrollTo 不会滚动它。现在取点同步/到点重放都处理内部滚动容器。\n- 旧取点需重新取。\n\n## v5.8.4 修复\n\n- 一键填写取点后自动把选中窗口的页面缩放（如75%）和滚动位置同步到其余窗口，避免其他窗口 element_changed。\n- 执行时按取点保存的 zoom 再应用一次；窗口变化仍要求重新取点。\n\n## v5.8.3 新增\n\n- 工具菜单新增“所有窗口页面缩小到 75%”/“恢复 100%”：解决工行页面在 9 窗口 3x3 中预约按钮位于右侧、被 `overflow-x:hidden` 裁掉的问题。\n- 缩放后要重新截图取点；不能先最大化取点再排列回小窗口（窗口尺寸变化会导致取点失效）。\n\n## v5.8.2 修复\n\n- 独立配置启动窗口时，若 CDP 先连到 about:blank，现在会主动 Page.navigate 到填写的预约网址并等待加载；修复部分窗口（尤其交行 SPA）一直空白。\n- 正常加载的窗口不重复导航。\n\n## v5.8.0 新功能

- 按两个主模式重新梳理：模式1=提前填好，到点点击（原定时点击）；模式2=到点进入并自动填表（一键填写）。
- 模式2只自动点击“进入填写页”的按钮一次：等待“未开始/灰色禁用”变可点才点击；不再要求第二次自动点击。
- 进入填写页后每 0.25 秒扫描姓名、身份证号、手机号字段并填写；最后预约/提交按钮由本人手动点击。
- 模式1保留原来的一个点击坐标；模式2只显示一个“进入页”点击坐标；两种坐标分开保存。
- 按钮不可点识别扩展：未开始/尚未开始/暂未开始/暂未开放/即将开始/已售罄/名额已满等文字，以及 disabled/aria-disabled/灰色 class。

## v5.7.0 新功能（历史：v5.8.0 已改为只点进入按钮一次）

- 一键填写增加两次可配置点击：第1次进入填写页、第2次填写前；都通过截图取点；
- 到点后每 0.15 秒检查进入按钮是否可点击，按钮就绪才点；点击第2个按钮后再扫描；
- 进入页面后每 0.25 秒扫描字段，最多等 8 秒；不点击“预约/提交”；
- 一键填写每个窗口用 CDP（Edge 远程调试）发送真实鼠标点击和 JavaScript 填表；
- 第1/2次点击均校验页面可视区和目标元素是否变化；窗口大小变化会提示重新取点；
- 取完第2次点击后请把每个窗口退回“入口页”再准备执行；到点程序从入口页开始点第1个按钮。

## v5.6.0 新功能

- 新增“一键填写（到点，不提交）”触发模式：到目标时间自动填写姓名、身份证号、手机号；
- 一键填写绝不点击“预约/提交”，验证码、短信、人脸仍由本人处理；
- 原“定时点击（到点）”“页面就绪触发（CDP）”保留不变；
- 预约人员表：选中人员后，下方“快捷复制”区每个字段（姓名/手机号/身份证号/备注）旁边有复制按钮；
- 预约人员表右键菜单增加“复制 → 复制姓名/手机号/身份证号/备注”。

## v5.5.2 新功能

- 新增“安装助手.bat / install_helper.ps1”：仅检测/补装 Windows、Edge、VC++ 环境，默认使用当前便携文件夹，不复制到 C 盘。
- 程序和数据都在解压文件夹内，数据在 `data`；不需要 Python/Tk。


- 定时点击模式新增“页面就绪触发（CDP）”：目标时间后轮询按钮，就绪才点击；原“定时点击（到点）”保留；
- 工具 → 环境自检：检查 Edge、安全软件、工作区、数据目录、共享配置、磁盘空间；
- 环境自检内提供“修复 Edge（应用设置）”和 Edge 调试诊断入口；
- `.github/workflows/build-release.yml`：推送 `v*` 标签自动构建并发布 Release。

## 0. 便携版与版本管理

- 换电脑请使用 `发布/预约窗口管理助手_v5.9.2_便携版.zip`，不要直接复制带 `data` 的整个目录；
- 便携包不包含 `data`、Edge 登录 Cookie、预约人员身份证/手机号；
- 新电脑第一次运行会重新创建 `data`，并从该电脑的 Edge 复制登录状态；
- 每个版本的源码和改动提交到 GitHub，EXE/便携包作为 Release 附件；
- 生成便携包：运行 `制作便携包.ps1`；
- 详细换电脑说明见 `README_便携版.txt`。

## 1. 运行环境

- Windows 10 / 11
- Microsoft Edge 稳定版（程序自动查找 `msedge.exe`）
- Python 3.9+（推荐 3.11 / 3.13），仅标准库
- 交付 exe 为 PyInstaller onedir，可脱离 Python
- 9 窗口建议 16GB 内存、1920×1080 以上屏幕

## 2. 文件结构

```
预约窗口管理助手.py         主程序
edge_cdp.py                 Edge CDP 客户端（WebSocket/标题/截图/点击/窗口目标）
normal_window.py            普通窗口 Win32 截图/顺序点击
timed_click.py              北京时间、定时任务、预检、同步点击
预约窗口管理助手.exe        onedir 主程序
_internal/                  依赖，必须与 exe 同级
launcher.ps1                启动辅助（UseShellExecute=false）
启动预约助手.bat            普通启动
调试启动.bat                带控制台启动
打包EXE.bat                 重新打包
create_shortcut.ps1         创建桌面快捷方式（旧方案）
create_shortcut.vbs         创建桌面快捷方式（便携版使用）
创建桌面快捷方式.bat        调用 VBS 创建快捷方式
制作便携包.ps1              生成不含 data 的便携发布包
README_便携版.txt           换电脑使用说明
CHANGELOG.md               版本记录
使用说明.txt                使用文档
README.md                   本文件
素材/图标.ico               图标
素材/界面预览.png           界面预览
data/
  ├─ 预约人员.json
  ├─ 预约人员.bak.json
  ├─ 设置.json               v4：url/窗口数/分配/edge_mode/click
  ├─ 设置.bak.json
  ├─ 运行日志.log            北京时间日志
  ├─ Edge共享配置/           共享模式的默认登录副本（Cookie 等）
  └─ Edge配置/               仅“独立配置”模式使用
```

## 3. v3 的问题与 v4.1 的修正

v3 启动参数：

```text
msedge.exe
  --user-data-dir=data/Edge配置/人员_xxx
  --remote-debugging-port=0
  --new-window <url>
```

`--new-window <url>` 本身正确，但 `--user-data-dir` 创建了全新 Edge profile：

- 不含用户默认配置的 Cookie，所以没有登录；
- 每位预约人一个独立 Edge 进程，4/9 个新 profile 同时启动时更容易空白/崩溃；
- 日志里出现过 `Target crashed` / `timed out`。

v4 最初尝试直接对默认 User Data 开调试端口，但 Edge 159 报：

```text
没有读到 Edge 调试端口：
C:\Users\...\AppData\Local\Microsoft\Edge\User Data\DevToolsActivePort
```

原因是 Chromium 136+ 的安全限制：**默认 User Data 目录不再接受
`--remote-debugging-port` / `--remote-debugging-pipe`，必须显式指定一个
非默认的 `--user-data-dir`**。Microsoft Q&A 已确认 Edge 继承了该行为：

<https://learn.microsoft.com/en-za/answers/questions/5976829/microsoft-edge-remote-debugging-is-not-working-whe>

v4.1 因此使用“默认配置的副本”：

1. 第一次共享启动前，关闭 Edge；
2. 把默认配置里的登录相关数据复制到：

```text
data\Edge共享配置\
  ├─ Local State
  ├─ Default\Network\Cookies
  ├─ Default\Local Storage
  ├─ Default\Session Storage
  ├─ Default\IndexedDB
  ├─ Default\Preferences / Secure Preferences
  └─ ...
```

3. 用显式非默认目录启动：

```text
msedge.exe
  --user-data-dir=C:\...\data\Edge共享配置
  --profile-directory=Default
  --remote-debugging-port=0
  --no-first-run
  --no-default-browser-check
  --hide-crash-restore-bubble
  --disable-background-mode
  --disable-features=msEdgeStartupBoost
  --new-window about:blank
```

调试端口写在：

```text
data\Edge共享配置\DevToolsActivePort
```

这样既保留 Cookie/登录，又满足 Edge 的非默认目录要求。

首次复制需要 Edge 完全退出（Cookie 文件被占用时复制会失败），复制使用
3 次重试；成功后写 `.copied` 标记。以后启动不需要再关闭正常 Edge，
两个不同 user-data-dir 的 Edge 可以同时运行。

如果登录过期，在任意共享窗口登录一次即可；登录会保存到
`data\Edge共享配置`。程序不会在之后自动覆盖这个副本。

未提交的网页内容可能丢失，首次关闭前会明确提示。

### 3.1 2026-12-13 实际故障：火绒拦截调试端口

v4.1 首次复制登录成功后，4 个窗口能出现，但内容空白，日志：

```text
窗口 1 启动失败：页面没有加载
窗口 4 启动失败：WinError 10053 连接被中止
```

Windows 事件日志：

```text
Faulting application name: msedge.exe, version: 159.0.4402.55
Faulting module name: msedge.dll
Exception code: 0x80000003
Fault offset: 0x0000000008e3f027
```

实测：

- 普通 Edge（不带 `--remote-debugging-port`）可以正常运行；
- 带调试端口的临时 profile（about:blank）也会崩溃；
- 百度同样空白，排除网址问题；
- `sc query HipsDaemon` 显示火绒服务运行中；
- 火绒数据库里有 Edge 的 browser 应用规则。

结论：火绒的浏览器保护/联网控制终止了带调试端口的 Edge。
这不是 `Target.createTarget`、标题或网址参数能修复的。

v4.2 增加：

- `tools → Edge 调试诊断…`：临时 profile 启动 Edge，检查进程退出码、
  `DevToolsActivePort`、`/json/version`、最近 WER 异常代码、安全软件；
- 启动失败时显示“检测到火绒”“异常代码 0x80000003”，不再只报“页面没有加载”；
- 建窗改为 `about:blank` + `Page.navigate`，并重试一次，日志记录真实 URL。

处理方式：

1. 火绒信任区添加 `msedge.exe` 和本程序；
2. 火绒防护中心放行浏览器保护/联网控制；
3. 仍不行时临时退出火绒测试，确认后恢复；只关闭火绒主窗口不算退出，
   任务管理器里 `HipsDaemon` 服务仍运行就仍会拦截；
4. 不在程序里自动关闭/绕过安全软件。

如果火绒无法放行，CDP 方案在这台机器上不可用，需要改“普通窗口 + Win32 顺序点击”
的降级模式（见使用说明/后续 v5）。

## 4. 共享模式窗口创建

启动一个空白控制窗口，然后通过 CDP：

```python
Target.createTarget({"url": <配置网址>, "newWindow": True})
```

Edge 159 实测支持，一次创建一个独立窗口，返回 targetId。
每个新窗口：

1. 通过 `/json/list` 找到 target；
2. 连接 target 的独立 WebSocket；
3. `install_title_prefix(slot, person_name)` 注入 `【窗口N·姓名】`；
4. 用 `list_edge_windows()` 的新增 HWND 集合找到对应 Windows 窗口；
5. 绑定 `hwnd/pid/target_id/window_id`；
6. `MoveWindow` 到 3×3/2×2 网格；
7. 关闭最初的空白控制窗口。

所有窗口属于同一个 Edge 进程，共用登录；HWND 仍各不相同，
因此排列/置前/关闭继续使用 Win32，定时点击使用 CDP。

如果 `Target.createTarget` 失败，worker 会报错并保留已成功窗口，不虚报成功。


## 5. 标题

共享模式 profile 名是“个人”，所以标题前缀必须带人员：

```text
【窗口1·张三】预约页面 - 个人 - Microsoft Edge
【窗口2·李四】预约页面 - 个人 - Microsoft Edge
```

`install_title_prefix(slot_no, person_name=None)`：

- 共享模式传 person_name；
- 独立模式不传，保持 `【窗口N】`，由 Edge 追加 profile 人员名。

JS 内部：

```javascript
let t = document.title || "预约页面";
t = t.replace(/^【窗口\d+(?:·[^】]*)?】/, "");
document.title = "【窗口N·姓名】" + t;
```

同时安装 1 秒 interval + `MutationObserver`；主程序有 3 秒标题守护线程，
页面导航后重新注入。

注意：v3 初版的正则只去掉 `【窗口N】`，带姓名时会不断叠加前缀，
导致标题无限增长、页面卡死；v4 已修正为可带 `·姓名` 的正则。

## 6. 页面加载检查

启动后读取：

```javascript
{
  url: location.href,
  title: document.title,
  readyState: document.readyState,
  contentType: document.contentType,
  bodyText: document.body.innerText.slice(0, 200),
  innerWidth, innerHeight, scrollX, scrollY
}
```

- URL 域名与配置不一致：窗口“定时点击”列显示“注意”，日志写明实际域名；
- `contentType` 为 JSON 或正文以 `{` 开头：提示“这是 JSON/API，不是预约网页”；
- 页面空白/崩溃：`Target crashed`，提示尝试兼容模式；
- 取点/准备执行仍会再次检查 URL、viewport、scroll、目标元素签名。

## 7. 北京时间与定时点击

- `beijing_now()` 固定 UTC+8，不依赖系统时区；
- UI 每 200ms 刷新北京时间（秒级显示）；
- 目标时间按 UTC+8 解析为 epoch；
- 调度线程 T-4 秒并行预检，T-0.4 秒创建每窗口点击线程；
- `threading.Barrier` 在目标时刻统一放行；
- 最后 50ms 忙等；
- `SetThreadExecutionState` 防休眠；
- 每窗口一次 `Input.dispatchMouseEvent` pressed/released；
- 记录发送时间，汇总成功/失败和时间差；
- 一次性执行，不自动重试；取消用 Event。

## 8. 普通窗口模式（无调试端口）

`edge_mode="normal"` 时不使用 CDP，适用于火绒/360 等拦截调试端口的机器：

- 使用 `data\Edge共享配置` 的登录副本，但**不带** `--remote-debugging-port`；\n- 固定加 `--no-sandbox --disable-gpu`，用于绕过火绒/向日葵造成的空白渲染；这会降低浏览器沙箱保护；
- 通过 `msedge --new-window <url>` 逐窗口打开；
- 用 Win32 `PrintWindow` 截图，用户点选按钮位置；
- 到点依次 `SetForegroundWindow` + `SendInput` 点击；
- 9 个窗口约 0.5～2 秒，不是毫秒同步；
- 会抢前台/移动鼠标；无法校验 URL/按钮；
- 窗口大小、滚动、位置变化后坐标失效；
- 顶部会显示 `--no-sandbox` 不受支持提示条；取点前先关闭该提示条并重新截图；
- 修改窗口数量会重启 Edge，先定数量再填写；
- 不支持应用重启后自动接管。

代码：`normal_window.py`（截图/PNG、置前、SendInput、NormalClickJob），
`App._normal_launch_worker`、`_collect_normal_participants`、`_arm_normal_click`。
## 9. 独立配置模式

`edge_mode="profiles"` 时保留 v3 行为：

```text
--user-data-dir=data/Edge配置/人员_xxx
--remote-debugging-port=0
```

- 每个窗口独立 Cookie，不共享登录；
- 每个窗口需单独登录；
- 适合每位预约人使用不同银行账号；
- 窗口标题 `【窗口N】... - 姓名 - Microsoft Edge`；
- 定时点击同样可用。

切换模式前必须关闭所有窗口。

## 10. 数据与迁移

`设置.json` v4 新增：

```json
"edge_mode": "shared",
"edge_profile_directory": "Default",
"compat_disable_gpu": false,
"click": {
  "x": 200, "y": 140,
  "viewport_w": 543, "viewport_h": 209,
  "target_desc": "button「立即预约」",
  "target_sig": "button|go",
  "target_time": "2026-12-13 09:00:00",
  "scroll_x": 0, "scroll_y": 0
}
```

- 从 v2/v3 自动迁移，人员、分配、网址、点击坐标保留；
- 旧配置默认 `edge_mode="shared"`；
- 保存前备份 `设置.bak.json`；
- 不持久化“已武装”状态。

## 11. 兼容模式

设置区新增“兼容模式（禁用 GPU）”，勾选后启动参数加：

```text
--disable-gpu
```

用于双显卡、向日葵/远程桌面虚拟显示器等导致 Edge 渲染崩溃/白屏的情况。
默认关闭；出现 `Target crashed` 时建议勾选后重新启动全部窗口。

## 12. 测试记录

在 Windows 11、Edge 159、Python 3.13、工作区 1707×912：

- v4 共享模式（临时 profile 模拟默认配置）9 窗口：
  - 9/9 窗口、9 个不同 HWND、标题 `【窗口N·共享N】`；
  - 3×3 排列；
  - 定时点击 9/9，`isTrusted=true`，发送时间差约 1～2ms；
- v4.1 复制流程（假默认配置 → 专用共享配置）2 窗口：
  - 复制出 `Local State`、`Cookies`、`Local Storage` 等；
  - 用显式 `--user-data-dir` 启动后成功读到 `DevToolsActivePort`；
  - 2/2 窗口和 CDP 就绪，标题 `【窗口N·复制N】`；
- 共享模式重启接管：关闭管理程序、保留 Edge 窗口，重新启动后 2/2 窗口和
  CDP target 自动接管；
- 独立配置模式 2 窗口回归通过；
- 取消测试：倒计时取消，0 点击；
- v4.1 自检 8/8；
- v4.2 Edge 调试诊断：在本机检出火绒 + `0x80000003`，报告“调试端口不可用”，
  临时 profile 退出码 21；证明确实是安全软件层，而不是页面代码；
- v5.0 普通窗口模块：Win32 `PrintWindow` 截图、PNG 编码、Tk 显示通过；
  `SendInput` 在无前台桌面测试中被安全拒绝，需在交互桌面验证。

**尚未自动验证**：真实银行账号的 Cookie 能否在复制配置里直接复用、真实
银行页面。Cookie 复制已按 Chromium 的 Local State + Network/Cookies +
Local Storage + IndexedDB 路径实现；如果银行会话绑定设备或已过期，需要在
共享窗口里登录一次。火绒放行后的真实 9 窗口点击仍需用户在本机验证。

## 13. 打包

`打包EXE.bat` 使用 onedir：

```bat
pyinstaller --noconfirm --clean --windowed ^
  --name "预约窗口管理助手" ^
  --icon "素材\图标.ico" ^
  "预约窗口管理助手.py"
```

`edge_cdp.py`、`timed_click.py` 自动收集。
输出 `dist\预约窗口管理助手\`，复制 exe 和 `_internal` 到程序根目录。

不使用 onefile：测试环境 onefile 引导较慢/易被拦截，onedir 更稳定。

## 14. 安全边界

- 共享模式复制默认 Edge 的登录状态到 `data\Edge共享配置`，程序不读取/上传密码；
- `data\Edge共享配置` 含 Cookie，等同登录凭据，不要外发；
- 调试端口仅绑定 127.0.0.1；
- 点击是真实 `isTrusted` 鼠标事件，可能提交预约；
- 不填写、不修改表单，不绕过验证码/短信/人脸；
- 银行可能限制多窗口或自动化，使用风险由用户承担；
- 首次复制前关闭 Edge 需用户确认，可能丢失未提交内容。

## 15. 代码索引

| 功能 | 位置 |
| --- | --- |
| 默认 Edge 数据目录 | `edge_cdp.default_edge_user_data()` |
| 共享配置目录 | `SHARED_PROFILE_ROOT` |
| 复制默认登录 | `App._copy_default_profile_to_shared()` |
| 共享启动参数 | `build_shared_edge_args()` |
| 创建新窗口 | `edge_cdp.create_window_target()` |
| 页面导航 | `CdpPage.navigate()` |
| 标题注入 | `CdpPage.install_title_prefix()` |
| 共享启动 worker | `App._shared_launch_worker()` |
| 共享接管 | `App._reconnect_shared_cdp_worker()` |
| 关闭 Edge | `App._force_close_edge()` |
| 安全软件检测 | `detect_security_software()` |
| Edge 调试诊断 | `run_edge_debug_diagnosis()` |
| WER 异常码 | `recent_edge_crash_code()` |
| 普通窗口截图/点击 | `normal_window.capture_window_png()` / `send_click()` |
| 普通窗口任务 | `normal_window.NormalClickJob` |
| 定时任务 | `timed_click.TimedClickJob` |
| 点击面板 | `App._build_click_tab()` |
