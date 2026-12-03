#pragma once

#include <cstdint>
#include <cstddef>
#include <string>

namespace ttf {

// 4.6.1 build 0x6B07CC2B 里定位到的锚点（定位方法见 tools/locate.py 与 docs/DESIGN.md）
struct AnchorsRva {
  // CTooltipManager::CreateTooltipWindow(manager, guiObject, tooltipKey, concept, text, extra)
  // 用字符串 "ToolTipConceptWindow" 的唯一引用者定位；返回新建的 CTooltipWindow*
  std::uint32_t create_tooltip_window = 0x1143F60;
  // CTooltipManager::HandleInput(manager)：每帧遍历输入事件（含滚轮），用来做 tooltip 滚动
  std::uint32_t handle_input = 0x1144670;
  // CTooltipManager::Update(manager)：只用来在运行期反查 g_CurrentIdler 的地址
  std::uint32_t update = 0x1144E60;

  // 以下不 hook，只用来在日志/工具里交叉核对
  std::uint32_t text_box_set_max_height = 0x1DCB7C0;  // CInstantTextBox::SetMaxHeight(box, h)
  std::uint32_t text_render = 0x1E49954;              // CInstantTextObject::Render
  std::uint32_t layout_text = 0x1E25E20;              // 真排版函数（行数上限在这里）
  std::uint32_t global_current_idler_fallback = 0x334D1C8;  // g_CurrentIdler（优先从 Update 序言里读）
};

// CTooltipWindow（Windows 4.6.1）里的字段偏移
namespace win {
constexpr std::size_t kContainer = 0x10;   // CContainerWindow*（tooltip 的外框）
constexpr std::size_t kTextBox = 0xF0;     // CInstantTextBox*（名字是 "text" 的那个）
constexpr std::size_t kPadX = 0xAC;        // 外框比文字多出来的宽（Show 里加在测量值上）
constexpr std::size_t kPadY = 0xB0;        // 同上，高
constexpr std::size_t kLocked = 0xFC;      // 已锁定
constexpr std::size_t kHasConcept = 0x100; // 文字里含 concept 链接
}  // namespace win

// CInstantTextBox
namespace box {
constexpr std::size_t kMaxHeight = 0x124;  // 直接字段；CInstantTextBox::SetMaxHeight 就是写它
constexpr std::size_t kTextObject = 0x128; // CInstantTextObject*
}  // namespace box

// CInstantTextObject
namespace text {
constexpr std::size_t kPosX = 0x1A8;
constexpr std::size_t kPosY = 0x1AC;
constexpr std::size_t kBorderW = 0x1B8;   // 文字与框的留白（渲染裁剪用）
constexpr std::size_t kBorderH = 0x1BC;
constexpr std::size_t kMaxWidth = 0x1C0;
constexpr std::size_t kMaxHeight = 0x1C4;
constexpr std::size_t kFont = 0x1E8;
constexpr std::size_t kScroll = 0x204;    // float，负值把文字往上推（Render 里 origin = pos + 它）
constexpr std::size_t kClip = 0x208;      // byte，1 = 按 maxWidth/maxHeight 裁剪（Render 里判它）
}  // namespace text

// CTooltipManager
namespace mgr {
constexpr std::size_t kWindows = 0x40;      // CTooltipWindow**（栈式数组）
constexpr std::size_t kWindowCount = 0x4C;  // int
}  // namespace mgr

// 屏幕尺寸（gui 坐标）：[[g_CurrentIdler+0xF0]+0x108] + 0x30 是一对 int（宽, 高）。
// 依据：CTooltipWindow::CalcTooltipPositionAndSetOffset（0x1143620）在 0x1143771 就是读这个，
// 拿它跟窗口尺寸比大小决定夹不夹。注意别用 Update 里的 +0x84×+0x358 —— 那是鼠标倾向用的，不是屏幕。
namespace gfx {
constexpr std::size_t kWidth = 0x30;
constexpr std::size_t kHeight = 0x34;
}  // namespace gfx

// CContainerWindow 的虚表槽（CalcTooltipPositionAndSetOffset 里读出来的：GetSize 0x130、SetPosition 0x30；
// SetSize 0x138 来自 Show。v0.1 不用，留着给 v0.2 调外框高度）
namespace vtable {
constexpr std::size_t kGetSize = 0x130;
constexpr std::size_t kSetSize = 0x138;
constexpr std::size_t kSetPosition = 0x30;
}  // namespace vtable

// CInputEvent / CMouseEvent
namespace ev {
constexpr std::size_t kType = 0xD8;      // 0 = 鼠标，1 = 键盘
constexpr std::size_t kNext = 0xE8;      // 链表 next
constexpr std::size_t kMouseButton = 0x3C;  // 6 = 滚轮
constexpr std::size_t kMouseWheel = 0x54;   // float，滚轮增量
}  // namespace ev

const AnchorsRva& anchors();

// 配置（tooltip_fit.ini）
struct Config {
  bool enabled = true;      // 总开关
  bool dry_run = false;     // yes = 只记日志，不改 tooltip
  int margin = 12;          // 上下各留多少像素
  int min_view_height = 120;  // 压到再小就没意义了，低于这个值就不压
  int wheel_step = 60;      // 滚一格滚多少像素
  int screen_height = 0;    // 0 = 自动检测；否则用这个值（gui 坐标）
  bool log_all = false;     // yes = 每个 tooltip 都记一行（诊断用）
  bool resize_box = true;   // 压高度后把外框也缩到同样高（不缩的话背景会画到屏幕外）
  int line_cap = 0;         // >70 = 改引擎把 tooltip 行数上限提到这么多（71..127，实验性）
};
const Config& config();

void log_anchor_table();
bool install_probes();

// 实验性：改引擎把 tooltip 行数上限从 70 提到 config().line_cap（见 docs/LIFT_LINE_CAP.md）
void line_cap_install();

}  // namespace ttf
