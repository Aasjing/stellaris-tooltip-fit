// 把 tooltip 行数上限从 70 提到 N（默认关闭，配置 line_cap 打开）。
// 原理和代价见 docs/LIFT_LINE_CAP.md；补丁表由 tools/patch_line_cap.py 生成。
//
// 两条约束（都是踩出来的）：
//   1. 栈帧 delta 必须是 16 的倍数，否则 rsp 歪 8 字节，函数里的 movaps 直接 #GP
//   2. 不要用 C 函数钩排版函数：它的栈参数比看起来多，转发容易喂垃圾参数 -> 文本错乱
//      所以这里只做「静态立即数补丁」，不挂钩子
#include <windows.h>

#include <cstdint>
#include <cstring>

#include "anchors.h"
#include "line_cap_patches.h"
#include "log.h"
#include "util.h"

namespace ttf {

namespace {

bool page_writable(std::uint64_t address, std::size_t size) {
  DWORD old = 0;
  return VirtualProtect(reinterpret_cast<void*>(address), size, PAGE_EXECUTE_READWRITE, &old) != 0;
}

bool write_bytes(std::uintptr_t address, const std::uint8_t* bytes, std::size_t size) {
  if (!page_writable(address, size)) return false;
  std::memcpy(reinterpret_cast<void*>(address), bytes, size);
  FlushInstructionCache(GetCurrentProcess(), reinterpret_cast<void*>(address), size);
  return true;
}

// 先校验全部原始字节，一个不对就一处都不改
bool apply_static_patches(std::uint64_t base) {
  for (const BytePatch& patch : kLineCapPatches) {
    const auto* address = reinterpret_cast<const std::uint8_t*>(static_cast<std::uintptr_t>(base) + patch.rva);
    if (std::memcmp(address, patch.original, patch.size) != 0) {
      log_error("行数上限补丁 0x%X 原始字节对不上（期望 %02X%02X%02X%02X），整组放弃", patch.rva,
                patch.original[0], patch.original[1], patch.original[2], patch.original[3]);
      return false;
    }
  }
  int applied = 0;
  for (const BytePatch& patch : kLineCapPatches) {
    if (!write_bytes(static_cast<std::uintptr_t>(base) + patch.rva, patch.patched, patch.size)) {
      log_error("行数上限补丁 0x%X 页不可写，整组放弃", patch.rva);
      return false;
    }
    ++applied;
  }
  log_info("行数上限：栈帧/数组扩容 %d 处已生效", applied);
  return true;
}

}  // namespace

void line_cap_install() {
  // 0 = 关；1 = 只扩容（上限仍 70，验证补丁是否安全）；2 = 扩容 + 把上限改成 127
  const int mode = config().line_cap;
  if (mode <= 0) return;
  if (kLineCapSite == 0) {
    log_warn("line_cap=%d 但补丁表是空的：先跑 tools/patch_line_cap.py 生成", mode);
    return;
  }
  const std::uint64_t base = runtime_base();
  if (!apply_static_patches(base)) return;

  if (mode <= 1) {
    log_info("行数上限：只做了扩容（上限仍是 %d）", kLineCapOld);
    return;
  }
  const std::uint8_t cap = kLineCapNew;
  if (!write_bytes(static_cast<std::uintptr_t>(base) + kLineCapSite, &cap, 1)) {
    log_error("行数上限切换点 0x%X 页不可写", kLineCapSite);
    return;
  }
  log_info("行数上限：%d -> %d 已生效（静态改立即数，不挂钩子）", kLineCapOld, kLineCapNew);
}

}  // namespace ttf
