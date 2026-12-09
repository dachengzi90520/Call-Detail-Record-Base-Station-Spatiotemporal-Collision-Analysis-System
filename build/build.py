r"""话单基站时空碰撞分析系统 V2.0.1 —— 打包脚本（一条命令、可重复执行、幂等）。

用法：
    D:\python312\python.exe build\build.py

产物：
    发布\文件夹版\<名称>.exe  + _internal\      onedir（推荐分发形态）
    发布\单文件版\<名称>.exe                    onefile
    发布\使用说明.txt
中间产物（可整目录删除）：
    .tmp\pybuild\                                构建工作区、日志、验证副本
"""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
BUILD = os.path.join(ROOT, "build")
SPEC = os.path.join(BUILD, "app.spec")
ICON = os.path.join(BUILD, "icon.ico")
VERSION_FILE = os.path.join(BUILD, "version_info.txt")

NAME = "话单基站时空碰撞分析系统V2.0.1"
RELEASE = os.path.join(ROOT, "发布")
TMP = os.path.join(ROOT, ".tmp")
WORK = os.path.join(TMP, "pybuild")
LOGS = os.path.join(WORK, "logs")
VERIFY = os.path.join(WORK, "verify")
PKGS = os.path.join(ROOT, ".pkgs")
SHIM = os.path.join(TMP, "pyshim")
README = os.path.join(RELEASE, "使用说明.txt")

VERSION_TEXT = """VSVersionInfo(
  ffi=FixedFileInfo(
    filevers=(2, 0, 1, 0),
    prodvers=(2, 0, 1, 0),
    mask=0x3f,
    flags=0x0,
    OS=0x40004,
    fileType=0x1,
    subtype=0x0,
    date=(0, 0),
  ),
  kids=[
    StringFileInfo(
      [
        StringTable(
          '080404b0',
          [
            StringStruct('CompanyName', '济宁经侦'),
            StringStruct('FileDescription', '话单基站时空碰撞分析系统'),
            StringStruct('FileVersion', '2.0.1.0'),
            StringStruct('InternalName', '话单基站时空碰撞分析系统'),
            StringStruct('LegalCopyright', '© 2026 济宁经侦 田成'),
            StringStruct('OriginalFilename', '话单基站时空碰撞分析系统V2.0.1.exe'),
            StringStruct('ProductName', '话单基站时空碰撞分析系统'),
            StringStruct('ProductVersion', '2.0.1.0'),
          ],
        )
      ]
    ),
    VarFileInfo([VarStruct('Translation', [2052, 1200])]),
  ],
)
"""

README_TEXT = """话单基站时空碰撞分析系统 V2.0.1　　　© 2026 济宁经侦 田成

一、双击哪个
1. 推荐：双击「发布\\文件夹版\\话单基站时空碰撞分析系统V2.0.1.exe」。
   同目录下的 _internal 文件夹是运行必需文件：不要删除、不要改名，
   也不要只单独拷贝这一个 exe。
2. 备用：双击「发布\\单文件版\\话单基站时空碰撞分析系统V2.0.1.exe」，只有一个 exe，方便拷贝；首次启动需要自解压，比文件夹版慢（约 5～15 秒）。

二、参数是什么（界面上）
- 时间区间：默认 5 分钟（1～1440）。判定「同时出现」允许的时间跨度，越小越严格。
- 同时出现号码数：默认 2（2～50）。同一基站在时间区间内至少出现多少个不同号码才输出，越大越严格。
- 灵敏度：V2 新增的三档下拉框，怎么选看第一节，默认「标准」。
- 输出路径：默认存在本程序所在文件夹的「碰撞结果」子文件夹里（没有会自动建），文件名 话单碰撞分析_年月日_时分秒.xlsx；也可点「浏览…」自己选别的位置。
- 数据输入：把 xlsx 文件拖进窗口，或点「＋ 添加文件」（可一次多选、可加多次）。
- 表头只需 3 列必需（开始时间/本方号码/基站地址），IMSI/IMEI/LAC/CI 等整列缺失也能分析。

三、灵敏度三档（V2 新增：地址多像才算同一个基站）
- 严格：去掉括号后完全一样才算同一个站，最保守，绝不误合并，结果最少。
- 标准：默认就用这档，相似度 0.86 以上算同一个站，准确和结果量都兼顾。
- 宽松：相似度 0.78 就算同一个站，结果更多，误合并的风险也更高。
- 拿不准就用默认「标准」；换档结果不一样是正常的，不是出错。

四、去括号规则（V2 新增：分析前自动做，不动你的原始文件）
- 「基站地址」里所有括号连同括号里的内容先删掉，只留括号外的主干。
- 中文（）、英文()、【】、[]、｛｝、{} 都算；嵌套括号、落单的半个括号也一并处理。
- 例：「山东金乡曼哈顿1号楼（金乡街道）」先变成「山东金乡曼哈顿1号楼」。

五、结果第 5 列是什么（V2 新增）
- 第 5 列「合并地址写法数」：这一行由几种原始写法合并而来。1 = 没合并过，3 = 3 种写法被认成同一个站。
- 列的顺序：基站地址 / {N}分钟内同时出现的目标号码数量 / 开始时间 / 本方号码 / 合并地址写法数。
- 排序没变：先按号码数量从多到少，数量相同再按开始时间从早到晚；基站地址显示这一组里信息最全的那条（最长、含括号详情的）。

六、结果在哪（重要，先看这一段）
- 真实路径以日志里的「结果文件：…」为准，完成后可点「打开输出文件夹」直接定位。
- 默认输出目录是「程序所在目录\\碰撞结果」子文件夹（不存在会自动创建）；这样定是因为火绒、360 等安全软件会拦住陌生程序往桌面、文档里写。
- 万一目标目录被安全软件拦住，程序会「自动改存」到能写的地方，
  并在日志和结果摘要里写明「已自动改存：<真实路径>」，结果不会丢。
- 想直接存到桌面：先把本程序加入火绒/360 的信任区（白名单），再点「浏览…」选桌面。
- 没加信任之前，别把输出路径选到桌面、文档这类被保护的目录。
- 开始前若弹出「输出目录被安全软件拦截」的对话框，选「改用该路径继续」即可。

七、遇到问题和卸载
- 项目根目录「开发文档.txt」：数据格式、算法口径、已知限制。
- 窗口一闪而过、报缺少 DLL 或界面打不开：请用「文件夹版」，并确认 _internal 完整。
- 本程序不写注册表，直接删除整个文件夹即可（文件夹版）；单文件版删掉 exe 即可。
"""


def say(text: str) -> None:
    print(text, flush=True)


def rmtree(path: str) -> None:
    if os.path.isdir(path):
        shutil.rmtree(path, ignore_errors=True)


def rmtree_clean(path: str, what: str) -> None:
    """清空目录；删不干净就立刻报错——宁可不构建，也不留下半残目录。"""
    if not os.path.isdir(path):
        return
    try:
        shutil.rmtree(path)
    except OSError as exc:
        raise SystemExit(
            "清理失败：%s 删不掉，构建已中止（不留下半残目录）。\n"
            "多为文件被占用（Excel、资源管理器、安全软件实时防护正在使用），"
            "请关闭相关窗口或稍等几秒后重跑。\n路径：%s\n原因：%s"
            % (what, path, exc))


def clear_dir(path: str, what: str) -> None:
    """只清空目录内容，保留目录本身。

    资源管理器、安全软件实时防护、工作区监视器会持有目录句柄，导致目录本身
    删不掉（WinError 32）。这种情况下继续用原目录、把内容清干净即可，既不留
    旧产物，也不会把发布目录删成半残目录。
    """
    if not os.path.isdir(path):
        return
    for name in os.listdir(path):
        target = os.path.join(path, name)
        try:
            if os.path.isdir(target) and not os.path.islink(target):
                shutil.rmtree(target)
            else:
                os.remove(target)
        except OSError as exc:
            raise SystemExit(
                "清理失败：%s 删不掉，构建已中止（不留下半残目录）。\n"
                "多为文件被占用（Excel、资源管理器、安全软件实时防护正在使用），"
                "请关闭相关窗口后重跑。\n路径：%s\n原因：%s"
                % (what, target, exc))


def clear_release() -> None:
    """清掉 发布 下所有旧产物；容器目录本身可能是被占用的，只清内容。"""
    if not os.path.isdir(RELEASE):
        return
    for name in os.listdir(RELEASE):
        target = os.path.join(RELEASE, name)
        if os.path.isdir(target) and not os.path.islink(target):
            clear_dir(target, "旧产物")
        else:
            try:
                os.remove(target)
            except OSError as exc:
                raise SystemExit(
                    "清理失败：旧产物删不掉，构建已中止（不留下半残目录）。\n"
                    "路径：%s\n原因：%s" % (target, exc))


def move(src: str, dst: str) -> None:
    """把 src（文件或目录）就位到 dst；dst 目录已存在且删不掉时，按内容合并。"""
    if not os.path.isdir(src):
        if os.path.isfile(dst):
            os.remove(dst)
        os.makedirs(os.path.dirname(dst), exist_ok=True)
        shutil.move(src, dst)
        return
    if not os.path.isdir(dst):
        if os.path.isfile(dst):
            os.remove(dst)
        os.makedirs(os.path.dirname(dst), exist_ok=True)
        shutil.move(src, dst)
        return
    clear_dir(dst, "目标目录")
    for name in os.listdir(src):
        inner = os.path.join(dst, name)
        if os.path.isdir(inner):
            rmtree(inner)
        elif os.path.isfile(inner):
            os.remove(inner)
        shutil.move(os.path.join(src, name), inner)
    rmtree(src)


def dir_size(path: str) -> tuple:
    total = 0
    files = 0
    for base, _dirs, names in os.walk(path):
        for name in names:
            try:
                total += os.path.getsize(os.path.join(base, name))
            except OSError:
                pass
            files += 1
    return total, files


def prepare_env() -> None:
    os.makedirs(os.path.join(TMP, "temp"), exist_ok=True)
    temp = os.path.join(TMP, "temp")
    os.environ["TEMP"] = temp
    os.environ["TMP"] = temp

    profile = os.environ.get("USERPROFILE", "")
    if not profile:
        drive = os.environ.get("HOMEDRIVE", "")
        leaf = os.environ.get("HOMEPATH", "")
        profile = (drive + leaf) if drive and leaf else os.path.join(
            os.environ.get("SystemDrive", "C:") + os.sep, "Users", os.environ.get("USERNAME", "user"))
    os.environ["USERPROFILE"] = profile
    drive, tail = os.path.splitdrive(os.path.abspath(profile))
    if not os.environ.get("HOMEDRIVE"):
        os.environ["HOMEDRIVE"] = drive or "C:"
    if not os.environ.get("HOMEPATH"):
        os.environ["HOMEPATH"] = tail or os.sep
    os.environ.setdefault("APPDATA", os.path.join(profile, "AppData", "Roaming"))
    os.environ.setdefault("LOCALAPPDATA", os.path.join(profile, "AppData", "Local"))

    parts = [PKGS] + ([SHIM] if os.path.isdir(SHIM) else [])
    if os.path.isdir(PKGS):
        parts.append(os.environ.get("PYTHONPATH", ""))
    os.environ["PYTHONPATH"] = os.pathsep.join([p for p in parts if p])
    if PKGS not in sys.path:
        sys.path.insert(0, PKGS)


def make_icon(path: str) -> None:
    from PIL import Image, ImageChops, ImageDraw, ImageFilter

    size = 1024
    space = "#071019"
    grid = "#1A8E92"
    glow = "#2BE9E0"

    canvas = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    ImageDraw.Draw(canvas).rounded_rectangle(
        [0, 0, size - 1, size - 1], radius=int(size * 0.22), fill=space)

    lattice = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    pen = ImageDraw.Draw(lattice)
    step = size / 8.0
    wire = max(2, int(size * 0.006))
    for idx in range(1, 8):
        pos = idx * step
        pen.line([(pos, 0), (pos, size)], fill=(26, 142, 146, 104), width=wire)
        pen.line([(0, pos), (size, pos)], fill=(26, 142, 146, 104), width=wire)
    mask = Image.new("L", (size, size), 0)
    ImageDraw.Draw(mask).rounded_rectangle(
        [0, 0, size - 1, size - 1], radius=int(size * 0.22), fill=255)
    lattice.putalpha(ImageChops.multiply(lattice.getchannel("A"), mask))
    canvas.alpha_composite(lattice)

    halo = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    ImageDraw.Draw(halo).ellipse(
        [size * 0.30, size * 0.30, size * 0.70, size * 0.70], fill=(43, 233, 224, 38))
    canvas.alpha_composite(halo.filter(ImageFilter.GaussianBlur(size * 0.045)))

    glyph = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    pen = ImageDraw.Draw(glyph)
    middle = size / 2.0
    ring = size * 0.235
    offset = size * 0.145
    stroke = int(size * 0.030)
    for sign in (-1, 1):
        centre = middle + sign * offset
        pen.ellipse([centre - ring, middle - ring, centre + ring, middle + ring],
                    outline=glow, width=stroke)
    pen.ellipse([middle - size * 0.115, middle - size * 0.115,
                 middle + size * 0.115, middle + size * 0.115],
                outline=(43, 233, 224, 210), width=int(size * 0.014))
    pen.ellipse([middle - size * 0.072, middle - size * 0.072,
                 middle + size * 0.072, middle + size * 0.072], fill=glow)
    canvas.alpha_composite(glyph)

    ImageDraw.Draw(canvas).rounded_rectangle(
        [0, 0, size - 1, size - 1], radius=int(size * 0.22),
        outline=grid, width=max(2, int(size * 0.012)))

    preview = os.path.join(WORK, "icon_preview.png")
    os.makedirs(WORK, exist_ok=True)
    canvas.resize((256, 256), Image.LANCZOS).save(preview, format="PNG")
    canvas.save(path, format="ICO",
                sizes=[(16, 16), (24, 24), (32, 32), (48, 48), (64, 64), (128, 128), (256, 256)])
    say("图标已生成：%s（含 16/24/32/48/64/128/256 尺寸，预览 %s）" % (path, preview))


def write_version_info(path: str) -> None:
    with open(path, "w", encoding="utf-8", newline="\n") as fh:
        fh.write(VERSION_TEXT)
    say("版本信息已生成：%s" % path)


def pyinstaller(mode: str, console: bool, distpath: str, tag: str) -> float:
    os.makedirs(distpath, exist_ok=True)
    os.makedirs(LOGS, exist_ok=True)
    env = os.environ.copy()
    env["PKG_ROOT"] = ROOT
    env["PKG_NAME"] = NAME
    env["PKG_MODE"] = mode
    env["PKG_CONSOLE"] = "1" if console else "0"
    cmd = [sys.executable, "-m", "PyInstaller", "--noconfirm",
           "--distpath", distpath, "--workpath", os.path.join(WORK, "work_" + tag), SPEC]
    log = os.path.join(LOGS, tag + ".log")
    started = time.time()
    with open(log, "wb") as sink:
        proc = subprocess.run(cmd, cwd=ROOT, env=env, stdin=subprocess.DEVNULL,
                              stdout=sink, stderr=sink)
    elapsed = time.time() - started
    if proc.returncode != 0:
        with open(log, encoding="utf-8", errors="replace") as fh:
            tail = fh.read().splitlines()[-40:]
        raise SystemExit("构建失败：%s（%.1fs）\n日志：%s\n%s"
                         % (tag, elapsed, log, "\n".join(tail)))
    say("  完成 %-9s %.1fs（日志 %s）" % (tag, elapsed, log))
    return elapsed


def report() -> None:
    say("")
    say("产物清单：")
    for folder in ("文件夹版", "单文件版"):
        path = os.path.join(RELEASE, folder)
        exe = os.path.join(path, NAME + ".exe")
        if os.path.isfile(exe):
            say("  %-46s %12s B" % (exe, format(os.path.getsize(exe), ",")))
        inner = os.path.join(path, "_internal")
        if os.path.isdir(inner):
            total, files = dir_size(inner)
            say("  %-46s %12s B（%d 个文件）" % (inner + os.sep, format(total, ","), files))
    if os.path.isfile(README):
        say("  %-46s %12s B" % (README, format(os.path.getsize(README), ",")))
    total, files = dir_size(RELEASE)
    say("  发布\\ 合计：%s B / %d 个文件" % (format(total, ","), files))
    exe = os.path.join(VERIFY, NAME + ".exe")
    if os.path.isfile(exe):
        total, _files = dir_size(VERIFY)
        say("  验证副本：%s（整目录 %s B）" % (exe, format(total, ",")))


def main(argv=None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    keep = "--keep" in argv
    began = time.time()

    prepare_env()
    say("项目根：%s" % ROOT)
    say("Python ：%s" % sys.executable)

    if not keep:
        clear_release()
        rmtree_clean(WORK, "构建工作区")
    for folder in ("文件夹版", "单文件版", "logs", "verify"):
        os.makedirs(os.path.join(RELEASE, folder) if folder in ("文件夹版", "单文件版")
                    else os.path.join(WORK, folder), exist_ok=True)

    make_icon(ICON)
    write_version_info(VERSION_FILE)
    with open(README, "w", encoding="utf-8", newline="\r\n") as fh:
        fh.write(README_TEXT)
    say("使用说明已生成：%s" % README)

    say("")
    say("构建 onedir（文件夹版，窗口模式）…")
    dist_dir = os.path.join(WORK, "dist_onedir")
    pyinstaller("onedir", False, dist_dir, "onedir")
    move(os.path.join(dist_dir, NAME), os.path.join(RELEASE, "文件夹版"))

    say("构建 onefile（单文件版，窗口模式）…")
    dist_file = os.path.join(WORK, "dist_onefile")
    pyinstaller("onefile", False, dist_file, "onefile")
    move(os.path.join(dist_file, NAME + ".exe"),
         os.path.join(RELEASE, "单文件版", NAME + ".exe"))

    say("构建验证副本（onedir + 控制台，供 --cli 自测）…")
    dist_verify = os.path.join(WORK, "dist_verify")
    pyinstaller("onedir", True, dist_verify, "verify")
    move(os.path.join(dist_verify, NAME), VERIFY)

    report()
    say("")
    say("总耗时 %.1fs" % (time.time() - began))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
