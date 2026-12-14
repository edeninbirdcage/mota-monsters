"""Validate AI-authored pixel blocks, run Aseprite MCP and publish checked files."""
import argparse
import json
import os
from pathlib import Path
import re
import shutil
import subprocess as sp
import sys
import tempfile
from zipfile import ZIP_DEFLATED, ZipFile

from bootstrap import setup, imports, env_python, pip

HERE = Path(__file__).resolve().parent
GPL = HERE.parent / "assets/MagicTower-32.gpl"
KEYS = "sWiwkvlLbcdeprRfAagyhGmnBDFHuqQx"


def require(ok, msg):
    if not ok:
        raise ValueError(msg)


def checked_name(value, seen, where):
    require(isinstance(value, str) and 1 <= len(value) <= 64 and value.strip(" .") == value
            and not re.search(r'[\x00-\x1f<>:"/\\|?*]', value), f"{where} 名称无效 {value!r}")
    require(value.casefold() not in seen and not re.fullmatch(
        r"(?:con|nul|aux|prn|com[1-9]|lpt[1-9])(?:\..*)?", value, re.I),
        f"{where} 名称重复或保留 {value}")
    seen.add(value.casefold())
    return value


def load_art(path):
    data = json.loads(path.read_text(encoding="utf-8-sig"))
    ms = data.get("ms", 300)
    require(type(ms) is int and ms % 10 == 0 and 20 <= ms <= 60000, "ms 使用 20 到 60000 的 10 毫秒倍数")
    lines = GPL.read_text(encoding="ascii").splitlines()[4:]
    palette = {key: "#%02X%02X%02X" % tuple(map(int, line.split()[:3]))
               for key, line in zip(KEYS, lines, strict=True)}
    for key, value in data.get("extra", {}).items():
        require(len(key) == 1 and key not in palette and key != "." and not key.isspace()
                and re.fullmatch("#[0-9a-fA-F]{6}", value), f"扩展颜色无效 {key!r}")
        palette[key] = value.upper()
    require(len(palette) <= 256, "色板最多 256 色")
    job = {"ms": ms, "palette": list(palette.values()), "sprites": []}
    names = {"preview", "enemys", "enemys-8x", "sheet", "job", "test", "tower"}
    for sprite in data["sprites"]:
        name = checked_name(sprite["name"], names, "角色")
        layers, layer_names = [], set()
        composite = [{}, {}]
        for layer in sprite["layers"]:
            label = checked_name(layer["name"], layer_names, name)
            frames = [{}, {}]
            for idx, part in enumerate(layer.get("parts", [layer])):
                where = f"{name} / {label} / 块 {idx+1}"
                require(set(part) <= {"name", "x", "axis", "y", "shift", "frame", "rows"},
                        f"{where} 含未知字段")
                require(("axis" in part) != ("x" in part), f"{where} 只选 x 或 axis")
                axis = part.get("axis")
                x0, y0 = part.get("x", axis), part["y"]
                dx, dy = part.get("shift", [0, 0])
                require(all(type(v) is int for v in (x0, y0, dx, dy)), f"{where} 坐标必须是整数")
                only = part.get("frame")
                require(only in (None,1,2), f"{where} 帧从 1 开始")
                rows = part["rows"]
                require(isinstance(rows, list) and rows and all(isinstance(s,str) for s in rows),
                        f"{where} rows 应为字符串数组")
                for row, line in enumerate(rows):
                    for col, key in enumerate(line):
                        if key == ".":
                            continue
                        require(key in palette, f"{where} 第 {row+1} 行出现未知色键 {key!r}")
                        u = x0 + col
                        locations = (u,) if axis is None else (u-len(line), x0+len(line)-1-col)
                        for frame in (0,1):
                            if only is not None and only != frame+1:
                                continue
                            for x in locations:
                                pos = (x+dx*frame, y0+row+dy*frame)
                                require(0 <= min(pos) and max(pos) < 32,
                                        f"{where} 第 {frame+1} 帧像素 {pos} 越界")
                                frames[frame][pos] = palette[key]
            require(any(frames), f"{name} 的 {label} 为空")
            for j in (0,1):
                composite[j].update(frames[j])
            layers.append({"name": label, "poses": [
                [[x,y,c] for (x,y),c in frame.items()] for frame in frames]})
        motion = sum(composite[0].get(p) != composite[1].get(p)
                     for p in composite[0].keys() | composite[1].keys())
        require(all(composite) and motion, f"{name} 需要两帧可见且不同的画面")
        require(all(len(pose) < 1024 for pose in composite), f"{name} 缺少透明底")
        print(f"{name}  {len(layers)} 层，变化 {motion} 像素", flush=True)
        job["sprites"].append({"name": name, "layers": layers})
    require(job["sprites"], "没有角色")
    return job


def checker(server, cache, offline):
    for py in dict.fromkeys([Path(sys.executable), server, cache/"venv"/("Scripts/python.exe" if os.name=="nt" else "bin/python")]):
        if imports(py, "from PIL import Image"):
            return py
    if offline:
        raise RuntimeError("离线模式需要已有 Pillow 才能核对导出结果")
    py = env_python(cache)
    pip(py, "Pillow>=10,<14")
    return py


def output_dir(root, value):
    base = (root/value).resolve()
    require(base != root and base.is_relative_to(root), "输出需使用工作区内的子目录")
    for i in range(1, 10000):
        candidate = base if i == 1 else base.with_name(f"{base.name}-{i:02d}")
        if not candidate.exists() and not candidate.is_symlink() and not Path(str(candidate)+".zip").exists():
            return candidate
    raise FileExistsError(base)


def publish(work, dest, job):
    full = job["mode"] == "render"
    files = {file: Path(file) for file in ("enemys.png","enemys-8x.png","preview.gif")}
    if full:
        files["tower.gpl"] = Path("色板.gpl")
        for sprite in job["sprites"]:
            name = sprite["name"]
            for ext in (".aseprite",".png",".gif"):
                key = name + ext
                files[key] = Path(key) if ext == ".aseprite" else Path("单只")/key
    stage = work / "result"
    stage.mkdir()
    for file, relative in files.items():
        target = stage / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(work/file, target)
    dest.parent.mkdir(parents=True, exist_ok=True)
    if full:
        with ZipFile(work/"result.zip", "x", compression=ZIP_DEFLATED) as package:
            for relative in files.values():
                package.write(stage/relative, (Path(dest.name)/relative).as_posix())
        with ZipFile(work/"result.zip") as package:
            require(package.testzip() is None, "ZIP 校验失败")
    shutil.copytree(stage, dest)
    if full:
        with (work/"result.zip").open("rb") as stream, Path(str(dest)+".zip").open("xb") as z:
            shutil.copyfileobj(stream, z)
    print("已验证", dest, flush=True)


def run():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("mode", choices=["doctor","lint","draft","render"])
    parser.add_argument("design", nargs="?", type=Path)
    parser.add_argument("--workspace", type=Path, default=Path.cwd())
    parser.add_argument("--out", type=Path)
    parser.add_argument("--ase-ai", type=Path, help="Existing tool directory")
    parser.add_argument("--offline", action="store_true")
    opt = parser.parse_args()
    root = opt.workspace.resolve(strict=True)
    doctor = opt.mode == "doctor"
    if not doctor and opt.design is None:
        parser.error("请给出像素设计 JSON 文件")
    job = {} if doctor else load_art(root / opt.design)
    if opt.mode == "lint":
        return
    dest = output_dir(root, opt.out or Path("魔塔草图" if opt.mode=="draft" else "魔塔怪物"))
    server, editor, cache = setup(root, opt.ase_ai, opt.offline)
    py = checker(server, cache, opt.offline)
    job.update(mode=opt.mode, exe=str(editor))
    with tempfile.TemporaryDirectory(prefix="mota-", dir=cache) as tmp:
        work = Path(tmp)
        (work/"job.json").write_text(json.dumps(job,ensure_ascii=False), encoding="utf-8")
        if not doctor:
            rows = ["GIMP Palette","Name: Magic Tower","Columns: 4","#"]
            for value in job["palette"]:
                rows.append("%3d %3d %3d  " % tuple(bytes.fromhex(value[1:])) + value)
            (work/"tower.gpl").write_text("\n".join(rows)+"\n",encoding="ascii")
        for interp, worker in ((server, "paint.py"), (py, "verify.py")):
            sp.run([str(interp),"-I","-B","-X","utf8",str(HERE/worker)], cwd=work, check=True)
        if not doctor:
            publish(work, dest, job)


if __name__ == "__main__":
    try:
        run()
    except (OSError, KeyError, ValueError, RuntimeError, sp.CalledProcessError) as exc:
        sys.exit(f"mota-monsters 失败 — {exc}")
