"""Resolve the local MCP and Aseprite, fetching missing tools only into this workspace."""
from __future__ import annotations

import argparse
import hashlib
import os
import platform
import shutil
import subprocess as sp
import sys
import tempfile
import urllib.request
import venv
import zipfile
from pathlib import Path

REV = "cdc58c1879726deb870d9d4ae85ea877460102df"
MCP_SHA = "0128D9EC069E4AD2F06BC96923D0B86D4812285E0EB20260FD5DBC9775A9FD70"
VERSION = "1.3.18.6"
SOURCE_SHA = "FA9DD07A0C2A5EC91A4166333296BBB9E5C237933B59875D0CFEE849D2358306"
SKIA_TAG = "m124-08a5439a6b"
SKIA = {
    ("Windows", "x64"): "5A371A4B2819BB4EB96E36CD75FA623585E1D5477E253A970302B6F2471B6934",
    ("Linux", "x64"): "A327E89B244F24CECAA34EB37544BAE00D447B96C583D26ED29D6A3AD2E8A8B8",
    ("macOS", "x64"): "C11C5FBFA3F8CDEFA2255D37CDD1ECA823D195FF61929F457A4714F1B6DB500A",
    ("macOS", "arm64"): "22663000967FC2C3F1A78190082228474955DE02FFD13A352B39A48B204DAC9A",
}
WIN = os.name == "nt"
EXE = "aseprite.exe" if WIN else "aseprite"
VENV_PY = Path("Scripts/python.exe" if WIN else "bin/python")
SDK = "mcp==1.30.0"


def sha(path):
    digest = hashlib.sha256()
    with path.open("rb") as source:
        for chunk in iter(lambda: source.read(1024*1024), b""):
            digest.update(chunk)
    return digest.hexdigest().upper()


def fetch(cache, name, url, expected, offline=False):
    path = cache / name
    if path.is_file() and sha(path) == expected:
        return path
    if offline:
        raise RuntimeError(f"离线模式缺少已校验的文件 {name}")
    print(f"下载 {url}", flush=True)
    req = urllib.request.Request(url, headers={"User-Agent": "mota-monsters/1"})
    with tempfile.NamedTemporaryFile(dir=cache, delete=False) as f:
        tmp = Path(f.name)
    try:
        with urllib.request.urlopen(req, timeout=120) as src, tmp.open("wb") as dst:
            if not src.geturl().startswith("https://"):
                raise RuntimeError("拒绝非 HTTPS 下载")
            shutil.copyfileobj(src, dst, 1024*1024)
        if sha(tmp) != expected:
            raise RuntimeError(f"{name} 的 SHA-256 不符，未执行下载内容")
        tmp.replace(path)
        return path
    finally:
        tmp.unlink(missing_ok=True)


def unpack(archive, dest):
    stamp = dest / ".verified"
    signature = sha(archive)
    if stamp.is_file() and stamp.read_text().strip() == signature:
        return
    if dest.exists():
        raise RuntimeError(f"已有未标记的目录，保留原文件 {dest}")
    with tempfile.TemporaryDirectory(dir=dest.parent) as tmp:
        stage = Path(tmp) / "files"
        stage.mkdir()
        with zipfile.ZipFile(archive) as z:
            for m in z.infolist():
                if (m.external_attr >> 28) == 10 or not (stage / m.filename).resolve().is_relative_to(stage.resolve()):
                    raise ValueError(f"不安全的压缩条目 {m.filename}")
            z.extractall(stage)
        (stage / stamp.name).write_text(signature)
        stage.rename(dest)


def imports(py, statement):
    try:
        return py.is_file() and sp.run([str(py), "-I", "-B", "-c", statement],
                                        stdout=sp.DEVNULL, stderr=sp.DEVNULL, timeout=35).returncode == 0
    except (OSError, sp.TimeoutExpired):
        return False


def pip(py, *packages):
    sp.run([str(py), "-I", "-X", "utf8", "-m", "pip", "--disable-pip-version", "install",
            "--no-input", "--retries", "2", "--timeout", "45", *map(str, packages)], check=True)


def env_python(cache):
    local = cache / "venv"
    py = local / VENV_PY
    if not py.is_file():
        venv.EnvBuilder(with_pip=True).create(str(local))
    return py


def get_mcp(roots, cache, offline):
    probe = "from mcp import ClientSession, StdioServerParameters; from aseprite_mcp.server import main"
    candidates = [p / VENV_PY for r in roots for p in
                  (r / "aseprite-mcp" / ".venv", r / ".mota-1" / "venv")]
    for py in candidates:
        if imports(py, probe):
            return py
    if offline:
        raise RuntimeError("未找到可用的 Aseprite MCP 虚拟环境")
    url = f"https://codeload.github.com/Ydarn/aseprite-mcp/zip/{REV}"
    package = fetch(cache, f"aseprite-mcp-{REV}.zip", url, MCP_SHA)
    py = env_python(cache)
    pip(py, package, SDK, "Pillow>=10,<14")
    if not imports(py, probe):
        raise RuntimeError("Aseprite MCP 安装后未能加载")
    return py


def find_editor(roots):
    candidates = []
    if os.getenv("ASEPRITE_EXE"):
        candidates.append(Path(os.environ["ASEPRITE_EXE"]).expanduser())
    for root in roots:
        candidates.extend([root / "aseprite" / EXE, root / EXE,
                           root / ".mota-1/portable" / EXE, root / "build/bin" / EXE])
    if found := shutil.which("aseprite"):
        candidates.append(Path(found))
    if WIN:
        for key in ("ProgramFiles", "ProgramFiles(x86)", "LOCALAPPDATA"):
            if os.getenv(key):
                for folder in ("Aseprite", "Steam/steamapps/common/Aseprite", "Programs/Aseprite"):
                    candidates.append(Path(os.environ[key]) / folder / EXE)
    else:
        candidates.extend([Path("/Applications/Aseprite.app/Contents/MacOS/aseprite"),
                           Path.home()/".local/share/Steam/steamapps/common/Aseprite/aseprite"])
    for path in dict.fromkeys(candidates):
        if path.is_file():
            try:
                p = sp.run([str(path), "--version"], capture_output=True, timeout=20)
            except (OSError, sp.TimeoutExpired):
                continue
            out = (p.stdout+p.stderr).lower()
            if p.returncode == 0 and b"aseprite" in out and b"trial" not in out:
                return path.resolve()


def msvc_env():
    env = os.environ.copy()
    if shutil.which("cl") and env.get("VSCMD_ARG_TGT_ARCH") == "x64":
        return env
    finder = Path(env.get("ProgramFiles(x86)", r"C:\Program Files (x86)"))/"Microsoft Visual Studio/Installer/vswhere.exe"
    vs = ""
    if finder.is_file():
        vs = sp.check_output([str(finder), "-latest", "-products", "*", "-requires",
                              "Microsoft.VisualStudio.Component.VC.Tools.x86.x64",
                              "-property", "installationPath", "-utf8"], encoding="utf-8").strip()
    bat = Path(vs)/"VC/Auxiliary/Build/vcvars64.bat"
    if not vs or not bat.is_file():
        raise RuntimeError("缺少 Visual Studio C++ x64 编译工具和 Windows SDK，或可通过 ASEPRITE_EXE 指定完整安装")
    env["MOTA_VCVARS"] = str(bat)
    raw = sp.check_output('cmd.exe /D /U /C call "%MOTA_VCVARS%" >nul && set', env=env, timeout=90)
    for line in raw.decode("utf-16le").splitlines():
        if "=" in line and not line.startswith("="):
            key, value = line.split("=", 1)
            env[key.upper()] = value
    return env


def compile_editor(cache, offline):
    system = {"Darwin": "macOS"}.get(platform.system(), platform.system())
    arch = {"amd64": "x64", "x86_64": "x64", "aarch64": "arm64"}.get(platform.machine().lower(),
                                                                    platform.machine().lower())
    if (system, arch) not in SKIA:
        raise RuntimeError(f"当前平台 {system}/{arch} 请按官方 INSTALL.md 构建并设置 ASEPRITE_EXE")
    env = msvc_env() if WIN else os.environ.copy()
    opts = []
    if WIN:
        opts = ["-DCMAKE_C_COMPILER=cl", "-DCMAKE_CXX_COMPILER=cl"]
    elif system == "macOS":
        opts = [f"-DCMAKE_OSX_ARCHITECTURES={arch}", "-DCMAKE_OSX_DEPLOYMENT_TARGET=11.0"]
        if arch == "arm64":
            opts.append("-DPNG_ARM_NEON=on")
    else:
        env.update(CC="clang", CXX="clang++")
        opts = ["-DCMAKE_CXX_FLAGS=-stdlib=libstdc++", "-DCMAKE_EXE_LINKER_FLAGS=-stdlib=libstdc++"]
    path = str(cache / "venv" / VENV_PY.parent) + os.pathsep + env["PATH"]
    if not (shutil.which("cmake", path=path) and shutil.which("ninja", path=path)):
        if offline:
            raise RuntimeError("构建需要 CMake 和 Ninja")
        pip(env_python(cache), "cmake>=3.24,<4", "ninja>=1.11,<2")
    env["PATH"] = path
    cmake = shutil.which("cmake", path=path)
    ninja = shutil.which("ninja", path=path)
    if not cmake or not ninja:
        raise RuntimeError("未找到 CMake 或 Ninja")
    src_name = f"Aseprite-v{VERSION}-Source.zip"
    src_url = f"https://github.com/aseprite/aseprite/releases/download/v{VERSION}/{src_name}"
    src_zip = fetch(cache, src_name, src_url, SOURCE_SHA, offline)
    sk_name = f"Skia-{system}-Release-{arch}.zip"
    sk_url = f"https://github.com/aseprite/skia/releases/download/{SKIA_TAG}/{sk_name}"
    sk_zip = fetch(cache, sk_name, sk_url, SKIA[system, arch], offline)
    # MSVC, Skia and some Ninja builds fail on non-ASCII or very long source paths.
    base = Path(tempfile.gettempdir()).resolve()
    if WIN:
        base = next((p for p in (base, cache, cache.parent.parent)
                     if str(p).isascii() and len(str(p)) <= 64 and "#" not in str(p)), None)
        if base is None:
            raise RuntimeError("编译需要较短的英文临时路径，请为本次进程设置可写的 TEMP 和 TMP")
    with tempfile.TemporaryDirectory(prefix="mota-",dir=base) as scratch:
        stage = Path(scratch).resolve()
        env.update(TEMP=scratch, TMP=scratch)
        src, sk, build = stage/"src", stage/"skia", stage/"build"
        build_portable(cache, src_zip, sk_zip, arch, env, opts, cmake, ninja, src, sk, build)
    return cache/"portable"/EXE


def build_portable(cache, src_zip, sk_zip, arch, env, opts, cmake, ninja, src, sk, build):
    unpack(src_zip, src)
    unpack(sk_zip, sk)
    libdir = sk/"out"/f"Release-{arch}"
    lib = libdir/("skia.lib" if WIN else "libskia.a")
    if not lib.is_file():
        raise RuntimeError(f"Skia 缺少库文件 {lib}")
    args = [cmake, "-S", str(src), "-B", str(build), "-G", "Ninja",
            f"-DCMAKE_MAKE_PROGRAM={Path(ninja).as_posix()}", "-DCMAKE_BUILD_TYPE=Release",
            "-DCMAKE_POLICY_VERSION_MINIMUM=3.5", "-DCMAKE_TRY_COMPILE_CONFIGURATION=Release", "-DLAF_BACKEND=skia", "-DENABLE_NEWS=OFF",
            "-DENABLE_UPDATER=OFF", f"-DSKIA_DIR={sk.as_posix()}",
            f"-DSKIA_LIBRARY_DIR={libdir.as_posix()}", f"-DSKIA_LIBRARY={lib.as_posix()}", *opts]
    print(f"编译 Aseprite {VERSION}，日志位于 {cache/'build.log'}", flush=True)
    jobs = os.environ.get("MOTA_JOBS", str(min(os.cpu_count() or 2, 6)))
    with (cache/"build.log").open("wb") as log:
        for cmd in (args, [cmake, "--build", str(build), "--target", "aseprite", "--parallel", jobs]):
            sp.run(cmd, env=env, stdout=log, stderr=sp.STDOUT, check=True)
    if WIN:
        (build/"bin/aseprite.ini").touch(exist_ok=True)
    if not (build/"bin"/EXE).is_file():
        raise RuntimeError("未生成编辑器，请检查 build.log")
    for file in ("EULA.txt","LICENSE.txt"):
        if (src/file).is_file():
            shutil.copy2(src/file, build/"bin"/file)
    with tempfile.TemporaryDirectory(dir=cache) as tmp:
        ready = Path(tmp)/"portable"
        shutil.copytree(build/"bin", ready)
        if (cache/"portable").exists():
            raise RuntimeError("保留已有的 portable 目录，请检查其中的程序是否能运行")
        ready.rename(cache/"portable")


def setup(root, tools=None, offline=False):
    root = Path(root).resolve(strict=True)
    roots = ([Path(tools).expanduser().resolve(strict=True)] if tools else []) + [root/"ase-ai", root]
    cache = (root/"ase-ai"/".mota-1").resolve()
    if not cache.is_relative_to(root):
        raise RuntimeError("工具缓存必须位于当前工作区")
    cache.mkdir(parents=True, exist_ok=True)
    server = get_mcp(roots, cache, offline)
    exe = find_editor(roots) or compile_editor(cache, offline)
    print(f"Aseprite {exe}\nMCP {server}", flush=True)
    return server, exe, cache


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--workspace", type=Path, default=Path.cwd())
    cli.add_argument("--ase-ai", type=Path)
    cli.add_argument("--offline", action="store_true")
    opt = cli.parse_args()
    setup(opt.workspace, opt.ase_ai, opt.offline)
