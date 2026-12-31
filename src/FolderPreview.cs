using System;
using System.Linq;
using System.Drawing;
using System.Diagnostics;
using System.Windows.Forms;
using System.IO;
using System.Text;
using System.Threading.Tasks;
using System.Runtime.InteropServices;

// Short-lived UI. Enumeration is isolated in a Rust worker, including UNC paths.
internal sealed partial class FolderPreview : Form {
    readonly TextBox path=new TextBox{Width=470};
    readonly ComboBox mode=new ComboBox{DropDownStyle=ComboBoxStyle.DropDownList,Width=178};
    readonly TextBox find=new TextBox{Width=136};
    readonly RichTextBox text=new RichTextBox{ReadOnly=true,DetectUrls=false,WordWrap=false,
        Dock=DockStyle.Fill,BackColor=Color.FromArgb(246,249,253),BorderStyle=BorderStyle.None,
        Font=new Font("Consolas",10.5f),HideSelection=false};
    readonly Label status=new Label{AutoSize=true,Margin=new Padding(4,8,0,0)};
    readonly Button details=new Button{Text="跳过明细",AutoSize=true,Visible=false};
    string report="";
    string[] roots;
    Process active;
    int generation;
    bool advanced;
    static readonly Encoding Utf8=new UTF8Encoding(false);
    static FlowLayoutPanel Bar(){
        return new FlowLayoutPanel{Dock=DockStyle.Fill,AutoSize=true,WrapContents=true,AutoSizeMode=AutoSizeMode.GrowAndShrink};
    }
    static void Add(FlowLayoutPanel bar,string label,Action click){
        var button=new Button{Text=label,AutoSize=true,FlatStyle=FlatStyle.Flat,BackColor=Color.FromArgb(235,243,252),Cursor=Cursors.Hand};
        button.FlatAppearance.BorderSize=0;
        button.Click+=(s,e)=>click();bar.Controls.Add(button);
    }
    FolderPreview(string[] selected){
        Text="FlowDeck   ·   文件夹预览";
        BackColor=Color.White;ForeColor=Color.FromArgb(30,55,78);
        Font=new Font("Microsoft YaHei UI",9.5f);
        AutoScaleMode=AutoScaleMode.Dpi;AutoScaleDimensions=new SizeF(96,96);
        StartPosition=FormStartPosition.CenterScreen;ClientSize=new Size(780,530);
        MinimumSize=new Size(580,380);Padding=new Padding(12);KeyPreview=true;
        var layout=new TableLayoutPanel{Dock=DockStyle.Fill,ColumnCount=1,RowCount=4};
        layout.ColumnStyles.Add(new ColumnStyle(SizeType.Percent,100));
        foreach(var style in new[]{SizeType.AutoSize,SizeType.AutoSize,SizeType.Percent,SizeType.AutoSize})
            layout.RowStyles.Add(new RowStyle(style,100));
        Controls.Add(layout);
        var top=Bar();var tools=Bar();var bottom=Bar();
        layout.Controls.Add(top,0,0);layout.Controls.Add(tools,0,1);
        layout.Controls.Add(text,0,2);layout.Controls.Add(bottom,0,3);
        top.Controls.Add(path);
        Add(top,"选择文件夹",Choose);Add(top,"刷新",Scan);Add(top,"停止",()=>Cancel(true));
        mode.Items.AddRange(new[]{"文件夹和文件","仅文件夹","仅文件 · 相对路径"});
        mode.SelectedIndex=0;tools.Controls.Add(mode);
        Add(tools,"复制全部",Copy);Add(tools,"保存",Save);
        tools.Controls.Add(find);Add(tools,"查找下一个",Next);
        Add(tools,"高级 / 大目录导出",()=>{advanced=true;Close();});
        bottom.Controls.Add(details);bottom.Controls.Add(status);
        details.Click+=(s,e)=>{
            using(var dialog=new Form{Text="跳过明细 · 最多显示 1000 项",Size=new Size(610,350),StartPosition=FormStartPosition.CenterParent}){
                dialog.Controls.Add(new TextBox{ReadOnly=true,Multiline=true,Dock=DockStyle.Fill,ScrollBars=ScrollBars.Both,Text=report});
                dialog.ShowDialog(this);
            }
        };
        roots=selected;
        path.ReadOnly=roots.Length>1;
        path.Text=roots.Length>1?"已选 "+roots.Length+" 个文件夹":roots.FirstOrDefault()??"";
        path.TextChanged+=(s,e)=>{Cancel(false);ResetView();};
        mode.SelectedIndexChanged+=(s,e)=>Scan();
        FormClosing+=(s,e)=>Cancel(false);
        Shown+=(s,e)=>{if(path.TextLength>0)Scan();else Choose();};
        KeyDown+=(s,e)=>{
            if(e.Control&&e.KeyCode==Keys.F)find.Focus();
            else if(e.KeyCode==Keys.F3||(e.KeyCode==Keys.Enter&&find.Focused))Next();
            else if(e.KeyCode==Keys.Enter&&path.Focused)Scan();
            else if(e.KeyCode==Keys.Escape){if(active!=null)Cancel(true);else Close();}
            else return;
            e.SuppressKeyPress=true;
        };
    }
    void ResetView(){text.Clear();report="";details.Visible=false;status.Text="请按 Enter 刷新。";}
    void Cancel(bool show){
        ++generation;
        var p=active;active=null;
        if(p==null)return;
        try{if(!p.HasExited)p.Kill();}catch(InvalidOperationException){}catch(System.ComponentModel.Win32Exception){}
        if(show)status.Text="已停止扫描。";
    }
    void Choose(){
        using(var picker=new FolderBrowserDialog{ShowNewFolderButton=false,Description="选择要预览的文件夹"}){
            if(picker.ShowDialog(this)!=DialogResult.OK)return;
            roots=new string[0];path.ReadOnly=false;path.Text=picker.SelectedPath;Scan();
        }
    }
    void Copy(){
        if(text.TextLength==0)return;
        try{Clipboard.SetText(text.Text.Replace("\r\n","\n").Replace("\n","\r\n"));status.Text="已复制。";}
        catch(ExternalException){status.Text="剪贴板正忙，请重试。";}
    }
    void Next(){
        if(find.TextLength==0){find.Focus();return;}
        int start=text.SelectionStart+text.SelectionLength;
        int at=text.Text.IndexOf(find.Text,start,StringComparison.OrdinalIgnoreCase);
        if(at<0)at=text.Text.IndexOf(find.Text,StringComparison.OrdinalIgnoreCase);
        if(at<0){status.Text="没有找到。";return;}
        text.Select(at,find.TextLength);text.ScrollToCaret();
    }
    void Save(){
        if(text.TextLength==0)return;
        var snapshot=text.Text;
        using(var picker=new SaveFileDialog{Filter="文本|*.txt|Markdown|*.md",FileName="目录树",OverwritePrompt=true}){
            if(picker.ShowDialog(this)!=DialogResult.OK)return;
            var destination=picker.FileName;
            var tmp=Path.Combine(Path.GetDirectoryName(destination),Guid.NewGuid().ToString("N")+".tmp");
            try{
                File.WriteAllText(tmp,picker.FilterIndex==2?"    "+snapshot.Replace("\n","\n    "):snapshot,Utf8);
                if(File.Exists(destination))File.Replace(tmp,destination,null);else File.Move(tmp,destination);
                status.Text="已保存。";
            }catch(Exception ex){status.Text=ex.Message;}
            finally{try{File.Delete(tmp);}catch(IOException){}catch(UnauthorizedAccessException){}}
        }
    }
    async void Scan(){
        Cancel(false);ResetView();
        int id=generation;
        string[] folders=roots.Length>1?roots:new[]{path.Text.Trim().Trim('"')};
        if(folders.Any(x=>String.IsNullOrWhiteSpace(x)||x.Contains("\n")||x.Contains("\r"))){status.Text="请选择文件夹。";return;}
        var info=new ProcessStartInfo(Path.Combine(AppDomain.CurrentDomain.BaseDirectory,@"..\FlowDeck.exe"),"--folder-tree"){
            UseShellExecute=false,RedirectStandardInput=true,RedirectStandardOutput=true,
            StandardOutputEncoding=Utf8,CreateNoWindow=true};
        status.Text="正在扫描…";
        var input=Utf8.GetBytes(mode.SelectedIndex+"\n"+String.Join("\n",folders));
        using(var p=new Process{StartInfo=info}){
            try{
                p.Start();active=p;
                var read=p.StandardOutput.ReadToEndAsync();
                var work=Task.Run(async ()=>{
                    using(var pipe=p.StandardInput.BaseStream)await pipe.WriteAsync(input,0,input.Length);
                    return await read;
                });
                if(await Task.WhenAny(work,Task.Delay(60000))!=work){
                    if(id==generation){Cancel(false);status.Text="扫描超时，可尝试高级导出。";}
                    return;
                }
                var result=await work;
                if(id!=generation)return;
                var parts=result.Split(new[]{'\0'},2);
                var index=parts[0].IndexOf('\n');
                if(parts.Length!=2||index<0){status.Text=String.IsNullOrEmpty(result)?"无法读取目录。"+(p.HasExited?p.ExitCode.ToString():""):result;return;}
                status.Text=parts[0].Substring(0,index);
                text.Text=parts[0].Substring(index+1);report=parts[1];details.Visible=report.Length>0;
            }catch(Exception ex){if(id==generation)status.Text=ex.Message;}
            finally{if(id==generation)active=null;}
        }
    }
    public static int Open(string origin){
        string[] selection=new string[0];
        if(!String.IsNullOrEmpty(origin)){
            var lookup=new System.Threading.Thread(()=>{
                try{selection=Explorer.Read(origin);}catch(Exception){selection=null;}
            }){IsBackground=true};
            lookup.SetApartmentState(System.Threading.ApartmentState.STA);
            lookup.Start();
            if(!lookup.Join(4500)||selection==null)return 24;
        }
        using(var form=new FolderPreview(selection)){Application.Run(form);return form.advanced?24:0;}
    }

    // Match the exact shell view supplied by the tray, not the first Explorer window.
    static class Explorer {
        [ComImport,Guid("6D5140C1-7436-11CE-8034-00AA006009FA"),InterfaceType(ComInterfaceType.InterfaceIsIUnknown)]
        interface Provider {void QueryService(ref Guid service,ref Guid iid,[MarshalAs(UnmanagedType.Interface)]out Browser b);}
        [ComImport,Guid("000214E2-0000-0000-C000-000000000046"),InterfaceType(ComInterfaceType.InterfaceIsIUnknown)]
        interface Browser {
            void GetWindow(out IntPtr h);void Help();void Insert();void Set();void Remove();void Status();
            void Enable();void Translate();void Browse();void State();void Control();void Send();
            void QueryActiveShellView([MarshalAs(UnmanagedType.Interface)]out View v);
        }
        [ComImport,Guid("000214E3-0000-0000-C000-000000000046"),InterfaceType(ComInterfaceType.InterfaceIsIUnknown)]
        interface View {void GetWindow(out IntPtr h);}
        [DllImport("user32.dll")]static extern bool IsWindowVisible(IntPtr h);
        [DllImport("user32.dll")]static extern bool IsChild(IntPtr h,IntPtr c);
        [DllImport("user32.dll",CharSet=CharSet.Unicode)]static extern IntPtr FindWindowEx(IntPtr parent,IntPtr after,string type,string title);
        [DllImport("user32.dll")]static extern bool GetClientRect(IntPtr h,out Rectangle bounds);
        [DllImport("user32.dll")]static extern IntPtr ChildWindowFromPointEx(IntPtr h,Point p,uint flags);
        [DllImport("user32.dll")]static extern uint GetWindowThreadProcessId(IntPtr h,out uint pid);
        static bool Match(object window,IntPtr target,uint pid,IntPtr child){
            uint a,b;GetWindowThreadProcessId(target,out a);GetWindowThreadProcessId(child,out b);
            if(a!=pid||b!=pid||!IsWindowVisible(child)||!IsChild(target,child))return false;
            var tab=FindWindowEx(target,IntPtr.Zero,"ShellTabWindowClass",null);
            if(tab!=IntPtr.Zero){
                Rectangle bounds;
                if(!IsWindowVisible(tab)||!IsChild(tab,child)||!GetClientRect(target,out bounds)||
                   bounds.Width<=0||bounds.Height<=0||
                   ChildWindowFromPointEx(target,new Point(bounds.Width/2,bounds.Height/2),7)!=tab)return false;
            }
            Guid service=new Guid("4C96BE40-915C-11CF-99D3-00AA004AE837"),iid=typeof(Browser).GUID;
            Browser browser;View view;IntPtr hwnd;
            ((Provider)window).QueryService(ref service,ref iid,out browser);
            browser.QueryActiveShellView(out view);view.GetWindow(out hwnd);
            return hwnd==child;
        }
        static string[] Items(dynamic window){
            dynamic items=window.Document.SelectedItems();int n=items.Count;
            if(n>512)throw new InvalidOperationException();
            var paths=new string[n];
            for(int i=0;i<n;i++){
                dynamic item=items.Item(i);
                if(!item.IsFileSystem||!item.IsFolder)return new string[0];
                paths[i]=item.Path;
            }
            return paths;
        }
        internal static string[] Read(string origin){
            var ids=origin.Split(',');
            var target=new IntPtr(long.Parse(ids[0]));var pid=uint.Parse(ids[1]);var child=new IntPtr(long.Parse(ids[2]));
            dynamic shell=Activator.CreateInstance(Type.GetTypeFromProgID("Shell.Application"));
            dynamic windows=shell.Windows();
            object match=null;
            for(int i=0;i<windows.Count;i++){
                try{
                    dynamic win=windows.Item(i);
                    if(win==null||(long)win.HWND!=target.ToInt64()||!Match((object)win,target,pid,child))continue;
                    if(match!=null)return null;
                    match=win;
                }catch(COMException){continue;}
            }
            if(match!=null&&Match(match,target,pid,child)){
                string[] paths=Items(match);string[] again=Items(match);
                if(paths.SequenceEqual(again)&&Match(match,target,pid,child))return paths;
            }
            return null;
        }
    }
}
