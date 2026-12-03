# Tooltip Fit (tooltip-fit)

版本 **0.1.0**。安装包见 [Releases](https://github.com/Aasjing/stellaris-tooltip-fit/releases/latest)
（`tooltip-fit-0.1.0.zip` + `.sha256`）。dll 注入插件：原版 tooltip 内容比屏幕还高时会顶到屏幕外、下半截看不到，
这个插件把它压到屏幕内，超出的部分用鼠标滚轮滚。

- 逆向细节、地址表、结构偏移、为什么这么改：见 [`docs/DESIGN.md`](docs/DESIGN.md)
- 状态：地址/偏移对着 4.6.1（build `0x6B07CC2B`）exe 反汇编逐条核过；**游戏内已实测：**
  DLL 加载（启动器报 `plugin tooltip-fit: loaded`）、两个钩子装上、`HandleInput` 每帧在跑、
  屏幕尺寸链读到 `2560x1440`。**tooltip 压制/滚动的视觉效果还没人实测**（跑一次看日志确认）

## 做了什么

| 原版 | 装了插件 |
|---|---|
| 文字高度没有上限，比屏幕高就画到屏幕外 | 高度压到「屏幕高 - 上下 margin」，文字按这个高度裁剪 |
| 看不到下半截，只能把鼠标挪来挪去碰运气 | 按住鼠标不动，**按着 Ctrl 滚轮**往下滚就能看完；滚到底/顶会自动停 |

只动 tooltip 自己，不动游戏数据、不动存档。

滚 tooltip 默认要求**按住 Ctrl**（`wheel_modifier = 1`），因为不这样的话同一格滚轮会同时缩放镜头、
把鼠标下的目标挪走、tooltip 当场消失。想要普通滚轮直接滚，把 `wheel_modifier` 改成 `0`。

## 安装

```bat
:: 用发布包（从 Releases 下载）
stl plugin install "tooltip-fit-0.1.0.zip"

:: 或者开发时挂工作区这份（config/ 与 logs/ 留在工程目录）
stl plugin install "<本工程路径>" --link
stl plugin enable tooltip-fit
stl launch
```

判断真的加载了：`logs\tooltip_fit.log` 里应该有

```
hook CreateTooltipWindow 已装（0x1143F60）
hook HandleInput 已装（0x1144670）
```

## 构建

只需要 g++（MinGW-w64 x86_64）+ `third_party/minhook`（已带）。

```bash
python tools/build.py             # 生成 tooltip_fit.dll
python tools/build.py --package   # 顺便打 dist/tooltip-fit-<版本>.zip
```

编译器来源：`$CXX` → PATH 里的 `g++` → `%LOCALAPPDATA%\gse-toolchain\mingw64\bin\g++.exe`。
MinHook 放别处就设 `$MINHOOK_DIR`。

## 配置

`config/tooltip_fit.ini`（launcher 从 `defaults/` 生成；改完重启游戏生效）：

| 键 | 默认 | 说明 |
|---|---|---|
| `enabled` | `yes` | 总开关。`no` = 一个钩子都不下 |
| `dry_run` | `no` | `yes` = 只在日志里写“本该压到多少”，不真改 |
| `margin` | `12` | 压到屏幕高度时上下各留多少像素 |
| `min_view_height` | `120` | 压完比这还矮就不压了 |
| `wheel_step` | `60` | 滚一格滚多少像素 |
| `screen_height` | `0` | 屏幕高度（gui 坐标）。`0` = 自动检测；自动检测不对就手写，比如 `1440` |
| `log_all` | `no` | `yes` = 每个 tooltip 都记一行（含放得下的），排查用 |
| `resize_box` | `yes` | 压高度后把外框（背景）也缩到同样高 |
| `wheel_modifier` | `1` | 滚 tooltip 要不要按组合键：`1`=Ctrl（默认） `2`=Shift `3`=Alt `0`=关（普通滚轮直接滚） |
| `wheel_consume` | `no` | `yes` = 滚 tooltip 时把那格滚轮吞掉（镜头缩放排在前面，不一定拦得住） |

## 游戏更新后

地址是钉在 exe 上的，更新就全变。一条命令重新定位并核对偏移：

```bash
python tools/locate.py              # 只打印，和 src/anchors.h 里的常量逐条对照
python tools/locate.py --apply      # 写回 src/anchors.h，并更新 stl-plugin.json 的 exe_timestamps
python tools/locate.py --exe "…\stellaris.exe"
```

exe 路径：`--exe` → `$STELLARIS_EXE` → 常见 Steam 位置。

跑完 `--apply` 后重编、`stl plugin install --link`（**注意这会重置 playset 里的开关，
装完要 `stl plugin enable tooltip-fit`**），进游戏看日志里两条 `hook … 已装` 的地址有没有更新。

已知记录：

| 游戏版本 | build | CreateTooltipWindow | HandleInput | 状态 |
|---|---|---|---|---|
| 4.6.1 | `0x6B07CC2B` | 0x1143F60 | 0x1144670 | 未实测 |

## 目录

```
src/
  anchors.h/.cpp  锚点表、结构偏移、配置读取、两个 detour（全部逻辑就这一个文件）
  dllmain.cpp     只做 CreateThread
  plugin.cpp      日志初始化、启动流程
  hook*/log*/util*  MinHook 后端、日志、路径工具（与 ship_designer_fix 同源）
tools/
  locate.py       游戏更新后重新定位锚点 + 核对偏移
  build.py        编译（+ 打包）
  gen_stress_mod.py  给测试 mod 造「超长 tooltip」素材（ship_modifier 89 条 + 国家修正 600 行）
  peutil.py       PE/反汇编小工具（locate.py 依赖，需要 capstone）
docs/DESIGN.md    逆向笔记：证据、地址表、偏移表、已知限制
third_party/minhook
```
