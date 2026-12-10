"""游戏更新后重新定位 tooltip_fit 的锚点。

插件是按 exe 里的硬地址打钩子的，游戏一更新地址就全变；本脚本用唯一字符串 + 调用形状
重新定位，并把结果和 src/anchors.h 里的常量对一遍。

用法:
    python tools/locate.py                     # 只打印
    python tools/locate.py --exe "…\\stellaris.exe"
    python tools/locate.py --apply             # 写回 src/anchors.h 和 stl-plugin.json 的时间戳

定位依据:
  1. "ToolTipConceptWindow" 的唯一引用者 -> CTooltipManager::CreateTooltipWindow
  2. 调用 CreateTooltipWindow 两次、且序言里 `mov rax,[rip+..]; mov rdx,[rax+0xf0];
     mov rbx,[rdx+0x108]` -> CTooltipManager::Update；顺带得到 g_CurrentIdler 的地址
  3. Update 里第一个遍历输入事件链表的调用 -> CTooltipManager::HandleInput
     （判据：读 g_CurrentIdler+0x128，按 +0xE8 走 next，比较 +0xD8 的事件类型）
  4. 从 CreateTooltipWindow 的调用里认出 CInstantTextBox::SetMaxHeight（小函数，
     同时写 [rcx+0x124] 和 [rax+0x1C4]），由它的前一条指令得出 CTooltipWindow 里
     文字框的偏移；由它后面两个 add 得出外框留白
  5. CInstantTextObject::Render：扫 `addss xmm,[reg+disp]`，要求同函数里还有
     `cmp byte [reg+disp2],0`、字体 `[+0x1E8]`、文本 `[+0x168]/[+0x178]`，
     由这两条指令读出 text::kScroll / text::kClip（不要用旧地址反查）
"""
import json
import os
import re
import struct
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
PLUGIN_DIR = os.path.dirname(HERE)
sys.path.insert(0, HERE)
import peutil as fui  # noqa: E402

COMMON_EXE_PATHS = [
    r"E:\SteamLibrary\steamapps\common\Stellaris\stellaris.exe",
    r"C:\Program Files (x86)\Steam\steamapps\common\Stellaris\stellaris.exe",
    r"D:\SteamLibrary\steamapps\common\Stellaris\stellaris.exe",
    r"F:\SteamLibrary\steamapps\common\Stellaris\stellaris.exe",
]


def exe_path():
    for i, arg in enumerate(sys.argv):
        if arg == "--exe" and i + 1 < len(sys.argv):
            return sys.argv[i + 1]
        if arg.startswith("--exe="):
            return arg.split("=", 1)[1]
    env = os.environ.get("STELLARIS_EXE")
    if env:
        return env
    for candidate in COMMON_EXE_PATHS:
        if os.path.exists(candidate):
            return candidate
    return COMMON_EXE_PATHS[0]


EXE = exe_path()
if not os.path.exists(EXE):
    print("找不到 stellaris.exe: %s" % EXE)
    print("用 --exe <路径> 或环境变量 STELLARIS_EXE 指定。")
    sys.exit(1)

data, base, stamp, sections, pdata_rva, pdata_size = fui.load(EXE)
pdata = fui.Pdata(data, sections, pdata_rva, pdata_size)


def function_of(rva):
    start, end = pdata.function(rva)
    return (start, end) if start is not None else (None, None)


def disasm(rva):
    start, end = function_of(rva)
    if start is None:
        return []
    return list(fui.disasm_function(data, sections, base, start, end))


def callers(target_rva):
    out = []
    for site in fui.scan_call_sites(data, sections, base, target_rva):
        start, _end = function_of(site)
        if start is not None and start not in out:
            out.append(start)
    return out


def rip_global(rva, size=0x80):
    """函数序言里的 `mov rax,[rip+disp32]`（48 8B 05）-> 目标 RVA"""
    offset = fui.rva_to_off(sections, rva)
    if offset is None:
        return None
    code = data[offset:offset + size]
    for i in range(min(len(code), size) - 7):
        if code[i] == 0x48 and code[i + 1] == 0x8B and code[i + 2] == 0x05:
            disp = struct.unpack_from("<i", code, i + 3)[0]
            return rva + i + 7 + disp
    return None


def find_create_tooltip_window():
    va = fui.find_string_va(data, sections, base, b"ToolTipConceptWindow")
    if va is None:
        return None
    hits = fui.scan_rip_refs(data, sections, base, {va})
    for ref in hits.get(va, []):
        start, _end = function_of(ref - base)
        if start is not None:
            return start
    return None


def find_update(create_rva):
    best = None
    for candidate in callers(create_rva):
        ins = disasm(candidate)
        calls = [i for i in ins if i["mnem"] == "call" and i["imm"] and (i["imm"] - base) == create_rva]
        if len(calls) < 2:
            continue
        ops = [i["op"] for i in ins[:24]]
        # 序言：*g_CurrentIdler -> +0xF0 -> +0x108
        if any("+ 0xf0]" in op for op in ops) and any("+ 0x108]" in op for op in ops):
            best = candidate
            break
        if best is None:
            best = candidate
    return best


def find_handle_input(update_rva):
    ins = disasm(update_rva)
    for insn in ins:
        if insn["mnem"] != "call" or not insn["imm"]:
            continue
        target = insn["imm"] - base
        body = disasm(target)
        if not body:
            continue
        ops = [i["op"] for i in body]
        if any("+ 0x128]" in op for op in ops) and any("+ 0xe8]" in op for op in ops) and any(
            "dword ptr [r" in op and "+ 0xd8]" in op for op in ops
        ):
            return target
    return None


def find_set_max_height(create_rva, update_rva):
    """CreateTooltipWindow 里调到的那个“同时写 [rcx+0x124] 和 [rax+0x1C4]”的小函数"""
    for target in {insn["imm"] - base for insn in disasm(create_rva) if insn["mnem"] == "call" and insn["imm"]}:
        body = disasm(target)
        if not body or len(body) > 40:
            continue
        ops = [i["op"] for i in body]
        if any(re.match(r"dword ptr \[r\w+ \+ 0x124\], edx", op) for op in ops) and any(
            re.match(r"dword ptr \[r\w+ \+ 0x1[0-9a-f]{2}\], edx", op) for op in ops
        ):
            return target
    return None


def offsets_from_set_max_height(rva):
    """-> (文字框里 textobject 的偏移, 文字框的 maxHeight 偏移, textobject 的 maxHeight 偏移)

    CInstantTextBox::SetMaxHeight 的样子（4.6.1）：
        rax = [rcx+0x128]        // textobject
        [rax+0x1C4] = edx
        [rcx+0x124] = edx
    """
    text_obj = box_off = text_off = None
    for insn in disasm(rva):
        if text_obj is None:
            m = re.match(r"rax, qword ptr \[rcx \+ (0x[0-9a-f]+)\]", insn["op"])
            if m:
                text_obj = int(m.group(1), 16)
            continue
        m = re.match(r"dword ptr \[rax \+ (0x[0-9a-f]+)\], edx", insn["op"])
        if m and text_off is None:
            text_off = int(m.group(1), 16)
            continue
        m = re.match(r"dword ptr \[rcx \+ (0x[0-9a-f]+)\], edx", insn["op"])
        if m:
            box_off = int(m.group(1), 16)
            break
    return text_obj, box_off, text_off


def offsets_from_create(create_rva, set_max_height_rva):
    """文字框偏移 / 外框留白 / 容器 SetSize 的 vtable 槽"""
    ins = disasm(create_rva)
    text_box = pad_x = pad_y = None
    set_size_slot = None
    for index, insn in enumerate(ins):
        if not (insn["mnem"] == "call" and insn["imm"] and (insn["imm"] - base) == set_max_height_rva):
            continue
        for back in reversed(ins[:index]):
            m = re.match(r"rcx, qword ptr \[r\w+ \+ (0x[0-9a-f]+)\]", back["op"])
            if m:
                text_box = int(m.group(1), 16)
                break
        # 之后先读 CTooltipWindow 里两个 int（外框宽/高比文字多出来的部分），再 add 到尺寸上
        pads = []
        pending = None
        for after in ins[index + 1:index + 24]:
            m = re.match(r"eax, dword ptr \[r\w+ \+ (0x[0-9a-f]+)\]", after["op"])
            if after["mnem"] == "mov" and m:
                pending = int(m.group(1), 16)
                continue
            if after["mnem"] == "add" and "dword ptr [rbp" in after["op"] and pending is not None:
                pads.append(pending)
                pending = None
                continue
            if len(pads) >= 2 and after["mnem"] == "call" and not after["imm"]:
                m2 = re.search(r"\[r\w+ \+ (0x[0-9a-f]+)\]", after["op"])
                if m2:
                    set_size_slot = int(m2.group(1), 16)
                break
        if len(pads) == 2:
            pad_x, pad_y = pads[0], pads[1]
        break
    return text_box, pad_x, pad_y, set_size_slot


def find_render():
    """定位 CInstantTextObject::Render，并读出 text::kScroll / text::kClip。

    不能拿 src/anchors.h 里上一次的 text_render 当地址用 —— 游戏更新后那个地址
    指向的是别的函数，会把无关的 `[+0x50]` 误认成 kClip。这里按函数特征找：

      - 有一条 `addss xmm?, dword ptr [reg + kScroll]`
      - 同函数里有一条 `cmp byte ptr [reg + kClip], 0`
      - 还读字体指针 `[reg+0x1E8]` 与文本 std::string `[reg+0x168]/[reg+0x178]`

    返回 (函数起点 RVA, scroll 偏移, clip 偏移)；找不到返回 (None, None, None)。
    """
    candidates = []
    for s in sections:
        if not s["exec"]:
            continue
        blob = data[s["rptr"]:s["rptr"] + s["rsize"]]
        for i in range(len(blob) - 8):
            if blob[i] != 0xF3 or blob[i + 1] != 0x0F or blob[i + 2] != 0x58:
                continue
            modrm = blob[i + 3]
            if (modrm & 0xC0) != 0x80 or (modrm & 7) in (4, 5):
                continue
            candidates.append((base + s["va"] + i, struct.unpack_from("<I", blob, i + 4)[0]))

    for site, scroll in candidates:
        start, end = function_of(site - base)
        if start is None or end - start > 0x800:
            continue
        clip = None
        has_font = has_string = False
        for insn in disasm(start):
            if insn["mnem"] == "cmp" and clip is None:
                m = re.match(r"byte ptr \[r\w+ \+ (0x[0-9a-f]+)\], 0$", insn["op"])
                if m:
                    clip = int(m.group(1), 16)
            if "+ 0x1e8]" in insn["op"]:
                has_font = True
            if "+ 0x168]" in insn["op"] or "+ 0x178]" in insn["op"]:
                has_string = True
        if clip is not None and has_font and has_string:
            return start, scroll, clip
    return None, None, None


def main():
    apply = "--apply" in sys.argv
    print("exe: %s" % EXE)
    print("build timestamp: 0x%X" % stamp)

    header_path = os.path.join(PLUGIN_DIR, "src", "anchors.h")
    header = open(header_path, encoding="utf-8").read()

    def current(name, namespace=None):
        region = header
        if namespace:
            m = re.search(r"namespace " + namespace + r" \{(.*?)\n\}  // namespace " + namespace, header, re.S)
            if m:
                region = m.group(1)
        m = re.search(name + r" = (0x[0-9A-Fa-f]+)", region)
        return int(m.group(1), 16) if m else 0

    create = find_create_tooltip_window()
    if create is None:
        print("! 找不到 CreateTooltipWindow（字符串 ToolTipConceptWindow 没被引用？）")
        return 1
    update = find_update(create)
    if update is None:
        print("! 找不到 Update（没有函数调用 CreateTooltipWindow 两次）")
        return 1
    inputs = find_handle_input(update)
    idler = rip_global(update)
    set_max_height = find_set_max_height(create, update)
    text_obj_off = box_max_h = text_max_h = None
    text_box = pad_x = pad_y = set_size = None
    if set_max_height is not None:
        text_obj_off, box_max_h, text_max_h = offsets_from_set_max_height(set_max_height)
        text_box, pad_x, pad_y, set_size = offsets_from_create(create, set_max_height)

    render_rva, scroll_off, clip_off = find_render()

    def line(label, old, new, fmt="0x%X"):
        if new is None:
            print("  %-28s %s -> ?" % (label, (fmt % old) if old else "?"))
            return
        mark = "  " if old == new else " <- 变了"
        print("  %-28s %s -> %s%s" % (label, (fmt % old) if old else "?", fmt % new, mark))

    print("\n=== 定位结果 ===")
    line("CreateTooltipWindow", current("create_tooltip_window"), create)
    line("HandleInput", current("handle_input"), inputs)
    line("Update", current("update"), update)
    line("g_CurrentIdler", current("global_current_idler_fallback"), idler)
    line("CInstantTextBox::SetMaxHeight", current("text_box_set_max_height"), set_max_height)
    line("CInstantTextObject::Render", current("text_render"), render_rva)

    print("\n=== 结构偏移（从反汇编里读的）===")
    line("win::kTextBox", current("kTextBox", "win"), text_box)
    line("win::kPadX", current("kPadX", "win"), pad_x)
    line("win::kPadY", current("kPadY", "win"), pad_y)
    line("box::kTextObject", current("kTextObject", "box"), text_obj_off)
    line("box::kMaxHeight", current("kMaxHeight", "box"), box_max_h)
    line("text::kMaxHeight", current("kMaxHeight", "text"), text_max_h)
    line("text::kScroll", current("kScroll", "text"), scroll_off)
    line("text::kClip", current("kClip", "text"), clip_off)
    print("  %-28s %s（v0.2 调容器大小用，先只打印）" % ("container SetSize 槽",
                                                  ("0x%X" % set_size) if set_size else "?"))

    if not apply:
        print("\n（加 --apply 会把这些写回 src/anchors.h 并更新 stl-plugin.json 的时间戳）")
        return 0

    text = header
    text = re.sub(r"(create_tooltip_window = )0x[0-9A-Fa-f]+", r"\g<1>0x%X" % create, text)
    if inputs:
        text = re.sub(r"(handle_input = )0x[0-9A-Fa-f]+", r"\g<1>0x%X" % inputs, text)
    text = re.sub(r"(update = )0x[0-9A-Fa-f]+", r"\g<1>0x%X" % update, text)
    if idler:
        text = re.sub(r"(global_current_idler_fallback = )0x[0-9A-Fa-f]+", r"\g<1>0x%X" % idler, text)
    if set_max_height:
        text = re.sub(r"(text_box_set_max_height = )0x[0-9A-Fa-f]+", r"\g<1>0x%X" % set_max_height, text)
    if render_rva:
        text = re.sub(r"(text_render = )0x[0-9A-Fa-f]+", r"\g<1>0x%X" % render_rva, text)
    for name, namespace, value in (("kTextBox", "win", text_box), ("kPadX", "win", pad_x),
                                   ("kPadY", "win", pad_y), ("kTextObject", "box", text_obj_off),
                                   ("kScroll", "text", scroll_off), ("kClip", "text", clip_off)):
        if not value:
            continue
        match = re.search(r"namespace " + namespace + r" \{(.*?)\n\}  // namespace " + namespace, text, re.S)
        if not match:
            continue
        block = re.sub(r"(" + name + r" = )0x[0-9A-Fa-f]+", r"\g<1>0x%X" % value, match.group(1))
        text = text[:match.start(1)] + block + text[match.end(1):]
    open(header_path, "w", encoding="utf-8", newline="\n").write(text)
    print("  已更新 src/anchors.h")

    manifest_path = os.path.join(PLUGIN_DIR, "stl-plugin.json")
    manifest = open(manifest_path, encoding="utf-8").read()
    manifest = re.sub(r'"exe_timestamps": \[[^\]]*\]', '"exe_timestamps": ["0x%X"]' % stamp, manifest)
    open(manifest_path, "w", encoding="utf-8", newline="\n").write(manifest)
    print('  已更新 stl-plugin.json exe_timestamps = ["0x%X"]' % stamp)
    return 0


sys.exit(main())
