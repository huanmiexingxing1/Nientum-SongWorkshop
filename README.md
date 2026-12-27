# Nientum 曲工坊（Nientum Song Workshop）

《Nientum - Op.ZERO》的非官方自制曲制作 / 谱面 / 场景 / 分享工具与游戏内 BepInEx 模组。

> 非官方粉丝项目，与 Nientum 开发/发行方无关。请先购买并安装正版 Nientum（Steam AppID `2725250`）。

## 功能特性

- **添加歌曲向导**：读取音频标签与内嵌封面 → 裁剪片段 → 选择官方 / 自动风格 / 自制场景 → 生成 Normal / Hard 双难度谱面 → 自动装入游戏槽位并部署。
- **双难度谱面生成**：可选 Normal 3–8 级、Hard 9–15 级；包含卡点精修、坡道 / 悬崖缺口、地面长按、跳跃长按、双押、双长按、MultiHit 连打与黄星等官方音符类型；两档难度独立生成。
- **谱面与跑道可视化编辑器**：显示底部跑道、缺口断崖和坡道走向，可手动编辑音符、缺口和跑道走向，谱面轨道遵循跑道轨道，并支持标注难度。
- **场景系统**：支持官方主题复用、按歌名/曲风自动匹配场景，以及场景搭建器（大背景、跑道、顶部/底部滚动条、粒子、漂浮物、流光等多层动态）。
- **自定义曲目槽位（2~8）**：默认使用两个官方隐藏测试轨，不占用官方 30 首曲目；扩建到 3~8 槽时由玩家自行勾选借用的官方曲目轨，借位曲目会在扩建期间隐藏，恢复 2 槽后自动还原。
- **每曲独立结束动画**：结算前由该曲主角沿跑道跑向右侧并起跳；支持自动匹配、预设与上传自定义角色图。
- **分享包 `.nswpack`**：导出歌曲音频、双难度谱面、封面、场景与整套跑道/装饰素材，别人导入即可游玩。
- **游戏内模组（C# / BepInEx）**：克隆曲目轨、FMOD 音频替换与同步、舞台背景与动态装饰、官方音符/跑道渲染适配、结束动画等。

## 仓库说明（重要）

本仓库只包含**源代码与文档**。由于版权和体积原因，以下内容**不包含**在仓库中：

- 游戏本体、官方背景/跑道/贴图/字体/音频等提取素材；
- 测试歌曲及任何音乐文件、封面、角色插画；
- BepInEx、.NET/Il2Cpp 运行库、Python 运行时、ffmpeg 等第三方二进制；
- 本地 `data/`（曲库、素材、场景模板、部署缓存与备份）和 `payload/`（模组运行环境）。

因此直接 `python app.py` 只能启动一个缺少素材的壳；完整运行需要你自备正版游戏，并补齐本地资源目录（见下方“目录结构”与“从源码运行”）。

如果你只是想直接使用软件，请使用项目发布页或作者提供的便携包，而不是从源码拼装。

## 目录结构

```text
app.py                 主界面（曲库、槽位扩建、部署与启动、分享包）
ui_add_song.py         添加歌曲向导
ui_chart_editor.py     谱面 / 跑道可视化编辑器
ui_scene_builder.py    场景搭建器
ui_common.py           界面主题与公共组件
core/
  audio_meta.py        音频元数据、封面、裁剪与波形
  chart.py             双难度谱面生成与精修
  deploy.py            部署到游戏（bundle/catalog、封面、场景、配置）
  end_anim.py          结束动画主角预设与自定义
  library.py           曲库管理
  pack.py              .nswpack 分享包导入导出
  paths.py             路径、设置与游戏目录探测
  pipeline.py          制曲流水线
  scene.py             场景预设、官方主题与素材库
engine/
  build_slots.py       多槽位 catalog / bundle 注入
  cat_inspect.py       Addressables BinaryStorageBuffer catalog 解析
  chart_maker.py       音频分析 → 谱面事件生成
  nrbf*.py / chartgen.py / make_chart.py / lora.py / roundtrip.py
                       官方谱面 NRBF (.bytes) 读写
  schema.json          NRBF 结构定义
mod/
  ProbePlugin.cs       游戏内 BepInEx 模组源码
  FreePlayProbe.csproj 模组工程（.NET 6）
tools/
  extract_official_assets.py  从正版游戏中提取官方场景素材（需自备游戏）
  make_presets.py / build_end_presets.py  内置模板生成脚本
使用说明.txt           面向最终用户的便携版使用说明
```

## 从源码运行

### 1. 环境

- Windows 10/11 64 位
- 正版 Nientum（Steam AppID `2725250`），通常目录名为 `Liora`
- Python 3.7+（带 Tkinter）
- 依赖：`pip install -r requirements.txt`
- ffmpeg / ffprobe：放在 `tools/ffmpeg/` 下，或设置环境变量 `NSW_FFMPEG` / `NSW_FFPROBE`，或加入 PATH

### 2. 补齐本地资源

在仓库根目录创建 `data/`，至少需要：

```text
data/
  templates/          场景预设、结束动画预设、官方曲目清单等
  materials/          素材库（贴图/背景/粒子等）
  orig_bundle/        正版游戏原始 catalog/bundle 备份（首次部署时由部署工具生成）
  library/            曲库（运行后自动生成）
  runtime/            部署缓存（运行后自动生成）
  settings.json       本机设置（运行后自动生成）
payload/
  game_mod/           模组与 BepInEx/运行环境（部署时复制到游戏目录）
```

- `data/materials/` 的官方场景素材可用正版游戏运行 `tools/extract_official_assets.py` 提取（需要额外安装 `requirements-assets.txt`，并设置 `NSW_GAME_ROOT` 指向你的游戏 `StreamingAssets/aa/StandaloneWindows64`）。
- `engine/src/` 需要从你自己的正版游戏中取得官方谱面骨架文件（`FreePlay_track.luckycoaster_0.bytes` 等），仓库因版权原因不包含它们；缺少时谱面生成无法工作。
- 首次部署时，曲工坊会把正版游戏原始 `catalog.bin` 与必要原始文件备份到 `data/orig_bundle/` 和 `data/backup_original/`，用于安全还原。

### 3. 启动

```bat
python app.py
```

## 编译游戏内模组

前置条件：正版游戏已安装 BepInEx 6（IL2CPP）且 `BepInEx/interop` 已生成。

```powershell
cd mod
dotnet build -c Release -p:GameDir="C:\Program Files (x86)\Steam\steamapps\common\Liora"
```

编译产物为 `bin/Release/FreePlayProbe.dll`，复制到游戏目录的 `BepInEx\plugins\` 下（部署脚本会自动完成）。也可以设置环境变量 `LIORA_GAME_DIR` 后直接 `dotnet build -c Release`。

## 免责声明

- 本项目仅供学习与个人自制谱面交流使用，请勿用于商业用途。
- 请勿分享含第三方音乐、官方游戏素材或角色版权的资源包；分享自制曲前请确认你拥有相应内容的分享与改编权利。
- 使用本工具修改游戏文件前请自行备份；因使用本工具造成的账号、存档或游戏文件问题由使用者自行承担。
- 本项目与 Nientum 及其开发/发行方没有任何关联。

## 开源协议

本项目自有源码采用 [MIT License](LICENSE) 开源。仓库中未包含的第三方组件、游戏素材及角色/音乐版权归各自权利人所有，不适用 MIT 协议。