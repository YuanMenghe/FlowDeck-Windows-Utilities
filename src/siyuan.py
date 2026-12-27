"""FlowDeck SiYuan client. One JSON request on stdin, no token arguments."""
import ctypes
import ipaddress
import json
import os
from pathlib import Path
import re
import secrets
import string
import sys
import tempfile
import threading
import time
from urllib.parse import urlsplit


class Error(Exception):
    """Only these messages may be shown to the user."""

class StaleConnection(Error):
    """Local settings changed before sending a request."""

class BeforeSend(Error):
    """No HTTP request bytes for this step have been sent."""


class Unconfirmed(Error):
    """The request may have arrived. Never retry a write automatically."""
    def __init__(self,message,book="",path="",parent="",asset=""):
        super().__init__(message)
        self.book,self.path=book,path
        self.parent,self.asset=parent,asset


class PendingImage(Unconfirmed):
    """The upload succeeded but no note write has been sent."""
    def __init__(self,message,asset,destination,*,book="",title=""):
        super().__init__(message,asset=asset)
        self.destination=({k:destination[k] for k in ("id","notebook","path")}
                          if destination is not None else None)
        self.new_book,self.title=book,title
        self.started=False
        self.lock=threading.Lock()


def require(condition, message="思源返回的数据格式不符合预期"):
    if not condition:
        raise Error(message)


def _unique_fields(pairs):
    result=dict(pairs)
    if len(result)!=len(pairs):
        raise ValueError("duplicate response field")
    return result


def endpoint(url):
    require(isinstance(url, str) and not re.search(r'[\s\\@?#\x00-\x1f\x7f]', url), "请填写思源地址，不含用户名、密码或参数")
    try:
        u = urlsplit(url)
    except ValueError:
        raise Error("思源地址格式无效，IPv6 地址请用方括号括起。") from None
    require(u.scheme in ("https", "http") and u.hostname and u.path in ("", "/"),
            "请填写含 http:// 或 https:// 的思源根地址，去掉文档路径。")
    try:
        port = u.port
    except ValueError:
        raise Error("端口应为 1 到 65535 之间的整数。") from None
    require(port != 0 and not u.netloc.endswith(":"), "端口应为 1 到 65535 之间的整数。")
    if "[" in u.netloc or "]" in u.netloc:
        require(re.fullmatch(r"\[[0-9a-fA-F:.]+\](?::[0-9]+)?",u.netloc), "请检查 IPv6 地址及端口。")
    if u.scheme == "http" and u.hostname != "localhost":
        try:
            ip = ipaddress.ip_address(u.hostname)
        except ValueError:
            raise Error("请用 HTTPS，或填写受信内网 IP")
        networks = ("10.0.0.0/8", "192.168.0.0/16", "172.16.0.0/12",
                    "100.64.0.0/10", "fc00::/7")
        require(ip.is_loopback or any(ip in ipaddress.ip_network(n) for n in networks),
                "公网地址请使用 HTTPS")
    return u.scheme + "://" + u.netloc


def node(value):
    require(isinstance(value, str) and re.fullmatch(r"[0-9]{14}-[a-z0-9]{7}", value),
            "思源 ID 无效，请重新选择笔记本或文档")
    return value


class Documents(list):
    def __init__(self, items, next_cursor=None):
        super().__init__(items)
        self.next_cursor = next_cursor


class Blob(ctypes.Structure):
    _fields_ = [("size", ctypes.c_uint32), ("p", ctypes.c_void_p)]


def dpapi(raw, encrypt):
    require(os.name == "nt", "思源凭据仅支持 Windows")
    buf = ctypes.create_string_buffer(raw)
    src = Blob(len(raw), ctypes.addressof(buf))
    dest = Blob()
    dll = ctypes.windll.crypt32
    fn = dll.CryptProtectData if encrypt else dll.CryptUnprotectData
    try:
        require(fn(ctypes.byref(src), None, None, None, None, 1, ctypes.byref(dest)),
                "无法使用当前 Windows 账户读取或保护思源配置")
        return ctypes.string_at(dest.p, dest.size)
    finally:
        ctypes.memset(src.p, 0, src.size)
        if dest.p:
            ctypes.memset(dest.p, 0, dest.size)
            ctypes.windll.kernel32.LocalFree(ctypes.c_void_p(dest.p))


def config_path():
    return Path(os.environ["LOCALAPPDATA"]) / "FlowDeck" / "siyuan.dpapi"


def load_config():
    path = config_path()
    if not path.exists():
        return {}
    return json.loads(dpapi(path.read_bytes(), False))


def forget_connection(expected=None, *, broken=None):
    from layout_ui import layout_lock
    path=config_path()
    with layout_lock(path):
        if broken is not None:
            require(path.read_bytes()==broken,"连接已更改，请重新打开设置。")
            try:load_config()
            except (Error,ValueError):pass
            else:raise Error("连接已更改，请重新打开设置。")
        elif expected is not None:
            require(load_config()==expected,"连接已更改，请重新打开设置。")
        path.unlink(missing_ok=True)


def configure(url, token, notebook="", quick=False, favorite=None, *, expected=None):
    from layout_ui import layout_lock
    cfg = dict(url=endpoint(url.strip()), token=token.strip(),
               notebook=node(notebook) if notebook else "")
    if quick is True and notebook:cfg["quick"]=True
    if favorite is not None:cfg["favorite"]=favorite
    Client(**cfg)
    sealed = dpapi(json.dumps(cfg).encode(), True)
    path = config_path()
    path.parent.mkdir(exist_ok=True, parents=True)
    fd, tmp = tempfile.mkstemp(dir=path.parent)
    try:
        with os.fdopen(fd, 'wb') as f:
            f.write(sealed)
        # Serialize only the local compare-and-replace, never network requests.
        with layout_lock(path):
            if expected is not None:
                require(load_config()==expected,"连接已在其他窗口更改，本次未保存。请重新打开设置。")
            for delay in (0,.02,.05,.12,.25):
                if delay:
                    time.sleep(delay)
                try:
                    os.replace(tmp, path)
                    break
                except PermissionError as exc:
                    if getattr(exc,"winerror",None) not in (5,32,33):
                        raise
            else:
                raise Error("本机加密配置被占用或目录不可写，原配置未替换。请稍后再试。")
    finally:
        Path(tmp).unlink(missing_ok=True)
    return status(cfg)


def status(cfg):
    return {"configured": bool(cfg), "url": cfg.get("url", ""), "notebook": cfg.get("notebook", "")}


def safe_asset(path):
    require(isinstance(path, str) and path.startswith("assets/") and
            not re.search(r'[\x00-\x1f\\%:#?]', path) and
            all(part.strip(" .") for part in path.split("/")), "资源路径无效")
    return path


def plain(text):
    # Escape GFM markup as well as SiYuan block references and embedded queries.
    escape = str.maketrans({s: "\\" + s for s in string.punctuation})
    return "\n\n".join(line.translate(escape) for line in text.splitlines())


def export_body(doc, *, probe=False):
    """SiYuan 3.9 can add YAML and a duplicate H1 to exported Markdown."""
    title=doc["hPath"].rsplit("/",1)[-1]
    text=doc["content"].replace("\r\n","\n")
    if text.startswith("---\n"):
        head,sep,body=text[4:].partition("\n---\n")
        if sep and head.startswith("title: "):
            if probe:
                stamp=r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d(?:Z|[+-]\d\d:\d\d)"
                require(re.fullmatch("title: "+re.escape(title)+r"\ndate: "+stamp+r"\nlastmod: "+stamp,head),
                        "测试页元数据不符合预期，保留文档供检查")
            text=body.lstrip("\n")
    return text.removeprefix("# "+title+"\n\n")


class Client:
    def __init__(self, url, token, notebook="", quick=False, favorite=None):
        self.u = urlsplit(endpoint(url))
        require(isinstance(token, str) and re.fullmatch(r"[!-~]{1,2048}", token),
                "请填写正确的 API Token")
        self.token = token
        self.notebook = notebook
        self.quick = bool(notebook) and quick is True
        self._bound_quick = None
        self.favorite = favorite
        if favorite is not None:
            require(isinstance(favorite,dict) and favorite.get("notebook")==node(notebook)
                    and isinstance(favorite.get("path"),str) and favorite["path"].startswith("/"),
                    "常用文档配置无效，请重新配置思源")
            node(favorite.get("id"))

    def check_config(self):
        current=Client.from_config()
        require((current.u,current.token,current.notebook,current.favorite)==
                (self.u,self.token,self.notebook,self.favorite),"思源配置已更改，请重新打开收藏窗口")
        return current

    def _check_bound(self):
        # Explicit setup clients have not been saved yet. Only guard clients
        # that were actually loaded from this Windows account's settings.
        if self._bound_quick is None:
            return
        try:
            cfg = load_config()
            if cfg:
                current = Client(**cfg)
                if ((current.u, current.token, current.notebook, current.favorite, current.quick)
                        == (self.u, self.token, self.notebook, self.favorite, self._bound_quick)):
                    return
        except (OSError, Error, ValueError, TypeError):
            raise StaleConnection("无法核对本机思源配置，已停止发送。请重新打开连接设置。") from None
        raise StaleConnection("思源配置已更改，已停止发送。请重新打开收藏窗口。")

    def check_target(self,doc):
        require(doc["notebook"]==self.notebook,"只能记住当前目标笔记本中的文档")
        actual=self.resolve(doc["id"])
        require(actual["notebook"]==self.notebook and actual["path"]==doc["path"],
                "常用文档已移动或改名，请重新选择")

    def remember(self,doc):
        self._check_bound()
        target=None
        if doc:
            self.check_target(doc)
            target={k:doc[k] for k in ("id","notebook","path")}
        previous=load_config()
        current=self.check_config()
        configure(self.u.geturl(),self.token,self.notebook,current.quick,target,expected=previous)
        self.favorite=target

    @classmethod
    def from_config(cls):
        cfg = load_config()
        require(cfg, "请先配置思源")
        client = cls(**cfg)
        client._bound_quick = client.quick
        return client

    def _post(self, route, obj, content_type="application/json", raw=False):
        from http import client
        import socket
        import ssl

        # Direct connection. No proxy, redirects, retries, cookies or debug logs.
        writing=route in ("filetree/createDocWithMd","block/appendBlock","asset/upload","filetree/removeDoc")
        self._check_bound()
        connection = client.HTTPSConnection if self.u.scheme == "https" else client.HTTPConnection
        conn = connection(self.u.hostname, self.u.port, timeout=12)
        body = obj if isinstance(obj, bytes) else json.dumps(obj).encode()
        r = None
        try:
            if writing:
                # Isolate DNS/TCP/TLS failures from an uncertain response after POST.
                try:
                    conn.connect()
                except (OSError,client.HTTPException):
                    raise BeforeSend("未能建立思源连接，本次请求尚未发送。请检查网络和服务地址。") from None
                self._check_bound()
            conn.request("POST", "/api/" + route, body,
                         {"Content-Type": content_type, "Authorization": "Token " + self.token})
            r = conn.getresponse()
            # A redirect can be issued after a successful POST. Never follow it
            # or leave the original submit button available for a blind replay.
            if writing and 300 <= r.status < 400:
                raise Unconfirmed("思源写入后返回重定向，无法确认结果。未跟随跳转，请先核对。")
            require(not 300 <= r.status < 400, "已拒绝思源重定向，请核对服务地址")
            require(r.status != 401, "思源未授权（401），请检查当前工作空间的 API 令牌。")
            require(r.status != 403, "访问被拒绝（403），请检查思源操作权限和反向代理访问限制。")
            if route=="notebook/lsNotebooks":
                require(r.status != 404, "找不到思源接口（404），请核对服务根地址和端口。")
                require(r.status not in (502,503,504), "思源服务暂时不可用，请检查 NAS 上的服务和反向代理。")
            if writing and (200 < r.status < 300 or r.status==408 or r.status>=500):
                raise Unconfirmed("思源未能确认写入，HTTP %d。" % r.status)
            require(r.status == 200, "思源请求失败，HTTP %d" % r.status)
            limit = 32 * 1024 * 1024 if raw else 8 * 1024 * 1024
            expected_length=r.length
            data = r.read(limit + 1)
            if len(data)<=limit and expected_length is not None and len(data)!=expected_length:
                if writing:
                    raise Unconfirmed("思源写入回执未接收完整。")
                raise Error("思源返回的内容不完整，请稍后重新读取。")
            if writing and len(data)>limit:
                raise Unconfirmed("思源写入回执过大，无法确认。")
            require(len(data) <= limit, "资源或文档过大")
            if raw:
                require(not r.getheader("Content-Type", "").startswith(("application/json", "text/html")),
                        "资源读取失败")
                return data
            result = json.loads(data,object_pairs_hook=_unique_fields)
            if writing and (not isinstance(result,dict) or type(result.get("code")) is not int):
                raise Unconfirmed("思源写入回执不完整。")
            require(isinstance(result, dict) and type(result.get("code")) is int and result["code"] == 0,
                    "思源拒绝操作，请确认权限、服务版本和目标")
            if route=="filetree/getIDsByHPath":
                require("data" in result,"思源未返回路径查询结果，无法核实文档是否存在。")
            return result.get("data")
        except (client.HTTPException, OSError) as exc:
            if route=="notebook/lsNotebooks":
                if isinstance(exc,ssl.SSLCertVerificationError):
                    raise Error("HTTPS 证书验证失败，请检查证书有效期、信任链和访问域名。") from None
                if isinstance(exc,ssl.SSLError):
                    raise Error("HTTPS 握手失败，请确认该端口支持 HTTPS。") from None
                if isinstance(exc,socket.gaierror):
                    raise Error("无法解析思源域名，请核对域名和 DNS。") from None
                if isinstance(exc,ConnectionRefusedError):
                    raise Error("连接被拒绝，请检查思源服务是否启动、端口是否正确。") from None
                if isinstance(exc,TimeoutError):
                    raise Error("读取笔记本超时，请检查 NAS 网络或 VPN 连接。") from None
                raise Error("读取笔记本时连接中断，请检查网络和服务地址。") from None
            raise Unconfirmed("连接思源失败。如已提交，请先核对写入结果。") from None
        except (ValueError, UnicodeError, RecursionError):
            if route=="notebook/lsNotebooks":
                raise Error("返回内容不是思源接口数据，请检查服务地址或代理登录页。") from None
            if not writing:
                raise Error("思源返回的数据无法核对，请稍后重新读取。") from None
            raise Unconfirmed("思源响应异常，请核对服务地址") from None
        finally:
            try:
                if r is not None:
                    r.close()
            finally:
                conn.close()

    def notebooks(self):
        data = self._post("notebook/lsNotebooks", {})
        problem="无法核对思源笔记本列表，请重新连接。"
        require(isinstance(data, dict) and isinstance(data.get("notebooks"), list),problem)
        books=[]
        seen=set()
        for n in data["notebooks"]:
            require(isinstance(n,dict) and isinstance(n.get("closed",False),bool),problem)
            key=node(n.get("id"))
            require(key not in seen,"思源返回了重复的笔记本 ID，请核对工作空间后重新连接。")
            seen.add(key)
            if n.get("closed"):continue
            name=n.get("name")
            require(isinstance(name,str) and name.strip() and "\0" not in name,problem)
            books.append(dict(id=key,name=name))
        return books

    def check_notebook(self,book,expected_name=None):
        selected=next((n for n in self.notebooks() if n["id"]==book),None)
        require(selected is not None,"请选择已打开的笔记本。请重新连接并核对收集位置。")
        require(expected_name is None or selected["name"]==expected_name,
                "笔记本名称已变化，请重新连接并核对收集位置。")

    def search(self, query, *, after=None):
        require(isinstance(query, str) and len(query) <= 150, "查询过长")
        # Hex encoding keeps user text out of the SQL grammar.
        value = query.strip().encode().hex()
        boundary = ""
        if after is not None:
            updated, key = after
            require(isinstance(updated, str) and len(updated) <= 32, "请重新搜索")
            boundary = (f"AND (COALESCE(updated,''), id) < "
                        f"(CAST(X'{updated.encode().hex()}' AS TEXT), '{node(key)}') ")
        stmt = ("SELECT id, content, hpath, box, COALESCE(updated,'') AS stamp FROM blocks WHERE type='d' "
                f"AND instr(lower(hpath),lower(CAST(X'{value}' AS TEXT)))>0 "
                f"{boundary}ORDER BY stamp DESC, id DESC LIMIT 41")
        rows = self._post("query/sql", {"stmt": stmt}) or []
        cursor = (rows[39]["stamp"], node(rows[39]["id"])) if len(rows)>40 else None
        return Documents((dict(id=node(d["id"]), title=d["content"], path=d["hpath"], notebook=node(d["box"]))
                          for d in rows[:40]), cursor)

    def resolve(self, id):
        key = node(id)
        stmt = ("SELECT id, type, content, hpath, box FROM blocks WHERE type='d' "
                f"AND id='{key}' LIMIT 1")
        rows = self._post("query/sql", {"stmt": stmt})
        require(isinstance(rows, list) and len(rows) == 1 and isinstance(rows[0], dict),
                "找不到文档，请检查是否使用了段落链接或笔记本未打开")
        row = rows[0]
        require(row.get("id") == key and row.get("type") == "d" and
                isinstance(row.get("content"), str) and isinstance(row.get("hpath"), str)
                and row["hpath"].startswith("/"), "请使用有效的思源文档链接")
        return dict(id=key, title=row["content"], path=row["hpath"], notebook=node(row.get("box")))

    def _export(self, id):
        data = self._post("export/exportMdContent", {"id": node(id)})
        require(isinstance(data, dict) and isinstance(data.get("content"), str) and
                isinstance(data.get("hPath"), str))
        return data

    def export(self, id):
        d = self._export(id)
        return {"title": d["hPath"].split("/")[-1], "markdown": export_body(d)}

    def export_selected(self,doc):
        """Verify the picker location on both sides of the Markdown fetch."""
        key=node(doc["id"])
        self._verify_location(self.resolve(key),doc)
        data=self._export(key)
        require(data["hPath"]==doc["path"],"导出时文档路径已变化，请重新选择。")
        self._verify_location(self.resolve(key),doc)
        return {"title":data["hPath"].split("/")[-1],"markdown":export_body(data)}

    def asset(self, path):
        return self._post("file/getFile", {"path": "/data/" + safe_asset(path)}, raw=True)

    def upload(self, image):
        path = Path(image)
        require(path.is_absolute() and path.is_file() and path.stat().st_size <= 16*1024*1024,
                "请使用不超过 16 MB 的本机图片")
        return self._upload_bytes(path.read_bytes())

    def _upload_bytes(self, data):
        require(isinstance(data, bytes) and 0 < len(data) <= 16*1024*1024, "请使用不超过 16 MB 的图片")
        suffix = next((ext for prefix, ext in ((b"\x89PNG\r\n\x1a\n", "png"),
                       (b"\xff\xd8\xff", "jpeg"), (b"GIF89a", "gif"), (b"GIF87a", "gif"))
                       if data.startswith(prefix)), None)
        require(suffix, "仅支持 PNG、JPEG 和 GIF")
        return self._multipart(data, suffix, "image/" + suffix)

    def upload_attachment(self, data, suffix):
        """Upload caller-supplied bytes only; no path expansion or local reads."""
        require(type(data) is bytes and 0 < len(data) <= 16 * 1024 * 1024, "附件限 16 MiB")
        require(suffix in ("pdf", "txt", "csv", "docx", "xlsx", "pptx", "epub", "zip",
                           "png", "jpg", "jpeg", "gif"), "不支持此附件类型")
        if suffix in ("png", "jpg", "jpeg", "gif"):
            return self._upload_bytes(data)
        if suffix == "pdf":
            require(data.startswith(b"%PDF-"), "PDF 文件头无效")
        return self._multipart(data, suffix, "application/pdf" if suffix == "pdf"
                               else "application/octet-stream")

    def _multipart(self, data, suffix, mime):
        name = "flowdeck-" + secrets.token_hex(8) + "." + suffix
        boundary = secrets.token_hex(24)
        body = (f'--{boundary}\r\nContent-Disposition: form-data; name="assetsDirPath"\r\n\r\n/assets/\r\n'
                f'--{boundary}\r\nContent-Disposition: form-data; name="file[]"; filename="{name}"\r\n'
                f'Content-Type: {mime}\r\n\r\n').encode() + data + f'\r\n--{boundary}--\r\n'.encode()
        result = self._post("asset/upload", body, "multipart/form-data; boundary=" + boundary)
        try:
            require(isinstance(result, dict) and isinstance(result.get("succMap"), dict))
            path = safe_asset(result["succMap"].get(name))
            require(re.fullmatch(r"assets/[\w.-]+", path))
        except Error:
            raise Unconfirmed("附件上传回执异常，尚未提交正文，请先检查思源资源。") from None
        return path

    def _create(self, notebook, title, markdown):
        result=self._post("filetree/createDocWithMd",
                          {"notebook": node(notebook), "path": "/" + title, "markdown": markdown})
        try:
            return node(result)
        except Error:
            raise Unconfirmed("未收到有效的思源文档 ID。") from None

    def _append(self, id, markdown):
        reply=self._post("block/appendBlock", {"dataType": "markdown", "data": markdown, "parentID": node(id)})
        # A successful envelope alone cannot identify the new block or its parent.
        try:
            require(isinstance(reply,list) and len(reply)==1 and isinstance(reply[0],dict))
            operations=reply[0].get("doOperations")
            require(isinstance(operations,list) and operations)
            # A valid first insert cannot vouch for the rest of the receipt.
            # Ambiguous responses go to read-back, never to another append.
            seen={id}
            for op in operations:
                require(isinstance(op,dict) and op.get("action") in ("appendInsert","insert"))
                block=node(op.get("id"))
                require(op.get("parentID")==id and block not in seen)
                seen.add(block)
        except Error:
            raise Unconfirmed("无法从思源回执确认追加位置和新增块，请先核对目标文档。") from None

    def verify_favorite(self,parent_id,favorite):
        require(favorite==self.favorite and parent_id==favorite["id"],"请重新选择常用文档")
        self.check_config()
        self.check_target(favorite)

    @staticmethod
    def _verify_location(actual,selected):
        require(all(actual[key]==selected.get(key) for key in ("id","notebook","path")),
                "目标文档已移动或改名，请重新搜索并确认位置。")

    def save(self, text="", image="", title="", notebook="", parent_id="", markdown=False, favorite=None,selected=None):
        require(isinstance(text, str) and len(text.encode()) <= 1024*1024 and (text.strip() or image),
                "请提供文字或图片，文字限 1 MB")
        target = node(parent_id or notebook or self.notebook)
        try:
            if favorite is not None:self.verify_favorite(parent_id,favorite)
            if selected is not None:self._verify_location(self.resolve(node(parent_id)),selected)
        except Unconfirmed:
            raise BeforeSend("未能读取目标文档，尚未发送收藏内容。请检查连接后再试。") from None
        body = text if markdown is True else plain(text)
        if image:
            body += "\n\n![FlowDeck](" + self.upload(image) + ")"
        return self._store(body, target, title, bool(parent_id))

    def save_image_bytes(self, data: bytes, title="", parent_id="", favorite=None,selected=None):
        target = node(parent_id or self.notebook)
        if selected is not None:require(bool(parent_id))
        destination=favorite if favorite is not None else selected
        try:
            if favorite is not None:
                self.verify_favorite(parent_id,favorite)
            elif parent_id:
                current=self.resolve(target)
                if destination is not None:self._verify_location(current,destination)
        except Unconfirmed:
            raise BeforeSend("未能读取目标文档，尚未上传图片或追加内容。") from None
        try:
            asset=self._upload_bytes(data)
        except Unconfirmed:
            raise Unconfirmed("未收到图片上传回执，服务器可能已有附件。尚未提交笔记正文。") from None
        body = "![FlowDeck](" + asset + ")"
        try:
            if destination is not None:
                try:self._verify_location(self.resolve(target),destination)
                except StaleConnection:raise
                except Error as exc:
                    raise PendingImage("图片已上传，未追加正文。"+str(exc),asset,destination) from None
            return self._store(body, target, title, bool(parent_id),asset)
        except BeforeSend:
            if destination is not None:
                raise PendingImage("图片已上传，未连接到思源追加正文。",asset,destination) from None
            if not parent_id:
                raise PendingImage("图片已上传，新建笔记的请求尚未发送。",asset,None,
                                   book=target,title=title) from None
            raise Unconfirmed("图片已上传，未能建立连接提交正文。请在思源中核对附件。",asset=asset) from None
        except StaleConnection as exc:
            raise StaleConnection("图片已上传到原工作空间，未提交笔记正文。"+str(exc)) from None

    def resume_image(self,pending,data):
        """Only an interruption before _store can enter here. Never replay a write."""
        require(isinstance(pending,PendingImage),"缺少上传记录，请先核对。")
        creating=pending.destination is None
        duplicate="已提交过新建请求，请先核对。" if creating else "已提交过追加请求，请先核对。"
        require(not pending.started,duplicate)
        target=node(pending.new_book if creating else pending.destination["id"])
        asset=safe_asset(pending.asset)
        try:
            if creating:
                require(target==self.notebook and any(n["id"]==target for n in self.notebooks()),
                        "原笔记本已变化或未打开，未新建。")
            else:self._verify_location(self.resolve(target),pending.destination)
            require(self.asset(asset)==data,"原附件内容不同，未写入。请在思源中核对图片。")
            if not creating:self._verify_location(self.resolve(target),pending.destination)
        except Unconfirmed:
            raise Error("暂时无法核对文档和附件，未写入。请稍后再试。") from None
        self._check_bound()
        with pending.lock:
            require(not pending.started,duplicate)
            pending.started=True
        try:
            return self._store("![FlowDeck]("+asset+")",target,pending.title,not creating,asset)
        except BeforeSend:
            with pending.lock:pending.started=False
            raise Error("连接未建立，正文尚未发送。可以再次核对后继续。") from None
        except Unconfirmed:
            raise
        except Error as exc:
            raise Unconfirmed(str(exc)+" 图片已上传，请在思源中核对。",parent="" if creating else target,asset=asset) from None

    def _store(self, body, target, title, append,asset=""):
        if append:
            try:
                self._append(target, body)
            except Unconfirmed as exc:
                raise Unconfirmed(str(exc),parent=target,asset=asset) from None
            return {"id": target}
        title = re.sub(r'[\x00-\x1f/\\:*?"<>|]', " ", title).strip(" .")[:90] or "快速收藏"
        title += " " + time.strftime("%Y%m%d-%H%M%S-") + secrets.token_hex(3)
        try:
            return {"id": self._create(target, title, body)}
        except Unconfirmed as exc:
            raise Unconfirmed(str(exc),target,"/"+title,asset=asset) from None

    def check_collection(self,receipt,payload,image=False,selected=None):
        """Compare the original quick-capture bytes only on an explicit read-back."""
        doc=self.resolve(receipt.parent) if receipt.parent else self.check_creation(receipt)
        if selected is not None:self._verify_location(doc,selected)
        exported=self._export(doc["id"])
        require(exported["hPath"]==doc["path"],"文档路径已变化，请在思源中核对。")
        actual=export_body(exported).strip("\r\n")
        expected=("![FlowDeck]("+safe_asset(receipt.asset)+")" if image
                  else plain(payload.decode("utf-8")).strip("\r\n"))
        # For an append, match whole paragraphs only. Existing identical paragraphs
        # cannot establish when or by whom the text was written.
        if receipt.parent:
            document="\n\n"+actual+"\n\n"
            block="\n\n"+expected+"\n\n"
            first=document.find(block)
            match=first>=0
            # Adjacent matches share their paragraph separator. str.count
            # would miss them, as well as overlapping multi-paragraph matches.
            position=("multiple" if match and document.find(block,first+1)>=0 else
                      "tail" if document.endswith(block) else "earlier")
        else:
            match=actual==expected
        require(expected and match,"尚未匹配到相同内容。同步延迟或格式变化都可能影响核对，请勿直接重发。")
        if image:
            require(self.asset(receipt.asset)==payload,"图片引用存在，但附件内容不同，请在思源中核对。")
        self._verify_location(self.resolve(doc["id"]),doc)
        self._check_bound()
        return dict(doc,append_match=position) if receipt.parent else doc

    def check_creation(self,receipt):
        book=node(receipt.book)
        require(book==self.notebook and receipt.path.startswith("/") and receipt.path.count("/")==1)
        ids=self._post("filetree/getIDsByHPath",dict(notebook=book,path=receipt.path))
        require(isinstance(ids,list) and len(ids)==1,"尚未找到唯一匹配的文档，可能仍在同步。未再次提交。")
        result=self.resolve(ids[0])
        require(result["notebook"]==book and result["path"]==receipt.path,"文档位置不一致，请在思源中核对。")
        return result

    def _check_probe_absent(self, book, name, doc_id, *, wait=False):
        # A rename or move can empty the old path without deleting the document.
        # Count across notebooks and insist on an explicit zero, not a null reply.
        stmt = f"SELECT COUNT(*) AS remaining FROM blocks WHERE type='d' AND id='{node(doc_id)}'"
        for delay in ((0, .3, 1, 2) if wait else (0,)):
            if delay:
                time.sleep(delay)
            rows = self._post("query/sql", {"stmt": stmt})
            require(isinstance(rows, list) and len(rows)==1 and isinstance(rows[0], dict)
                    and type(rows[0].get("remaining")) is int and rows[0]["remaining"]>=0,
                    "无法核实测试文档 ID，请稍后只读复查。")
            if rows[0]["remaining"] == 0:
                ids = self._post("filetree/getIDsByHPath", dict(notebook=book, path="/"+name))
                if ids in (None, []):
                    return
                require(ids==[doc_id], "测试路径已变化，请手动核对。")
        raise Error("仍能查到测试文档，可能已移动或索引尚未更新。请稍后只读复查。")

    def _probe_scope(self, book, name, doc_id, *, wait=False):
        """Recheck the logical and physical paths after reading the marker."""
        stmt = (f"SELECT id FROM blocks WHERE type='d' AND box='{node(book)}' "
                f"AND (path='/{node(doc_id)}.sy' OR path LIKE '/{doc_id}/%') LIMIT 2")
        for delay in ((0, .4, 1, 2) if wait else (0,)):
            if delay:
                time.sleep(delay)
            ids = self._post("filetree/getIDsByHPath", dict(notebook=book, path="/"+name))
            if ids in (None, []):
                continue
            require(ids == [doc_id], "测试路径对应多份文档或文档已改变，已停止。")
            rows = self._post("query/sql", {"stmt": stmt})
            if rows in (None, []):
                continue
            require(rows == [{"id": doc_id}], "测试文档位置不符或含有子页，已停止。")
            return
        raise Error("测试文档位置已变化或索引未就绪，已停止。")

    def _guard_probe_write(self, book, name, doc_id, expected, *, wait=False):
        # Index polling can take seconds. Never act on a pre-poll content snapshot.
        self._probe_scope(book, name, doc_id, wait=wait)
        doc = self._export(doc_id)
        require(doc["hPath"] == "/" + name and export_body(doc, probe=True).split() == expected,
                "复查期间测试页内容或位置已变化，已停止操作并保留文档。")

    def inspect_probe(self):
        """Read only. The receipt is private to the client that ran this probe."""
        pending=getattr(self,"_pending_probe",None)
        require(pending is not None,"本窗口没有可核对的测试记录。")
        book,name,marker,extra=pending["identity"]
        require(any(n["id"]==book for n in self.notebooks()),"测试笔记本未打开，无法核实。")
        ids=self._post("filetree/getIDsByHPath",dict(notebook=book,path="/"+name))
        if ids in (None,[]):
            if pending["id"]:
                self._check_probe_absent(book, name, pending["id"])
            return None
        require(isinstance(ids,list) and len(ids)==1,"测试路径对应多份文档或响应异常，请手动检查。")
        doc_id=node(ids[0])
        require(not pending["id"] or pending["id"]==doc_id,"测试路径对应的文档已改变，请手动检查。")
        rows=self._post("query/sql",{"stmt":f"SELECT id FROM blocks WHERE type='d' AND box='{book}' AND (path='/{doc_id}.sy' OR path LIKE '/{doc_id}/%') LIMIT 2"})
        require(rows==[{"id":doc_id}],"测试文档位置不符、索引未就绪或含有子页，已停止。")
        doc=self._export(doc_id)
        parts=export_body(doc,probe=True).split()
        require(doc["hPath"]=="/"+name and parts in ([marker],[marker,extra]),
                "测试文档内容或位置已变化，已保留供手动检查。")
        pending["id"]=doc_id
        return dict(id=doc_id,segments=len(parts),can_remove=not pending["remove_sent"])

    def clean_probe(self,checked):
        current=self.inspect_probe()
        require(current and current==checked and current["can_remove"],
                "复查结果已改变或曾提交清理，请手动核对。")
        pending=self._pending_probe
        book,name,marker,extra=pending["identity"]
        self._guard_probe_write(book, name, current["id"], [marker,extra][:current["segments"]])
        pending["remove_sent"]=True
        self._post("filetree/removeDoc",dict(notebook=book,path="/"+current["id"]+".sy"))
        self._check_probe_absent(book, name, current["id"], wait=True)

    def probe(self, notebook="", *, expected_name=None):
        self._pending_probe=None
        book = node(notebook or self.notebook)
        name = "FlowDeckTest" + secrets.token_hex(12)
        marker, extra = secrets.token_hex(16), secrets.token_hex(16)
        state = dict(success=False, cleaned=False, id="", steps=[], test_title="")
        step = "列出笔记本"

        def record(ok=True, detail=""):
            state["steps"].append(dict(step=step, ok=ok, detail=detail))

        def verify(expected):
            for delay in (0, .3, 1):
                time.sleep(delay)
                doc = self._export(state["id"])
                if doc["hPath"] == "/" + name and export_body(doc,probe=True).split()==expected:
                    return
            raise Error("测试文档内容或位置不一致，保留文档供检查")

        try:
            self.check_notebook(book,expected_name)
            record()
            step = "检查测试路径"
            target = dict(notebook=book, path="/" + name)
            require(self._post("filetree/getIDsByHPath", target) in (None, []), "路径已存在，停止测试")
            record()
            step = "新建测试文档"
            state["test_title"]=name
            self._pending_probe=dict(identity=(book,name,marker,extra),id="",remove_sent=False)
            state["id"] = self._create(book, name, marker)
            self._pending_probe["id"]=state["id"]
            record()
            step = "核对测试文档"
            verify([marker])
            self._guard_probe_write(book, name, state["id"], [marker], wait=True)
            record()
            step = "追加测试片段"
            self._append(state["id"], extra)
            record()
            step = "复核追加内容"
            verify([marker,extra])
            record()
            step = "检查测试文档无子页"
            id = state["id"]
            verify([marker,extra])
            self._guard_probe_write(book, name, id, [marker,extra])
            record()
            step = "清理测试文档"
            # v3.1.0 also supports removeDoc. Scope it to the notebook and
            # the exact physical root path already checked in the index.
            self._pending_probe["remove_sent"]=True
            self._post("filetree/removeDoc", {"notebook": book, "path": f"/{id}.sy"})
            record()
            step = "复核清理"
            self._check_probe_absent(book, name, id, wait=True)
            record()
            state["success"] = state["cleaned"] = True
            self._pending_probe=None
        except Error as e:
            record(False, str(e))
        except Exception:
            record(False, "响应异常，已停止测试，请核对测试文档")
        return state


def setup_connection(url,token,book,quick,previous,test,*,on_pending=None,expected_name=None):
    """Only switch the default destination once a requested probe succeeds."""
    client=Client(url,token,book)
    if load_config()!=previous:
        raise Error("连接已在其他窗口更新，本次未提交。请重新打开设置。")
    result=client.probe(expected_name=expected_name) if test else None
    if test and not result["success"]:
        if on_pending and getattr(client,"_pending_probe",None):
            on_pending(client)
        return result
    if load_config()!=previous:
        raise Error("连接已在其他窗口更新，本次未保存。请重新打开设置。")
    if expected_name is not None:
        client.check_notebook(book,expected_name)
    same=(bool(previous) and endpoint(previous["url"])==endpoint(url) and previous.get("token")==token
          and previous.get("notebook")==book)
    configure(url,token,book,quick=quick,favorite=previous.get("favorite") if same else None,expected=previous)
    return result


def execute(request):
    try:
        args = dict(request)
        action = args.pop("action")
        if action == "status":
            return status(load_config())
        if action == "configure":
            return configure(**args)
        if action == "forget":
            forget_connection()
            return status({})
        if action == "set_notebook":
            cfg = load_config()
            previous=cfg.copy()
            require(cfg, "请先配置思源")
            cfg["notebook"] = node(args["notebook"])
            cfg.pop("quick",None)
            cfg.pop("favorite",None)
            return configure(**cfg,expected=previous)
        require(action in ("notebooks", "probe", "save", "search", "export", "resolve"), "未知思源操作")
        return getattr(Client.from_config(), action)(**args)
    except Error:
        raise
    except Exception:
        raise Error("请检查参数、思源配置及响应格式") from None


if __name__ == "__main__":
    try:
        result = {"ok": True, "data": execute(json.load(sys.stdin.buffer))}
    except Error as e:
        result = {"ok": False, "error": str(e)}
    except Exception:
        result = {"ok": False, "error": "请求格式错误"}
    sys.stdout.buffer.write(json.dumps(result, ensure_ascii=False).encode("utf-8"))
    sys.exit(0 if result["ok"] else 1)
