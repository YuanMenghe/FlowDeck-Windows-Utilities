using System;
using System.IO;
using System.Linq;
using System.Windows.Forms;
using System.Security.Cryptography;
using System.IO.Compression;
class Probe {
    [STAThread]
    public static int Main(string[] args){
        Setup.Probe(args);return 0;
    }
}
internal static partial class Setup {
    static void Check(bool ok){if(!ok)throw new Exception("Setup regression");}
    static void UpdateProbe(){
        var parent=Local("updates");
        Directory.CreateDirectory(parent);
        var archive=Local("fixture.zip");
        using(var zip=ZipFile.Open(archive,ZipArchiveMode.Create)){
            zip.CreateEntry("FlowDeck.exe");
            zip.CreateEntry("src/notes_ui.py");
        }
        var sha=Hash(archive);
        var asset=new {name="FlowDeck-Windows-x64.zip",digest="sha256:"+sha};
        var json=Json.Serialize(new[]{new {draft=false,tag_name="v0.1.0-beta.3",assets=new[]{asset}}});
        bool interrupt=true;
        Action<string,string,long,string> fetch=(url,path,limit,digest)=>{
            if(digest==null){File.WriteAllText(path,json);return;}
            Check(digest==sha && url.EndsWith(asset.name));
            File.Copy(archive,path);
            if(interrupt)throw new IOException();
        };
        try{CheckUpdate(parent,fetch);Check(false);}catch(IOException){}
        Check(!Directory.EnumerateFileSystemEntries(parent).Any());
        interrupt=false;
        var dest=CheckUpdate(parent,fetch);
        var file=Path.Combine(dest,"FlowDeck.exe");
        Check(File.Exists(file));
        File.WriteAllText(file,"keep");
        try{CheckUpdate(parent,fetch);Check(false);}catch(IOException){}
        Check(File.ReadAllText(file)=="keep");
        Console.WriteLine("PASS interrupted update, staging and no overwrite");
    }
    internal static void Probe(string[] args){
        Check(File.Exists(Local("test.marker")) && Root.StartsWith(Path.GetTempPath(),StringComparison.OrdinalIgnoreCase));
        Check(!Newer(Version)&&!Newer("v0.1.0-beta.1")&&Newer("v0.1.0")&&Newer("v0.1.0-beta.3")&&!Newer("../v3"));
        foreach(bool english in new[]{true,false}){
            en=english;
            using(window=new Form()){
                Guide(true);
                Check(window.Controls.OfType<CheckBox>().First().Checked);
            }
            using(window=new Form()){
                Manager(null);
                Check(labels.Count==5);
            }
        }
        UpdateProbe();
        if(args.Length==0)return;
        if(args.Length>3){
            Change("xml",args[3],true);
            Check(Group("xml").All(n=>Match(Local(n),n)));
            Change("xml",null);
            Check(!Group("xml").Any(n=>File.Exists(Local(n))));
        }
        foreach(var group in new[]{"runtime","ocr","video","pdf","xml"}){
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
