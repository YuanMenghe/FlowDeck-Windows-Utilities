"""Codex CLI with a private, single-use text-only model endpoint."""
import json
import os
from pathlib import Path
import re
import tempfile
import time

import harness

VERSION="codex-cli 0.179.0"

def command(exe,env,work,port,token,timeout,cancel):
    env.update(CODEX_HOME=str(work.parent),TMPDIR=str(work.parent),FLOW_TOKEN=token)
    if harness._run([exe,"--version"],b"",work,env,min(timeout,10),cancel).decode().strip()!=VERSION:
        raise harness.Failure("尚未验证此 Codex CLI 版本，未发送文档。")
    args=[exe,"--no-daemon","exec","--ephemeral","--ignore-user-config","--no-subagents",
          "--skip-git-repo-check","--sandbox","read-only","--json","-m","translation"]
    for option in ('model_provider="flowdeck"','model_providers.flowdeck.name="FlowDeck"',
                   f'model_providers.flowdeck.base_url="http://127.0.0.1:{port}/v1"',
                   'model_providers.flowdeck.wire_api="responses"','model_providers.flowdeck.env_key="FLOW_TOKEN"',
                   'project_doc_max_bytes=0','web_search="disabled"','skills.include_instructions=false',
                   'skills.bundled.enabled=false'):
        args.extend(["-c",option])
    for feature in ("shell_tool","unified_exec","apps","plugins","hooks","computer_use","goals","view_image",
                    "defer_async_user_messaging"):
        args.extend(["--disable",feature])
    return args+["-"]


def check_request(req,payload):
    # Codex includes local context. Only compare the final user message.
    # None of the CLI request, tool definitions or headers is forwarded.
    tools=req.get("tools",[])
    items=req.get("input")
    if (req.get("model")!="translation" or req.get("store") is not False or
            not isinstance(items,list) or not items or not isinstance(tools,list) or
            any(t.get("type")!="namespace" or t.get("name")!="message_user" for t in tools) or
            any(i.get("type")!="message" or i.get("role") not in ("developer","user") for i in items) or
            items[-1]["role"]!="user" or items[-1].get("content")!=[dict(type="input_text",text=payload.decode())]):
        raise harness.Failure("Codex 请求与已验证的翻译格式不符，未外发。")


def stream(out,reply):
    item=dict(id="msg_translation",type="message",role="assistant",status="completed",
              content=[dict(type="output_text",text=json.dumps(reply,ensure_ascii=False))])
    for event in (dict(type="response.created",response=dict(id="resp_translation")),
                  dict(type="response.output_item.done",item=item,output_index=0),
                  dict(type="response.completed",response=dict(id="resp_translation",status="completed",output=[item]))):
        out.write(b"data: "+json.dumps(event).encode()+b"\n\n")


def verified(events,reply):
    messages=[]
    for event in events:
        if event.get("type") in ("thread.started","turn.started","turn.completed"):continue
        if event.get("type")!="item.completed":return False
        item=event["item"]
        if item.get("type")=="error" and item.get("severity")=="warning":continue
        if item.get("type")!="agent_message":return False
        messages.append(harness._read(item["text"]))
    return reply is not None and messages==[reply] and events[-1]["type"]=="turn.completed"


def _exe(*, exists=Path.is_file):
    # No PATH shims, project binaries, cmd.exe or PowerShell command lines.
    root = Path(os.environ.get('APPDATA', ''))
    if os.name != 'nt' or not root.is_absolute():
        return None
    npm = root/'npm/node_modules/@openai/codex/node_modules/@openai'
    for arch, triplet in (('x64','x86_64'), ('arm64','aarch64')):
        folder = npm/('codex-win32-'+arch)/'vendor'/(triplet+'-pc-windows-msvc')
        for sub in ('bin','codex'):
            path = folder/sub/'codex.exe'
            if exists(path):
                return str(path)
    return None


def inspect_cli():
    """Only inspect CLI help. New help flags alone cannot authorize an adapter."""
    deadline = time.monotonic()+10
    try:
        exe = _exe()
        if not exe:
            return '未找到 Codex 的 Windows npm 安装，未发送文本。'
        with tempfile.TemporaryDirectory(prefix='flowdeck-codex-check-') as tmp:
            env={k:os.environ[k] for k in ('SystemRoot','WINDIR') if k in os.environ}
            env.update({k:tmp for k in ('TMP','TEMP','TMPDIR','APPDATA','LOCALAPPDATA',
                                        'HOME','USERPROFILE','CODEX_HOME')})
            def help_only(*args):
                left=deadline-time.monotonic()
                if left<=0:
                    raise TimeoutError
                return harness._run([exe,*args],b'',tmp,env,left,None).decode('utf-8')
            version=help_only('--version').strip()
            if not re.fullmatch(r'codex-cli [0-9]+\.[0-9]+\.[0-9]+',version):
                return '无法识别 Codex 版本，未发送文本。'
            cli=help_only('--help')
            execution=help_only('exec','--help')
            if ('--no-daemon' not in cli or
                    any(f not in execution for f in ('--ephemeral','--no-subagents','--ignore-user-config'))):
                return version+' 缺少已知的会话隔离选项，未启用翻译。'
            if version==VERSION:
                return version+' 可选独立 API Key 翻译。未检查密钥，不使用本机登录。'
            return version+' 版本未验证，未启用翻译。'
    except Exception:
        return 'Codex 本机检测失败或超时，未发送文本。'
