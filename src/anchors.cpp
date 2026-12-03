#include "anchors.h"

#include <windows.h>

#include <cmath>
#include <cstdio>
#include <cstring>
#include <cstdlib>

#include "hook.h"
#include "log.h"
#include "util.h"

namespace ttf {

namespace {

constexpr AnchorsRva kAnchors;
Config g_config;

// g_CurrentIdler 的 RVA：安装时从 CTooltipManager::Update 序言里的
// `mov rax,[rip+disp32]` 反查出来，所以换版本只要 Update 的锚点对得上就不用改常量
std::uint32_t g_idler_rva = kAnchors.global_current_idler_fallback;

// —— 当前被压过的 tooltip ——
struct Fitted {
  void* window = nullptr;
  void* text_object = nullptr;
  int content_height = 0;
  int view_height = 0;
  int max_scroll = 0;
  int scroll = 0;
};
Fitted g_fitted;

volatile long g_created = 0;
volatile long g_clamped = 0;
volatile long g_wheel_steps = 0;

// ---------- 配置 ----------

void load_config(const std::wstring& dir) {
  std::string raw;
  const std::wstring candidates[] = {join(dir, L"config\\tooltip_fit.ini"), join(dir, L"tooltip_fit.ini")};
  for (const std::wstring& path : candidates) {
    if (!read_file(path, raw)) continue;
    log_info("config: %s", to_utf8(path).c_str());
    break;
  }
  if (raw.empty()) {
    log_info("config: 没找到 ini，用内置默认值");
    return;
  }
  // 逐行解析，只认“行首（去空白后）就是 key”的行
  const auto value_of = [&raw](const char* key) -> std::string {
    const std::string needle(key);
    std::size_t pos = 0;
    while (pos < raw.size()) {
      std::size_t eol = raw.find(0x0A, pos);
      if (eol == std::string::npos) eol = raw.size();
      std::string line = raw.substr(pos, eol - pos);
      pos = eol + 1;
      std::size_t begin = line.find_first_not_of(" \t\r");
      if (begin == std::string::npos) continue;
      if (line[begin] == '#') continue;
      const std::size_t equals = line.find('=', begin);
      if (equals == std::string::npos) continue;
      std::string name = line.substr(begin, equals - begin);
      while (!name.empty() && (name.back() == ' ' || name.back() == '\t' || name.back() == '\r')) name.pop_back();
      if (name != needle) continue;
      std::string value = line.substr(equals + 1);
      const std::size_t comment = value.find('#');
      if (comment != std::string::npos) value.resize(comment);
      std::string trimmed;
      for (char c : value) {
        if (c != ' ' && c != '\t' && c != '\r') trimmed.push_back(static_cast<char>(tolower(static_cast<unsigned char>(c))));
      }
      return trimmed;
    }
    return std::string();
  };
  const auto bool_of = [&value_of](const char* key, bool fallback) -> bool {
    const std::string v = value_of(key);
    if (v.empty()) return fallback;
    return !(v == "no" || v == "false" || v == "0" || v == "off");
  };
  const auto int_of = [&value_of](const char* key, int fallback) -> int {
    const std::string v = value_of(key);
    if (v.empty()) return fallback;
    const int parsed = std::atoi(v.c_str());
    return parsed;
  };

  g_config.enabled = bool_of("enabled", g_config.enabled);
  g_config.dry_run = bool_of("dry_run", g_config.dry_run);
  g_config.log_all = bool_of("log_all", g_config.log_all);
  g_config.resize_box = bool_of("resize_box", g_config.resize_box);
  g_config.lift_height_cap = bool_of("lift_height_cap", g_config.lift_height_cap);
  g_config.overflow_probe = int_of("overflow_probe", g_config.overflow_probe);
  if (g_config.overflow_probe < 1) g_config.overflow_probe = 1;
  g_config.margin = int_of("margin", g_config.margin);
  g_config.min_view_height = int_of("min_view_height", g_config.min_view_height);
  g_config.wheel_step = int_of("wheel_step", g_config.wheel_step);
  g_config.screen_height = int_of("screen_height", g_config.screen_height);
  if (g_config.margin < 0) g_config.margin = 0;
  if (g_config.min_view_height < 40) g_config.min_view_height = 40;
  if (g_config.wheel_step <= 0) g_config.wheel_step = 60;

  log_info("config: enabled=%d dry_run=%d margin=%d min_view_height=%d wheel_step=%d screen_height=%d log_all=%d "
           "resize_box=%d",
           g_config.enabled ? 1 : 0, g_config.dry_run ? 1 : 0, g_config.margin, g_config.min_view_height,
           g_config.wheel_step, g_config.screen_height, g_config.log_all ? 1 : 0, g_config.resize_box ? 1 : 0);
  log_info("config: lift_height_cap=%d overflow_probe=%d", g_config.lift_height_cap ? 1 : 0,
           g_config.overflow_probe);
}

// ---------- 屏幕尺寸 ----------

bool screen_size(int* width, int* height) {
  if (g_config.screen_height > 0) {
    if (width != nullptr) *width = 0;
    if (height != nullptr) *height = g_config.screen_height;
    return true;
  }
  const auto* base = reinterpret_cast<unsigned char*>(static_cast<std::uintptr_t>(runtime_base()));
  static long complained = 0;  // 每一档只抱怨一次
  static long reported = 0;    // 成功那一行只记一次
  const auto* idler = *reinterpret_cast<unsigned char* const*>(base + g_idler_rva);
  if (idler == nullptr) {
    if (InterlockedIncrement(&complained) == 1) log_info("屏幕尺寸：g_CurrentIdler 还是空的（游戏还没起来）");
  } else {
    const auto* gui = *reinterpret_cast<unsigned char* const*>(idler + 0xF0);
    if (gui == nullptr) {
      if (InterlockedIncrement(&complained) == 1) log_info("屏幕尺寸：idler+0xF0 是空的（CGui 还没建）");
    } else {
      const auto* graphics = *reinterpret_cast<unsigned char* const*>(gui + 0x108);
      if (graphics == nullptr) {
        if (InterlockedIncrement(&complained) == 1) log_info("屏幕尺寸：gui+0x108 是空的（CGuiGraphics 还没建）");
      } else {
        const int w = *reinterpret_cast<const int*>(graphics + gfx::kWidth);
        const int h = *reinterpret_cast<const int*>(graphics + gfx::kHeight);
        if (w > 320 && h > 240 && w < 20000 && h < 20000) {
          if (InterlockedIncrement(&reported) == 1) log_info("屏幕（gui 坐标）：%dx%d", w, h);
          if (width != nullptr) *width = w;
          if (height != nullptr) *height = h;
          return true;
        }
        if (InterlockedIncrement(&complained) == 1) {
          log_warn("屏幕尺寸不像话（%dx%d），改用窗口尺寸", w, h);
        }
      }
    }
  }
  // 兜底：用游戏窗口客户区（ui_scale 不是 1 时会偏，所以只当兜底）
  RECT rect{};
  if (GetClientRect(GetActiveWindow(), &rect) != 0) {
    const int w = static_cast<int>(rect.right - rect.left);
    const int h = static_cast<int>(rect.bottom - rect.top);
    if (w > 320 && h > 240) {
      if (width != nullptr) *width = w;
      if (height != nullptr) *height = h;
      return true;
    }
  }
  return false;
}

// ---------- tooltip 适配 ----------

void reset_fit() { g_fitted = Fitted{}; }

void apply_scroll() {
  if (g_fitted.text_object == nullptr) return;
  if (g_config.dry_run) return;
  *reinterpret_cast<float*>(static_cast<unsigned char*>(g_fitted.text_object) + text::kScroll) =
      -static_cast<float>(g_fitted.scroll);
}

// 外框（CContainerWindow）尺寸：虚表槽 0x130 是 GetSize、0x138 是 SetSize(this, CVector2 const&, bool)，
// 两个槽都是从工具提示自己的代码里读出来的（CalcTooltipPositionAndSetOffset / Show）
struct BoxSize {
  int w;
  int h;
};

bool container_size(void* container, BoxSize& out) {
  if (container == nullptr) return false;
  auto* vtable = *reinterpret_cast<void***>(container);
  if (vtable == nullptr || vtable[vtable::kGetSize / 8] == nullptr) return false;
  using GetSizeFn = const void* (*)(void*, void*);
  auto get_size = reinterpret_cast<GetSizeFn>(vtable[vtable::kGetSize / 8]);
  BoxSize size{0, 0};
  const auto* got = static_cast<const BoxSize*>(get_size(container, &size));
  if (got == nullptr) return false;
  out = *got;
  return true;
}

bool container_resize(void* container, int width, int height) {
  if (container == nullptr) return false;
  auto* vtable = *reinterpret_cast<void***>(container);
  if (vtable == nullptr || vtable[vtable::kSetSize / 8] == nullptr) return false;
  using SetSizeFn = void (*)(void*, const void*, char);
  auto set_size = reinterpret_cast<SetSizeFn>(vtable[vtable::kSetSize / 8]);
  BoxSize size{width, height};
  set_size(container, &size, 1);
  return true;
}


// ---------- 诊断：tooltip 原文到底多长 ----------
// 之前直接按猜的 std::string 偏移读，拿到假指针就崩了；这里先 VirtualQuery 确认整段可读再解引用。

bool region_readable(const void* address, std::size_t size) {
  if (address == nullptr || size == 0) return false;
  MEMORY_BASIC_INFORMATION info;
  if (VirtualQuery(address, &info, sizeof(info)) == 0) return false;
  if (info.State != MEM_COMMIT) return false;
  if ((info.Protect & (PAGE_NOACCESS | PAGE_GUARD)) != 0) return false;
  const auto* start = static_cast<const char*>(address);
  const auto* end = static_cast<const char*>(info.BaseAddress) + info.RegionSize;
  return start + size <= end;
}

// 直接 hexdump + 尾串，别猜布局了（每次读之前都 VirtualQuery 校验，读不到就不读）
void probe_tooltip_text(unsigned char* object) {
  const auto* raw = object + 0x140;
  if (!region_readable(raw, 0x48)) return;
  char hex[3 * 0x48 + 1] = {0};
  for (std::size_t i = 0; i < 0x48; ++i) {
    std::snprintf(hex + i * 3, 4, "%02X ", raw[i]);
  }
  log_info("PROBE obj+0x140..0x188: %s", hex);

  // 每个候选：(buffer 位置, size 位置, capacity 位置)，按 MSVC std::string 的 buf/size/cap
  struct Candidate {
    std::size_t buffer;
    std::size_t size;
    std::size_t capacity;
  };
  const Candidate candidates[] = {{0x158, 0x168, 0x170}, {0x150, 0x160, 0x168}, {0x160, 0x170, 0x178}};
  for (const Candidate& candidate : candidates) {
    const auto length = *reinterpret_cast<std::size_t*>(object + candidate.size);
    const auto capacity = *reinterpret_cast<std::size_t*>(object + candidate.capacity);
    if (length < 16 || length > (1u << 20) || capacity < length || capacity > (1u << 21)) continue;
    const char* buffer = capacity > 15 ? *reinterpret_cast<const char**>(object + candidate.buffer)
                                       : reinterpret_cast<const char*>(object + candidate.buffer);
    if (!region_readable(buffer, length)) continue;
    std::size_t lines = 0;
    std::size_t printable = 0;
    for (std::size_t i = 0; i < length; ++i) {
      if (buffer[i] == 10) ++lines;
      const auto c = static_cast<unsigned char>(buffer[i]);
      if (c >= 0x20 || c == 10 || c >= 0x80) ++printable;
    }
    if (printable * 10 < length * 9) continue;  // 九成以上得是可打印字符
    char tail[49] = {0};
    const std::size_t tail_start = length > 40 ? length - 40 : 0;
    std::size_t out = 0;
    for (std::size_t i = tail_start; i < length && out + 4 < sizeof(tail); ++i) {
      const auto c = static_cast<unsigned char>(buffer[i]);
      if (c == 10) {
        tail[out++] = '|';
      } else if (c < 0x20) {
        tail[out++] = '.';
      } else {
        tail[out++] = static_cast<char>(c);
      }
    }
    log_info("PROBE 候选 buf=+0x%X size=%zu cap=%zu：%zu 行，尾部「%s」",
             static_cast<unsigned>(candidate.buffer), length, capacity, lines, tail);
    return;
  }
  log_info("PROBE 没有候选通过校验");
}

void fit_window(void* window) {
  const long n = InterlockedIncrement(&g_created);
  if (window == nullptr) return;
  auto* win = static_cast<unsigned char*>(window);
  auto* box = *reinterpret_cast<unsigned char**>(win + win::kTextBox);
  if (box == nullptr) return;
  auto* text_object = *reinterpret_cast<unsigned char**>(box + box::kTextObject);
  if (text_object == nullptr) return;

  const int pad_y = *reinterpret_cast<int*>(win + win::kPadY);
  const int content_height = *reinterpret_cast<int*>(text_object + text::kMaxHeight);
  if (content_height <= 0) return;  // 还没量过，别拿脏数据算
  int screen_w = 0;
  int screen_h = 0;
  if (!screen_size(&screen_w, &screen_h)) return;

  const int available = screen_h - 2 * g_config.margin;
  const int container_height = content_height + pad_y;

  if (container_height <= available) {
    reset_fit();
    if (g_config.log_all || n <= 30) {
      log_info("TOOLTIP #%ld 放得下：文字 %d + 留白 %d = %d / 可用 %d（屏 %dx%d）", n, content_height, pad_y,
               container_height, available, screen_w, screen_h);
    }
    return;
  }

  int view_height = available - pad_y;
  if (view_height < g_config.min_view_height) view_height = g_config.min_view_height;
  const int hidden = content_height - view_height;

  const long clamped = InterlockedIncrement(&g_clamped);
  if (clamped <= 20) {
    log_info("TOOLTIP #%ld 超出屏幕：文字 %d、可用 %d（屏 %dx%d）-> 压到 %d，藏起 %d px%s", n, content_height,
             available, screen_w, screen_h, view_height, hidden, g_config.dry_run ? "（dry_run，不改）" : "");
    if (clamped <= 3) probe_tooltip_text(text_object);
    {
      const auto length = *reinterpret_cast<std::size_t*>(text_object + 0x178);
      const auto capacity = *reinterpret_cast<std::size_t*>(text_object + 0x180);
      const char* buffer = capacity > 15 ? *reinterpret_cast<const char**>(text_object + 0x168)
                                         : reinterpret_cast<const char*>(text_object + 0x168);
      if (length < (1u << 20) && capacity >= length && region_readable(buffer, length)) {
        std::size_t lines = 1;
        for (std::size_t i = 0; i < length; ++i) {
          if (buffer[i] == 10) ++lines;
        }
        log_info("TOOLTIP 原文 %zu 字节 / %zu 行；滚动上限按 content-view 放宽到 %dx", length, lines,
                 g_config.overflow_probe);
      }
    }
    if (clamped <= 2) {
      // 把字体测量函数的地址打出来，好去 exe 里找那 70 行的天花板
      const auto* font = *reinterpret_cast<unsigned char* const*>(text_object + text::kFont);
      const std::uint64_t base = runtime_base();
      if (font != nullptr) {
        auto* vtable = *reinterpret_cast<void***>(const_cast<unsigned char*>(font));
        if (vtable != nullptr) {
          const auto rva_of = [base](void* address) {
            return address == nullptr ? static_cast<unsigned long long>(0)
                                      : static_cast<unsigned long long>(reinterpret_cast<std::uintptr_t>(address) - base);
          };
          log_info("PROBE 字体测量 vtable[0x78]=+0x%llX  vtable[0x88]=+0x%llX  textobj+0x1e0=%p +0x1f0=%p",
                   rva_of(vtable[0x78 / 8]), rva_of(vtable[0x88 / 8]),
                   *reinterpret_cast<void**>(text_object + 0x1e0), *reinterpret_cast<void**>(text_object + 0x1f0));
        }
      }
    }
  }

  reset_fit();
  g_fitted.window = window;
  g_fitted.text_object = text_object;
  g_fitted.content_height = content_height;
  g_fitted.view_height = view_height;
  g_fitted.max_scroll = (content_height - view_height) * g_config.overflow_probe;
  g_fitted.scroll = 0;
  if (g_config.dry_run) return;

  *reinterpret_cast<int*>(box + box::kMaxHeight) = view_height;
  *reinterpret_cast<int*>(text_object + text::kMaxHeight) = view_height;
  *reinterpret_cast<unsigned char*>(text_object + text::kClip) = 1;
  apply_scroll();

  // 外框也要缩：不然背景按原高度画，照样漏到屏幕外
  auto* container = *reinterpret_cast<void**>(win + win::kContainer);
  BoxSize before{0, 0};
  const bool got_before = container_size(container, before);
  bool resized = false;
  if (g_config.resize_box && got_before && before.w > 0) {
    resized = container_resize(container, before.w, view_height + pad_y);
  }
  if (clamped <= 20) {
    BoxSize after{0, 0};
    const bool got_after = resized && container_size(container, after);
    log_info("TOOLTIP 外框：%dx%d -> %dx%d（%s）", before.w, before.h, got_after ? after.w : -1,
             got_after ? after.h : -1, resized ? "已缩" : "没缩");
  }
}

// ---------- 滚轮 ----------

void scroll_by(int delta) {
  if (g_fitted.text_object == nullptr || delta == 0) return;
  const int max_scroll = g_fitted.max_scroll;
  if (max_scroll <= 0) return;
  int next = g_fitted.scroll + delta;
  if (next < 0) next = 0;
  if (next > max_scroll) next = max_scroll;
  if (next == g_fitted.scroll) return;
  g_fitted.scroll = next;
  apply_scroll();
  const long step = InterlockedIncrement(&g_wheel_steps);
  if (step <= 40) {
    log_info("TOOLTIP 滚动 %d / %d px（内容 %d，窗口 %d）", next, max_scroll, g_fitted.content_height,
             g_fitted.view_height);
  }
}

void poll_wheel(void* manager) {
  if (!g_config.enabled || g_fitted.window == nullptr || manager == nullptr) return;

  // 先确认被压过的那个窗口还是栈顶（窗口是一hover一new，销毁后指针就废了）
  auto* mgr = static_cast<unsigned char*>(manager);
  const int count = *reinterpret_cast<int*>(mgr + mgr::kWindowCount);
  if (count <= 0) {
    reset_fit();
    return;
  }
  auto* stack = *reinterpret_cast<unsigned char**>(mgr + mgr::kWindows);
  if (stack == nullptr) {
    reset_fit();
    return;
  }
  if (*reinterpret_cast<void**>(stack + static_cast<std::size_t>(count - 1) * 8) != g_fitted.window) {
    reset_fit();
    return;
  }

  const auto* base = reinterpret_cast<unsigned char*>(static_cast<std::uintptr_t>(runtime_base()));
  const auto* idler = *reinterpret_cast<unsigned char* const*>(base + g_idler_rva);
  if (idler == nullptr) return;
  auto* event = *reinterpret_cast<unsigned char**>(const_cast<unsigned char*>(idler) + 0x128);
  // 一格滚多少：普通 tooltip 用 ini 的 wheel_step，超长的那种按内容比例加快，
  // 这样 600 行的 tooltip 大约滚 20 格就能到底，不用滚上百次
  const int span = g_fitted.content_height - g_fitted.view_height;
  int step = g_config.wheel_step;
  if (span / 20 > step) step = span / 20;
  for (int guard = 0; event != nullptr && guard < 256; ++guard) {
    if (*reinterpret_cast<int*>(event + ev::kType) == 0 &&
        *reinterpret_cast<int*>(event + ev::kMouseButton) == 6) {
      const float wheel = *reinterpret_cast<float*>(event + ev::kMouseWheel);
      if (wheel != 0.0f) scroll_by(static_cast<int>(-wheel * static_cast<float>(step)));
    }
    event = *reinterpret_cast<unsigned char**>(event + ev::kNext);
  }
}

// ---------- detour ----------

// CTooltipWindow* CreateTooltipWindow(manager, CGuiObject*, CString const& key,
//                                     CGameConceptType const*, CString const& text, CString const& extra)
using CreateFn = void* (*)(void*, void*, const void*, void*, const void*, const void*);
CreateFn g_create_original = nullptr;

void* create_detour(void* manager, void* gui_object, const void* key, void* concept_type, const void* text,
                    const void* extra) {
  void* window =
      g_create_original != nullptr ? g_create_original(manager, gui_object, key, concept_type, text, extra) : nullptr;
  if (g_config.enabled) fit_window(window);
  return window;
}

// 放开高度上限时用的值（比任何真实文本都大）
constexpr int kNoHeightCap = 100000;

// void CInstantTextBox::ChangeString(box, CString&&)
using ChangeStringFn = void (*)(void*, const void*);
ChangeStringFn g_change_string_original = nullptr;
std::uintptr_t g_create_begin = 0;
std::uintptr_t g_create_end = 0;
volatile long g_lifted = 0;

void change_string_detour(void* box, const void* string) {
  const auto caller = reinterpret_cast<std::uintptr_t>(__builtin_return_address(0));
  if (g_config.lift_height_cap && g_config.enabled && box != nullptr && caller >= g_create_begin &&
      caller < g_create_end) {
    // 只有 CreateTooltipWindow 里那次（tooltip 的文字框）才动；别的文本框一律不碰
    auto* object = *reinterpret_cast<unsigned char**>(static_cast<unsigned char*>(box) + box::kTextObject);
    if (object != nullptr) {
      *reinterpret_cast<int*>(static_cast<unsigned char*>(box) + box::kMaxHeight) = kNoHeightCap;
      *reinterpret_cast<int*>(object + text::kMaxHeight) = kNoHeightCap;
      if (InterlockedIncrement(&g_lifted) <= 5) log_info("TOOLTIP 排布前已放开高度上限（%d）", kNoHeightCap);
    }
  }
  if (g_change_string_original != nullptr) g_change_string_original(box, string);
}

// void HandleInput(manager)
using HandleInputFn = void (*)(void*);
HandleInputFn g_handle_input_original = nullptr;

void handle_input_detour(void* manager) {
  if (g_handle_input_original != nullptr) g_handle_input_original(manager);
  // 头几帧摸一下屏幕尺寸：这时游戏已经起来了，日志里能确认那条链读得对不对
  static long warmup = 0;
  if (warmup < 2) {
    const long frame = InterlockedIncrement(&warmup);
    int w = 0;
    int h = 0;
    if (screen_size(&w, &h) && frame == 1) {
      log_info("HandleInput 第 1 帧已跑起来（屏幕 %dx%d）", w, h);
    }
  }
  poll_wheel(manager);
}

// ---------- 杂项 ----------

bool executable_at(std::uint64_t address) {
  MEMORY_BASIC_INFORMATION info;
  if (VirtualQuery(reinterpret_cast<void*>(address), &info, sizeof(info)) == 0) return false;
  if (info.State != MEM_COMMIT) return false;
  return (info.Protect & (PAGE_EXECUTE | PAGE_EXECUTE_READ | PAGE_EXECUTE_READWRITE |
                          PAGE_EXECUTE_WRITECOPY)) != 0;
}

// 从 Update 序言里找 `mov rax,[rip+disp32]`（48 8B 05）反查 g_CurrentIdler
std::uint32_t resolve_idler_rva(std::uint32_t update_rva) {
  const auto* code = reinterpret_cast<const unsigned char*>(static_cast<std::uintptr_t>(runtime_base()) + update_rva);
  for (int i = 0; i + 7 <= 0x80; ++i) {
    if (code[i] == 0x48 && code[i + 1] == 0x8B && code[i + 2] == 0x05) {
      std::int32_t disp = 0;
      std::memcpy(&disp, code + i + 3, sizeof(disp));
      const std::uint32_t target = static_cast<std::uint32_t>(static_cast<std::int64_t>(update_rva) + i + 7 + disp);
      if (target > 0x1000 && target < 0x4000000) return target;
    }
  }
  return kAnchors.global_current_idler_fallback;
}

}  // namespace

const AnchorsRva& anchors() { return kAnchors; }
const Config& config() { return g_config; }

void log_anchor_table() {
  log_info("anchors: base=0x%llX", static_cast<unsigned long long>(runtime_base()));
  log_info("  CreateTooltipWindow      +0x%X", kAnchors.create_tooltip_window);
  log_info("  HandleInput              +0x%X", kAnchors.handle_input);
  log_info("  Update                   +0x%X", kAnchors.update);
  log_info("  g_CurrentIdler           +0x%X（运行期反查）", g_idler_rva);
  log_info("  SetMaxHeight / Render    +0x%X / +0x%X（核对用，不 hook）", kAnchors.text_box_set_max_height,
           kAnchors.text_render);
  log_info("  offsets: win{container=0x%X textbox=0x%X pad=0x%X/0x%X} box{maxH=0x%X textObj=0x%X} "
           "text{maxW=0x%X maxH=0x%X scroll=0x%X clip=0x%X}",
           static_cast<unsigned>(win::kContainer), static_cast<unsigned>(win::kTextBox),
           static_cast<unsigned>(win::kPadX), static_cast<unsigned>(win::kPadY),
           static_cast<unsigned>(box::kMaxHeight), static_cast<unsigned>(box::kTextObject),
           static_cast<unsigned>(text::kMaxWidth), static_cast<unsigned>(text::kMaxHeight),
           static_cast<unsigned>(text::kScroll), static_cast<unsigned>(text::kClip));
}

bool install_probes() {
  load_config(dir_name(module_path()));
  if (!g_config.enabled) {
    log_warn("enabled=no，什么都没装");
    return false;
  }
  if (hooks_initialize() != HookStatus::Ok) {
    log_warn("hook backend unavailable (%s)", hooks_backend());
    return false;
  }
  const std::uint64_t base = runtime_base();

  if (executable_at(base + kAnchors.update)) {
    g_idler_rva = resolve_idler_rva(kAnchors.update);
  } else {
    log_warn("Update 0x%X 不可执行，g_CurrentIdler 退回内置常量 0x%X", kAnchors.update,
             kAnchors.global_current_idler_fallback);
  }
  log_info("g_CurrentIdler = +0x%X", g_idler_rva);

  {
    // 启动这一刻游戏还没起来，这里只试一次、不报警；真正的屏幕尺寸在 HandleInput 头几帧里记
    int w = 0;
    int h = 0;
    screen_size(&w, &h);
  }

  const std::uint64_t create = base + kAnchors.create_tooltip_window;
  if (!executable_at(create)) {
    log_error("CreateTooltipWindow 0x%X 不可执行，游戏版本可能变了", kAnchors.create_tooltip_window);
    return false;
  }
  if (hooks_install(create, reinterpret_cast<void*>(&create_detour),
                    reinterpret_cast<void**>(&g_create_original)) != HookStatus::Ok) {
    log_error("hook CreateTooltipWindow 失败");
    return false;
  }
  log_info("hook CreateTooltipWindow 已装（0x%X）", kAnchors.create_tooltip_window);

  const std::uint64_t input = base + kAnchors.handle_input;
  if (!executable_at(input)) {
    log_error("HandleInput 0x%X 不可执行，游戏版本可能变了", kAnchors.handle_input);
    return false;
  }
  if (hooks_install(input, reinterpret_cast<void*>(&handle_input_detour),
                    reinterpret_cast<void**>(&g_handle_input_original)) != HookStatus::Ok) {
    log_error("hook HandleInput 失败（tooltip 不能滚动，压高度仍然有效）");
    return true;
  }
  log_info("hook HandleInput 已装（0x%X）", kAnchors.handle_input);

  if (g_config.lift_height_cap) {
    const std::uint64_t change_string = base + kAnchors.text_box_change_string;
    if (!executable_at(change_string)) {
      log_warn("ChangeString 0x%X 不可执行，跳过放开高度上限", kAnchors.text_box_change_string);
    } else {
      g_create_begin = static_cast<std::uintptr_t>(create);
      g_create_end = g_create_begin + 0x6D2;  // CreateTooltipWindow 的长度（locate.py 里能重新量）
      if (hooks_install(change_string, reinterpret_cast<void*>(&change_string_detour),
                        reinterpret_cast<void**>(&g_change_string_original)) != HookStatus::Ok) {
        log_warn("hook ChangeString 失败（不放开上限，其余照旧）");
      } else {
        log_info("hook ChangeString 已装（0x%X），只在 CreateTooltipWindow 里那次生效", kAnchors.text_box_change_string);
      }
    }
  }
  return true;
}

}  // namespace ttf
