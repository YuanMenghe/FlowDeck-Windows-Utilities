"""Exercise installed CLIs against simulated upstreams in a freshly unpacked ZIP."""
import argparse
from pathlib import Path
import os
import hashlib
import json
import subprocess
import tempfile
import zipfile

ROOT=Path(__file__).resolve().parent


def verify(edition, packages=ROOT.parent):
    if edition not in ("Basic","Basic-MSVC","OCR","Documents","Offline","Personal","Compact"):
        raise ValueError(edition)
    with tempfile.TemporaryDirectory(prefix="flowdeck-cli-") as folder:
        root=Path(folder)
        path=packages/f"FlowDeck-{edition}.zip"
        with path.open("rb") as f:
            digest=hashlib.file_digest(f,"sha256").hexdigest()
        if edition in ("Personal","Compact"):
            assert digest==json.loads(path.with_suffix(".json").read_text("utf8"))["sha256"]
        with zipfile.ZipFile(path) as archive:
            archive.extractall(root)
        for module in ("test_translate_ui.py","test_codex_translate.py"):
            (root/module).write_bytes((ROOT/"src"/module).read_bytes())
        env={key:os.environ[key] for key in ("SystemRoot","WINDIR","COMSPEC","PATH")}
        # Discovery uses the npm install under APPDATA. The CLI itself receives
        # a fresh profile from harness._private_cli, as in the installed app.
        env.update(LOCALAPPDATA=folder,APPDATA=os.environ["APPDATA"],TEMP=folder,TMP=folder,USERPROFILE=folder,
                   FLOWDECK_TEST_DSH="1",FLOWDECK_TEST_OC="1",FLOWDECK_TEST_CODEX="1")
        subprocess.run([root/"runtime/python.exe","-B","-X","utf8","-c","""
from pathlib import Path
import sys,unittest
root=Path.cwd()
sys.path[:0]=[str(root/"src"),str(root)]
import translate_ui,harness,codex_translate
import threading
from unittest.mock import patch
from docx import Document
sample=root/"consent.docx"
out=root/"result.docx"
doc=Document()
doc.add_paragraph("Example 12")
doc.save(sample)
check=unittest.TestCase()
with patch.object(harness,"translate",side_effect=AssertionError("unexpected request")) as send, patch.object(translate_ui,"_exchange",return_value=None) as cache:
    for provider in ("claude-login","claude-api","opencode-go-cli","opencode-console","codex-api","dsh-api","loopback"):
        args=(sample,out,provider,"demo","zh",threading.Event())
        cache.reset_mock()
        for flag in (False,None,1,"true"):
            with check.assertRaisesRegex(translate_ui.sy.Error,"未确认"):
                translate_ui._process(*args,agreed=flag)
        cache.assert_not_called()
        with check.assertRaisesRegex(translate_ui.sy.Error,"取消"):
            translate_ui._process(*args,agreed=True,review=lambda *_:False)
        assert not out.exists()
        assert all(call.args[0]==b"GET" for call in cache.call_args_list)
    send.assert_not_called()
print("PASS seven provider consent and batch cancellation checks",flush=True)
for m in (translate_ui,harness,codex_translate):
    assert Path(m.__file__).parent==root/"src"
behavior=unittest.defaultTestLoader.loadTestsFromNames([
    "test_translate_ui.TranslationTests.test_console_cache_and_consent",
    "test_translate_ui.TranslationTests.test_review_cancel_second_batch",
    "test_translate_ui.TranslationTests.test_invalid_cache_no_external_fallback",
    "test_translate_ui.TranslationTests.test_invalid_model_output_not_cached",
    "test_translate_ui.TranslationTests.test_cache_failure_after_save",
])
local=unittest.TextTestRunner(verbosity=2).run(behavior)
if local.testsRun!=5 or local.skipped or not local.wasSuccessful():
    raise SystemExit(1)
suite=unittest.defaultTestLoader.loadTestsFromNames([
    "test_translate_ui.OpenCodeGo.test_private_cli",
    "test_translate_ui.Dsh.test_loopback",
    "test_codex_translate.Tests.test_real_cli",
    "test_translate_ui.RunningCancellation",
])
result=unittest.TextTestRunner(verbosity=2).run(suite)
if result.testsRun!=6 or result.skipped or not result.wasSuccessful():
    raise SystemExit(1)
"""],cwd=root,env=env,timeout=180,check=True)
    report={"sha256":digest,"consent_and_batch_cancel":7,"cache_and_document_failure_cases":5,
            "real_cli_with_mock_response":["OpenCode","DSH","Codex"],
            "running_cancel":["OpenCode","DSH","Codex"],"paid_api_test":False}
    (packages/f"FlowDeck-{edition}-harness.json").write_text(json.dumps(report,indent=2),"utf8")
    print(edition,"PASS",flush=True)


if __name__=="__main__":
    parser=argparse.ArgumentParser()
    parser.add_argument("editions",nargs="*",default=["Offline"])
    parser.add_argument("--packages",type=Path,default=ROOT.parent)
    args=parser.parse_args()
    for name in args.editions:
        verify(name,args.packages)
