"""给测试 mod 造「tooltip 超屏」的素材（改的是 mod，不是插件）。

三样东西：

  1. common/ship_sizes/qqq.txt 里 EX_colossus 的 ship_modifier 塞进一堆原版真实用过的
     ship_* 修正（从原版 common/ship_sizes 的 ship_modifier / modifier 块里抓）
  2. common/static_modifiers/zz_tooltip_stress.txt：国家静态修正 zzp_tooltip_stress，
     用 mod 里 200 个 zzp_ 组件 tag 自动生成的 3 个修正键（`<tag>_weapon_damage_mult` /
     `_weapon_fire_rate_mult` / `_speed_mult`），600 行，保证键都合法、tooltip 必炸
  3. events/zz_tooltip_stress_events.txt：控制台 `event zzp_tooltip.1` 挂上、`.2` 摘掉

重复执行会重写这两块（带标记，不碰别的内容）。

用法:
    python tools/gen_stress_mod.py                      # 默认 mod = E:\\~~~~~~MOD_ceshi
    python tools/gen_stress_mod.py --mod-dir "E:\\xxx"
    python tools/gen_stress_mod.py --game "E:\\SteamLibrary\\steamapps\\common\\Stellaris"
"""
import glob
import os
import re
import sys

MARK_START = "# >>> tooltip_fit stress（gen_stress_mod.py 生成，删掉这一段就还原）"
MARK_END = "# <<< tooltip_fit stress"
TECH_TEXT_LINES = 150  # 压测科技“解锁说明”写多少行
DEFAULT_MOD = r"E:\~~~~~~MOD_ceshi"
GAME_CANDIDATES = [
    os.environ.get("STELLARIS_EXE", ""),
    r"E:\SteamLibrary\steamapps\common\Stellaris\stellaris.exe",
    r"C:\Program Files (x86)\Steam\steamapps\common\Stellaris\stellaris.exe",
    r"D:\SteamLibrary\steamapps\common\Stellaris\stellaris.exe",
]
# 这些不是修正，是块名/结构键
STRUCTURAL = {
    "modifier", "ship_modifier", "factor", "value", "weight", "chance", "ai_weight", "min", "max",
    "years", "days", "cost", "amount", "trigger", "potential", "scale", "duration", "mult", "random",
    "icon", "picture", "name", "desc", "key", "hidden", "inline_script", "node", "add", "has_technology",
    "has_tradition", "has_crisis_level", "is_preferred_weapons", "country_uses_bio_ships",
}


def arg(name, fallback):
    for i, item in enumerate(sys.argv):
        if item == "--" + name and i + 1 < len(sys.argv):
            return sys.argv[i + 1]
        if item.startswith("--" + name + "="):
            return item.split("=", 1)[1]
    return fallback


def flatten(path):
    text = open(path, encoding="utf-8", errors="replace").read()
    text = re.sub(r"#[^\n]*", "", text)
    tokens = re.findall(r"[{}]|[^\s{}]+", text)
    stack, pending, out = [], None, []
    i = 0
    while i < len(tokens):
        token = tokens[i]
        if token == "{":
            stack.append(pending or "?")
            pending = None
            i += 1
        elif token == "}":
            if stack:
                stack.pop()
            pending = None
            i += 1
        elif i + 1 < len(tokens) and tokens[i + 1] == "=":
            key = token
            j = i + 2
            if j < len(tokens) and tokens[j] == "{":
                out.append((tuple(stack), key, None))
                pending = key
                i = j
            else:
                out.append((tuple(stack), key, tokens[j] if j < len(tokens) else None))
                i = j + 1
        else:
            i += 1
    return out


def harvest_ship_keys(game_dir):
    """原版 ship_sizes 里 ship_modifier / modifier 块用过的键（一定合法）"""
    keys = set()
    for path in glob.glob(os.path.join(game_dir, "common", "ship_sizes", "*.txt")):
        for stack, key, value in flatten(path):
            if value is None or key in STRUCTURAL:
                continue
            # 只认舰船本身那一层的 modifier / ship_modifier；ai_ship_data 里也有 modifier 块，
            # 那里面是 AI 权重（add / factor / uses_standard_ship_sizes），不是修正
            if len(stack) == 2 and stack[1] in ("ship_modifier", "modifier"):
                keys.add(key)
    return sorted(keys)


def harvest_static_ship_keys(game_dir):
    """原版静态修正里 ship_ 开头的键（补一部分 ship 修正）"""
    keys = set()
    for path in glob.glob(os.path.join(game_dir, "common", "static_modifiers", "*.txt")):
        if "readme" in path:
            continue
        for stack, key, value in flatten(path):
            if value is None or "inline_script" in stack:
                continue
            if key.startswith("ship_") and key not in STRUCTURAL:
                keys.add(key)
    return sorted(keys)


def patch_ship_size(mod_dir, ship_keys):
    path = os.path.join(mod_dir, "common", "ship_sizes", "qqq.txt")
    text = open(path, encoding="utf-8").read()
    # 先删掉上一次生成的块
    text = re.sub(re.escape(MARK_START) + r".*?" + re.escape(MARK_END) + r"\n", "", text, flags=re.S)
    match = re.search(r"^([ \t]*)size_multiplier[ \t]*=[ \t]*100[ \t]*$", text, re.M)
    if not match:
        raise SystemExit("qqq.txt 里找不到插入点（EX_colossus 的 size_multiplier = 100）")
    indent = match.group(1)
    lines = [MARK_START, indent + "ship_modifier = {"]
    for index, key in enumerate(ship_keys):
        value = "0.01" if key.endswith("_mult") else "5"
        lines.append("%s%s%s = %s   # #%d" % (indent, indent, key, value, index + 1))
    lines.append(indent + "}")
    lines.append(MARK_END)
    block = "\n".join(lines) + "\n"
    text = text[:match.start()] + block + text[match.start():]
    open(path, "w", encoding="utf-8", newline="\n").write(text)
    return len(ship_keys)


def tag_keys(mod_dir):
    path = os.path.join(mod_dir, "common", "component_tags", "zz_tagprobe_tags.txt")
    tags = []
    for line in open(path, encoding="utf-8"):
        line = line.split("#")[0].strip()
        if line:
            tags.append(line)
    return tags


def write_static_modifier(mod_dir, tags):
    path = os.path.join(mod_dir, "common", "static_modifiers", "zz_tooltip_stress.txt")
    lines = [
        "# tooltip_fit 的压力测试用国家静态修正：每个组件 tag 自动生成的 3 个修正全塞进来，",
        "# %d 个 tag × 3 = %d 行，国家修正 tooltip 一定比屏幕高。" % (len(tags), len(tags) * 3),
        "#",
        "# 挂上：控制台 event zzp_tooltip.1      摘掉：event zzp_tooltip.2",
        "# 数值都很小，只为了撑tooltip 行数，不影响平衡性测试以外的东西。",
        "zzp_tooltip_stress = {",
    ]
    for tag in tags:
        for suffix in ("_weapon_damage_mult", "_weapon_fire_rate_mult", "_speed_mult"):
            lines.append("\t%s%s = 0.01" % (tag, suffix))
    lines.append("}")
    open(path, "w", encoding="utf-8", newline="\n").write("\n".join(lines) + "\n")
    return len(tags) * 3


def write_events(mod_dir):
    path = os.path.join(mod_dir, "events", "zz_tooltip_stress_events.txt")
    text = """namespace = zzp_tooltip

# tooltip_fit 压测：挂上/摘掉那个 600 行的国家静态修正
# 控制台 event zzp_tooltip.1 -> 加；event zzp_tooltip.2 -> 删

country_event = {
	id = zzp_tooltip.1
	hide_window = yes
	is_triggered_only = yes
	trigger = { is_ai = no }
	immediate = { add_modifier = { modifier = zzp_tooltip_stress } }
}

country_event = {
	id = zzp_tooltip.2
	hide_window = yes
	is_triggered_only = yes
	trigger = { is_ai = no }
	immediate = { remove_modifier = zzp_tooltip_stress }
}
"""
    open(path, "w", encoding="utf-8", newline="\n").write(text)


def write_localisation(mod_dir, line_count, tags):
    chinese = [
        'l_simp_chinese:',
        ' zzp_tooltip_stress:0 "tooltip 压测（%d 行修正）"' % line_count,
        ' zzp_tooltip_stress_desc:0 "tooltip_fit 插件压力测试用的静态修正，不是给正常游戏用的。"',
        ' zzp_tooltip.1:0 "tooltip 压测：挂上"',
        ' zzp_tooltip.2:0 "tooltip 压测：摘掉"',
    ]
    english = [
        'l_english:',
        ' zzp_tooltip_stress:0 "Tooltip stress test (%d modifiers)"' % line_count,
        ' zzp_tooltip_stress_desc:0 "Static modifier used by the tooltip_fit plugin test, not for normal play."',
        ' zzp_tooltip.1:0 "Tooltip stress: add"',
        ' zzp_tooltip.2:0 "Tooltip stress: remove"',
    ]
    # tag 自动生成的修正，引擎查的本地化键带 mod_ 前缀（error.log 里能看到它要的就是这个）
    for tag in tags:
        for suffix, label in (("_weapon_damage_mult", "武器伤害"), ("_weapon_fire_rate_mult", "武器射速"),
                              ("_speed_mult", "航速")):
            chinese.append(' mod_%s%s:0 "%s（%s）"' % (tag, suffix, label, tag))
            english.append(' mod_%s%s:0 "weapon tag %s%s"' % (tag, suffix, tag, suffix.replace("_", " ")))
    # 压测科技：解锁说明写成 150 行，专治“修正列表被引擎截断”测不出极端高度
    chinese.extend([
        ' zzp_tooltip_tech:0 "tooltip 压测科技（%d 行描述）"' % TECH_TEXT_LINES,
        ' zzp_tooltip_tech_desc:0 "只为测 tooltip 高度，不影响游戏机制。"',
        ' zzp_tooltip_tech_title:0 "解锁说明（长文本压测）"',
        ' zzp_tooltip_tech_longdesc:0 "%s"' % "\\n".join("第 %03d 行 tooltip_fit 压测" % (i + 1)
                                                       for i in range(TECH_TEXT_LINES)),
    ])
    english.extend([
        ' zzp_tooltip_tech:0 "Tooltip stress tech (%d lines)"' % TECH_TEXT_LINES,
        ' zzp_tooltip_tech_desc:0 "Only here to make a tall tooltip."',
        ' zzp_tooltip_tech_title:0 "Unlock note (long text test)"',
        ' zzp_tooltip_tech_longdesc:0 "%s"' % "\\n".join("line %03d tooltip_fit stress" % (i + 1)
                                                       for i in range(TECH_TEXT_LINES)),
    ])
    for folder, body in (("simp_chinese", chinese), ("english", english)):
        path = os.path.join(mod_dir, "localisation", folder, "zz_tooltip_stress_l_%s.yml" % folder)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        # 游戏的本地化文件必须是 UTF-8 **带 BOM**，否则整份文件不加载
        open(path, "w", encoding="utf-8-sig", newline="\n").write("\n".join(body) + "\n")


def write_stress_tech(mod_dir):
    """开局就能研的测试科技：解锁说明是一条 150 行的长文本，tooltip 一屏肯定装不下。"""
    folder = os.path.join(mod_dir, "common", "technology")
    os.makedirs(folder, exist_ok=True)
    path = os.path.join(folder, "zz_tooltip_stress_tech.txt")
    text = """# tooltip_fit 压测科技：开局就在科研候选里，hover 它 -> 一屏装不下的长 tooltip
# 想让它开局直接送（那样就没候选可以 hover 了）：把 start_tech = yes 取消注释
zzp_tooltip_tech = {
\tarea = physics
	tier = 1
\tcost = 50
\tcategory = { computing }
\t# start_tech = yes
\tpotential = { always = yes }
\tweight_modifier = { factor = 1000 }

\tprereqfor_desc = {
\t\tcustom = {
\t\t\ttitle = "zzp_tooltip_tech_title"
\t\t\tdesc = "zzp_tooltip_tech_longdesc"
\t\t}
\t}
}
"""
    open(path, "w", encoding="utf-8", newline="\n").write(text)


def main():
    mod_dir = arg("mod-dir", DEFAULT_MOD)
    game = arg("game", "")
    if not game:
        for candidate in GAME_CANDIDATES:
            if candidate and os.path.exists(candidate):
                game = os.path.dirname(candidate) if candidate.endswith(".exe") else candidate
                break
    if not game or not os.path.isdir(game):
        raise SystemExit("找不到游戏目录：用 --game 指定（stellaris.exe 所在目录）")
    if not os.path.isdir(mod_dir):
        raise SystemExit("找不到 mod 目录：%s" % mod_dir)

    ship_keys = sorted(set(harvest_ship_keys(game)) | set(harvest_static_ship_keys(game)))
    ship_count = patch_ship_size(mod_dir, ship_keys)

    tags = tag_keys(mod_dir)
    line_count = write_static_modifier(mod_dir, tags)
    write_events(mod_dir)
    write_stress_tech(mod_dir)
    write_localisation(mod_dir, line_count, tags)

    print("EX_colossus ship_modifier：%d 条" % ship_count)
    print("zzp_tooltip_stress：%d 个 tag × 3 = %d 行" % (len(tags), line_count))
    print("事件：zzp_tooltip.1 / .2")
    print("压测科技：zzp_tooltip_tech（解锁说明 %d 行，开局就能研）" % TECH_TEXT_LINES)
    return 0


if __name__ == "__main__":
    sys.exit(main())
