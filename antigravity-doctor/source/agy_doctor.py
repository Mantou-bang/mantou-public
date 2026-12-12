"""Local diagnostics for the Windows Antigravity desktop app. Python 3.10+."""
from __future__ import annotations

import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile

VERSION = r"[0-9]{1,5}\.[0-9]{1,5}\.[0-9]{1,5}"
LIMIT = 1024 * 1024
FAQ = "https://antigravity.google/docs/faq/"
SUPPORT = "https://antigravity.google/support/"
DOWNLOAD = "https://antigravity.google/download/"
GUIDE = {
    "LOCATION_NOT_ELIGIBLE": "服务端拒绝了地区资格。请核对 Google 账号关联地区和官方支持范围。重装无法改变资格。",
    "LICENSE_REQUIRED": "请在官方客户端核对当前账号的方案。单位账号请联系管理员确认授权。",
    "PERMISSION_DENIED": "服务端拒绝访问，日志没有给出明确的地区原因。请核对账号权限。",
    "RATE_LIMITED": "请求达到限额。请核对用量，稍后再试。",
    "NETWORK_ERROR": "请求出现网络或证书错误。请检查网络、系统时间和受信任证书。",
    "LOGIN_INCOMPLETE": "只看到部分登录步骤。请保持应用开启，在默认浏览器完成授权并返回桌面端。",
    "LOGIN_FAILED": "登录未完成。请在官方客户端重试，若仍失败，请联系官方支持。",
    "LOGIN_COMPLETED": "最近一次登录记录显示成功。若模型调用仍失败，请查看发起请求时的错误。",
    "VERSION_MISMATCH": "日志中的服务版本与已安装版本不同。请重新打开客户端，复现一次后再检查。",
    "NO_LOG": "没有可读的语言服务日志。请先启动桌面端并尝试登录。",
    "UNKNOWN": "当前日志中缺少可确认的登录结果。请复现后重试。",
}
STEPS = {
    "listener_bound": "本地回调已就绪",
    "browser_open_requested": "已请求打开浏览器",
    "callback_received": "已收到浏览器回调",
    "code_exchanged": "已完成 OAuth 授权码交换",
    "started": "登录开始",
    "unknown": "未记录",
}

# Only emit fixed status names, booleans and numeric versions. Paths are data,
# never interpolated into a shell command. Do not execute files being inspected.
_INSPECT = r"""
$ErrorActionPreference = 'Stop'
function Inspect-File($path) {
    if (-not (Test-Path -LiteralPath $path -PathType Leaf)) {
        return @{state='missing'; version=$null}
    }
    try {
        $v = [Diagnostics.FileVersionInfo]::GetVersionInfo($path)
        $state = 'unknown'
        try {
            $s = Get-AuthenticodeSignature -LiteralPath $path
            if ($s.Status -eq 'Valid') {
                $state = 'other'
                if ($s.SignerCertificate.GetNameInfo('SimpleName', $false) -eq 'Google LLC') {
                    $state = 'google'
                }
            } elseif ($s.Status -ne 'UnknownError') { $state = 'invalid' }
        } catch { $state = 'unknown' }
        $version = $null
        if ($v.FileVersion -match '^\d+\.\d+\.\d+(\.0)?$') {
            $version = "$($v.FileMajorPart).$($v.FileMinorPart).$($v.FileBuildPart)"
        }
        return @{
            state=$state; version=$version
            product=($v.ProductName -eq 'Antigravity')
            installer=($v.FileDescription -eq 'Antigravity - Agentic Desktop Application')
        }
    } catch { return @{state='unknown'; version=$null} }
}
$result = @{}
if ($env:AGD_INSTALLER) {
    $result.installer = Inspect-File $env:AGD_INSTALLER
} else {
    $result.app = Inspect-File (Join-Path $env:AGD_HOME 'Antigravity.exe')
    $result.server = Inspect-File (Join-Path $env:AGD_HOME 'resources\bin\language_server.exe')
    $result.running = [bool](Get-Process -Name Antigravity -ErrorAction SilentlyContinue)
    $desktop = [Environment]::GetFolderPath('DesktopDirectory')
    $result.patcher = @()
    if ($desktop) {
        $result.patcher = @(Get-ChildItem -LiteralPath $desktop -Filter 'Open_AG_Patcher_Windows*.exe' -File -ErrorAction SilentlyContinue |
            ForEach-Object { $_.VersionInfo.ProductVersion } |
            Where-Object { $_ -match '^[0-9]{1,5}\.[0-9]{1,5}\.[0-9]{1,5}$' } |
            Sort-Object -Unique)
    }
}
$result | ConvertTo-Json -Depth 3 -Compress
"""


class CheckError(Exception):
    """Messages are fixed strings and safe to display."""


def inspect_files(*, home: Path | None = None, installer: Path | None = None) -> dict:
    system = Path(os.environ["SystemRoot"]) / "System32"
    ps = system / "WindowsPowerShell/v1.0/powershell.exe"
    env = dict(os.environ, AGD_HOME=str(home or ""), AGD_INSTALLER=str(installer or ""))
    # A parent pwsh 7 can export incompatible versions of Windows PowerShell modules.
    env["PSModulePath"] = str(ps.parent / "Modules")
    result = subprocess.run(
        [str(ps), "-NoLogo", "-NoProfile", "-NonInteractive", "-Command", _INSPECT],
        env=env, cwd=system, capture_output=True, timeout=60, check=True,
    )
    return json.loads(result.stdout)


def read_tail(path: Path) -> str:
    try:
        with path.open("rb") as stream:
            size = stream.seek(0, 2)
            stream.seek(max(size - LIMIT, 0))
            return stream.read(LIMIT).decode("utf-8", "replace")
    except OSError:
        return ""


def classify(log: str, installed: str | None) -> dict:
    # The language server can restart without clearing every old log record.
    session = log.rsplit("Starting language server process", 1)[-1]
    versions = re.findall(r"Language server version: (" + VERSION + r")\b", session)
    server = versions[-1] if versions else None
    attempts = re.split(r"\[auth-login\][^\n]*?\bstep=started\b", session)
    recent = attempts[-1]
    steps = re.findall(r"\[auth-login\][^\n]*?\b(?:last_)?step=([a-z_]+)", recent)
    step = next((s for s in reversed(steps) if s in STEPS),
                "started" if len(attempts) > 1 else "unknown")
    # Keep only the most recent explicit outcome. A generic license failure
    # can follow a more specific rejection in the same sign-in attempt.
    status = "UNKNOWN"
    if not log.strip():
        status = "NO_LOG"
    elif server and installed and server != installed:
        status, step = "VERSION_MISMATCH", "unknown"
    else:
        for line in recent.splitlines():
            login = "[auth-login]" in line
            if login and re.search(r"\b(success=true|failure_kind=none|result=success)\b", line):
                status = "LOGIN_COMPLETED"
            elif re.search(r"LOCATION_NOT_ELIGIBLE|not (?:currently )?available in your location"
                           r"|Your location is not eligible", line, re.I):
                status = "LOCATION_NOT_ELIGIBLE"
            elif "failure_kind=license_required" in line or "SUBSCRIPTION_REQUIRED" in line:
                if status != "LOCATION_NOT_ELIGIBLE":
                    status = "LICENSE_REQUIRED"
            elif "PERMISSION_DENIED" in line or "HTTP 403" in line:
                if status not in ("LOCATION_NOT_ELIGIBLE", "LICENSE_REQUIRED"):
                    status = "PERMISSION_DENIED"
            elif re.search(r"RESOURCE_EXHAUSTED|HTTP 429|\bcode 429\b", line):
                status = "RATE_LIMITED"
            elif re.search(r"x509:|ERR_CERT_|ERR_NAME_NOT_RESOLVED|dial tcp:|TLS handshake timeout", line):
                status = "NETWORK_ERROR"
            elif login and ("failure_kind=" in line or "success=false" in line):
                if status in ("UNKNOWN", "LOGIN_COMPLETED"):
                    status = "LOGIN_FAILED"
        if status == "UNKNOWN" and step != "unknown":
            status = "LOGIN_INCOMPLETE"
    return {"server_version": server, "step": step, "status": status}


def report(info: dict, logs: Path) -> dict:
    version = info["app"]["version"]
    previous = None
    launches = re.findall(r"Starting app \(v(" + VERSION + r")\)", read_tail(logs / "main.log"))
    if launches and launches[-1] == version:
        previous = next((v for v in reversed(launches) if v != version), None)
    auth = classify(read_tail(logs / "language_server.log"), version)
    return {
        "desktop": version,
        "previous_launch": previous,
        "app_signature": info["app"]["state"],
        "server_signature": info["server"]["state"],
        "patcher_versions": info["patcher"],
        "known_version_pair": version == "2.40.0" and "1.3.8" in info["patcher"],
        **auth,
    }


def print_report(data: dict) -> None:
    labels = {"google": "Google 签名有效", "other": "签名者非 Google",
              "missing": "文件缺失", "invalid": "签名未通过", "unknown": "无法验证"}
    print("Antigravity Doctor  |  Windows 桌面版")
    print("桌面端版本  ", data["desktop"] or "未知", "·", labels[data["app_signature"]])
    if data["previous_launch"]:
        print("此前启动过  ", data["previous_launch"])
    print("语言服务日志", data["server_version"] or "未知", "·", labels[data["server_signature"]])
    if data["patcher_versions"]:
        print("桌面补丁版本", ", ".join(data["patcher_versions"]))
    if data["known_version_pair"]:
        print("兼容提示     2.40.0 与 1.3.8 有兼容性报告。检测到文件不代表曾运行。")
    print("登录步骤    ", STEPS[data["step"]])
    print("诊断结果    ", data["status"])
    print(GUIDE[data["status"]])
    if data["status"] in ("LOCATION_NOT_ELIGIBLE", "LICENSE_REQUIRED"):
        print(FAQ)
    elif data["status"] != "LOGIN_COMPLETED":
        print(SUPPORT)
    if any(data[k] != "google" for k in ("app_signature", "server_signature")):
        print("请确认安装位置与签名，必要时从官网重新安装。", DOWNLOAD)


def digest(file: Path) -> str:
    sha = hashlib.sha256()
    with file.open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            sha.update(block)
    return sha.hexdigest()


def check_installer(file: Path, version: str) -> None:
    if not file.is_file() or file.is_symlink():
        raise CheckError("找不到常规安装包文件。请从官网获取安装程序。")
    meta = inspect_files(installer=file)["installer"]
    if meta["state"] != "google" or not meta.get("product") or not meta.get("installer"):
        raise CheckError("无法确认这是 Google 签名有效的 Antigravity 安装包，操作已停止。")
    if meta["version"] != version:
        raise CheckError("安装包版本与当前桌面版不同，操作已停止。")


def verify_backup(folder: Path, version: str) -> Path:
    package = folder / "installer.exe"
    checksum = folder / "sha256.txt"
    if not checksum.is_file() or checksum.stat().st_size > 128:
        raise CheckError("未找到可用的同版本备份校验文件。")
    expected = checksum.read_text(encoding="ascii").strip()
    if not package.is_file() or not re.fullmatch("[a-f0-9]{64}", expected) or digest(package) != expected:
        raise CheckError("备份缺失或 SHA-256 不一致，操作已停止。")
    check_installer(package, version)
    return package


def manage_installer(info: dict, local: Path, restore: bool) -> str:
    app = info["app"]
    version = app["version"]
    if (app["state"] != "google" or not app.get("product")
            or not re.fullmatch(VERSION, version or "")):
        raise CheckError("无法验证已安装的 Antigravity 桌面版及版本。请使用官网安装包。")
    root = local / "AntigravityDoctor" / "backups"
    target = root / version
    if restore:
        if info["running"]:
            raise CheckError("请先退出 Antigravity，再执行恢复。工具不会强制结束进程。")
        package = verify_backup(target, version)
        # Explicit --restore only. Leave installation and confirmation to the official UI.
        subprocess.Popen([str(package)], cwd=target)
        return f"已启动 {version} 官方安装程序。请在安装窗口中完成操作。"
    if target.exists():
        verify_backup(target, version)
        return f"{version} 备份已存在且校验通过，原文件未覆盖。"
    cached = local / "antigravity-updater" / "installer.exe"
    check_installer(cached, version)
    root.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=root) as work:
        stage = Path(work) / "stage"
        stage.mkdir()
        shutil.copyfile(cached, stage / "installer.exe")
        (stage / "sha256.txt").write_text(digest(cached) + "\n", encoding="ascii")
        verify_backup(stage, version)
        stage.rename(target)
    return f"已备份 {version} 官方安装包并验证 SHA-256。位置为 %LOCALAPPDATA%\\AntigravityDoctor\\backups\\{version}"


def default_app(local: Path) -> Path:
    candidates = [local / "Programs/antigravity"]
    for key in ("ProgramW6432", "ProgramFiles", "ProgramFiles(x86)"):
        if os.environ.get(key):
            candidates.append(Path(os.environ[key]) / "Antigravity")
    return next((p for p in candidates if (p / "Antigravity.exe").is_file()), candidates[0])


def main(argv: list[str] | None = None) -> int:
    for stream in (sys.stdout, sys.stderr):
        if stream is not None and not stream.isatty() and hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8")
    parser = argparse.ArgumentParser(description="Antigravity Windows 桌面版诊断。默认只读。")
    parser.add_argument("--app-dir", type=Path, help="桌面版安装目录")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--json", action="store_true", help="仅输出诊断字段，适合脚本调用")
    mode.add_argument("--backup", action="store_true", help="备份更新缓存中的同版本官方安装包")
    mode.add_argument("--restore", action="store_true", help="验证备份并启动同版本官方安装程序")
    args = parser.parse_args(argv)
    try:
        if sys.platform != "win32":
            raise CheckError("仅支持 Windows 桌面版。")
        local = Path(os.environ["LOCALAPPDATA"])
        home = args.app_dir.resolve() if args.app_dir else default_app(local)
        info = inspect_files(home=home)
        if args.backup or args.restore:
            print(manage_installer(info, local, args.restore))
            return 0
        data = report(info, Path(os.environ["APPDATA"]) / "Antigravity/logs")
        if args.json:
            print(json.dumps(data, ensure_ascii=True, indent=2))
        else:
            print_report(data)
        return 0
    except (CheckError, OSError, ValueError, KeyError, subprocess.SubprocessError) as exc:
        error = str(exc) if isinstance(exc, CheckError) else "操作失败。请检查安装目录、文件权限和 Windows PowerShell。"
        if args.json:
            print(json.dumps({"error": error}))
        else:
            print(error, file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
