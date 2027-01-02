// Optional, short-lived Windows helper. No background network requests.
using System;
using System.Collections.Generic;
using System.Diagnostics;
using System.Drawing;
using System.IO;
using System.IO.Compression;
using System.Linq;
using System.Net;
using System.Reflection;
using System.Security.Cryptography;
using System.Threading.Tasks;
using System.Web.Script.Serialization;
using System.Windows.Forms;
using System.Threading;

internal static partial class Setup {
    const string Repo="YuanMenghe/FlowDeck-Windows-Utilities";
    const string Api="https://api.github.com/repos/"+Repo+"/releases";
    const string FFUrl="https://github.com/GyanD/codexffmpeg/releases/download/9.1/ffmpeg-9.1-essentials_build.zip";
    const string FFHash="b9bbbb3acece000cbeec994f856649354e52c773807841e78908374b24d658fd";
    const string FFExe="ed8f66cb877087a96f5bbb40a2944f0e764f2ad8870d5cb647360d912e62bc07";
    const string Version="v0.1.2";
    const string PdfUrl="https://files.pythonhosted.org/packages/44/47/5fb10fe73f96b31253a41647c362ea9e0380920bddf16028414a051247fc/pymupdf-1.27.2.3-cp310-abi3-win_amd64.whl";
    const string PdfHash="d20f68ef15195e073071dbc4ae7455257c7889af7584e39df490c0a92728526e";
    static readonly string Root=Directory.GetParent(AppDomain.CurrentDomain.BaseDirectory.TrimEnd('\\')).FullName;
    static readonly JavaScriptSerializer Json=new JavaScriptSerializer{MaxJsonLength=4000000};
    static readonly Dictionary<string,object[]> Files=Inventory();
    static Dictionary<string,object[]> Inventory(){
        using(var r=new StreamReader(Assembly.GetExecutingAssembly().GetManifestResourceStream("inventory")))
            return Json.Deserialize<Dictionary<string,object[]>>(r.ReadToEnd());
    }
    static bool en;
    static string T(string zh,string english){return en?english:zh;}
    static string Hash(string path){
        using(var sha=SHA256.Create())using(var s=File.OpenRead(path))
            return BitConverter.ToString(sha.ComputeHash(s)).Replace("-","").ToLowerInvariant();
    }
    static string Local(string relative){
        var path=Path.GetFullPath(Path.Combine(Root,relative));
        if(!path.StartsWith(Root+"\\",StringComparison.OrdinalIgnoreCase))throw new InvalidDataException();
        for(var p=path;p!=Root;p=Path.GetDirectoryName(p)){
            if((File.Exists(p)||Directory.Exists(p))&&(File.GetAttributes(p)&FileAttributes.ReparsePoint)!=0)
                throw new IOException(T("请勿使用链接目录","Linked paths are unsupported"));
        }
        return path;
    }
    static readonly string[] PrivateParts={"cryptography","cffi","_cffi","pycparser"};
    static readonly string[] OfficeParts={"docx","openpyxl","pptx","python_docx","python_pptx","xlsxwriter","et_xmlfile"};
    static bool Part(string n,string[] parts){
        return parts.Any(p=>n.StartsWith("runtime/"+p,StringComparison.OrdinalIgnoreCase));
    }
    static string[] Group(string group){
        if(group=="image")return Files.Keys.Where(n=>n.StartsWith("runtime/PIL/")).ToArray();
        if(group=="siyuan")return Files.Keys.Where(n=>n.StartsWith("runtime/mistune/")).ToArray();
        if(group=="private")return Files.Keys.Where(n=>Part(n,PrivateParts)).ToArray();
        if(group=="office")return Files.Keys.Where(n=>Part(n,OfficeParts)).ToArray();
        return Files.Keys.Where(n=>group=="video"?n=="tools/ffmpeg.exe":group=="ocr"?n.StartsWith("ocr/"):
            group=="pdf"?n.StartsWith("runtime/pymupdf/")||n.StartsWith("runtime/pymupdf-")||n=="runtime/pdf-runtime.txt":
            group=="xml"?n.StartsWith("runtime/lxml"):
            group=="runtime"&&n.StartsWith("runtime/")&&!Part(n,PrivateParts)&&!Part(n,OfficeParts)&&!n.StartsWith("runtime/lxml")&&!n.StartsWith("runtime/pymupdf")&&n!="runtime/pdf-runtime.txt"
                && !n.StartsWith("runtime/PIL/")&&!n.StartsWith("runtime/mistune/")
                && !n.StartsWith("runtime/numpy-")&&!n.StartsWith("runtime/CTranslate2-")).ToArray();
    }
    static bool Match(string file,string name){
        var size=new FileInfo(file).Length;
        if(name=="tools/ffmpeg.exe"&&size==110590976)return Hash(file)==FFExe;
        return size==Convert.ToInt64(Files[name][0])&&Hash(file)==(string)Files[name][1];
    }
    static void ReadZip(string zip,string folder,string[] names,bool upstream){
        using(var z=ZipFile.OpenRead(zip)){
            foreach(string n in names){
                var dest=Path.Combine(folder,n);
                Directory.CreateDirectory(Path.GetDirectoryName(dest));
                if(upstream && n=="runtime/pdf-runtime.txt"){
                    File.WriteAllText(dest,"PyMuPDF 1.27.2.3\n",System.Text.Encoding.ASCII);
                }else{
                    bool ff=upstream&&n=="tools/ffmpeg.exe";
                    var entry=ff?z.Entries.Single(x=>x.FullName.EndsWith("/bin/ffmpeg.exe")):z.GetEntry(upstream?n.Substring(8):n);
                    if(entry==null || entry.Length!=(ff?110590976:Convert.ToInt64(Files[n][0])))
                        throw new InvalidDataException(T("组件不匹配，请选择配套的完整离线包","Incompatible archive. Choose the matching offline ZIP."));
                    entry.ExtractToFile(dest);
                }
                if(!Match(dest,n))throw new InvalidDataException(T("组件校验失败","Component checksum failed"));
            }
        }
    }
    static readonly string[] OfficeShared={"xml","image"};
    static bool Verified(string n){return File.Exists(Local(n))&&Match(Local(n),n);}
    // Only files matching the embedded inventory can be removed. Roll back
    // completed moves if another process holds a file or storage runs out.
    static void Change(string group,string archive,bool upstream=false){
        var names=Group(group);
        if(OfficeShared.Contains(group)&&archive==null&&Group("office").Any(n=>File.Exists(Local(n))))
            throw new IOException(T("请先卸载 Office 文档，仍在使用此组件。","Remove Office tools first. They use this component."));
        if(group=="office"&&archive!=null)
            names=names.Concat(OfficeShared.SelectMany(Group).Where(n=>!Verified(n))).ToArray();
        if(names.Length==0)throw new InvalidDataException();
        var temp=Local(".fd-"+Guid.NewGuid().ToString("N"));
        Directory.CreateDirectory(temp);
        var undo=new Stack<Action>();
        bool keep=false;
        try{
            if(archive!=null)ReadZip(archive,temp,names,upstream);
            foreach(var n in names){
                var file=Local(n);
                if(File.Exists(file)&&!Match(file,n)) throw new IOException(T("发现其他版本或被修改的文件，已保留。请在空目录重试。","Unknown file preserved. Retry in a fresh folder.")+n);
            }
            foreach(var n in names){
                var file=Local(n);
                var old=Path.Combine(temp,"old",n);
                var next=Path.Combine(temp,n);
                if(archive!=null&&File.Exists(file)&&Match(file,n))continue;
                if(File.Exists(file)){
                    Directory.CreateDirectory(Path.GetDirectoryName(old));
                    File.Move(file,old);
                    undo.Push(()=>File.Move(old,file));
                }
                if(archive!=null){
                    Directory.CreateDirectory(Path.GetDirectoryName(file));
                    File.Move(next,file);
                    undo.Push(()=>File.Move(file,next));
                }
            }
        }catch{
            while(undo.Count>0){try{undo.Pop()();}catch{keep=true;}}
            if(keep)throw new IOException(T("恢复未完成，备份保留在 ","Recovery incomplete. Backup: ")+temp);
            throw;
        }finally{if(!keep)Directory.Delete(temp,true);}
        // Empty packages can otherwise appear as installed Python namespaces.
        if(archive==null){
            foreach(var dir in names.Select(n=>Path.GetDirectoryName(Local(n))).Distinct().OrderByDescending(d=>d.Length)){
                if(dir==Local("runtime")||dir==Local("tools"))continue;
                try{Directory.Delete(dir,false);}catch(IOException){}catch(UnauthorizedAccessException){}
            }
        }
    }
    static void Fetch(string url,string path,long limit,string digest){
        var request=(HttpWebRequest)WebRequest.Create(url);
        request.UserAgent="FlowDeck-Setup/"+Version;
        request.Timeout=30000;
        request.ReadWriteTimeout=30000;
        using(var response=request.GetResponse())
        using(var stream=response.GetResponseStream())
        using(var output=new FileStream(path,FileMode.CreateNew)){
            if(response.ResponseUri.Scheme!="https"||response.ContentLength>limit)throw new InvalidDataException();
            var buffer=new byte[65536];int read;
            while((read=stream.Read(buffer,0,buffer.Length))>0){
                if(output.Length+read>limit)throw new InvalidDataException();
                output.Write(buffer,0,read);
            }
        }
        if(digest!=null && Hash(path)!=digest)throw new InvalidDataException(T("下载校验失败","Download checksum failed"));
    }
    // Read the pinned wheels without executing pip, setup.py or any package code.
    static void Wheels(string key,string target,Action<string,string,long,string> fetch){
        Dictionary<string,string[][]> specs;
        using(var r=new StreamReader(Assembly.GetExecutingAssembly().GetManifestResourceStream("wheels")))
            specs=Json.Deserialize<Dictionary<string,string[][]>>(r.ReadToEnd());
        var groups=new List<string>{key};
        if(key=="office")groups.AddRange(OfficeShared.Where(g=>!Group(g).All(Verified)));
        var pendingFiles=new HashSet<string>(groups.SelectMany(Group),StringComparer.Ordinal);
        using(var output=ZipFile.Open(target,ZipArchiveMode.Create)){
            foreach(var g in groups)foreach(var spec in specs[g]){
                var tmp=Path.Combine(Path.GetTempPath(),Guid.NewGuid().ToString("N")+".whl");
                try{
                    fetch(spec[0],tmp,16L<<20,spec[1]);
                    using(var z=ZipFile.OpenRead(tmp))foreach(var entry in z.Entries){
                        string n="runtime/"+entry.FullName;
                        if(!pendingFiles.Remove(n))continue;
                        if(entry.Length!=Convert.ToInt64(Files[n][0]))throw new InvalidDataException(n);
                        using(var src=entry.Open())using(var dst=output.CreateEntry(n,CompressionLevel.NoCompression).Open())src.CopyTo(dst);
                    }
                }finally{File.Delete(tmp);}
            }
            if(pendingFiles.Count>0)throw new InvalidDataException(pendingFiles.First());
        }
    }
    static void SaveOffline(string key,string dest){
        var names=Group(key).AsEnumerable();
        if(key=="office")names=names.Concat(OfficeShared.SelectMany(Group));
        var temp=dest+"."+Guid.NewGuid().ToString("N")+".tmp";
        try{
            using(var z=ZipFile.Open(temp,ZipArchiveMode.Create)){
                foreach(string n in names){
                    var path=Local(n);
                    if(!File.Exists(path)||!Match(path,n))throw new IOException(T("请先安装并校验组件。","Install and verify the component first."));
                    z.CreateEntryFromFile(path,n);
                }
            }
            if(File.Exists(dest))File.Replace(temp,dest,null);else File.Move(temp,dest);
        }finally{File.Delete(temp);}
    }
    static void Download(string key){
        var temp=Path.Combine(Path.GetTempPath(),Guid.NewGuid().ToString("N")+".zip");
        try{
            if(key=="office"||key=="private"||key=="xml"||key=="image"||key=="siyuan"){
                Wheels(key,temp,Fetch);
                Change(key,temp);
                return;
            }
            if(key=="video")Fetch(FFUrl,temp,180L<<20,FFHash);
            else Fetch(PdfUrl,temp,21L<<20,PdfHash);
            Change(key,temp,true);
        }
        finally{File.Delete(temp);}
    }
    static string CheckUpdate(){
        return CheckUpdate(Directory.GetParent(Root).FullName,Fetch);
    }
    static string CheckUpdate(string parent,Action<string,string,long,string> fetch){
        var temp=Path.Combine(Path.GetTempPath(),Guid.NewGuid().ToString("N")+".json");
        try{
            fetch(Api+"?per_page=20",temp,4000000,null);
            var releases=Json.Deserialize<Dictionary<string,object>[]>(File.ReadAllText(temp));
            var edition=File.Exists(Local("edition.txt"))?File.ReadAllText(Local("edition.txt")).Trim():"Windows";
            if(edition!="Windows"&&edition!="Standard"&&edition!="Full")throw new InvalidDataException();
            var assetName="FlowDeck-"+edition+"-x64.zip";
            foreach(var row in releases){
                string tag=(string)row["tag_name"];
                if((bool)row["draft"] || !Newer(tag))continue;
                foreach(Dictionary<string,object> asset in (System.Collections.IEnumerable)row["assets"]){
                    if((string)asset["name"]!=assetName || !asset.ContainsKey("digest"))continue;
                    var digest=asset["digest"] as string;
                    if(digest==null||!System.Text.RegularExpressions.Regex.IsMatch(digest,"^sha256:[0-9a-f]{64}$"))continue;
                    var outDir=Path.Combine(parent,"FlowDeck-"+tag+"-"+edition);
                    if(Directory.Exists(outDir))throw new IOException(T("目标版本目录已存在，未覆盖。","Destination exists. No files replaced."));
                    var tmp=outDir+"-"+Guid.NewGuid().ToString("N");
                    Directory.CreateDirectory(tmp);
                    try{
                        var file=Path.Combine(tmp,"update.zip");
                        fetch("https://github.com/"+Repo+"/releases/download/"+tag+"/"+assetName,file,300L<<20,digest.Substring(7));
                        using(var z=ZipFile.OpenRead(file)){
                            if(z.GetEntry("FlowDeck.exe")==null || z.GetEntry("src/notes_ui.py")==null || z.Entries.Sum(x=>x.Length)>800L<<20)
                                throw new InvalidDataException();
                            foreach(var entry in z.Entries){
                                var dest=Path.GetFullPath(Path.Combine(tmp,entry.FullName));
                                if(entry.FullName.Contains(":")||!dest.StartsWith(tmp+"\\",StringComparison.OrdinalIgnoreCase))throw new InvalidDataException();
                                Directory.CreateDirectory(Path.GetDirectoryName(dest));
                                entry.ExtractToFile(dest);
                            }
                        }
                        File.Delete(file);
                        Directory.Move(tmp,outDir);
                        return outDir;
                    }finally{if(Directory.Exists(tmp))Directory.Delete(tmp,true);}
                }
            }
            return null;
        }finally{File.Delete(temp);}
    }
    static bool Newer(string tag){
        var match=System.Text.RegularExpressions.Regex.Match(tag,@"^v(\d+\.\d+\.\d+)(?:-beta\.(\d+))?$");
        if(!match.Success)return false;
        var v=new System.Version(match.Groups[1].Value);
        var current=new System.Version(Version.Substring(1).Split('-')[0]);
        if(!Version.Contains("-beta."))return !match.Groups[2].Success && v>current;
        return v>current || v==current && (!match.Groups[2].Success||int.Parse(match.Groups[2].Value)>int.Parse(Version.Split('.').Last()));
    }
    static readonly Color Ink=Color.FromArgb(28,53,74),Teal=Color.FromArgb(15,104,94);
    static Form window;
    static Label status;
    static bool busy;
    static Label TextAt(string text,int x,int y,int w,int h,bool big=false){
        var l=new Label{Text=text,Left=x,Top=y,Width=w,Height=h,TextAlign=ContentAlignment.MiddleLeft,ForeColor=Ink};
        if(big)l.Font=new Font(window.Font.FontFamily,15,FontStyle.Bold);
        window.Controls.Add(l);return l;
    }
    static Button ButtonAt(string text,int x,int y,int w,Action action,bool main=false){
        var b=new Button{Text=text,Left=x,Top=y,Width=w,Height=32,FlatStyle=FlatStyle.Flat,
            BackColor=main?Teal:Color.FromArgb(230,244,241),ForeColor=main?Color.White:Teal};
        b.FlatAppearance.BorderSize=0;
        b.Click+=(s,e)=>{if(!busy)action();};
        window.Controls.Add(b);return b;
    }
    static bool Ask(string prompt){
        return MessageBox.Show(window,prompt,"FlowDeck",MessageBoxButtons.OKCancel,MessageBoxIcon.Information)==DialogResult.OK;
    }
    static void Guide(bool login){
        TextAt(T("欢迎使用 FlowDeck","Welcome to FlowDeck"),24,15,416,44,true);
        TextAt(T("鼠标中键       动作盘、会议录音与文件工具\n托盘花瓣       搜索剪贴历史，Ctrl + P 固定常用提示词\nF1                 截图、标注与录制 GIF\nCtrl + Alt + Shift + V     清理格式并粘贴",
            "Middle click       Actions, audio and files\nTray icon            Search clips, Ctrl + P pins a prompt\nF1                       Capture, annotate or record GIFs\nCtrl + Alt + Shift + V     Clean and paste"),26,62,432,105);
        var clip=new CheckBox{Text=T("在本机保存剪贴历史（默认最近 200 条）","Save clipboard history locally (latest 200)"),Left=26,Top=179,Width=422,Checked=true};
        var boot=new CheckBox{Text=T("登录 Windows 时启动","Start at sign-in"),Left=26,Top=211,Width=415,Visible=login};
        window.Controls.AddRange(new Control[]{clip,boot});
        TextAt(T("以后可右键托盘花瓣修改。","Change these from the tray menu."),24,254,290,40);
        ButtonAt(T("开始使用","Get started"),322,258,116,()=>{result=10+(clip.Checked?1:0)+(boot.Checked?2:0);window.Close();},true);
    }
    static int result=0;
    static Dictionary<string,Label> labels=new Dictionary<string,Label>();
    static void RefreshState(){
        foreach(var pair in labels){
            var names=Group(pair.Key);
            var count=names.Count(n=>File.Exists(Local(n)));
            bool complete=count==names.Length && (pair.Key!="office"||OfficeShared.SelectMany(Group).All(n=>File.Exists(Local(n))));
            pair.Value.Text=complete?T("已安装","Installed"):count==0?T("未安装","Missing"):T("不完整","Partial");
        }
    }
    static string pending;
    static async void Work(Func<string> job,bool open=false,string installed=null){
        busy=true;
        window.UseWaitCursor=true;status.Text=T("正在处理，请稍候…","Working…");
        try{
            var message=await Task.Run(job);
            RefreshState();
            if(installed!=null && installed==pending){
                busy=false;
                result=20;
                window.Close();
                return;
            }
            if(open && message!=null){
                status.Text=T("新版已就绪。退出旧版后运行新目录的 FlowDeck.exe。","Quit the old version before launching the new one.");
                Process.Start("explorer.exe","\""+message+"\"");
            }else status.Text=message??T("没有可用的同版型更新。","No matching update available.");
        }catch(Exception e){status.Text=T("未完成 · ","Stopped · ")+e.Message;}
        finally{busy=false;window.UseWaitCursor=false;}
    }
    static void Install(string group){
        using(var dialog=new OpenFileDialog{Filter="FlowDeck ZIP|*.zip",Title=T("选择对应组件 ZIP 或完整离线包","Select a component ZIP or full offline ZIP")}){
            if(dialog.ShowDialog(window)!=DialogResult.OK)return;
            var path=dialog.FileName;
            Work(()=>{Change(group,path);return T("安装成功，请重新打开相关工具。","Installed. Reopen the tool.");},false,group);
        }
    }
    static void Manager(string need){
        pending=need;
        TextAt(T("组件与更新","Components and updates"),22,12,344,44,true);
        TextAt(Version,405,16,140,36);
        TextAt(T("离线安装请选择组件包或完整包。导出仅包含程序文件。","Import a component or full ZIP. Exports contain software only."),23,58,534,32);
        int y=103;
        foreach(var key in new[]{"runtime","image","private","office","siyuan","xml","video","ocr","pdf"}){
            var title=key=="private"?T("私人迁移","Private data"):key=="office"?T("Office 文档","Office tools"):
                key=="image"?T("图片处理","Images"):key=="siyuan"?T("思源网页","SiYuan HTML"):
                key=="xml"?T("共享 lxml","Shared lxml"):key=="runtime"?T("基础工具","Base tools"):key=="video"?T("MP4 编码","MP4 encoder"):key=="ocr"?T("中英文 OCR","OCR · EN / ZH"):T("PDF 引擎","PDF engine");
            var heading=TextAt(title,24,y,130,32);
            if(key==need)heading.ForeColor=Teal;
            labels[key]=TextAt("",156,y,80,32);
            if(key!="runtime"&&key!="ocr")ButtonAt(T("下载","Get"),236,y,72,()=>{
                if(key!="video"&&!File.Exists(Local("runtime/python.exe"))){
                    status.Text=T("请先离线导入基础工具。","Import the base tools first.");return;
                }
                var prompt=key=="private"?T("从 PyPI 下载并校验私人迁移组件。不会上传私人数据。","Download private transfer libraries from PyPI? No personal data is sent."):
                    key=="image"?T("从 PyPI 下载并校验 Pillow 图片处理库，约 7 MB。","Download and verify Pillow from PyPI (7 MB)?"):
                    key=="siyuan"?T("从 PyPI 下载并校验 Mistune，用于思源 Markdown 网页排版。","Download and verify Mistune for SiYuan HTML from PyPI?"):
                    key=="office"?T("从 PyPI 下载并校验 Office 文档组件，自动补齐 lxml 和图片处理库。","Download Office libraries from PyPI, including missing lxml and Pillow?"):
                    key=="xml"?T("从 PyPI 下载并校验 lxml 6.2.1。","Download and verify lxml 6.2.1 from PyPI?"):
                    key=="video"?T("从 GitHub 下载 GyanD FFmpeg 9.1（GPL，约 100 MB），校验后安装到 tools。","Download GyanD FFmpeg 9.1 (GPL, about 100 MB) from GitHub into tools?"):
                    T("从 PyPI 下载 PyMuPDF 1.27.2.3（AGPL 或商业许可，约 19 MB），校验后安装到本程序。","Download PyMuPDF 1.27.2.3 from PyPI (AGPL or commercial, 19 MB)?");
                if(Ask(prompt))Work(()=>{Download(key);return T("安装完成","Installed");},false,key);
            },key==need);
            ButtonAt(T("导入","Import"),312,y,71,()=>Install(key));
            if(key=="private"||key=="office"||key=="image"||key=="siyuan")ButtonAt(T("导出","Export"),387,y,71,()=>{
                using(var save=new SaveFileDialog{Filter="FlowDeck ZIP|*.zip",FileName="FlowDeck-"+key+"-x64.zip"}){
                    if(save.ShowDialog(window)!=DialogResult.OK)return;
                    string path=save.FileName;
                    Work(()=>{SaveOffline(key,path);return T("组件包已导出，不含个人数据。","Exported software only.");});
                }
            });
            if(key!="runtime")ButtonAt(T("卸载","Remove"),462,y,80,()=>{
                if(Ask(T("仅移除清单匹配的组件，不删除个人数据。","Remove matching component files only?")+"   "+title))
                    Work(()=>{Change(key,null);return T("已移除","Removed");});
            });
            y+=39;
        }
        if(need!=null){
            window.Shown+=(s,e)=>{
                status.Text=need=="private"?T("私人迁移需要加密组件。取消不会导出任何内容。","Private transfer requires encryption. Cancelling exports nothing."):
                    need=="office"?T("请安装 Office 文档组件，再继续当前操作。","Install Office tools to continue."):
                    need=="image"?T("请安装图片处理组件，再继续当前操作。","Install Images to continue."):
                    need=="siyuan"?T("请安装思源网页组件，再继续导出。","Install SiYuan HTML to continue."):
                    need=="xml"?T("请安装共享 lxml，再继续当前操作。","Install shared lxml to continue."):
                    need=="video"?T("录屏需要 MP4 编码组件。","MP4 recording needs an encoder."):T("此操作需要 PDF 引擎。","This tool requires the PDF engine.");
            };
        }
        status=TextAt(T("不会自动联网。更新下载到新目录，原版保留。","Updates are opt-in and use a new folder."),23,y,515,59);
        status.AutoEllipsis=true;
        ButtonAt(T("校验组件","Verify"),24,y+72,114,()=>Work(()=>{
            var bad=Files.Keys.Where(n=>File.Exists(Local(n))&&!Match(Local(n),n)).ToList();
            return bad.Count==0?T("已找到的组件文件校验通过。缺项见上方。","Present files verified. Check missing items above."):
                T("文件不匹配，已保留 · ","Unrecognized file kept · ")+bad[0];
        }));
        ButtonAt(T("版本列表","Releases"),148,y+72,112,()=>Process.Start("https://github.com/"+Repo+"/releases"));
        ButtonAt(T("检查并下载更新","Get updates"),352,y+72,184,()=>{
            if(Ask(T("连接 GitHub，若有新版正式版，校验后解压到旁边的新目录。不会自动运行。","Check GitHub for stable releases, verify and extract alongside this version? No automatic launch.")))Work(CheckUpdate,true);
        },true);
        RefreshState();
    }
    [System.Runtime.InteropServices.DllImport("user32.dll")]
    static extern bool SetProcessDPIAware();
    [STAThread]
    static int Main(string[] args){
        if(args.Length==2 && args[0]=="--tree"){
            SetProcessDPIAware();
            Application.EnableVisualStyles();
            return FolderPreview.Open(args[1]);
        }
        en=args.Contains("--en");bool guide=args.Contains("--welcome");
        ServicePointManager.SecurityProtocol=SecurityProtocolType.Tls12;
        using(var single=new Mutex(false,@"Local\FlowDeck.Setup."+Path.GetFullPath(Root).ToUpperInvariant().GetHashCode())){
            try{if(!single.WaitOne(0))return 1;}catch(AbandonedMutexException){}
            SetProcessDPIAware();
            Application.EnableVisualStyles();
            window=new Form{Text="FlowDeck",BackColor=Color.White,Font=new Font("Microsoft YaHei UI",9.5f),StartPosition=FormStartPosition.CenterScreen,
                FormBorderStyle=FormBorderStyle.FixedDialog,MaximizeBox=false,AutoScaleMode=AutoScaleMode.None,AutoScroll=true,
                ClientSize=guide?new Size(464,312):new Size(560,581)};
            window.FormClosing+=(s,e)=>{if(busy && e.CloseReason==CloseReason.UserClosing)e.Cancel=true;};
            if(File.Exists(Local("runtime/system-vc.txt")) &&
                new[]{"vcruntime140.dll","vcruntime140_1.dll","msvcp140.dll"}.Any(n=>!File.Exists(Path.Combine(Environment.SystemDirectory,n)))){
                var msg=T("批量改名等工具需要微软 VC++ x64 运行库。打开微软官方下载页面吗？","Some tools need Microsoft Visual C++ x64. Open Microsoft's download page?");
                if(MessageBox.Show(msg,"FlowDeck",MessageBoxButtons.YesNo,MessageBoxIcon.Information)==DialogResult.Yes){
                    try{Process.Start("https://learn.microsoft.com/cpp/windows/latest-supported-vc-redist");}
                    catch(System.ComponentModel.Win32Exception){MessageBox.Show("https://learn.microsoft.com/cpp/windows/latest-supported-vc-redist");}
                }
            }
            if(guide)Guide(args.Contains("--offer-login"));else Manager(new[]{"private","office","image","siyuan","xml","video","pdf"}.FirstOrDefault(k=>args.Contains("--need-"+k)));
            using(var g=window.CreateGraphics()){
                float scale=g.DpiX/96f;
                window.Scale(new SizeF(scale,scale));
                var screen=Screen.FromControl(window).WorkingArea;
                window.Size=new Size(Math.Min(window.Width,screen.Width),Math.Min(window.Height,screen.Height));
            }
            Application.Run(window);
            return result;
        }
    }
}
