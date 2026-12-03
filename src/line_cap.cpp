// 把 tooltip 行数上限从 70 提到 N（默认关闭，配置 line_cap 打开）。
// 原理和代价见 docs/LIFT_LINE_CAP.md；补丁表由 tools/patch_line_cap.py 生成。
#include <windows.h>

#include <cstdint>
#include <cstring>

#include "anchors.h"
#include "hook.h"
#include "line_cap_patches.h"
#include "log.h"
#include "util.h"

namespace ttf {

namespace {

bool page_writable(std::uint64_t address, std::size_t size) {
  DWORD old = 0;
  return VirtualProtect(reinterpret_cast<void*>(address), size, PAGE_EXECUTE_READWRITE, &old) != 0;
}

// 先校验全部原始字节，一个不对就一处都不改
bool apply_static_patches(std::uint64_t base) {
  for (const BytePatch& patch : kLineCapPatches) {
    const auto* address = reinterpret_cast<const std::uint8_t*>(static_cast<std::uintptr_t>(base) + patch.rva);
    if (std::memcmp(address, patch.original, patch.size) != 0) {
      log_error("行数上限补丁 0x%X 原始字节对不上（期望 %02X%02X%02X%02X），整组放弃",
                patch.rva, patch.original[0], patch.original[1], patch.original[2], patch.original[3]);
      return false;
    }
  }
  int applied = 0;
  for (const BytePatch& patch : kLineCapPatches) {
    auto* address = reinterpret_cast<std::uint8_t*>(static_cast<std::uintptr_t>(base) + patch.rva);
    if (!page_writable(reinterpret_cast<std::uint64_t>(address), patch.size)) {
      log_error("行数上限补丁 0x%X 页不可写，整组放弃", patch.rva);
      return false;
    }
    std::memcpy(address, patch.patched, patch.size);
    FlushInstructionCache(GetCurrentProcess(), address, patch.size);
    ++applied;
  }
  log_info("行数上限：已改 %d 处（只扩容，不改行为）", applied);
  return true;
}

// 排版函数：void f(ctx, layoutObject, ?, maxWidth, ...7 个栈参数)
using LayoutFn = void (*)(void*, void*, void*, int, int, int, void*, char, char, char, char);
LayoutFn g_layout_original = nullptr;
std::uint8_t* g_cap_byte = nullptr;
bool g_cap_lifted = false;
volatile long g_lift_calls = 0;

void layout_detour(void* ctx, void* layout, void* a3, int max_width, int a5, int a6, void* a7, char a8,
                   char a9, char a10, char a11) {
  if (g_cap_byte == nullptr) {
    if (g_layout_original != nullptr) g_layout_original(ctx, layout, a3, max_width, a5, a6, a7, a8, a9, a10, a11);
    return;
  }
  const auto caller = reinterpret_cast<std::uintptr_t>(__builtin_return_address(0));
  bool lift = false;
  for (const std::uint32_t host : kLiftedHosts) {
    if (caller == static_cast<std::uintptr_t>(runtime_base()) + host) {
      lift = true;
      break;
    }
  }
  // 调用者可能是宿主函数里头（call 后面那条指令也算），所以再按区间粗判一次
  if (!lift) {
    const std::uintptr_t start = static_cast<std::uintptr_t>(runtime_base());
    for (const std::uint32_t host : kLiftedHosts) {
      const std::uintptr_t begin = start + host;
      if (caller >= begin && caller < begin + 0x400) {
        lift = true;
        break;
      }
    }
  }
  if (lift) {
    *g_cap_byte = kLineCapNew;
    g_cap_lifted = true;
    if (InterlockedIncrement(&g_lift_calls) <= 5) log_info("TOOLTIP 行数上限临时提到 %d", kLineCapNew);
  }
  if (g_layout_original != nullptr) g_layout_original(ctx, layout, a3, max_width, a5, a6, a7, a8, a9, a10, a11);
  if (lift && g_cap_lifted) {
    *g_cap_byte = kLineCapOld;
    g_cap_lifted = false;
  }
}

}  // namespace

void line_cap_install() {
  // 0 = 关；1 = 只上静态扩容（上限仍是 70，行为等价原版，用来二分定位）；
  // 2 = 静态扩容 + 运行时提高上限（真功能）
  const int mode = config().line_cap;
  if (mode <= 0) return;
  const int cap = (mode <= 1) ? 70 : 127;
  if (kLineCapSite == 0) {
    log_warn("line_cap=%d 但补丁表是空的（先跑 tools/patch_line_cap.py 生成）", cap);
    return;
  }
  if (cap != kLineCapNew) {
    log_warn("line_cap=%d 和补丁表里的 %d 不一致，按补丁表来（重新跑 tools/patch_line_cap.py 改）", cap,
             kLineCapNew);
  }
  const std::uint64_t base = runtime_base();
  if (!apply_static_patches(base)) return;

  if (cap == 70) {
    log_info("行数上限：只做了静态扩容（mode=1），上限仍是 70");
    return;
  }
  g_cap_byte = reinterpret_cast<std::uint8_t*>(static_cast<std::uintptr_t>(base) + kLineCapSite);
  if (!page_writable(reinterpret_cast<std::uint64_t>(g_cap_byte), 1)) {
    log_error("行数上限切换点 0x%X 页不可写", kLineCapSite);
    return;
  }
  const void* layout = reinterpret_cast<const void*>(static_cast<std::uintptr_t>(base) + anchors().layout_text);
  if (hooks_install(reinterpret_cast<std::uint64_t>(layout), reinterpret_cast<void*>(&layout_detour),
                    reinterpret_cast<void**>(&g_layout_original)) != HookStatus::Ok) {
    log_error("hook 排版函数失败（静态扩容已生效，但上限仍是 70）");
    return;
  }
  log_info("行数上限：%d -> %d，钩排版函数 0x%X，切换点 0x%X", kLineCapOld, kLineCapNew, anchors().layout_text,
           kLineCapSite);
}

}  // namespace ttf
