using System;
using System.IO;
using System.Text;
using System.Drawing;
using System.Web.Script.Serialization;
using System.Windows.Forms;
using System.Runtime.InteropServices;
using Microsoft.Web.WebView2.WinForms;
using Microsoft.Web.WebView2.Core;

class Editor : Form {
    [DllImport("user32.dll")] static extern bool SetProcessDpiAwarenessContext(IntPtr context);
    [DllImport("user32.dll")] static extern bool AllowSetForegroundWindow(uint pid);
    readonly WebView2 view = new WebView2();
    readonly JavaScriptSerializer json = new JavaScriptSerializer { MaxJsonLength = 32 << 20 };
    readonly Timer timeout = new Timer { Interval = 15000 };
    bool loaded, started;
    string input;
    uint parent;
    int result = 1;
    readonly bool quick;
    protected override bool ShowWithoutActivation { get { return quick; } }
    Editor(string data, uint parentId, bool cleanPaste) {
        quick = cleanPaste;
        if (quick) { ShowInTaskbar=false; Opacity=0; }
        parent = parentId;
        input = data;
        Text = "FlowDeck · 飞书文档";
        StartPosition = FormStartPosition.CenterScreen;
        AutoScaleMode = AutoScaleMode.Dpi;
        AutoScaleDimensions = new SizeF(96,96);
        ClientSize = new Size(740,560);
        MinimumSize = new Size(420,340);
        view.Dock = DockStyle.Fill;
        view.AllowExternalDrop = false;
        Controls.Add(view);
        timeout.Tick += (s,e)=>Close();
        Shown += Init;
        FormClosed += (s,e)=>{timeout.Dispose();view.Dispose();};
    }
    async void Init(object sender,EventArgs evt) {
        try {
            timeout.Start();
            string profile = Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData),"FlowDeck","EditorRuntime");
            var options = new CoreWebView2EnvironmentOptions("--disable-gpu --disable-extensions --disable-background-networking --disable-component-update --no-first-run");
            var env = await CoreWebView2Environment.CreateAsync(null,profile,options);
            if(IsDisposed)return;
            var controller = env.CreateCoreWebView2ControllerOptions();
            controller.IsInPrivateModeEnabled = true;
            await view.EnsureCoreWebView2Async(env,controller);
            var core = view.CoreWebView2;
            try {
                string theme = File.ReadAllText(Path.Combine(Path.GetDirectoryName(profile), "theme.txt"));
                core.Profile.PreferredColorScheme = theme == "dark" ? CoreWebView2PreferredColorScheme.Dark :
                    theme == "system" ? CoreWebView2PreferredColorScheme.Auto : CoreWebView2PreferredColorScheme.Light;
            } catch (IOException) {
                core.Profile.PreferredColorScheme = CoreWebView2PreferredColorScheme.Light;
            } catch (UnauthorizedAccessException) {
                core.Profile.PreferredColorScheme = CoreWebView2PreferredColorScheme.Light;
            }
            core.Settings.AreDevToolsEnabled = false;
            core.Settings.IsPasswordAutosaveEnabled = false;
            core.Settings.IsGeneralAutofillEnabled = false;
            core.Settings.AreHostObjectsAllowed = false;
            core.Settings.AreDefaultContextMenusEnabled = false;
            core.NavigationStarting += (s,e)=>{
                e.Cancel=started || !(e.Uri=="about:blank" || e.Uri.StartsWith("data:text/html;",StringComparison.Ordinal));
                started=true;
            };
            core.NewWindowRequested += (s,e)=>e.Handled=true;
            core.DownloadStarting += (s,e)=>e.Cancel=true;
            core.PermissionRequested += (s,e)=>e.State=CoreWebView2PermissionState.Deny;
            core.ProcessFailed += (s,e)=>Close();
            core.WebMessageReceived += Receive;
            core.NavigateToString(File.ReadAllText(Path.Combine(AppDomain.CurrentDomain.BaseDirectory,"page.html")));
        } catch { if(!IsDisposed) Close(); }
    }
    void Receive(object sender,CoreWebView2WebMessageReceivedEventArgs evt) {
        try {
            string value=evt.TryGetWebMessageAsString();
            if(value=="ready"){
                var fields=input.Split('\0');
                if(fields.Length!=2){Close();return;}
                view.CoreWebView2.PostWebMessageAsJson(json.Serialize(new[]{fields[0],fields[1],quick?"clean-paste":"edit"}));
                input=null;
                return;
            }
            if(value=="loaded"){loaded=true;result=0;if(!quick){timeout.Stop();view.Focus();}return;}
            if(!loaded)return;
            if(value=="cancel"){Close();return;}
            var parts=json.Deserialize<string[]>(value);
            if(parts.Length!=3 || (parts[0]!="copy" && parts[0]!="paste" && parts[0]!="replace") || (quick?parts[0]!="paste":!ContainsFocus))return;
            var output=Encoding.UTF8.GetBytes(string.Join("\0",parts));
            if(output.Length>(12<<20)) {if(quick){Close();return;}MessageBox.Show(this,"内容过大，请精简后重试。");return;}
            if(!quick)AllowSetForegroundWindow(parent);
            using(var stream=Console.OpenStandardOutput())stream.Write(output,0,output.Length);
            Close();
        } catch {result=1;Close();}
    }
    [STAThread] static int Main(string[] args) {
        try {
            SetProcessDpiAwarenessContext(new IntPtr(-4));
            Application.EnableVisualStyles();
            string data;
            using(var reader=new StreamReader(Console.OpenStandardInput(),new UTF8Encoding(false,true)))data=reader.ReadToEnd();
            var window=new Editor(data,uint.Parse(args[0]),args.Length==2 && args[1]=="--clean-paste");
            if(window.quick) {
                // A transparent top-level form can still alter activation on close.
                // Pump WebView2 on a hidden handle for one-shot formatting.
                window.FormClosed += (sender,evt)=>Application.ExitThread();
                var handle = window.Handle;
                var child = window.view.Handle;
                window.BeginInvoke(new Action(()=>window.Init(window,EventArgs.Empty)));
                Application.Run();
            } else {
                Application.Run(window);
            }
            return window.result;
        } catch {return 1;}
    }
}
