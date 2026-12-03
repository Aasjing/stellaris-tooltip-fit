#include <windows.h>

#include <cstdio>

#include <string>

#include "anchors.h"
#include "log.h"
#include "plugin.h"
#include "util.h"

namespace {

void run() {
  std::wstring dir = ttf::dir_name(ttf::module_path());
  ttf::log_info("tooltip_fit start, dll dir=%s", ttf::to_utf8(dir).c_str());
  ttf::log_info("game=%s", ttf::to_utf8(ttf::exe_path()).c_str());
  ttf::log_anchor_table();
  ttf::install_probes();
  ttf::log_info("done");
}

}  // namespace

namespace ttf {

void plugin_main() {
  const std::wstring dir = ttf::dir_name(ttf::module_path());
  if (dir.empty()) return;
  // 主日志放 DLL 旁边（--link 安装时就是工程目录）；再兜底写一份到 %TEMP%，
  // 这样即使启动器把插件复制到别处、没开 --link，也能找到日志确认到底跑没跑
  bool opened = ttf::log_open(ttf::join(dir, L"logs\\tooltip_fit.log"));
  if (!opened) {
    wchar_t temp[MAX_PATH] = {0};
    if (GetTempPathW(MAX_PATH, temp) != 0) {
      opened = ttf::log_open(ttf::join(temp, L"tooltip_fit.log"));
    }
  }
  if (!opened) return;
  ttf::log_info("dll 路径: %s", ttf::to_utf8(ttf::module_path()).c_str());
  ttf::log_info("日志目录: %s", ttf::to_utf8(dir).c_str());
  run();
  // 钩子活整个进程，日志句柄不能关
}

}  // namespace ttf
