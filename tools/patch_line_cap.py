"""生成「把 tooltip 行数上限从 70 提到 N」的补丁表（静态部分）+ 上限切换点。

原理见 docs/LIFT_LINE_CAP.md。分两半：

  * **静态补丁**（本脚本生成）：给 4 个「自己带栈帧」的宿主函数
    （0x1E296F0 / 0x1E29930 / 0x1E2B570 / 0x1E2B7E0）扩容——帧、清零长度、栈上引用、
    数组 B 的基址、以及 0x1E2B7E0 会被压掉的 3 个 spill 槽。
    这些补丁**只扩容、不改行为**：上限还是 70 时它们完全等价于原样，所以可以单独先上。
  * **上限切换**（DLL 里做）：排版函数 0x1E25E20 里 `cmp [rbx+0x3c], 0x46` 那一个字节，
    只在调用者属于上面 4 个宿主时临时改成 N，返回前改回 70。
    0x1E2AC3C 没有自己的帧（父帧里的分裂块），不在名单里，永远走 70 —— 一个字节都不碰它。

用法:
    python tools/patch_line_cap.py                # 生成 src/line_cap_patches.h 并打印计划
    python tools/patch_line_cap.py --cap 71       # 只多一行（用来验证补丁机制是否安全）
    python tools/patch_line_cap.py --dry-run      # 只打印

校验（任何一条不过 -> 整组拒绝，输出空表）：
  * cap 指令必须是 `cmp dword ptr [rbx+0x3c], 0x46`
  * 两个数组写指令必须是 [rbx + rcx*4 + 0x40] / [rbx + rcx*4 + 0x15C]
  * 每个宿主的帧、清零长度、结构体位置必须和已知布局对得上
  * 放大后不许有任何未处理的引用落进被撑大的区间
"""
import argparse
import os
import re
import struct
import sys

import capstone

HERE = os.path.dirname(os.path.abspath(__file__))
PLUGIN_DIR = os.path.dirname(HERE)
HEADER = os.path.join(PLUGIN_DIR, "src", "line_cap_patches.h")

EXE_CANDIDATES = [
    os.environ.get("STELLARIS_EXE", ""),
    r"E:\SteamLibrary\steamapps\common\Stellaris\stellaris.exe",
    r"C:\Program Files (x86)\Steam\steamapps\common\Stellaris\stellaris.exe",
    r"D:\SteamLibrary\steamapps\common\Stellaris\stellaris.exe",
]

LAYOUT_RVA = 0x1E25E20     # 排版函数
ARRAY_A = 0x40             # 行 y 数组（相对结构体基址）
ARRAY_B = 0x15C            # 行高数组
ARRAY_COUNT = 71           # (0x15C-0x40)/4
OLD_CAP = 70
OLD_MEMSET = 0x238         # 71 * 2 * 4
SPILL_HEADROOM = 0x20      # 给搬走的 spill 槽留的空间

# (rva, 帧大小, 结构体基址相对 rsp, rbp 相对 rsp, 需要搬走的 spill 槽(rbp 相对))
HOSTS = [
    (0x1E296F0, 0x2E0, 0x60, None, []),
    (0x1E29930, 0x2E0, 0x60, None, []),
    (0x1E2B570, 0x2E0, 0x60, None, []),
    (0x1E2B7E0, 0x370, None, 0x50, [0x350, 0x358, 0x360]),
]
FORWARDERS = {0x1E26600}    # 只把结构体转发下去，自己没有结构体
UNHANDLED = {0x1E2AC3C}     # 父帧里的分裂块：不碰，永远 70 行

sys.path.insert(0, HERE)
import peutil as fui  # noqa: E402


def imm_value(insn):
    for op in insn.operands:
        if op.type == capstone.x86.X86_OP_IMM:
            return op.imm
    return None


def mem_disp(insn, reg):
    out = []
    for op in insn.operands:
        if op.type == capstone.x86.X86_OP_MEM and op.mem.base == reg and op.mem.disp:
            out.append(op.mem.disp)
    return out


class Planner:
    def __init__(self, data, base, sections, pdata):
        self.data, self.base, self.sections, self.pdata = data, base, sections, pdata
        self.patches = []
        self.problems = []

    def insns(self, rva):
        start, end = self.pdata.function(rva)
        if start is None:
            return []
        off = fui.rva_to_off(self.sections, start)
        md = capstone.Cs(capstone.CS_ARCH_X86, capstone.CS_MODE_64)
        md.detail = True
        return list(md.disasm(self.data[off:off + (end - start)], self.base + start))

    def bytes_at(self, rva, size):
        off = fui.rva_to_off(self.sections, rva)
        return self.data[off:off + size]

    def patch(self, insn, field, value, what):
        if field == "disp":
            offset, size = insn.encoding.disp_offset, insn.encoding.disp_size
        else:
            offset, size = insn.encoding.imm_offset, insn.encoding.imm_size
        rva = insn.address - self.base + offset
        if not offset or size not in (1, 2, 4):
            self.problems.append("0x%X: %s 没有可改的 %s" % (insn.address - self.base, insn.op_str, field))
            return
        original = self.bytes_at(rva, size)
        if size == 1:
            new = struct.pack("<b", value if value < 0x80 else value - 0x100)
        elif size == 2:
            new = struct.pack("<H", value)
        else:
            new = struct.pack("<i", value)
        if len(original) != size or len(new) != size:
            self.problems.append("0x%X: 字段大小不对" % rva)
            return
        self.patches.append([rva, original, new, what])


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--cap", type=int, default=127)
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args()
    cap = args.cap
    if not 71 <= cap <= 127:
        raise SystemExit("--cap 只能取 71..127（cmp 用的是 imm8）")

    exe = next((p for p in EXE_CANDIDATES if p and os.path.exists(p)), None)
    if exe is None:
        raise SystemExit("找不到 stellaris.exe：用 $STELLARIS_EXE 指定")
    data, base, ts, sections, pdata_rva, pdata_size = fui.load(exe)
    pdata = fui.Pdata(data, sections, pdata_rva, pdata_size)
    plan = Planner(data, base, sections, pdata)

    slots = cap + 1                      # 收尾行单独占一格
    new_memset = 8 * slots
    grow = new_memset - OLD_MEMSET       # 数组区变长多少
    new_b = ARRAY_A + 4 * slots

    print("exe: %s  build 0x%X" % (exe, ts))
    print("目标 %d 行：数组 %d -> %d 格，清零 0x%X -> 0x%X（+0x%X），数组 B 0x%X -> 0x%X"
          % (cap, ARRAY_COUNT, slots, OLD_MEMSET, new_memset, grow, ARRAY_B, new_b))

    # ---- 排版函数：确认 cap 指令和两处数组写 ----
    cap_site = None
    b_sites = 0
    for insn in plan.insns(LAYOUT_RVA):
        if insn.mnemonic == "cmp" and "0x3c" in insn.op_str and imm_value(insn) == OLD_CAP:
            cap_site = insn.address - base + insn.encoding.imm_offset
        elif insn.mnemonic == "mov" and re.search(r"\[rbx \+ rcx\*4 \+ 0x%x\]" % ARRAY_B, insn.op_str):
            b_sites += 1
            plan.patch(insn, "disp", new_b, "数组 B 基址")
    if cap_site is None:
        plan.problems.append("排版函数里找不到 `cmp [rbx+0x3c], 0x46`")
    if b_sites != 2:
        plan.problems.append("数组 B 的写指令不是 2 处（是 %d）" % b_sites)

    # ---- 覆盖检查：所有调用者都得在名单里 ----
    for site in fui.scan_call_sites(data, sections, base, LAYOUT_RVA):
        caller, _ = pdata.function(site)
        if caller is None or caller in FORWARDERS or caller in UNHANDLED:
            continue
        if caller not in {h[0] for h in HOSTS}:
            plan.problems.append("排版函数还被 0x%X 调用（0x%X），不在名单里" % (caller, site))

    # ---- 布局簇内的数组 B 引用（只认 0x1E25450..0x1E26600 这一段）----
    # 这里的函数都是排版函数自己或它直接调用的 helper，结构体指针明确。
    # 注意：0x2174DCE / 0x1E2AC3C 是父函数的冷块、没有调用者，它们的 r8/rcx 是别的指针，
    # 不能按 0x15C 去改（上一轮就踩了这个坑：文本错乱的另一个来源）。
    CLUSTER_LO, CLUSTER_HI = 0x1E25450, 0x1E26600
    s0 = [s for s in sections if s["name"] == ".text"][0]
    start, stop = s0["rptr"], s0["rptr"] + s0["rsize"] - 4
    needle = struct.pack("<I", ARRAY_B)
    extra_b = 0
    index = start
    while True:
        index = data.find(needle, index, stop)
        if index < 0:
            break
        rva = s0["va"] + (index - start)
        st, _en = pdata.function(rva)
        if st is not None and CLUSTER_LO <= st < CLUSTER_HI:
            modrm, sib = data[index - 2], data[index - 1]
            if (modrm & 0xC0) == 0x80 and (modrm & 0x07) == 0x04 and (sib & 0xC0) == 0x80:
                original = data[index:index + 4]
                if original != struct.pack("<I", new_b):
                    plan.patches.append([rva, original, struct.pack("<i", new_b), "簇内索引 B 基址", 3])
                    extra_b += 1
        index += 1
    print("布局簇内 [reg+reg*4+0x15C] 补丁 %d 处（应为 4：排版函数 2 + helper 2）" % extra_b)
    if extra_b != 4:
        plan.problems.append("簇内索引 B 的处数是 %d，不是预期的 4" % extra_b)

    # B[1] 的固定偏移读法（lea rax,[rcx+0x160]，SIB 扫描抓不到）
    b1_site = 0x1E25704 + 3   # lea rax,[rcx+0x160] 的 disp32 字段
    off_b1 = fui.rva_to_off(sections, b1_site)
    original = data[off_b1:off_b1 + 4]
    if original != struct.pack("<I", 0x160):
        plan.problems.append("B[1] 的 lea 原始字节不是 0x160（实际 %s）" % original.hex())
    else:
        plan.patches.append([b1_site, original, struct.pack("<i", new_b + 4), "簇内 B[1] 固定偏移", 3])

    # ---- 每个宿主 ----
    for host, frame, base_rsp, rbp_off, spills in HOSTS:
        insns = plan.insns(host)
        if not insns:
            plan.problems.append("宿主 0x%X 反汇编不出" % host)
            continue
        extra = SPILL_HEADROOM if spills else 0
        # 关键：帧大小必须保持和原来一样的 16 字节对齐，否则 rsp 歪 8 字节，
        # 函数里 movaps/movdqa 往栈上写 xmm 就会 #GP（实测直接静默崩）
        delta = ((grow + extra + 15) // 16) * 16
        frame_new = frame + delta
        # 结构体数组区在宿主帧里的位置（绝对 rsp 偏移）
        if base_rsp is not None:
            arrays_rsp = base_rsp + ARRAY_A
        else:
            arrays_rsp = rbp_off + 0xA0 + ARRAY_A      # rbp+0xa0 是结构体基址
        arrays_end_new = arrays_rsp + new_memset
        spills_new = {}
        for index, old in enumerate(spills):
            # arrays_end_new 是 rsp 相对；spill 是 rbp 相对，换算一下
            spills_new[old] = arrays_end_new - (rbp_off or 0) + index * 8

        # 帧
        for insn in insns:
            if insn.mnemonic == "sub" and insn.op_str.startswith("rsp, 0x") and imm_value(insn) == frame:
                plan.patch(insn, "imm", frame_new, "宿主 0x%X 帧 0x%X -> 0x%X" % (host, frame, frame_new))
                break
        else:
            plan.problems.append("宿主 0x%X 找不到 `sub rsp, 0x%X`" % (host, frame))
        # 清零长度
        for insn in insns:
            if insn.mnemonic == "mov" and insn.op_str.startswith("r8d, 0x") and imm_value(insn) == OLD_MEMSET:
                plan.patch(insn, "imm", new_memset, "宿主 0x%X 清零长度" % host)
                break
        else:
            plan.problems.append("宿主 0x%X 找不到 `mov r8d, 0x238`" % host)

        # 栈上引用
        for insn in insns:
            for disp in mem_disp(insn, capstone.x86.X86_REG_RSP):
                if disp >= frame:
                    plan.patch(insn, "disp", disp + delta, "宿主 0x%X [rsp+0x%X] -> +0x%X" % (host, disp, disp + delta))
                elif disp == arrays_rsp + ARRAY_B - ARRAY_A:
                    plan.patch(insn, "disp", arrays_rsp + new_b - ARRAY_A, "宿主 0x%X 数组 B 的 lea" % host)
                elif base_rsp is not None and arrays_rsp <= disp < arrays_rsp + OLD_MEMSET:
                    pass  # 结构体内部（header），不动
                elif disp >= arrays_rsp + OLD_MEMSET:
                    plan.problems.append(
                        "宿主 0x%X [rsp+0x%X] 落在结构体后面：放大后会被覆盖，需要先搬走" % (host, disp))
            if rbp_off is not None:
                for disp in mem_disp(insn, capstone.x86.X86_REG_RBP):
                    rsp_equiv = rbp_off + disp
                    if disp in spills_new:
                        plan.patch(insn, "disp", spills_new[disp], "宿主 0x%X spill 0x%X -> 0x%X"
                                   % (host, disp, spills_new[disp]))
                    elif rsp_equiv >= frame:
                        plan.patch(insn, "disp", disp + delta,
                                   "宿主 0x%X [rbp+0x%X] -> +0x%X" % (host, disp, disp + delta))
                    elif arrays_rsp <= rsp_equiv < arrays_rsp + OLD_MEMSET:
                        pass  # 结构体 header
                    elif rsp_equiv >= arrays_rsp + OLD_MEMSET:
                        plan.problems.append(
                            "宿主 0x%X [rbp+0x%X] 落在结构体后面：放大后会被覆盖，需要先搬走" % (host, disp))

    print("\n=== 静态补丁 %d 处 ===" % len(plan.patches))
    for entry in sorted(plan.patches):
        rva, original, new, what = entry[0], entry[1], entry[2], entry[3]
        print("  0x%-7X %-12s -> %-12s %s" % (rva, original.hex(), new.hex(), what))
    print("\n上限切换点：0x%X（0x%02X <-> 0x%02X，由 DLL 按调用者临时切换）"
          % (cap_site or 0, OLD_CAP, cap))

    if plan.problems:
        print("\n!!! 有问题，整组拒绝：")
        for problem in plan.problems:
            print("  - " + problem)
        return 1
    if args.dry_run:
        print("\n（--dry-run：没写头文件）")
        return 0

    out = [
        "// 由 tools/patch_line_cap.py 生成，勿手改。",
        "// 把 tooltip 行数上限从 %d 提到 %d；原理见 docs/LIFT_LINE_CAP.md。" % (OLD_CAP, cap),
        "// 这些补丁只扩容，不改行为：上限仍为 70 时它们等价于原样。",
        "#pragma once",
        "",
        "#include <cstdint>",
        "",
        "namespace ttf {",
        "",
        "constexpr std::uint32_t kLineCapSite = 0x%X;" % (cap_site or 0),
        "constexpr std::uint8_t kLineCapOld = %d;" % OLD_CAP,
        "constexpr std::uint8_t kLineCapNew = %d;" % cap,
        "",
        "// 允许临时提高上限的排版宿主（按返回地址判断）",
        "constexpr std::uint32_t kLiftedHosts[] = {",
    ]
    for host, _f, _b, _r, _s in HOSTS:
        out.append("    0x%X," % host)
    out += ["};", "", "struct BytePatch {", "  std::uint32_t rva;",
            "  std::uint8_t original[4];", "  std::uint8_t patched[4];",
            "  std::uint8_t size;", "  const char* what;", "};", "",
            "constexpr BytePatch kLineCapPatches[] = {"]
    for entry in sorted(plan.patches):
        rva, original, new, what = entry[0], entry[1], entry[2], entry[3]
        if len(original) > 4:
            print("补丁超过 4 字节：0x%X" % rva)
            return 1
        pad_o = list(original) + [0] * (4 - len(original))
        pad_n = list(new) + [0] * (4 - len(new))
        out.append('    {0x%X, {%s}, {%s}, %d, "%s"},'
                   % (rva, ", ".join("0x%02X" % b for b in pad_o),
                      ", ".join("0x%02X" % b for b in pad_n), len(new), what))
    out += ["};", "", "}  // namespace ttf", ""]
    open(HEADER, "w", encoding="utf-8", newline="\n").write("\n".join(out))
    print("\n已写入 %s" % HEADER)
    return 0


if __name__ == "__main__":
    sys.exit(main())
