"""Read the exported files, never write pixels. Run before publishing any output."""
import json
from pathlib import Path
from PIL import Image

job = json.loads(Path("job.json").read_text(encoding="utf-8"))


def expect(condition, where):
    if not condition:
        raise ValueError("校验失败 " + str(where))


def check():
    if job["mode"] == "doctor":
        p = Image.open("test.png").convert("RGBA")
        expect(p.size == (32,32) and p.getpixel((15,15)) == (255,233,137,255)
               and p.getpixel((0,0))[3] == 0, "MCP 创建、绘制或保存")
        print("MCP 读写检查通过")
        return

    count = len(job["sprites"])
    cols = min(count,4)
    atlas = Image.open("enemys.png").convert("RGBA")
    big = Image.open("enemys-8x.png").convert("RGBA")
    preview = Image.open("preview.gif")
    expect(atlas.size == (64,32*count) and big.size == (512,256*count), "图集尺寸")
    expect(preview.size == (8*(40*cols+4),8*(40*((count+cols-1)//cols)+4)), "预览尺寸")
    expect(preview.n_frames == 2 and preview.info.get("loop") == 0, "预览循环")
    frames = []
    for j in (0,1):
        preview.seek(j)
        expect(preview.info["duration"] == job["ms"], "预览帧长")
        frames.append(preview.convert("RGB"))
    full = job["mode"] == "render"
    for i, item in enumerate(job["sprites"]):
        name = item["name"]
        if full:
            row = Image.open(name+".png").convert("RGBA")
            expect(row.size == (64,32) and row.tobytes() == atlas.crop((0,i*32,64,i*32+32)).tobytes(), name)
            gif = Image.open(name+".gif")
            expect(gif.size == (256,256) and gif.n_frames == 2 and gif.info.get("loop")==0, name)
            meta = json.loads(Path(name+".json").read_text(encoding="utf-8"))["frames"]
            expect(len(meta)==2, name)
            for j, pose in enumerate(meta.values()):
                expect(not pose["trimmed"] and not pose["rotated"] and pose["duration"] == job["ms"]
                       and pose["frame"] == dict(x=j*32,y=0,w=32,h=32), name)
        for j in (0,1):
            art = {(x,y):tuple(bytes.fromhex(h[1:]))+(255,) for layer in item["layers"]
                   for x,y,h in layer["poses"][j]}
            if full:
                gif.seek(j)
                expect(gif.info["duration"] == job["ms"], name)
                animated = gif.convert("RGBA")
            stray = []
            for y in range(32):
                for x in range(32):
                    target = art.get((x,y), (0,0,0,0))
                    pt = (name,j+1,x,y)
                    expect(atlas.getpixel((32*j+x,32*i+y)) == target, pt)
                    if target[3] and not any((x+dx,y+dy) in art for dx in (-1,0,1)
                                             for dy in (-1,0,1) if dx or dy):
                        stray.append((x,y))
                    bg = target[:3] if target[3] else (35,42,48)
                    for u,v in ((0,0),(4,4),(7,7)):
                        a, b = 8*x+u, 8*y+v
                        expect(big.getpixel((256*j+a,i*256+b)) == target, pt)
                        expect(frames[j].getpixel(((i%cols*40+6)*8+a,(i//cols*40+6)*8+b)) == bg, pt)
                        if full:
                            c = animated.getpixel((a,b))
                            expect(c[3] == target[3] and (not c[3] or c == target), pt)
            if stray:
                print(f"{name} 帧 {j+1} 孤立像素 {stray}，检查是否为有意保留的光点")
        print(name, "双帧、色值、透明度和预览通过")


if __name__ == "__main__":
    check()
