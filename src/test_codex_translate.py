"""Optional real CLI, synthetic documents, mocked upstream only."""
import os
import tempfile
import threading
import json
from pathlib import Path
from unittest.mock import patch
import unittest

import codex_translate as codex
import harness


class Tests(unittest.TestCase):
    def inspect(self, responses):
        def mock_run(args,payload,cwd,env,timeout,cancel):
            self.commands.append(args[1:])
            if (payload!=b'' or env['CODEX_HOME']!=cwd or env['USERPROFILE']!=cwd
                    or list(Path(cwd).iterdir()) or 'OPENAI_API_KEY' in env or 'PATH' in env):
                self.bad=True
            return responses.pop(0)
        self.commands=[]
        self.bad=False
        with patch.object(codex,'_exe',return_value='test.exe'), \
                patch.object(harness,'_run',side_effect=mock_run):
            result=codex.inspect_cli()
        self.assertFalse(self.bad)
        return result

    def test_probe_has_empty_input_and_isolated_config(self):
        result=self.inspect([b'codex-cli 0.179.0',b'--no-daemon',
                             b'--ephemeral --no-subagents --ignore-user-config'])
        self.assertEqual(self.commands,[['--version'],['--help'],['exec','--help']])
        self.assertIn('独立 API Key',result)
        self.assertIn('0.179.0',result)

    def test_missing_options(self):
        result=self.inspect([b'codex-cli 99.0.0',b'--no-daemon',b'--no-tools --disable-mcp'])
        self.assertIn('缺少',result)
        self.assertFalse(hasattr(codex,'translate'))

    def test_diagnostics_remap_errors(self):
        with patch.object(codex,'_exe',return_value='test.exe'), \
                patch.object(harness,'_run',side_effect=RuntimeError('private')):
            result=codex.inspect_cli()
            self.assertNotIn('private',result)
            self.assertIn('失败',result)

    def test_absent_cli(self):
        with patch.object(codex,'_exe',return_value=None),patch.object(harness,'_run') as run:
            self.assertIn('未找到',codex.inspect_cli())
            run.assert_not_called()

    def test_request_rejections(self):
        msg=dict(type="message",role="user",content=[dict(type="input_text",text="approved")])
        req=dict(input=[msg],model="translation",store=False)
        codex.check_request(req,b"approved")
        for changed in (dict(store=True),dict(tools=[dict(type="function",name="shell")]),
                        dict(input=[dict(msg,role="developer")]),dict(input=[dict(msg,content=[])])):
            with self.assertRaises(harness.Failure):
                codex.check_request(dict(req,**changed),b"approved")
        self.assertFalse(codex.verified([dict(type="item.completed",item=dict(type="command_execution"))],{}))

    def test_openai_request(self):
        with patch("http.client.HTTPSConnection") as connection:
            client=connection.return_value
            reply=client.getresponse.return_value
            reply.status=200
            message=dict(role="assistant",content='{"blocks":[]}')
            def respond():
                reply.read.return_value=json.dumps(dict(choices=[dict(finish_reason="stop",message=message)]))
                return harness.console_request("fixture","demo",b"approved",openai=True)
            self.assertEqual(respond(),{"blocks":[]})
            connection.assert_called_once_with("api.openai.com",timeout=85)
            method,path,body,headers=client.request.call_args.args
            self.assertEqual((method,path),("POST","/v1/chat/completions"))
            self.assertEqual(json.loads(body),dict(model="demo",stream=False,store=False,messages=[
                dict(role="system",content=harness.SYSTEM),dict(role="user",content="approved")]))
            self.assertNotIn("x-opencode-session",headers)
            message["tool_calls"]=[dict(name="example")]
            with self.assertRaises(harness.Failure):respond()
            reply.status=429
            with self.assertRaisesRegex(harness.Failure,"429"):respond()
            self.assertEqual(client.request.call_count,3)

    @unittest.skipUnless(os.getenv("FLOWDECK_TEST_CODEX")=="1","requires Codex CLI")
    def test_real_cli(self):
        import translate_ui
        from docx import Document
        actual=harness._run
        dirs=[]
        def run(args,payload,cwd,env,*rest):
            self.assertNotIn("fixture-secret",str((args,env)))
            self.assertNotIn("OPENAI_API_KEY",env)
            dirs.append(cwd.parent)
            (cwd/"AGENTS.md").write_text("PROJECT_SENTINEL")
            return actual(args,payload,cwd,env,*rest)
        self.enterContext(patch.object(harness,"_run",side_effect=run))
        api=self.enterContext(patch.object(harness,"console_call",return_value=dict(blocks=[dict(id="b1",text="值 12")])))
        cache=self.enterContext(patch.object(translate_ui,"_exchange",return_value=None))
        with tempfile.TemporaryDirectory() as tmp:
            doc=Document()
            doc.add_paragraph("Value 12")
            src=Path(tmp)/"private.docx"
            dst=Path(tmp)/"translated.docx"
            doc.save(src)
            info=translate_ui._process(src,dst,"codex-api","demo","zh",threading.Event(),
                                      agreed=True,console_key="fixture-secret")
            self.assertEqual(info["sent"],1)
            self.assertEqual(Document(dst).paragraphs[0].text,"值 12")
        api.assert_called_once()
        self.assertEqual(api.call_args.kwargs,dict(openai=True))
        self.assertEqual(json.loads(api.call_args.args[1]),dict(target="zh",blocks=[dict(id="b1",text="Value 12")]))
        self.assertNotIn("fixture-secret",str(cache.call_args_list))
        self.assertTrue(dirs and not any(d.exists() for d in dirs))


if __name__=='__main__':
    unittest.main()
