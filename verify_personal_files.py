"""Run file tools from an extracted Personal archive using synthetic data only."""
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import zipfile

ROOT = Path(__file__).resolve().parent
OUT = ROOT.parent
CHECK = r"""
import sys, time, unittest, gc
from pathlib import Path
from unittest.mock import patch
base=Path(sys.executable).resolve().parents[1]
sys.path.insert(0,str(base/'src'))
import notes_ui, rename_ui, tree_ui, pdf_local, pymupdf
for mod in (notes_ui,rename_ui,tree_ui,pdf_local):
    assert Path(mod.__file__).resolve().parent==base/'src'
assert Path(pymupdf.__file__).resolve().is_relative_to(base/'runtime')
root=Path.cwd()/'合成项目'
folder=root/'第一层'/'第二层'/'第三层'
folder.mkdir(parents=True)
(root/'空目录').mkdir()
(root/'第一层'/'同名.txt').write_bytes(b'outside')
sources=[folder/'同名.txt',folder/'报告 甲.md']
for p,body in zip(sources,(b'inner',b'draft')):
    p.write_bytes(body)
def snapshot():
    return {p.relative_to(root):p.read_bytes() for p in root.rglob('*') if p.is_file()}
before=snapshot()
def check_tree(expected):
    assert snapshot()==expected
    view=notes_ui.Window()
    view.root.withdraw()
    view.selected=[root]
    errors=[]
    view.root.report_callback_exception=lambda *args: errors.append(args[1])
    def wait():
        deadline=time.monotonic()+20
        while True:
            view.root.update()
            if errors: raise errors[0]
            if not view.busy: return
            assert time.monotonic()<deadline,'preview timed out'
            time.sleep(.01)
    try:
        with patch.object(view.root,'clipboard_clear') as clear,patch.object(view.root,'clipboard_append') as copy:
            tree_ui.present(view)
            wait()
            mode=next(w for f in view.main.winfo_children() for w in f.winfo_children()
                      if isinstance(w,tree_ui.ttk.Combobox))
            for i in range(3):
                if i:
                    mode.current(i)
                    mode.event_generate('<<ComboboxSelected>>')
                    wait()
                view.buttons[2].invoke()
                assert copy.call_count==clear.call_count==i+1,view.msg.get()
                text=copy.call_args.args[0]
                if i==2:
                    assert sorted(text.splitlines())==sorted(map(str,expected)),text
                else:
                    assert all(s in text for s in ('空目录','第一层','第二层','第三层')),text
                    assert len(text.splitlines())==(5 if i else 5+len(expected)),text
                    for name in {p.name for p in expected}:
                        assert text.count(name)==(0 if i else sum(p.name==name for p in expected)),text
            assert snapshot()==expected
    finally:
        view.root.destroy()
    gc.collect()
check_tree(before)
ui=notes_ui.Window()
ui.root.withdraw()
ui.selected=sources
try:
    edit=rename_ui.present(ui)
    edit.edit.insert("1.end"," 修订")
    ui.root.update()
    stems=[sources[0].stem+" 修订",sources[1].stem]
    assert edit.lines()==stems and snapshot()==before
    edit.mode.set("增加字符")
    edit.rule_fields()
    edit.opts["position"].set("-1")
    for version in ("_v4","_v4.1"):
        edit.opts["value"].set(version)
        ui.root.update()
        assert edit.lines()==[s+version for s in stems] and snapshot()==before
    names=[s+"_v4.1"+p.suffix for s,p in zip(stems,sources)]
    assert edit.full()==names
    after=before.copy()
    for p,name in zip(sources,names):
        after[p.with_name(name).relative_to(root)]=after.pop(p.relative_to(root))
    with patch.object(rename_ui.messagebox,"showerror") as error,patch.object(
        rename_ui.messagebox,"askokcancel",side_effect=[False,True,True]) as ask:
        edit.commit_button.invoke()
        assert ask.call_count==1 and edit.full()==names and snapshot()==before
        edit.commit_button.invoke()
        assert ask.call_count==2 and edit.undo_plan
        check_tree(after)
        edit.undo_button.invoke()
        assert ask.call_count==3 and not edit.undo_plan
        error.assert_not_called()
finally:
    ui.root.destroy()
gc.collect()
check_tree(before)
print("PASS 3 snapshots x 3 copy modes, cancel, commit and undo",flush=True)
suite=unittest.defaultTestLoader.loadTestsFromNames(sys.argv[1:])
result=unittest.TextTestRunner(verbosity=2).run(suite)
assert result.wasSuccessful() and not result.skipped and result.testsRun==len(sys.argv)-1
"""

TESTS = [
    "test_pdf_local.PasswordCopy.test_known_password_route",
    "test_pdf_local.PasswordCopy.test_window",
    "test_pdf_local.PasswordCopy.test_copy",
    "test_pdf_local.PasswordCopy.test_editable_form_copy",
    "test_pdf_local.PasswordCopy.test_reject_complex_forms",
    "test_pdf_local.PasswordCopy.test_form_changed_before_publish",
    "test_pdf_local.PasswordCopy.test_restricted",
    "test_pdf_local.PasswordCopy.test_no_output",
    "test_pdf_local.PasswordCopy.test_publish_retry",
    "test_pdf_local.PageTools.test_merge_split",
    "test_pdf_local.PageTools.test_extract_remove_render",
    "test_pdf_local.PageTools.test_multi_render",
    "test_pdf_local.PageTools.test_first_last_and_split_order",
    "test_pdf_local.PageTools.test_safety",
    "test_pdf_local.PageTools.test_group_order_and_rollback",
    "test_pdf_local.PageTools.test_group_preference",
    "test_rename_ui.BatchTests.test_windows_lock_and_editor_retry",
    "test_rename_ui.BatchTests.test_restart_all_moves",
    "test_rename_ui.BatchTests.test_new_occupant_number_and_undo",
    "test_tree_ui.TreeTests.test_selected_branches",
    "test_tree_ui.TreeTests.test_ui_copy_and_stale_input",
    "test_tree_ui.TreeTests.test_export_preserves_tree_and_no_overwrite",
]


def main(compact=None):
    archive=compact/"FlowDeck-Compact.zip" if compact else OUT/"FlowDeck-Personal.zip"
    with tempfile.TemporaryDirectory() as temp, archive.open("rb") as stream:
        sha=hashlib.file_digest(stream,"sha256").hexdigest()
        if sha!=json.loads(archive.with_suffix(".json").read_text("utf8"))["sha256"]:
            raise ValueError("Build changed")
        base=Path(temp)/"工具箱"
        work=Path(temp)/"样本"
        work.mkdir()
        # Produce independent PDF inputs on the development host. Only the two
        # synthetic files cross into the portable runtime, never ReportLab.
        pages=Path(temp)/"输入"
        pages.mkdir()
        sys.path.insert(0,str(ROOT/"src"))
        try:
            from test_pdf_local import make_pages
            for title,count in (("A",4),("B",2)):
                make_pages(pages/(title+".pdf"),title,count)
        finally:
            sys.path.pop(0)
        with zipfile.ZipFile(stream) as z:
            z.extractall(base)
        for name in ("test_rename_ui.py","test_tree_ui.py","test_pdf_local.py"):
            (base/"src"/name).write_bytes((ROOT/"src"/name).read_bytes())
        env={k:os.environ[k] for k in ("SystemRoot","WINDIR","COMSPEC")}
        env.update(PATH=str(Path(env["SystemRoot"])/"System32"),TEMP=temp,TMP=temp,
                   USERPROFILE=temp,APPDATA=temp,LOCALAPPDATA=temp,FLOWDECK_TEST_PAGES=str(pages))
        subprocess.run([base/"runtime/python.exe","-I","-B","-X","utf8","-c",CHECK,*TESTS],
                       env=env,cwd=work,check=True,timeout=180)
    report=dict(sha256=sha,tests=TESTS,copy_modes=3,snapshots=["original","renamed","restored"],
                clipboard="intercepted",synthetic=True)
    archive.with_name(archive.stem+"-files.json").write_text(json.dumps(report,indent=2),"utf8")


if __name__=="__main__":
    import argparse
    if not __debug__:raise SystemExit("Assertions required")
    parser=argparse.ArgumentParser()
    parser.add_argument("--compact",type=Path)
    main(parser.parse_args().compact)
