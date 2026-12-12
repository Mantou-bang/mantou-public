# Antigravity Doctor

Windows 版 Antigravity 桌面端的本地诊断工具。适用于升级后打不开应用、登录卡住，或需要区分补丁兼容问题与账号授权失败的情况。已在桌面版 2.40.0 上验证。

**双击 [Check.cmd](Check.cmd) 即可检查。** 默认只读，无需管理员权限。请先下载并解压[仓库 ZIP](https://github.com/Mantou-bang/mantou-public/archive/refs/heads/main.zip)，保留 `source` 子目录。需要 Python 3.10 或更新版本和 Windows PowerShell 5.1，无需安装 Python 第三方库。

工具不会改写客户端、尝试登录、调整账号地区或绕过服务授权。若服务端明确拒绝地区资格，重新安装也不能解除限制。

## 如何看结果

输出按三部分排列。

1. **安装情况**　读取主程序的文件版本，检查桌面端和语言服务的 Google 数字签名。此前版本来自最近启动记录。安装目录中的 `version` 文件可能记录的是 Electron 版本。
2. **兼容提示**　仅检查桌面上文件名符合 `Open_AG_Patcher_Windows*.exe` 的版本信息。桌面端 2.40.0 和工具 1.3.8 有[兼容性报告](https://github.com/trustybird/AvenCores-open-antigravity-patcher/issues/23)。检测到文件无法证明用户运行过它。
3. **登录情况**　根据最近一次语言服务启动及登录尝试，区分浏览器回调、OAuth 授权码交换和后续服务授权。完成授权码交换后，服务仍可能拒绝请求。

| 诊断结果 | 建议 |
| --- | --- |
| `LOCATION_NOT_ELIGIBLE` | 查阅[官方支持地区](https://antigravity.google/docs/faq/)并核对 [Google 账号关联地区](https://policies.google.com/terms)。如关联地区有误，可[申请更正](https://policies.google.com/country-association-form)。 |
| `LICENSE_REQUIRED` 或 `PERMISSION_DENIED` | 检查所选账号、方案及组织授权。单独的 403 无法确定具体原因。 |
| `LOGIN_INCOMPLETE` 或 `LOGIN_FAILED` | 保持应用打开，在默认浏览器完成授权。若只看到回调而没有完成记录，请重试并检查网络。 |
| `NETWORK_ERROR` 或 `RATE_LIMITED` | 前者检查网络和系统时间，后者核对用量后稍等再试。 |
| `VERSION_MISMATCH`、`NO_LOG` 或 `UNKNOWN` | 先重新打开桌面端，复现问题后再检查。 |
| `LOGIN_COMPLETED` | 最近一次登录显示成功。如果模型请求仍报错，请通过[官方支持](https://antigravity.google/support/)反馈。 |

## 命令行

在本目录打开 PowerShell。以下命令均为只读检查。没有 `py` 启动器时可把 `py -3` 换成 `python`。

```powershell
py -3 -I -B .\source\agy_doctor.py
py -3 -I -B .\source\agy_doctor.py --json
py -3 -I -B .\source\agy_doctor.py --app-dir "D:\Programs\Antigravity"
```

工具优先检查用户安装目录，再检查系统安装目录。自定义安装目录请使用 `--app-dir`。退出码 0 表示检查或指定操作执行成功，登录状态请读取 JSON 的 `status` 字段。退出码 1 表示操作失败，2 表示参数错误。

每份日志最多读取末尾 1 MiB。来源为 `%APPDATA%\Antigravity\logs` 下的 `main.log` 和 `language_server.log`。日志被轮转、格式变化或过长时可能缺少证据。工具不会导出原始日志、邮箱、令牌、地区代码或本机路径，也不会上传报告。系统验证数字签名时可能联网检查证书。

## 备份与恢复

**只备份同版本的官方安装包。** 不包含对话、项目、用户配置或账号数据。默认检查不会自动备份。

- 执行 `py -3 -I -B .\source\agy_doctor.py --backup`，读取 `%LOCALAPPDATA%\antigravity-updater\installer.exe`，核对 Google 签名、产品、安装程序描述和版本，复制后再次校验。备份保存在 `%LOCALAPPDATA%\AntigravityDoctor\backups\<版本>\`。已有备份只做校验，不会覆盖。
- 需要修复本地程序文件时，退出 Antigravity，执行 `py -3 -I -B .\source\agy_doctor.py --restore`。工具复核 SHA-256、数字签名、产品和版本，随后打开官方安装窗口。由用户在窗口中完成安装。
- 无法确认主程序签名、版本不匹配或备份已损坏时，恢复会停止。缓存或备份缺失时请使用[官方下载页](https://antigravity.google/download/)。此功能不提供跨版本回退。

## 可选的源码入口补丁

独立运行无需此步骤。[entrypoint.patch](entrypoint.patch) 只为 [Open AG Patcher 的 Python 入口](https://github.com/trustybird/AvenCores-open-antigravity-patcher/blob/b59258fbc2f4c397e3b752c5a9033b5185bd9641/source/main.py) 增加 `--doctor`。该分支在原菜单和提权逻辑加载前执行并退出，不会修改已编译的 EXE。

在原项目的干净源码副本根目录执行以下命令，将第一行改为本工具的实际目录。

```powershell
$doctor = 'D:\mantou-public\antigravity-doctor'
git apply --check --ignore-space-change "$doctor\entrypoint.patch"
if ($LASTEXITCODE -ne 0) { throw '入口版本不匹配，已停止' }
if (Test-Path .\source\agy_doctor.py) { throw '目标文件已存在，已停止' }
Copy-Item -LiteralPath "$doctor\source\agy_doctor.py" -Destination .\source\agy_doctor.py -ErrorAction Stop
git apply --ignore-space-change "$doctor\entrypoint.patch"
if ($LASTEXITCODE -ne 0) { throw '未能应用入口补丁' }
py -3 -B .\source\main.py --doctor --json
```

## 测试

在本工具目录运行 `py -3 -B -m unittest discover -s tests -v`。测试使用合成日志与临时文件，模拟签名查询和安装程序启动，不依赖真实账号。
