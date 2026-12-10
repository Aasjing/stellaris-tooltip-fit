# Tooltip Fit (tooltip-fit)

版本 **0.1.1**。安装包见 [Releases](https://github.com/Aasjing/stellaris-tooltip-fit/releases/latest)
（`tooltip-fit-0.1.1.zip` + `.sha256`）。dll 注入插件：原版 tooltip 内容比屏幕还高时会顶到屏幕外、下半截看不到，
这个插件把它压到屏幕内，超出的部分用鼠标滚轮滚。

- 逆向细节、地址表、结构偏移、为什么这么改：见 [`docs/DESIGN.md`](docs/DESIGN.md)
- 状态：地址/偏移对着 4.6.2（build `0x6B12A621`）exe 反汇编逐条核过；4.6.1 时游戏内实测过
  DLL 加载、两个钩子装上、`HandleInput` 每帧在跑、屏幕尺寸链读到 `2133x1200`。
  **4.6.2 已实测 DLL 加载 + 两个钩子装上 + 屏幕链（2133x1200）；tooltip 压制/滚动的视觉效果还没人实测**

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
stl plugin install "tooltip-fit-0.1.1.zip"

:: 或者开发时挂工作区这份（config/ 与 logs/ 留在工程目录）
stl plugin install "<本工程路径>" --link
stl plugin enable tooltip-fit
stl launch
```

判断真的加载了：`logs\tooltip_fit.log` 里应该有

```
hook CreateTooltipWindow 已装（0x114B180）
hook HandleInput 已装（0x114B890）
```

## 构建

只需要 g++（MinGW-w64 x86_64）+ `third_party/minhook`（已带）。

```bash
python tools/build.py             # 生成 tooltip_fit.dll
python tools/build.py --package   # 顺便打 dist/tooltip-fit-<版本>.zip
```

编译器来源：`$CXX` → PATH 里的 `g++` → `%LOCALAPPDATA%\gse-toolchain\mingw64\bin\g++.exe`。
MinHook 放别处就设 `$MINHOOK_DIR`。

## 怎么设置

装完就**用默认值**，不用配任何东西：超屏的 tooltip 会自动压进屏幕，**按住 Ctrl 滚轮**往下滚就能看完。
下面按「你遇到什么情况」来查。

### 只改一分钟就好

| 你想干的事 | 改 `config/tooltip_fit.ini` 里的 | 效果 |
|---|---|---|
| 不想按 Ctrl，普通滚轮就滚 tooltip | `wheel_modifier = 0` | 滚 tooltip 会顺带缩放镜头（不推荐，见下） |
| 想换成 Shift / Alt | `wheel_modifier = 2` / `3` | 组合键换掉 |
| tooltip 压得太满、想多留白 | `margin = 24` | 上下各留 24px |
| 觉得压得太狠/太窄，宁可少压 | `min_view_height = 400` | 可用高度不足 400px 就不压 |
| 滚一格太慢 / 太快 | `wheel_step = 120` / `30` | 每格像素（超长 tooltip 会自动按比例加快） |
| 屏幕尺寸认错了，压得不对 | `screen_height = 1440` | 手写屏幕高度（gui 坐标 = 物理高 ÷ 界面缩放） |
| 想先看不改 | `dry_run = yes` | 只在日志写“本该压到多少”，不动 tooltip |
| 彻底关掉 | `enabled = no` | 一个钩子都不下 |

### 为什么滚 tooltip 要按 Ctrl

不按 Ctrl 的话，同一格滚轮会**同时**缩放镜头；镜头一动鼠标底下的目标就挪开了，tooltip 当场消失，
结果根本滚不动。所以默认用组合键把两件事分开：**普通滚轮 = 缩放镜头，Ctrl+滚轮 = 滚 tooltip**。

### 全部键（一般不用动）

| 键 | 默认 | 说明 |
|---|---|---|
| `enabled` | `yes` | 总开关，`no` = 一个钩子都不下 |
| `dry_run` | `no` | `yes` = 只写日志，不改 tooltip |
| `margin` | `12` | 压到屏幕高度时上下留多少像素 |
| `min_view_height` | `120` | 压完比这还矮就不压了 |
| `wheel_step` | `60` | 滚一格滚多少像素 |
| `wheel_modifier` | `1` | 滚 tooltip 的组合键：`1`=Ctrl `2`=Shift `3`=Alt `0`=不用 |
| `wheel_consume` | `no` | `yes` = 滚 tooltip 时吞掉那格滚轮（镜头更新排在前面，不保证拦得住） |
| `resize_box` | `yes` | 压高度后外框（背景）也一起缩 |
| `screen_height` | `0` | `0` = 自动检测；自动不对就手写 |
| `log_all` | `no` | `yes` = 每个 tooltip 都记一行，排查用 |

改完**重启游戏**生效。

### 出问题怎么查

看 `<插件目录>\logs	ooltip_fit.log`（`--link` 安装时就在工程目录 `logs/`）：

```
hook CreateTooltipWindow 已装（0x114B180）
hook HandleInput         已装（0x114B890）
屏幕（gui 坐标）：2133x1200                                   ← 这条不对就先手写 screen_height
TOOLTIP #12 超出屏幕：文字 1450、可用 1176（屏 2133x1200）-> 压到 1176，藏起 274 px
```

- **没有 `hook … 已装`** → DLL 没加载，检查 `stl plugins` 里是否 enabled
- **有 `超出屏幕` 但画面没变** → 把 `dry_run = yes` 改回 `no`
- **`屏幕（gui 坐标）` 明显不对**（比如几百）→ 手写 `screen_height`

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
| 4.6.2 | `0x6B12A621` | 0x114B180 | 0x114B890 | 未实测（地址/偏移已核） |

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
