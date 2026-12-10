# Tooltip Fit 设计 / 逆向笔记

结论先说：**能，dll 注入可以修**。原版不是“算错了位置”，而是**从头到尾没有给 tooltip 设高度上限**，
所以文字比屏幕高的时候只能往屏幕外画。注入点很少——一个函数、三个字段。

以下是 4.5 反编译（`stellaris_4.5_source.cpp`）+ 4.6.2 真实 exe（build `0x6B12A621`）两边的证据。

## 1. 原版为什么顶出屏幕

tooltip 是每帧按需新建的窗口：`CTooltipManager::CreateTooltipWindow` 里

```
CTooltipWindow::CTooltipWindow(...)                     // 造窗口
CTooltipWindow::Show(text)                              // 塞文字、按文字大小定死窗口尺寸
容器->SetSize(测得宽 + padX, 测得高 + padY, true)
```

`Show` 里（4.5 源码第 5150214 行，4.6.1 被内联进 `CreateTooltipWindow`）：

```c
尺寸 = textBox->GetActualRequiredSize();   // 按 maxWidth 折行后的“真实文字尺寸”
textBox->SetMaxHeight(尺寸高);              // ← 上限 = 真实高度，等于没上限
container->SetSize({尺寸宽 + padX, 尺寸高 + padY}, true);
```

`CTooltipWindow::CalcTooltipPositionAndSetOffset`（4.5 第 5150381 行）只夹**位置**：

```c
if (屏幕宽 < 窗口宽 + x)  x = 屏幕宽 - 窗口宽;
if (屏幕高 < 窗口高 + y)  y = y + 2*offset - 窗口高;   // 想翻到鼠标上方
if (y < 0) y = 0;                                     // ← 夹完就贴顶，下半截照样在屏幕外
```

所以 tooltip 比屏幕高时，最后是「贴着屏幕上沿、从屏幕底下漏出去」。
文字的折行宽度还被 gui 定义焊死了：`interface/core.gui` 里 `ToolTipWindow` 的
`instantTextBoxType { font = "cg_16b"  borderSize = {35,15}  maxWidth = 500 }`——
500 px 宽，多行文字的条目一多，高度就线性涨。

`CInstantTextObject::Render` 里本来就有裁剪和滚动两套机制，只是 tooltip 的 gui 定义没启用：

```c
origin.y = 位置.y + scroll;                 // scroll 是 float 字段（4.6.2: +0x204）
if (clip_flag) { ...SetScissorRectangle(...); }   // clip_flag（4.6.2: +0x208）
```

于是修法就是：**把高度上限压到屏幕内 + 打开裁剪 + 用滚轮改 scroll**。

## 2. 钩了什么

| 钩子 | 作用 |
|---|---|
| `CTooltipManager::CreateTooltipWindow`（post） | 拿到新建的 `CTooltipWindow*`：量一下高度，超出就压 `maxHeight`、开 `clip`、`scroll` 归零，并记住这个窗口 |
| `CTooltipManager::HandleInput`（pre） | 每帧扫输入事件里的滚轮（鼠标事件 `type==0 && button==6`，增量在 `+0x54`），把 `scroll` 推进/回退 |

窗口是谁、还活着没有：`CTooltipManager` 的窗口是个栈（`+0x40` 数组、`+0x4C` 计数），
栈顶就是当前生效的那个；每帧比一下指针，不是栈顶就把状态丢掉，**绝不碰已释放的窗口**。

屏幕尺寸走引擎**自己夹 tooltip 时用的那条链**（`CTooltipWindow::CalcTooltipPositionAndSetOffset`
0x114A840 在 `0x114A991` 读的就是它）：

```
g_CurrentIdler(+0x335A3D0) → [+0xF0] CGui → [+0x108] → [+0x30] = 一对 int（宽, 高）
```

实测 2560x1440 屏幕、`gui_scale = 1.2` 时读到 **2133x1200**，和 `settings.txt` 里的
`size=2560x1440 / gui_scale=1.2` 完全对得上 —— 这就是 gui 坐标空间，也就是 tooltip 尺寸的单位。

> 踩过的坑：先按 `CTooltipManager::Update` 序言里的 `[+0x84] float × [+0x358] float` 算，
> 那是**鼠标倾向**用的另一个量，读出来每帧都不一样（1695x1026、488x440…），害得 tooltip 被压得只剩 416px。

`g_CurrentIdler` 的地址不是写死的：插件在安装时从 `Update` 序言里那条
`mov rax,[rip+disp32]`（`48 8B 05`）现算，游戏更新也不会错位。
数值不像屏幕（比如 < 320×240）就退回 `GetClientRect`，再不行就什么都不做——
**宁可不动，也不按错的值乱压**。

## 3. 4.6.2（build `0x6B12A621`）地址表

`tools/locate.py` 每次都能从 exe 重新算出来并核对（当前全部对上）：

| 用途 | RVA | 定位依据 |
|---|---|---|
| `CTooltipManager::CreateTooltipWindow` | **0x114B180** | 唯一引用字符串 `ToolTipConceptWindow` 的函数 |
| `CTooltipManager::HandleInput` | **0x114B890** | `Update` 里第一个遍历事件链表（`+0x128` 起、`+0xE8` 走 next、`+0xD8` 是类型）的调用 |
| `CTooltipManager::Update` | 0x114C080 | 调用 `CreateTooltipWindow` 两次，且序言是 `[idler+0xF0] → [+0x108]` |
| `g_CurrentIdler` | 0x335A3D0 | `Update` 序言 `48 8B 05` 的目标（运行期现算） |
| `CInstantTextBox::SetMaxHeight` | 0x1DD4720 | 写 `[rax+0x1C4]` 和 `[rcx+0x124]` 的小函数（不 hook，用来认偏移） |
| `CInstantTextObject::Render` | 0x1E52924 | 含 `addss xmm0,[rcx+0x204]` 与 `cmp byte ptr [r15+0x208],0`（不 hook，用来核对） |

## 4. 结构偏移（4.6.2，逐条有反汇编依据）

`CTooltipWindow`

| 偏移 | 是什么 | 依据 |
|---|---|---|
| +0x10 | 外框 `CContainerWindow*` | `mov rcx,[rbx+0x10]; call [rax+0x138]`（SetSize） |
| +0xF0 | 文字框 `CInstantTextBox*` | `mov rcx,[rbx+0xF0]` → `call SetMaxHeight` |
| +0xAC / +0xB0 | 外框宽 / 高比文字多出来的部分 | `mov eax,[rbx+0xAC]; add [rbp+0xA40],eax`（宽），`[rbx+0xB0]`（高） |
| +0xFC | 已锁定 | `HandleInput` 里 `cmp byte ptr [rax+0xFC],0` |
| +0x100 | 文字含 concept | `[textobj+0x22C] != 0` 的结果写进来 |

`CInstantTextBox`：+0x124 `maxHeight`（int）、+0x128 `CInstantTextObject*`

`CInstantTextObject`

| 偏移 | 是什么 | 依据 |
|---|---|---|
| +0x1A8 / +0x1AC | 位置 x / y | `SetMaxHeight` 里算滚动条位置时读它们 |
| +0x1B8 / +0x1BC | 文字留白 w / h | Render 里做裁剪矩形用 |
| +0x1C0 / +0x1C4 | maxWidth / maxHeight | `Render`、`SetMaxHeight` |
| +0x1E8 | 字体 `CBitmapFont*` | Render 里 `mov rcx,[r15+0x1E8]` |
| +0x204 | 滚动量（float） | `Render`：`addss xmm0,[rcx+0x204]` → 加进渲染原点；构造时置 0 |
| +0x208 | 裁剪开关（byte） | `Render`：`cmp byte ptr [r15+0x208],0` 才走 SetScissorRectangle |

`CTooltipManager`：+0x40 窗口数组、+0x4C 计数

`CInputEvent`：+0xD8 类型（0 鼠标 / 1 键盘）、+0xE8 next；鼠标在 +0x38（+0x3C button、+0x54 滚轮 float）

`CContainerWindow` 的虚表槽：`GetSize` **+0x130**、`SetPosition` **+0x30**（都在
`CalcTooltipPositionAndSetOffset` 里）、`SetSize` **+0x138**（`Show` 里）。v0.1 只用来看/不调。

另外实测：tooltip 外框会**跟着文字框缩**（压完 maxHeight 后外框自己就变矮了），
所以 v0.1 不用调 `SetSize`，外框照样在屏幕内。`win+0xB0`（外框留白）在实际 tooltip 上是 0。

> 注意：这些偏移是 **Windows 4.6.2** 的。同一个字段在 4.5 Linux 里普遍小 8 字节左右
> （比如文字对象 maxWidth 4.5 是 +0x1B8、4.6.2 是 +0x1C0；`hasConcept` 4.5 +0x224、4.6.2 +0x22C）。
> 所以换版本一定要跑 `python tools/locate.py` 对一遍，别照抄。

## 4.5 引擎的 tooltip 天花板：1450px / ~70 行

实测（4.6.1，2560x1440、gui_scale 1.2 → gui 空间 2133x1200）：

| 素材 | 塞进去的文本 | 引擎量出来的高度 | 滚到底之后 |
|---|---|---|---|
| 600 行国家静态修正 | 600 行 | **1450** | 到 ~第 70 行就没字了 |
| 150 行科技长描述 | 4649 字节 / 150 行 | **1450** | 到第 70 行就没字了 |

排掉的可能：

- **不是文本被截断**。hexdump 文字对象：`+0x168` 堆指针、`+0x178` size=4649、`+0x180` cap=4655，
  150 行的字符串完整躺在对象里。
- **不是 `maxHeight` 掐的**。钩 `CInstantTextBox::ChangeString`，在 `CreateTooltipWindow` 里那次
  调用之前把 box/textobj 的 `maxHeight` 抬到 100000，高度照样 1450。
- **不是我们裁的**。1450 是创建 tooltip 那一刻引擎自己量出来的，我们之后才改成 1176。
- **排布真的只排到 70 行**。把滚动范围故意放大到 3 倍往下滚，第 70 行之后是空白。

所以这是引擎侧的一个硬天花板（每次都是 1450，看起来跟 1440 的物理高度有亲缘关系，但没找到常量）。
它对**所有** tooltip 生效，包括原版——这就是「原版 tooltip 内容太多、显示不全」的根因：
1450 比屏幕（gui 1200）高 250px，1080p 屏幕上高得更多。

### 70 行的来源：排版对象里的内联数组装不下更多

一路挖到真排版函数 `0x1E25E20`（`CInstantTextObject` 的测量/渲染都走它），里面有这段：

```
0x1E25F60  cmp  dword ptr [rbx + 0x3c], 0x46   ; 已经排了多少行？>= 70
0x1E25F64  jge  0x1E264CE                       ; 是 -> 收尾，剩下的字符一行都不排
...
0x1E26493  mov  dword ptr [rbx + rcx*4 + 0x40],  eax   ; 行 y 坐标写进内联数组 A
0x1E2649E  mov  dword ptr [rbx + rcx*4 + 0x15C], eax   ; 行高度写进内联数组 B
0x1E264A8  inc  dword ptr [rbx + 0x3c]                  ; 行数 +1
```

`0x46` = **70** 就是那堵墙。但**改不动**：数组是内联在排版对象里的定长数组，A 从 `+0x40` 起、
B 从 `+0x15C` 起，(0x15C−0x40)/4 = **71 格**；循环最多写 70 行，循环结束后再补 1 行收尾，
正好用满 71 格。把 70 改大，越界写的就是 `obj+0x15C` 之后的内存（B 数组/别的成员）→ 画面错乱或直接崩。

也就是说 **70 行是这套文本排版的容量上限**，原版 tooltip 一样受它约束。要突破只有两条路，
都不划算：把 tooltip 拆成多个窗口首尾拼接，或者改引擎的数据结构/分配大小（每次更新重做）。

插件能做的就是把引擎给的这段（≤70 行、≤1450px）塞进屏幕 + 滚动；不存在
「原版能显示 150 行、我们只能 70 行」的情况。

## 5. v0.1 做到哪、没做什么

做了：压高度（`box+0x124`、`textobj+0x1C4`）、开裁剪（`textobj+0x208`）、滚轮滚（`textobj+0x204`）。

**没做（已知限制）**：

1. **外框没跟着缩**。`container->SetSize` 没调，所以被压过的 tooltip 背景仍然按原高度画，
   会一直画到屏幕外（看不见下边框）。文字被裁在屏幕内，功能上没问题，只是难看一点。
   v0.2 用 `SetSize`（vtable +0x138）修；宽度要靠 `GetSize`（槽位先猜 +0x130，运行时用
   「算出来的高度 == 读到的高度」自校验，对不上就不调），没写进 v0.1 是因为测不了。
2. **宽度没动**。把 `maxWidth` 从 500 放宽能减少折行，但改完得重新测量（`GetActualRequiredSize`
   在 4.6.1 被内联进 `CreateTooltipWindow`，没有独立函数可调），所以先没碰。
3. **字体没缩**。缩字体能“全都看得见”，但 3000 px 的内容压进 1000 px 屏幕要缩到 1/3，不清楚。
4. 只在 `HandleInput` 里读滚轮、不吃事件，所以滚轮在底层控件上照常生效（列表照样能滚）。

## 6. 实测到哪一步（4.6.1 / 4.6.2）

4.6.1 对着真实 exe 跑过三次启动；4.6.2 也启动游戏跑过一次，日志坐实了这些：

```
plugin tooltip-fit: loaded               ← 启动器那边也认
hook CreateTooltipWindow 已装（0x114B180）
hook HandleInput         已装（0x114B890）
HandleInput 第 1 帧已跑起来（屏幕 2560x1440）   ← 钩子真在跑，屏幕尺寸链也读对了
```

**还没验证的是“看起来对不对”**：压制后的裁剪、滚轮滚动要人真的把鼠标放上去看。
下面的日志格式就是它该长的样子：

```
logs\tooltip_fit.log
  g_CurrentIdler = +0x335A3D0
  屏幕（gui 坐标）：2133x1200            ← 这条不对就说明屏幕尺寸那条链读错了，先在 ini 里写 screen_height
  hook CreateTooltipWindow 已装（0x114B180）
  hook HandleInput 已装（0x114B890）
  TOOLTIP #12 超出屏幕：文字 1782、可用 1056（屏 1920x1080）-> 压到 1041，藏起 741 px
  TOOLTIP 滚动 60 / 741 px（内容 1782，窗口 1041）
```

日志里出现 `TOOLTIP #… 超出屏幕` 就说明量到了；滚轮有反应说明 `+0x204` 这个字段没错位。
