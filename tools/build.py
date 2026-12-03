"""构建 tooltip_fit.dll（可选：顺便打发布 zip）。

用法:
    python tools/build.py            # 只编译
    python tools/build.py --package  # 编译 + dist/tooltip-fit-<version>.zip
"""
import json
import os
import shutil
import subprocess
import sys
import zipfile

HERE = os.path.dirname(os.path.abspath(__file__))
PLUGIN_DIR = os.path.dirname(HERE)
BUILD = os.path.join(PLUGIN_DIR, "build-mingw")
OBJ = os.path.join(BUILD, "objhook")
DIST = os.path.join(PLUGIN_DIR, "dist")
DLL = os.path.join(PLUGIN_DIR, "tooltip_fit.dll")
SOURCES = ["dllmain.cpp", "plugin.cpp", "anchors.cpp", "log.cpp", "util.cpp", "hook_minhook.cpp", "line_cap.cpp"]

GXX_CANDIDATES = [
    os.environ.get("CXX", ""),
    "g++",
    os.path.join(os.environ.get("LOCALAPPDATA", ""), "gse-toolchain", "mingw64", "bin", "g++.exe"),
]


def fail(message):
    print("错误: " + message)
    sys.exit(1)


def find_gxx():
    for candidate in GXX_CANDIDATES:
        if not candidate:
            continue
        found = shutil.which(candidate) if os.path.sep not in candidate else (candidate if os.path.exists(candidate) else None)
        if found:
            return found
    fail("找不到 C++ 编译器：设 $CXX，或把 g++ 放进 PATH")


def minhook_dir():
    explicit = os.environ.get("MINHOOK_DIR")
    if explicit:
        return explicit
    local = os.path.join(PLUGIN_DIR, "third_party", "minhook")
    if os.path.isdir(local):
        return local
    fail("找不到 MinHook：放到 third_party/minhook，或设 MINHOOK_DIR")


def run(cmd, cwd=None):
    print("+ " + " ".join(cmd))
    result = subprocess.run(cmd, cwd=cwd)
    if result.returncode != 0:
        fail("命令失败: %s" % " ".join(cmd))


def build():
    gxx = find_gxx()
    hook = minhook_dir()
    os.makedirs(OBJ, exist_ok=True)

    # ① MinHook 的 C 部分（编译一次，之后有 .o 就跳过）
    hook_sources = []
    for sub in ("src", os.path.join("src", "hde")):
        folder = os.path.join(hook, sub)
        if not os.path.isdir(folder):
            continue
        for name in sorted(os.listdir(folder)):
            if name.endswith(".c"):
                hook_sources.append(os.path.join(folder, name))
    objects = []
    for source in hook_sources:
        obj = os.path.join(OBJ, os.path.basename(source)[:-2] + ".o")
        objects.append(obj)
        if os.path.exists(obj) and os.path.getmtime(obj) >= os.path.getmtime(source):
            continue
        run([gxx, "-O2", "-I" + os.path.join(hook, "include"), "-I" + os.path.join(hook, "src"),
             "-c", source, "-o", obj])

    # ② 插件本体
    run([gxx, "-std=c++17", "-O2", "-Wall", "-Wextra",
         "-DWIN32_LEAN_AND_MEAN", "-DNOMINMAX", "-DUNICODE", "-D_UNICODE", "-D_CRT_SECURE_NO_WARNINGS",
         "-DTTF_WITH_MINHOOK",
         "-I" + os.path.join(PLUGIN_DIR, "src"), "-I" + os.path.join(hook, "include"),
         "-shared", "-static", "-static-libgcc", "-static-libstdc++",
         ] + [os.path.join(PLUGIN_DIR, "src", name) for name in SOURCES] + objects +
        ["-o", DLL, "-lole32", "-luuid"])

    size = os.path.getsize(DLL)
    print("已生成 %s（%d 字节）" % (DLL, size))
    return DLL


def package():
    manifest_path = os.path.join(PLUGIN_DIR, "stl-plugin.json")
    with open(manifest_path, encoding="utf-8") as handle:
        manifest = json.load(handle)
    os.makedirs(DIST, exist_ok=True)
    zip_path = os.path.join(DIST, "%s-%s.zip" % (manifest["id"], manifest["version"]))
    with zipfile.ZipFile(zip_path, "w", zipfile.ZIP_DEFLATED) as archive:
        archive.write(manifest_path, "stl-plugin.json")
        archive.write(DLL, manifest["dll"])
        defaults = os.path.join(PLUGIN_DIR, "defaults")
        for name in sorted(os.listdir(defaults)):
            archive.write(os.path.join(defaults, name), "defaults/" + name)
    print("已打包 %s" % zip_path)
    return zip_path


def main():
    build()
    if "--package" in sys.argv:
        package()
    return 0


if __name__ == "__main__":
    sys.exit(main())
