# 魔塔怪物绘制 · mota-monsters

用文字或参考图，让 Codex 通过 Aseprite MCP 绘制《魔塔》风格的像素怪物。默认每帧 32×32 像素，两帧循环，每帧 300 毫秒。

<img src="gallery/preview.gif" width="756" alt="28 个魔塔风格双帧造型，每排 14 个">

[角色图鉴与单只下载](gallery/README.md) · [透明双帧图集](gallery/enemys.png) · [Aseprite 源文件](gallery/source) · [静态作品](gallery/stills)

## 安装

将仓库克隆到 Codex 的用户技能目录。使用默认目录时可运行以下命令。

```sh
git clone https://github.com/edeninbirdcage/mota-monsters.git ~/.codex/skills/mota-monsters
```

如果设置了 `CODEX_HOME`，把目标路径改为该目录下的 `skills/mota-monsters`。在 Codex 新对话中输入以下任一句话。

> $mota-monsters 画一只黄金巨蟒，盘身昂首，第二帧偏头吐信。

> $mota-monsters 把我刚上传的两张图画成魔塔怪物，保留各自的配色和轮廓。

## 环境和输出

需要 Python 3.10 或更高版本。技能优先复用现有工具，缺少时下载 [Aseprite MCP](https://github.com/Ydarn/aseprite-mcp) 并配置独立环境。若本机没有可保存的 Aseprite，会下载[官方源码](https://github.com/aseprite/aseprite/releases/tag/v1.3.18.6)和 Skia 构建便携版。首次构建需要联网和本机 C++ 工具链。已在 Windows x64 测试。

每批都会导出分层 Aseprite 文件、透明 PNG 图集、单只素材、GIF 预览和 ZIP。图集每行一只，左右两列分别为第一帧和第二帧。

[技能流程](SKILL.md) · [像素设计格式](references/pixel-map.md) · [示例设计](assets/example.json)
