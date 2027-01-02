using System;
using System.Collections.Generic;
using System.Diagnostics;
using System.Drawing;
using System.IO;
using System.IO.Compression;
using System.Linq;
using System.Text.RegularExpressions;
using System.Threading.Tasks;
using System.Windows.Forms;

internal static partial class Setup {
    static string stageName;
    sealed class Release {
        internal string Tag, Asset, Digest, Notes, Edition;
        internal long Bytes;
    }
    static string Edition(){
        var path=Local("edition.txt");
        // Some early Standard installations predate edition.txt.
        return File.Exists(path)?File.ReadAllText(path).Trim():"Standard";
    }
    static Release SelectRelease(string json,string edition){
        if(edition!="Standard" && edition!="Full" && edition!="Windows")throw new InvalidDataException();
        var expected="FlowDeck-"+edition+"-x64.zip";
        Release best=null;
        var highest=new System.Version(Version.Substring(1));
        foreach(var row in Json.Deserialize<Dictionary<string,object>[]>(json)){
            object raw;
            if(!row.ContainsKey("draft") || !false.Equals(row["draft"]) ||
               !row.ContainsKey("prerelease") || !false.Equals(row["prerelease"]))continue;
            var tag=row["tag_name"] as string;
            System.Version v;
            if(tag==null || !Regex.IsMatch(tag,@"\Av[0-9]+\.[0-9]+\.[0-9]+\z") ||
               !System.Version.TryParse(tag.Substring(1),out v) || v<=highest)continue;
            foreach(Dictionary<string,object> a in (System.Collections.IEnumerable)row["assets"]){
                if((string)a["name"]!=expected || !a.TryGetValue("digest",out raw))continue;
                var digest=raw as string;
                if(digest==null || !Regex.IsMatch(digest,@"\Asha256:[0-9a-f]{64}\z"))continue;
                long bytes=Convert.ToInt64(a["size"]);
                if(bytes<=0 || bytes>(300L<<20))continue;
                highest=v;
                best=new Release{Tag=tag,Asset=expected,Edition=edition,Bytes=bytes,Digest=digest.Substring(7),
                    Notes=row.TryGetValue("body",out raw)?raw as string:""};
            }
        }
        return best;
    }

    static Release Latest(){
        var path=Path.Combine(Path.GetTempPath(),Guid.NewGuid().ToString("N")+".json");
        try{
            Fetch(Api+"?per_page=20",path,4000000,null);
            return SelectRelease(File.ReadAllText(path),Edition());
        }finally{File.Delete(path);}
    }
    static int ProbeUpdate(){
        try{
            var release=Latest();
            if(release!=null){
                var data=System.Text.Encoding.ASCII.GetBytes(release.Tag);
                using(var output=Console.OpenStandardOutput())output.Write(data,0,data.Length);
            }
            return 0;
        }catch{return 1;}
    }

    // Never extract on top of an installation. The Rust owner makes the final
    // busy check and commits only this validated, same-volume staging tree.
    static void Stage(Release release,string slot,Action<string,string,long,string> fetch){
        if(!Regex.IsMatch(slot,@"\A\.flowdeck-update-[a-f0-9]{32}\z"))throw new InvalidDataException();
        var folder=Local(slot);
        if(Directory.Exists(folder)||File.Exists(folder))throw new IOException("Staging conflict");
        Directory.CreateDirectory(folder);
        try{
            var zip=Path.Combine(folder,"download.zip");
            fetch("https://github.com/"+Repo+"/releases/download/"+release.Tag+"/"+release.Asset,
                  zip,release.Bytes,release.Digest);
            if(new FileInfo(zip).Length!=release.Bytes || Hash(zip)!=release.Digest)
                throw new InvalidDataException("SHA-256");
            var dir=Path.Combine(folder,"payload");
            var names=new HashSet<string>(StringComparer.OrdinalIgnoreCase);
            using(var archive=ZipFile.OpenRead(zip)){
                if(archive.Entries.Count>20000 || archive.Entries.Sum(e=>e.Length)>(800L<<20))throw new InvalidDataException();
                foreach(var item in archive.Entries){
                    string name=item.FullName;
                    if(name.IndexOfAny(new[]{':','\\'})>=0 || name.Split('/').Any(p=>
                        p.Length==0 || p.EndsWith(".") || p.EndsWith(" ") || p.IndexOfAny(Path.GetInvalidFileNameChars())>=0)
                        || !names.Add(name))throw new InvalidDataException(name);
                    var dest=Path.GetFullPath(Path.Combine(dir,name));
                    if(!dest.StartsWith(dir+"\\",StringComparison.OrdinalIgnoreCase))throw new InvalidDataException();
                    Directory.CreateDirectory(Path.GetDirectoryName(dest));
                    item.ExtractToFile(dest);
                }
            }
            foreach(var name in new[]{"FlowDeck.exe","src/notes_ui.py","tools/FlowDeckSetup.exe"})
                if(!names.Contains(name)||new FileInfo(Path.Combine(dir,name)).Length==0)throw new InvalidDataException(name);
            if(release.Edition!="Windows" && File.ReadAllText(Path.Combine(dir,"edition.txt")).Trim()!=release.Edition)
                throw new InvalidDataException("Edition mismatch");
            File.Delete(zip);
            File.WriteAllText(Path.Combine(folder,"version"),release.Tag);
        }catch{Directory.Delete(folder,true);throw;}
    }

    static void ShowUpdate(){
        using(var dialog=new Form{Text=T("FlowDeck · 软件更新","FlowDeck · Software update"),StartPosition=FormStartPosition.CenterScreen,
            ClientSize=new Size(494,342),AutoScaleMode=AutoScaleMode.Dpi,AutoScaleDimensions=new SizeF(96,96),
            Font=new Font("Microsoft YaHei UI",9.5f),BackColor=Color.White,ForeColor=Ink,MinimizeBox=false,MaximizeBox=false,
            FormBorderStyle=FormBorderStyle.FixedDialog}){
            var title=new Label{Left=22,Top=18,Width=452,Height=34,Font=new Font(dialog.Font.FontFamily,13,FontStyle.Bold),
                Text=T("正在检查正式版…","Checking stable releases…")};
            var notes=new TextBox{Left=24,Top=60,Width=444,Height=154,ReadOnly=true,Multiline=true,ScrollBars=ScrollBars.Vertical,
                BorderStyle=BorderStyle.None,BackColor=Color.White,ForeColor=Ink,Text=Version+"   ·   GitHub Releases",TabStop=false};
            var info=new Label{Left=22,Top=222,Width=450,Height=50,Text=T("更新后自动重启，保留设置和剪贴历史。","Restarts in place and keeps your settings and clipboard history.")};
            var close=new Button{Left=257,Top=285,Width=91,Height=34,Text=T("关闭","Close"),DialogResult=DialogResult.Cancel};
            var apply=new Button{Left=356,Top=285,Width=112,Height=34,Text=T("立即更新","Update now"),Enabled=false,
                BackColor=Teal,ForeColor=Color.White,FlatStyle=FlatStyle.Flat};
            var opt=Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData),"FlowDeck","no-daily-update");
            var daily=new CheckBox{Left=23,Top=285,Width=226,Height=34,Checked=!File.Exists(opt),
                Text=T("每天首次启动时检查新版","Check daily on first launch")};
            daily.Click+=(s,e)=>{
                try{
                    if(daily.Checked)File.Delete(opt);
                    else {Directory.CreateDirectory(Path.GetDirectoryName(opt));using(File.Open(opt,FileMode.CreateNew)){}}
                }catch{daily.Checked=!daily.Checked;info.Text=T("无法保存偏好。","Could not save preference.");}
            };
            dialog.Controls.AddRange(new Control[]{title,notes,info,daily,close,apply});
            dialog.CancelButton=close;
            bool downloading=false;
            Release found=null;
            dialog.FormClosing+=(s,e)=>{if(downloading && e.CloseReason==CloseReason.UserClosing)e.Cancel=true;};
            dialog.Shown+=async (s,e)=>{
                try{
                    found=await Task.Run(()=>Latest());
                    if(dialog.IsDisposed)return;
                    if(found==null){title.Text=T("当前版型没有更新","No newer release for this edition");return;}
                    title.Text=Version+"   →   "+found.Tag+"     "+(found.Bytes/1048576.0).ToString("0.0")+" MiB";
                    notes.Text=(found.Notes??"").Replace("\r","").Replace("\n","\r\n").Replace("**","").Replace("## ","");
                    notes.Select(0,0);
                    apply.Enabled=stageName!=null;
                    if(!apply.Enabled)info.Text=T("请从托盘菜单选择「检查更新」。","Choose Check for updates in the tray menu.");
                }catch(Exception ex){if(!dialog.IsDisposed){title.Text=T("检查未完成","Update check failed");info.Text=ex.Message;}}
            };
            apply.Click+=async (s,e)=>{
                downloading=true;
                close.Enabled=apply.Enabled=false;
                info.Text=T("正在下载并校验，请稍候…","Downloading and verifying…");
                try{
                    await Task.Run(()=>Stage(found,stageName,Fetch));
                    result=42;
                    downloading=false;
                    dialog.Close();
                }catch(Exception ex){
                    downloading=false;
                    close.Enabled=apply.Enabled=true;
                    info.Text=ex is UnauthorizedAccessException?T("目录不可写，请以管理员身份运行 FlowDeck 后重试。","Restart FlowDeck as administrator to update this folder."):ex.Message;
                }
            };
            dialog.ShowDialog(window);
            if(result==42 && window!=null)window.Close();
        }
    }
}
