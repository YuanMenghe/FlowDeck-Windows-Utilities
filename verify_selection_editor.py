"""Run from the source root beside trusted, locally built portable archives."""
from pathlib import Path
import os, zipfile,tempfile,sys,subprocess
for version in ['Basic-MSVC','Basic','OCR','Documents','Offline']:
 with tempfile.TemporaryDirectory(dir='..') as tmp:
  root=Path(tmp).resolve()
  with zipfile.ZipFile('../FlowDeck-'+version+'.zip') as z:
   assert z.read('src/notes_ui.py')==Path('src/notes_ui.py').read_bytes()
   z.extractall(root)
  env=dict(os.environ,LOCALAPPDATA=str(root/'isolated'),PATH=os.environ['SystemRoot']+'\\System32')
  tests=Path('src/test_notes_ui.py').resolve()
  subprocess.run([root/'runtime/python.exe','-B','-X','utf8','-c',"""
import sys,runpy,pathlib
sys.path.insert(0,str(pathlib.Path.cwd()/'src'))
import notes_ui as l
assert pathlib.Path(l.__file__).is_relative_to(pathlib.Path.cwd()/'src')
import unittest
suite=unittest.TestSuite()
cls=runpy.run_path(sys.argv[1])['SelectionEditor']
for name in unittest.defaultTestLoader.getTestCaseNames(cls):
 if name.startswith('test_'):suite.addTest(cls(name))
res=unittest.TextTestRunner().run(suite)
assert res.wasSuccessful() and res.testsRun==5 and not res.skipped
""",tests],cwd=root,env=env,check=True,timeout=75)
  script=r"""
import sys,runpy,tkinter as tk,time
def drive(root):
 root.withdraw()
 def children(w):
  for child in w.winfo_children():
   yield child
   yield from children(child)
 buttons={w.cget('text'):w for w in children(root) if w.winfo_class()=='TButton'}
 draft=[w for w in children(root) if w.winfo_class()=='Text'][-1]
 choice=sys.argv[3]
 original=draft.get("1.0","end-1c")
 if choice=='取消':
  buttons[choice].invoke()
  return
 if choice=='编辑':
  draft.insert('end','，手动')
 elif choice=='文本流程':
  buttons[choice].invoke()
  win=next(w for w in children(root) if isinstance(w,tk.Toplevel))
  win.withdraw()
  tools={w.cget('text'):w for w in children(win) if w.winfo_class()=='TButton'}
  picker=next(w for w in children(win) if w.winfo_class()=='TCombobox')
  for index in (0,1,2):
   picker.current(index)
   tools['添加'].invoke()
  tools['保存步骤'].invoke()
  for _ in range(3):tools['单步'].invoke()
  assert draft.get("1.0","end-1c")==original
  tools['放回预览'].invoke()
  assert draft.get("1.0","end-1c")=='甲\n乙'
 else:
  buttons[choice].invoke()
  before=time.monotonic()
  while buttons[choice].instate(['disabled']):
   root.update()
   assert time.monotonic()-before<40
   time.sleep(.02)
  assert draft.get("1.0","end-1c")!=original
 buttons['确认替换'].invoke()
tk.Tk.mainloop=drive
runpy.run_path("src/notes_ui.py",run_name="__main__")
"""
  for choice,source in [('取消','取消'),('编辑','原文'),('文本流程',' 甲 \n\n甲\n 乙 ')]+([('译为中文','The response rate was 12.5%.'),('译为英文','有效率为12.5%。')] if version=='Offline' else []):
   output=subprocess.run([root/'runtime/python.exe','-E','-P','-B','-X','utf8','-c',script,'edit_selection','--selection-bytes='+str(len(source.encode())),choice],cwd=root,env=env,input=source.encode(),capture_output=True,timeout=70)
   assert output.returncode==0,output.stderr
   assert output.stdout.startswith(b'FD-END\n'),output.stdout
   data=output.stdout[7:]
   if choice=='取消':assert not data
   else:
    assert data.startswith(b"FD-APPLY\n") and int.from_bytes(data[9:13],"little")==len(data)-13,data
    value=data[13:].decode()
    if choice=='编辑':assert value==source+'，手动'
    elif choice=='文本流程':assert value=='甲\n乙'
    else:
     print(value)
     assert '12.5' in value and value!=source
  print(version,'OK',flush=True)
