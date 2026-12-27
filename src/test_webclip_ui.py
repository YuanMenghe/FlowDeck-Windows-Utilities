from unittest.mock import Mock,patch
import io,base64
from PIL import Image, PngImagePlugin
import siyuan as sy
import time
import unittest
from notes_ui import Window
import webclip_ui as clip

class BrowserErrors(unittest.TestCase):
    def test_direct_selection_refusals(self):
        import subprocess
        for code,hint in [(2,"窗口"),(3,"正文"),(4,"连续"),(5,"变化"),(6,"未能"),
                          (7,"多个"),(8,"密码框"),(9,"接口"),(10,"过长")]:
            with self.subTest(code=code),patch("subprocess.run",return_value=Mock(
                    returncode=code,stdout=b"secret",stderr=b"private")) as call:
                with self.assertRaisesRegex(sy.Error,hint) as caught:
                    clip.read_browser("111,222")
                self.assertNotIn("secret",str(caught.exception))
                self.assertNotIn("private",str(caught.exception))
                call.assert_called_once()

    def test_direct_selection_unavailable(self):
        import subprocess
        for error,hint in [(subprocess.TimeoutExpired("web",8),"8 秒"),
                           (FileNotFoundError(),"WebSelection.exe")]:
            with patch("subprocess.run",side_effect=error):
                with self.assertRaisesRegex(sy.Error,hint):
                    clip.read_browser("111,222")


def sample(html,url="https://example.org/doc/page?private=unset#secret"):
    template=("Version:1.0\r\nStartHTML:%010d\r\nEndHTML:%010d\r\n"
              "StartFragment:%010d\r\nEndFragment:%010d\r\nSourceURL:"+url+"\r\n").encode()
    size=len(template%(0,0,0,0))
    left="<html><body>外部文字<!--StartFragment-->".encode()
    right=b"<!--EndFragment-->endonly</body></html>"
    data=html.encode()
    start=size+len(left)
    end=start+len(data)
    return template%(size,end+len(right),start,end)+left+data+right+b"\0"


class Tests(unittest.TestCase):
    @staticmethod
    def image(fmt="PNG"):
        b=io.BytesIO()
        meta=PngImagePlugin.PngInfo()
        meta.add_text("comment","NEVER_SEND")
        Image.new("RGB",(14,8),"green").save(b,fmt,pnginfo=meta)
        return f'<img src="data:image/{fmt.lower()};base64,{base64.b64encode(b.getvalue()).decode()}">'

    def test_mixed(self):
        with patch("socket.socket.connect",side_effect=AssertionError):
            c=clip.parse_clip(sample("前"+self.image()+"中"+self.image("JPEG")+"后"+
                 '<img src="https://example.org/no"><img src="file:///bad">'
                 '<img src="data:image/png;base64,INVALID"><img src="data:image/svg+xml;base64,Zm9v">'
                 '<div hidden>'+self.image()+'</div>'))
        self.assertEqual(len(c.images),2)
        self.assertEqual(c.source,"https://example.org/doc/page")
        self.assertIn("4 张图缺失",str(c.warnings))
        client=Mock()
        client.upload_attachment.side_effect=["assets/1.png","assets/2.png"]
        clip.save_clip(client,c,"test",True,confirmed=True)
        self.assertEqual(client.upload_attachment.call_count,2)
        text=client.save.call_args.kwargs["text"]
        self.assertIn("前![图片 1](assets/1.png)中![图片 2](assets/2.png)后",text)
        self.assertNotIn("file:",text)
        self.assertNotIn("data:",text)
        self.assertNotIn("private",text)
        for call in client.upload_attachment.call_args_list:
            data,ext=call.args
            self.assertNotIn(b"NEVER_SEND",data)
            self.assertEqual(ext,"png")
            with Image.open(io.BytesIO(data)) as img:
                self.assertEqual(img.format,"PNG")
                self.assertEqual(img.size,(14,8))

    def test_limits_and_media_types(self):
        with patch.object(clip,"PIXEL_LIMIT",100):
            self.assertFalse(clip.parse_clip(sample(self.image())).images)
        self.assertFalse(clip.parse_clip(sample(self.image().replace("image/png","image/jpeg"))).images)
        c=clip.parse_clip(sample(self.image()*14))
        self.assertEqual(len(c.images),12)
        self.assertIn("2 张图缺失",str(c.warnings))

    def test_consent_and_failure(self):
        c=clip.parse_clip(sample("body"+self.image()*2))
        client=Mock()
        with self.assertRaises(sy.Error):
            clip.save_clip(client,c,"test",True)
        self.assertFalse(client.mock_calls)
        clip.save_clip(client,c,"test",confirmed=True)
        client.upload_attachment.assert_not_called()
        self.assertNotIn("![",client.save.call_args.kwargs["text"])
        client.reset_mock()
        client.upload_attachment.side_effect=["assets/test.png",sy.Error("超时")]
        with self.assertRaisesRegex(sy.Error,"已确认上传 1"):
            clip.save_clip(client,c,"test",True,confirmed=True)
        self.assertEqual(client.upload_attachment.call_count,2)
        client.save.assert_not_called()

    def test_preview_pictures(self):
        ui=Window()
        ui.root.withdraw()
        self.addCleanup(ui.root.destroy)
        client=Mock()
        client.upload_attachment.return_value="assets/sample.png"
        with patch.object(clip,"read_html",return_value=sample("正文"+self.image())), \
             patch.object(clip.messagebox,"askokcancel",side_effect=[False,True]):
            clip.present(ui,client)
            check=next(w for w in ui.main.winfo_children() if isinstance(w,clip.ttk.Checkbutton))
            self.assertFalse(check.instate(["selected"]))
            check.invoke()
            ui.buttons[0].invoke()
            self.assertFalse(client.mock_calls)
            ui.buttons[0].invoke()
            until=time.monotonic()+4
            while ui.busy and time.monotonic()<until:
                ui.root.update()
                time.sleep(.03)
        client.upload_attachment.assert_called_once()
        client.save.assert_called_once()

    def test_structure(self):
        title,body,_=clip.parse(sample("""<h2>示例文章</h2><ol><li>第一项</li><li>第二项</li></ol>
        <table><tr><th>分组</th><th>数值</th></tr>
        <tr><td>甲</td><td>12.5%</td></tr></table>
        <p>查看<a href="./details?a=redacted">详情</a></p>"""))
        self.assertEqual(title,"示例文章")
        for term in ["## 示例文章","1. 第一项","| 甲 | 12.5% |","https://example.org/doc/details","https://example.org/doc/page"]:
            self.assertIn(term,body)
        for term in ["外部文字","endonly","private","redacted","secret"]:
            self.assertNotIn(term,body)

    def test_sensitive(self):
        _,body,_=clip.parse(sample("""<style>NEVER</style><script>NEVER</script>
             <div style='display: none'>NEVER</div><p>正文</p>
             <a href="file:///Z:/NEVER">内网</a>
             <a href="https://portal.lan/NEVER">内网</a>
             <a href="https://user:NEVER@example.com/">凭据</a>
             <img src="https://cdn.invalid/NEVER">
             <p>Token: <b>NEVER</b> http://192.168.1.1/test?NEVER</p>
             <p>{{query}} ![x](file://NEVER) 10.23.45.67</p>""","http://127.0.0.1/NEVER"))
        for text in ["NEVER","192.168","10.23","{{","![","portal.lan","cdn.invalid","127.0.0.1"]:
            self.assertNotIn(text,body)
        self.assertIn("正文",body)

    def test_no_fallback(self):
        with self.assertRaises(ValueError):
            clip.parse(b"<html>private</html>")
        title,body,_=clip.parse(b"unselected<!--StartFragment-->ok<!--EndFragment-->other")
        self.assertEqual(body,"ok")

    def test_preview_then_confirm(self):
        ui=Window()
        ui.root.withdraw()
        self.addCleanup(ui.root.destroy)
        client=Mock()
        with patch.object(clip,"read_html",return_value=sample("<h1>测试</h1><p>内容</p>")),\
             patch.object(clip.messagebox,"askokcancel",side_effect=[False,True]):
            clip.present(ui,client)
            client.save.assert_not_called()
            ui.buttons[0].invoke()
            client.save.assert_not_called()
            ui.buttons[0].invoke()
            until=time.monotonic()+4
            while ui.busy and time.monotonic()<until:
                ui.root.update()
                time.sleep(.03)
        client.save.assert_called_once()
        self.assertTrue(client.save.call_args.kwargs["markdown"])
        self.assertIn("内容",client.save.call_args.kwargs["text"])


if __name__=="__main__":
    unittest.main()
