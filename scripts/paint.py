"""Run inside the MCP venv. All changes to images go through stdio tools."""
import asyncio
import json
import os
from pathlib import Path
import sys

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

DIR = Path.cwd()
job = json.loads((DIR / "job.json").read_text(encoding="utf-8"))


def flatten(item, frame):
    return {(x, y): color for layer in item["layers"] for x, y, color in layer["poses"][frame]}


async def draw(call):
    async def create(file, width=32, height=32):
        await call("create_sprite", output_path=file, width=width, height=height, color_mode="rgb")

    async def change(tool, file, **args):
        return await call(tool, sprite_path=file, in_place=True, confirm=True, **args)

    async def paint(file, pixels, layer=0, frame=1):
        for start in range(0, len(pixels), 4096):
            chunk = [dict(x=x, y=y, color=c) for x, y, c in pixels[start:start+4096]]
            info = await change("draw_pixels", file, pixels=chunk, frame_number=frame, layer_index=layer)
            if info["details"]["pixels_changed"] != len(chunk):
                raise ValueError(f"{file} 写入像素数不符")

    async def animate(file):
        await change("duplicate_frame", file, frame_number=1)
        await change("apply_lua_operation", file, operation_id="set_all_frame_durations",
                     args={"duration_seconds": job["ms"]/1000})
        await change("add_tag", file, name="Idle", from_frame=1, to_frame=2)

    async def png(file, target, scale=1):
        await call("export_png", sprite_path=file, output_path=target, scale=scale)

    async def gif(file, target):
        await call("export_gif", sprite_path=file, output_path=target, scale=8)

    if job["mode"] == "doctor":
        await create("test.aseprite")
        await paint("test.aseprite", [(15, 15, "#FFE989")])
        await png("test.aseprite", "test.png")
        return

    items = job["sprites"]
    n = len(items)
    atlas = "sheet.aseprite"
    await create(atlas, 64, 32*n)
    for index, item in enumerate(items):
        both = [(x+frame*32, y+index*32, c) for frame in (0, 1)
                for (x, y), c in flatten(item, frame).items()]
        await paint(atlas, both)
    await png(atlas, "enemys.png")
    await png(atlas, "enemys-8x.png", 8)

    cols = min(n, 4)
    width, height = cols*40+4, ((n+cols-1)//cols)*40+4
    view = "preview.aseprite"
    await create(view, width, height)
    await animate(view)
    for frame in (0, 1):
        for i in range(n):
            left, top = (i%cols)*40+6, (i//cols)*40+6
            pose = flatten(items[i], frame)
            pixels = []
            for y in range(-6, 38 if top+38 == height else 34):
                for x in range(-6, 38 if left+38 == width else 34):
                    border = -1 <= x <= 32 and -1 <= y <= 32 and (x in (-1,32) or y in (-1,32))
                    color = pose.get((x,y), "#343E48" if border else "#232A30")
                    pixels.append((x+left, y+top, color))
            await paint(view, pixels, frame=frame+1)
        if n % cols:
            x0, y0 = n%cols*40, height-44
            await paint(view, [(x,y,"#232A30") for x in range(x0,width) for y in range(y0,height)],
                        frame=frame+1)
    await gif(view, "preview.gif")
    if job["mode"] == "draft":
        return

    for item in items:
        name = item["name"]
        print("制作", name, flush=True)
        file = name+".aseprite"
        await create(file)
        layers = item["layers"]
        await change("rename_layer", file, layer_index=0, new_name=layers[0]["name"])
        for layer in layers[1:]:
            await change("add_layer", file, name=layer["name"])
        await animate(file)
        for idx, layer in enumerate(layers):
            for frame in (0, 1):
                await paint(file, layer["poses"][frame], idx, frame+1)
        await change("apply_lua_operation", file, operation_id="replace_palette_from_file",
                     args={"palette_path": str(DIR / "tower.gpl")})
        info = (await call("inspect_sprite", sprite_path=file))["details"]
        palette = (await call("list_palettes", sprite_path=file, include_entries=True,
                              sample_limit=len(job["palette"])))["details"]["palettes"][0]
        colors = ["#%02X%02X%02X" % tuple(e["color"][k] for k in ("red","green","blue"))
                  for e in palette["entries"]]
        if not (info["sprite"]["width"] == info["sprite"]["height"] == 32
                and [x["name"] for x in info["layers"]] == [x["name"] for x in layers]
                and [round(x["duration"]*1000) for x in info["frames"]] == [job["ms"]]*2
                and info["tags"][0]["name"] == "Idle" and colors == job["palette"]):
            raise ValueError(f"{file} 尺寸、图层、帧或色板不匹配")
        await call("export_sprite_sheet", sprite_path=file, sheet_path=name+".png",
                   data_path=name+".json", sheet_type="horizontal", sheet_pack=False,
                   trim=False, ignore_empty=False)
        await gif(file, name+".gif")


async def main():
    keep = "SYSTEMROOT LOCALAPPDATA TMP TEMP HOMEDRIVE USERPROFILE APPDATA PATH COMSPEC WINDIR HOMEPATH PATHEXT HOME LANG TMPDIR DISPLAY XAUTHORITY XDG_RUNTIME_DIR WAYLAND_DISPLAY".split()
    env = {k:v for k,v in os.environ.items() if k.upper() in keep}
    env.update(ASEPRITE_EXE=job["exe"], ASEPRITE_MCP_WORKSPACE=str(DIR),
               ASEPRITE_MCP_ENABLE_TRUSTED_LUA="false", PYTHONUTF8="1")
    cfg = StdioServerParameters(command=sys.executable, args=["-I","-B","-X","utf8","-m","aseprite_mcp"],
                                cwd=str(DIR), env=env)
    with (DIR/"server.log").open("w", encoding="utf-8") as log:
        async with stdio_client(cfg, errlog=log) as (reader, writer):
            await run_session(reader, writer)


async def run_session(reader, writer):
    async with ClientSession(reader, writer) as client:
        server = await client.initialize()
        tools = {t.name for t in (await client.list_tools()).tools}
        missing = {"create_sprite","inspect_sprite","draw_pixels","apply_lua_operation",
                   "duplicate_frame","export_sprite_sheet","export_gif","export_png"} - tools
        if missing:
            raise RuntimeError(f"MCP 缺少工具 {missing}")

        async def call(tool, **args):
            response = await asyncio.wait_for(client.call_tool(tool, args), 150)
            if response.isError:
                raise RuntimeError(f"{tool} {response.content[0].text[:800]}")
            data = response.structuredContent or json.loads(response.content[0].text)
            if not data.get("ok"):
                raise RuntimeError(f"{tool} {data.get('error')}")
            return data

        info = await call("get_aseprite_version")
        print(server.serverInfo.name, info.get("version",""), flush=True)
        await draw(call)


if __name__ == "__main__":
    try:
        asyncio.run(main())
    except Exception:
        log = DIR/"server.log"
        if log.exists():
            print(log.read_text(encoding="utf-8", errors="replace")[-1400:], file=sys.stderr)
        raise
