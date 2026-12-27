"""Check the compact desktop and both directions of migration with Personal."""
import argparse
import hashlib
import json
from pathlib import Path
from zipfile import ZipFile

from PIL import Image
from portable_personal import digest

OUT = Path(__file__).resolve().parents[1]


def report(label):
    return json.loads((OUT / f"FlowDeck-{label}.json").read_text("utf8"))


def check(previous=None):
    if previous:
        return check_upgrade(previous)
    packages = {edition: digest(OUT / f"FlowDeck-{edition}.zip")
                for edition in ("Compact", "Personal")}
    if any(report(k)["sha256"] != v for k, v in packages.items()):
        raise ValueError("Archive digest differs from build report")
    data = report("Compact-desktop")
    desktop = data["editions"]["Compact"]
    with ZipFile(OUT / "FlowDeck-Compact.zip") as z:
        if hashlib.sha256(z.read("FlowDeck.exe")).hexdigest() != desktop["exe_sha256"]:
            raise ValueError("Desktop executable changed")
    if (data["sha256"] != packages["Compact"] or desktop["sha256"] != packages["Compact"]
            or data["export_counts"] != [205, 5, 200] or desktop["search"]["cycles"] != 50
            or desktop["search"]["labels"] <= 0):
        raise ValueError("Incomplete desktop evidence")
    for dpi in (96, 192):
        for view in ("panel", "second", "history", "draft"):
            key = f"{view}{dpi}"
            frame = desktop["frames"][key]
            with Image.open(OUT / f"FlowDeck-Compact-Synthetic-{key}.png") as image:
                if (list(image.size) != frame["size"]
                        or hashlib.sha256(image.tobytes()).hexdigest() != frame["pixels"]):
                    raise ValueError(f"Frame mismatch: {key}")
    for label, routes, checks in [
        ("transfer", [["Compact","Compact-copy"],["Personal","Compact"],["Compact-copy","Personal"]],
         {"private markers excluded","backup restore after restart","six sections after restart"}),
        ("private", [["Compact","Personal"],["Personal","Compact"]],
         {"nonempty history preserved","wrong password","pin position, zoom, opacity, lock and pixels"})]:
        data = report("Compact-" + label)
        if data["packages"] != packages or data["routes"] != routes or not checks.issubset(data["checks"]):
            raise ValueError(f"Incomplete {label} evidence")
    print("PASS Compact desktop, 8 frames, 3 settings and 2 private transfer routes")


def check_upgrade(previous):
    packages={}
    for key,directory in (("Previous",previous),("Compact",OUT)):
        archive=directory/"FlowDeck-Compact.zip"
        packages[key]=digest(archive)
        if packages[key]!=json.loads(archive.with_suffix(".json").read_text("utf8"))["sha256"]:
            raise ValueError(f"Wrong {key} archive")
    data=report("Compact-desktop")
    desktop=data["editions"]["Compact"]
    with ZipFile(OUT/"FlowDeck-Compact.zip") as z:
        if hashlib.sha256(z.read("FlowDeck.exe")).hexdigest()!=desktop["exe_sha256"]:
            raise ValueError("Executable mismatch")
    if (data["sha256"]!=packages["Compact"] or desktop["sha256"]!=data["sha256"]
            or data["export_counts"]!=[205,5,200] or desktop["search"]["cycles"]!=50
            or desktop["search"]["labels"]<=0):
        raise ValueError("History evidence incomplete")
    rows=[]
    for dpi in (96,120,144,168,192):
        links=[]
        for view,label in (("panel","首页"),("second","翻页"),("history","历史"),("draft","编辑")):
            key=f"{view}{dpi}"
            path=OUT/f"FlowDeck-Compact-Synthetic-{key}.png"
            frame=desktop["frames"][key]
            with Image.open(path) as im:
                if list(im.size)!=frame["size"] or hashlib.sha256(im.tobytes()).hexdigest()!=frame["pixels"]:
                    raise ValueError(f"Frame mismatch: {key}")
            links.append(f"[{label}]({path.name})")
        m=desktop["history_by_dpi"][str(dpi)]
        rows.append(f"|{dpi*100//96}%|{m['idle_private']:.2f}|{m['idle_working']:.2f}|{m['four_queries_ms']:.0f}|{' · '.join(links)}|")
    for label,routes,checks in [
        ("credential-transfer",[["Compact","Compact-copy"],["Previous","Compact"],["Compact-copy","Previous"]],
         {"private markers excluded","backup restore after restart","six sections after restart",
          "real Windows DPAPI with offline fixture token","clean destination stays disconnected",
          "local credentials and URLs excluded from configuration exports and backups"}),
        ("private",[["Compact","Previous"],["Previous","Compact"]],
         {"wrong password","nonempty history preserved","selected screenshots","pin position, zoom, opacity, lock and pixels"})]:
        result=json.loads((OUT/f"upgrade-FlowDeck-Compact-{label}.json").read_text("utf8"))
        if result["packages"]!=packages or result["routes"]!=routes or not checks.issubset(result["checks"]):
            raise ValueError(f"Migration report mismatch: {label}")
    summary=[
        "# FlowDeck 精简版桌面与迁移验收","",
        f"在同一台 Windows 电脑上用独立临时目录验证 {previous.name} 与 {OUT.name} 双向迁移，以及 {OUT.name} 同版配置迁移。未连接真实 NAS，未读写系统剪贴板。","",
        "默认导出未携带测试凭据、连接地址和私人标记。单独迁移私人内容时，核对了错误密码、非空历史保护、截图和贴图的像素、位置、缩放、锁定与透明度。","",
        "## 隔离桌面","",
        "每档使用 100 张合成图片、100 条文字及 1 条固定文字。隐藏历史窗口五秒后测量内存。单次结果受缓存和进程调度影响。缩放由测试程序指定，未测试实体多屏切换。","",
        "|缩放|私有内存 MiB|工作集 MiB|四次查询合计 ms|界面截图|","|---|---:|---:|---:|---|",*rows,"",
        "独立容量测试核对 200 条最近记录和 5 条固定记录的顺序。动作搜索完成 50 轮。","",
        "[桌面数据](FlowDeck-Compact-desktop.json) · [配置与凭据](upgrade-FlowDeck-Compact-credential-transfer.json) · [私人内容](upgrade-FlowDeck-Compact-private.json)"]
    (OUT/"桌面与迁移验收.md").write_text("\n".join(summary)+"\n","utf8")
    print("PASS 20 frame hashes, 5 DPI levels, history, 3 settings and 2 private routes")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--packages",type=Path,default=OUT)
    parser.add_argument("--previous",type=Path)
    parser.add_argument("--run", action="store_true")
    args = parser.parse_args()
    OUT=args.packages.resolve()
    if args.run:
        import profile_portable, verify_settings_transfer, verify_private_transfer
        profile_portable.profile_history(compact=True,packages=OUT)
        verify_settings_transfer.main(compact=True,packages=OUT,previous=args.previous,credentials=bool(args.previous))
        verify_private_transfer.main(compact=True,packages=OUT,previous=args.previous)
    check(args.previous)
