import json
import os
import sys
import tempfile
import threading
import unittest
from unittest.mock import patch
import harness as h

SRC = [{"id": "a", "text": "Value -12.5% {{name}}"}, {"id": "b", "text": "Hello"}]
DST = [{"id": "a", "text": "值 -12.5% {{name}}"}, {"id": "b", "text": "你好"}]


class HarnessTests(unittest.TestCase):
    def test_console_transport(self):
        with patch("http.client.HTTPSConnection") as connection:
            client=connection.return_value
            reply=client.getresponse.return_value
            reply.status=200
            message={"role":"assistant","content":json.dumps({"blocks":DST})}
            choice={"message":message,"finish_reason":"stop"}
            reply.read.return_value=json.dumps({"choices":[choice]}).encode()
            payload=json.dumps({"blocks":SRC,"target":"zh"}).encode()
            self.assertEqual(h.console_request("dummy","model",payload),{"blocks":DST})
            connection.assert_called_once_with("opencode.ai",timeout=85)
            method,path,body,headers=client.request.call_args.args
            self.assertEqual((method,path),("POST","/inference/openai/v1/chat/completions"))
            self.assertEqual(headers["Authorization"],"Bearer dummy")
            self.assertNotIn(b"dummy",body)
            self.assertEqual(set(json.loads(body)),{"messages","model","stream"})
            self.assertEqual(json.loads(json.loads(body)["messages"][1]["content"])["blocks"],SRC)
            client.close.assert_called_once()
            for status in (301,307,401,403,429,500):
                reply.status=status
                client.request.reset_mock()
                with self.assertRaises(h.Failure):
                    h.console_request("dummy","model",payload)
                self.assertEqual(client.request.call_count,1)
            reply.status=200
            for bad in [dict(choice,finish_reason="length"),
                        dict(choice,message=dict(message,tool_calls=[{"name":"x"}])),
                        dict(choice,message=dict(message,refusal="no"))]:
                reply.read.return_value=json.dumps({"choices":[bad]}).encode()
                with self.assertRaises(h.Failure):h.console_request("dummy","model",payload)

    def test_console_subprocess(self):
        original=h._run
        def fake(cmd,payload,tmp,env,timeout,stop):
            self.assertNotIn("test-secret",str((env,cmd)))
            self.assertNotIn("Hello",str((env,cmd)))
            code="""import runpy,sys
from unittest.mock import patch
import http.client,json
with patch.object(http.client,'HTTPSConnection') as factory:
    response=factory.return_value.getresponse.return_value
    response.status=200
    answer={'role':'assistant','content':json.dumps({'blocks':%r})}
    response.read.return_value=json.dumps({'choices':[{'message':answer,'finish_reason':'stop'}]}).encode()
    sys.argv=sys.argv[1:]
    runpy.run_path(sys.argv[0],run_name='__main__')
""" % DST
            return original(cmd[:3]+["-c",code]+cmd[3:],payload,tmp,env,timeout,stop)
        with patch.dict(os.environ,{"OPENCODE_API_KEY":""}),patch.object(h,"_run",side_effect=fake) as run:
            with self.assertRaises(h.Failure):h.translate(SRC,"zh","model",provider="opencode-console")
            run.assert_not_called()
            args=dict(provider="opencode-console",console_key="test-secret")
            self.assertEqual(h.translate(SRC,"zh","model",**args),DST)
            stop=threading.Event()
            stop.set()
            with self.assertRaisesRegex(h.Failure,"取消"):h.translate(SRC,"zh","model",cancel=stop,**args)

    def test_isolated(self):
        def fake(cmd, payload, tmp, env, timeout, cancel):
            self.assertEqual(cmd[cmd.index("--tools")+1], "")
            for flag in ("--bare", "--strict-mcp-config", "--no-session-persistence", "--disable-slash-commands"):
                self.assertIn(flag, cmd)
            self.assertEqual(env["CLAUDE_CONFIG_DIR"], tmp)
            self.assertNotIn("PRIVATE", env)
            self.assertNotIn("Hello", str(cmd))
            self.assertEqual(json.loads(payload)["blocks"], SRC)
            return json.dumps({"is_error": False, "subtype": "success",
                               "result": json.dumps({"blocks": DST})}).encode()
        with patch.dict(os.environ, {"ANTHROPIC_API_KEY": "dummy", "PRIVATE": "secret"}, clear=True), \
                patch.object(h, "_exe", return_value="fake"), patch.object(h, "_run", side_effect=fake):
            self.assertEqual(h.translate(SRC, "zh", "sonnet"), DST)

    def test_login_opt_in(self):
        fake_env = {"HOME": "dummy", "USERPROFILE": "dummy", "ANTHROPIC_API_KEY": "dummy",
                    "CLAUDE_CODE_OAUTH_TOKEN": "dummy", "CLAUDE_CODE_USE_BEDROCK": "1"}
        reply = json.dumps({"is_error": False, "subtype": "success",
                            "result": json.dumps({"blocks": DST})}).encode()
        with patch.dict(os.environ, fake_env, clear=True), patch.object(h, "_exe", return_value="fake"), \
                patch.object(h, "_run", return_value=reply) as call:
            self.assertEqual(h.translate(SRC, "zh", "sonnet", provider="claude-login"), DST)
            cmd, payload, tmp, env, _, _ = call.call_args.args
            self.assertIn("--safe-mode", cmd)
            self.assertNotIn("--bare", cmd)
            self.assertIn("--strict-mcp-config", cmd)
            self.assertIn("--no-session-persistence", cmd)
            self.assertEqual(cmd[cmd.index("--tools")+1], "")
            self.assertEqual(env["HOME"], "dummy")
            self.assertEqual(env["CLAUDE_CODE_SAFE_MODE"], "1")
            for name in ("ANTHROPIC_API_KEY", "CLAUDE_CODE_OAUTH_TOKEN", "CLAUDE_CODE_USE_BEDROCK"):
                self.assertNotIn(name, env)
            self.assertEqual(tmp, env["TMP"])
            self.assertEqual(json.loads(payload)["blocks"], SRC)

    def test_codex_login_fails_before_access(self):
        with patch.object(h, "_exe") as exe, patch.object(h, "_run") as run:
            for provider in ("codex", "codex-login"):
                with self.assertRaisesRegex(h.Failure, "禁用 MCP"):
                    h.translate(SRC, "zh", "unused", provider=provider)
            exe.assert_not_called()
            run.assert_not_called()

    def test_no_unsafe_fallback(self):
        with patch.dict(os.environ, {"HOME":"dummy", "USERPROFILE":"dummy"}, clear=True), \
                patch.object(h, "_exe", return_value="fake"), \
                patch.object(h, "_run", side_effect=h.Failure("模拟安全参数不支持")) as call:
            for name in ("codex", "opencode", "dsh", "unknown"):
                with self.assertRaises(h.Failure):
                    h.translate(SRC, "zh", "sonnet", provider=name)
            call.assert_not_called()
            with self.assertRaises(h.Failure):
                h.translate(SRC, "zh", "sonnet", provider="claude-login")
            self.assertEqual(call.call_count, 1)

    def test_rejects_corruption(self):
        for result in (DST[::-1], DST[:1], [DST[0]]*2, [], None):
            with self.assertRaises(h.Failure):
                h.validate(SRC, {"blocks": result})
        for text in ("值 12.5% {{name}}", "值 -12.5 {{name}}", "值 -12.5% {{other}}", "值 -12.5%"):
            with self.assertRaises(h.Failure):
                h.validate(SRC, {"blocks": [{"id":"a","text":text}, DST[1]]})

    def test_no_auth_no_call(self):
        with patch.dict(os.environ, {}, clear=True), patch.object(h, "_run") as call:
            with self.assertRaisesRegex(h.Failure, "ANTHROPIC_API_KEY"):
                h.translate(SRC, "zh", "sonnet")
            call.assert_not_called()

    def test_mock_process(self):
        with tempfile.TemporaryDirectory() as tmp:
            run = lambda program, timeout, flag=None: h._run(
                [sys.executable, "-I", "-c", program], b"abc", tmp,
                {"SYSTEMROOT":os.environ.get("SYSTEMROOT","")}, timeout, flag)
            self.assertEqual(run("import sys;sys.stdout.buffer.write(sys.stdin.buffer.read())", 8), b"abc")
            with self.assertRaisesRegex(h.Failure,"超时"):
                run("import time;time.sleep(8)", 0.15)
            flag = threading.Event()
            threading.Timer(0.2, flag.set).start()
            with self.assertRaisesRegex(h.Failure,"取消"):
                run("import time;time.sleep(8)", 5, flag)


if __name__ == "__main__":
    unittest.main()
