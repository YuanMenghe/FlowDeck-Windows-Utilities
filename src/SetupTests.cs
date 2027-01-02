using System;
using System.IO;
using System.Linq;
using System.Windows.Forms;
using System.Security.Cryptography;
using System.IO.Compression;
class Probe {
    [STAThread]
    public static int Main(string[] args){
        if(args.Length==2 && args[0]=="--tree-worker"){
            FolderPreview.Probe(args[1]);return 0;
        }
        Setup.Probe(args);return 0;
    }
}
internal sealed partial class FolderPreview {
    internal static void Probe(string exe){
        string dir=Path.GetDirectoryName(Application.StartupPath);
        if(!File.Exists(Path.Combine(dir,"test.marker")))throw new Exception();
        File.Copy(exe,Path.Combine(dir,"FlowDeck.exe"));
        string a=Path.Combine(dir,"合成甲"),b=Path.Combine(dir,"合成乙");
        Directory.CreateDirectory(a);Directory.CreateDirectory(b);
        File.WriteAllText(Path.Combine(a,"sample.txt"),"");
        using(var form=new FolderPreview(new[]{a,b})){
            var control=form.Handle;
            for(int i=0;i<3;i++){
                if(i==0)form.Scan();else form.mode.SelectedIndex=i;
                var timer=System.Diagnostics.Stopwatch.StartNew();
                while(form.active!=null && timer.ElapsedMilliseconds<9000){
                    Application.DoEvents();System.Threading.Thread.Sleep(10);
                }
                var s=form.text.Text;
                if(form.active!=null || s.Contains("test.marker") || s.Contains("sample.txt")!=(i!=1)
                    || s.Contains("合成乙")!=(i!=2) || !s.Contains("合成甲"))
                    throw new Exception("Preview failed "+i+" "+form.status.Text);
            }
        }
        Console.WriteLine("PASS unshown native preview, multiple roots, three modes, no Python");
    }
}
internal static partial class Setup {
    static void Check(bool ok){if(!ok)throw new Exception("Setup regression");}
    static void UpdateProbe(){
        var slot=".flowdeck-update-"+Guid.NewGuid().ToString("N");
        var parent=Local(slot);
        var archive=Local("fixture.zip");
        using(var zip=ZipFile.Open(archive,ZipArchiveMode.Create)){
            foreach(var name in new[]{"FlowDeck.exe","src/notes_ui.py","tools/FlowDeckSetup.exe","edition.txt"})
                using(var writer=new StreamWriter(zip.CreateEntry(name).Open()))writer.Write("Standard");
        }
        var sha=Hash(archive);
        var asset=new {name="FlowDeck-Standard-x64.zip",digest="sha256:"+sha,size=new FileInfo(archive).Length};
        Func<string,bool,bool,object> row=(tag,draft,pre)=>new {draft=draft,prerelease=pre,tag_name=tag,assets=new[]{asset}};
        var json=Json.Serialize(new[]{row("v9.0.1",true,false),row("v8.0.0",false,true),row("v0.1.4",false,false),row("v0.1.5",false,false),row("v0.1.6-beta.1",false,false),row("v0.1.4",false,false)});
        var release=SelectRelease(json,Edition());
        Check(release.Tag=="v0.1.5" && SelectRelease(json,"Full")==null);
        Check(SelectRelease(Json.Serialize(new[]{row(Version,false,false),row("v0.1.2",false,false)}),"Standard")==null);
        bool interrupt=true;
        Action<string,string,long,string> fetch=(url,path,limit,digest)=>{
            if(digest==null){File.WriteAllText(path,json);return;}
            Check(digest==sha && url.EndsWith(asset.name));
            File.Copy(archive,path);
            if(interrupt)throw new IOException();
        };
        try{Stage(release,slot,fetch);Check(false);}catch(IOException){}
        Check(!Directory.Exists(parent));
        interrupt=false;
        try{Stage(release,slot,(u,p,l,d)=>File.WriteAllText(p,"bad"));Check(false);}catch(InvalidDataException){}
        Check(!Directory.Exists(parent));
        Stage(release,slot,fetch);
        var file=Path.Combine(parent,"payload","FlowDeck.exe");
        Check(File.Exists(file));
        File.WriteAllText(file,"keep");
        try{Stage(release,slot,fetch);Check(false);}catch(IOException){}
        Check(File.ReadAllText(file)=="keep");
        Console.WriteLine("PASS interrupted update, staging and no overwrite");
    }
    internal static void Probe(string[] args){
        Check(File.Exists(Local("test.marker")) && Root.StartsWith(Path.GetTempPath(),StringComparison.OrdinalIgnoreCase));
        if(args.Length==2 && args[0]=="--stage-package"){
            string src=args[1];
            var release=new Release{Tag=Version,Edition="Standard",Asset="FlowDeck-Standard-x64.zip",Digest=Hash(src),Bytes=new FileInfo(src).Length};
            var name=".flowdeck-update-"+Guid.NewGuid().ToString("N");
            Stage(release,name,(u,p,l,d)=>File.Copy(src,p));
            Check(File.Exists(Local(name+"/payload/FlowDeck.exe")));
            Console.WriteLine("PASS full package validation and extraction");return;
        }
        foreach(bool english in new[]{true,false}){
            en=english;
            using(window=new Form()){
                Guide(true);
                Check(window.Controls.OfType<CheckBox>().First().Checked);
            }
            using(window=new Form()){
                Manager(null);
                Check(labels.Count==9);
            }
        }
        UpdateProbe();
        if(args.Length==0)return;
        if(args[0]=="--online-extensions"){
            foreach(string key in new[]{"private","xml","siyuan","office","image"}){
                Download(key);
                Check(Group(key).All(n=>Match(Local(n),n)));
                Console.WriteLine("PASS verified online install: "+key);
            }
            return;
        }
        if(args[0]=="--extensions"){
            Directory.CreateDirectory(args[2]);
            Directory.CreateDirectory(Local("runtime"));
            File.WriteAllText(Local("runtime/user.txt"),"keep");
            foreach(string key in new[]{"private","image","siyuan","office"}){
                var zip=Local(key+".zip");
                Wheels(key,zip,(url,path,limit,sha)=>{
                    File.Copy(Path.Combine(args[1],Path.GetFileName(new Uri(url).LocalPath)),path);
                    Check(new FileInfo(path).Length<=limit && Hash(path)==sha);
                });
                Change(key,zip);
                var output=Path.Combine(args[2],"FlowDeck-"+key+"-x64.zip");
                SaveOffline(key,output);
                using(var z=ZipFile.OpenRead(output))Check(z.GetEntry("runtime/user.txt")==null);
                if(key=="office"){
                    foreach(var shared in OfficeShared){
                        try{Change(shared,null);Check(false);}catch(IOException){}
                    }
                }
                Change(key,null);
                Check(!Group(key).Any(n=>File.Exists(Local(n))));
                if(key=="office"){
                    foreach(var shared in OfficeShared){
                        Check(Group(shared).All(Verified));
                        Change(shared,null);
                    }
                }
                Change(key,output);
                Check(Group(key).All(n=>Match(Local(n),n)));
                Check(File.ReadAllText(Local("runtime/user.txt"))=="keep");
                Console.WriteLine("PASS wheel and offline roundtrip: "+key);
            }
            Check(OfficeShared.SelectMany(Group).All(Verified));
            return;
        }
        if(args.Length>3){
            Change("xml",args[3],true);
            Check(Group("xml").All(n=>Match(Local(n),n)));
            Change("xml",null);
            Check(!Group("xml").Any(n=>File.Exists(Local(n))));
        }
        foreach(var group in new[]{"runtime","ocr","video","pdf","xml","image","siyuan","office","private"}){
            Change(group,args[0]);
            Check(Group(group).All(n=>Match(Local(n),n)));
        }
        Console.WriteLine("Installed and validated full offline inventory");
        var file=Local("tools/ffmpeg.exe");
        var original=Hash(file);
        try{Change("video",args[2],true);throw new Exception("Wrong archive accepted");}catch(InvalidOperationException){}
        Check(Hash(file)==original);
        File.AppendAllText(file,"x");
        try{Change("video",null);throw new Exception("Modified file removed");}catch(IOException){}
        Check(File.Exists(file));
        File.Delete(file);
        Change("video",args[1],true);
        Check(Hash(file)==FFExe);
        Change("video",null);
        Check(!File.Exists(file));
        Change("pdf",null);
        Change("pdf",args[2],true);
        Check(Group("pdf").All(n=>Match(Local(n),n)));
        var sentinel=Local("ocr/custom.txt");
        File.WriteAllText(sentinel,"test");
        Change("ocr",null);
        Check(File.Exists(sentinel)&&!File.Exists(Local("ocr/tesseract.exe")));
        Console.WriteLine("PASS offline, download payloads, invalid input, user files, uninstall");
    }
}
