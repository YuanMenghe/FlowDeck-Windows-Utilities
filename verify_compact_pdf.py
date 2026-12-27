import argparse,tempfile,zipfile,sys,subprocess,os,hashlib,json
from pathlib import Path
if not __debug__:raise SystemExit('Assertions required')
parser=argparse.ArgumentParser()
parser.add_argument("directory",type=Path)
parser.add_argument("--word",action="store_true",help="Allow an isolated installed Word instance for a synthetic DOCX")
args=parser.parse_args()
os.chdir(args.directory)
with tempfile.TemporaryDirectory() as tmp:
 root=Path(tmp)
 manifest=json.loads(Path("packages.json").read_text())
 for name in ["FlowDeck-Compact.zip","FlowDeck-Connect-source.zip"]:
  assert hashlib.sha256(Path(name).read_bytes()).hexdigest()==manifest[name]["sha256"]
  with zipfile.ZipFile(name) as z:
   if "source" in name:
    for script in ("src/pdf_local.py","src/notes_ui.py","src/convert_local.py"):
     assert (root/script).read_bytes()==z.read(script)
    z.extract("src/test_pdf_local.py",root)
   else:z.extractall(root)
 profile=root/"profile"
 profile.mkdir()
 env={k:os.environ[k] for k in ('WINDIR','SystemRoot','COMSPEC')}
 env.update(PATH=str(Path(env['WINDIR'])/'System32'),APPDATA=str(profile),
            LOCALAPPDATA=str(profile),USERPROFILE=str(profile),TEMP=str(profile),TMP=str(profile))
 sys.path.insert(0,str(Path(__file__).resolve().parent/'src'))
 from test_pdf_local import make_pages
 for title,count in (("A",4),("B",2)):make_pages(root/(title+".pdf"),title,count)
 env["FLOWDECK_TEST_PAGES"]=str(root)
 if args.word:
  # Installed Office and its add-ins expect a normal Windows user profile.
  # Keep application preference tests isolated in the regular pass.
  env.update({k:os.environ[k] for k in ("USERPROFILE","TEMP","TMP","APPDATA","LOCALAPPDATA","ProgramFiles","ProgramData","PATH")})
  env["FLOWDECK_TEST_WORD"]="1"
 code="import sys,unittest;sys.path.insert(0,'src');unittest.main(module=None,argv=['test','-v','test_pdf_local'])"
 if args.word:code=code.replace("'test_pdf_local'","'test_pdf_local.PageTools.test_mixed_office'")
 p=subprocess.run([root/'runtime/python.exe','-I','-B','-X','utf8','-c',code],env=env,cwd=root,timeout=120,stderr=-2,stdout=-1)
 Path("pdf-word-tests.txt" if args.word else "pdf-tests.txt").write_bytes(p.stdout)
 if args.word and (b"test_mixed_office" not in p.stdout or b"skipped" in p.stdout):
  raise SystemExit("Installed Word route not verified")
 print(p.stdout.decode('utf8','replace')[-900:])
 sys.exit(p.returncode)
