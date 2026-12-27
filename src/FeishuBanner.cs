// One-shot helper. Only the notification page is targeted. No window titles or chat logs.
using System;
using System.Diagnostics;
using System.Linq;
using System.Runtime.InteropServices;
using System.Text;
using System.Threading;
using System.Windows.Automation;
using A = System.Windows.Automation.AutomationElement;

partial class FeishuBanner {
    const string Show = "显示消息详情", Hide = "隐藏消息详情";
    delegate bool Each(IntPtr h, IntPtr p);
    [DllImport("user32")] static extern bool EnumWindows(Each cb, IntPtr p);
    [DllImport("user32")] static extern bool EnumChildWindows(IntPtr h, Each cb, IntPtr p);
    [DllImport("user32")] static extern uint GetWindowThreadProcessId(IntPtr h, out int pid);
    [DllImport("user32")] static extern bool IsWindowVisible(IntPtr h);
    [DllImport("user32")] static extern IntPtr GetForegroundWindow();
    [DllImport("user32")] static extern bool SetForegroundWindow(IntPtr h);
    [DllImport("user32",CharSet=CharSet.Unicode)] static extern int GetClassName(IntPtr h,StringBuilder b,int n);
    [DllImport("user32")] static extern IntPtr SendMessageTimeout(IntPtr h,uint m,IntPtr w,IntPtr l,uint flags,uint timeout,out IntPtr r);
    static void Wake(IntPtr h) {
        IntPtr result;
        SendMessageTimeout(h,0x3d,IntPtr.Zero,new IntPtr(-4),2,150,out result);
    }
    static A Find(A root,string name) {
        return root.FindFirst(TreeScope.Descendants,new PropertyCondition(A.NameProperty,name));
    }
    static A Radio(A el) {
        var cond = new PropertyCondition(A.ControlTypeProperty,ControlType.RadioButton);
        for(int i=0;i<4 && el!=null;i++,el=TreeWalker.RawViewWalker.GetParent(el)) {
            if(el.Current.ControlType==ControlType.RadioButton) return el;
            var items=el.FindAll(TreeScope.Descendants,cond);
            if(items.Count==1) return items[0];
            if(items.Count>1) break;
        }
        return null;
    }
    static bool? Selected(A r) {
        object p;
        if(r.TryGetCurrentPattern(SelectionItemPattern.Pattern,out p))
            return ((SelectionItemPattern)p).Current.IsSelected;
        if(r.TryGetCurrentPattern(TogglePattern.Pattern,out p)) {
            var state=((TogglePattern)p).Current.ToggleState;
            if(state!=ToggleState.Indeterminate) return state==ToggleState.On;
        }
        return null;
    }
    static int State(bool? show,bool? hide) {
        if(!show.HasValue || !hide.HasValue || show==hide) return -1;
        return show.Value ? 1 : 0;
    }
    class Page {
        public IntPtr Window;
        public A Yes, No;
        public int Value;
    }
    static Page Probe(IntPtr h, IntPtr probe) {
        try {
            var root=A.FromHandle(probe);
            var banner=Find(root,"横幅消息通知");
            if(banner==null) return null;
            object toggle;
            if(!banner.Current.IsEnabled ||
               (banner.TryGetCurrentPattern(TogglePattern.Pattern,out toggle) &&
                ((TogglePattern)toggle).Current.ToggleState!=ToggleState.On))
                return new Page {Window=h,Value=-2};
            var y=Radio(Find(root,Show));
            var n=Radio(Find(root,Hide));
            if(y==null || n==null || !y.Current.IsEnabled || !n.Current.IsEnabled)
                return new Page {Window=h,Value=-2};
            return new Page {Window=h,Yes=y,No=n,Value=State(Selected(y),Selected(n))};
        } catch {return null;}
    }
    static Page Scan(string path) {
        var ids=Process.GetProcessesByName("Feishu").Where(p=>String.Equals(PathOf(p),path,StringComparison.OrdinalIgnoreCase)).Select(p=>p.Id).ToArray();
        Page best=null;
        EnumWindows(delegate(IntPtr h,IntPtr unused) {
            int id;
            GetWindowThreadProcessId(h,out id);
            if(!IsWindowVisible(h) || !ids.Contains(id)) return true;
            Wake(h);
            var probes=new System.Collections.Generic.List<IntPtr>{h};
            EnumChildWindows(h,delegate(IntPtr c,IntPtr p) {
                var b=new StringBuilder(128);
                GetClassName(c,b,128);
                if(b.ToString()=="Chrome_RenderWidgetHostHWND" && IsWindowVisible(c)) {
                    Wake(c); probes.Add(c);
                }
                return true;
            },IntPtr.Zero);
            foreach(var probe in probes) {
                var page=Probe(h,probe);
                if(page==null) continue;
                best=page;
                if(page.Value>=0) return false;
            }
            return true;
        },IntPtr.Zero);
        return best;
    }
    static string PathOf(Process proc) {
        try {return proc.MainModule.FileName;} catch {return null;}
    }
    static void Open(string exe,string prefix) {
        Process.Start(new ProcessStartInfo(exe,"-- --open-url=\""+prefix+"/setting/section?key=NOTIFICATION\""){UseShellExecute=false});
    }
    static int Run(bool change) {
        var exe=Process.GetProcessesByName("Feishu").Select(PathOf).FirstOrDefault(s=>s!=null);
        if(exe==null) return 2;
        var old=GetForegroundWindow();
        var clock=Stopwatch.StartNew();
        Open(exe,"lark://client");
        bool fallback=false;
        Page page=null;
        while(clock.ElapsedMilliseconds<12000) {
            Thread.Sleep(300);
            page=Scan(exe);
            if(page!=null && page.Value>=0) break;
            if(!fallback && clock.ElapsedMilliseconds>2000) {
                fallback=true;
                Open(exe,"https://applink.feishu.cn/client");
            }
        }
        int result=Apply(page,change,GetForegroundWindow,delegate {return Scan(exe);});
        if(result>=10 && GetForegroundWindow()==page.Window && old!=IntPtr.Zero) SetForegroundWindow(old);
        return result;
    }
    static int Apply(Page page,bool change,Func<IntPtr> foreground,Func<Page> scan) {
        if(page==null) return 3;
        if(page.Value<0) return page.Value==-2 ? 4 : 5;
        if(!change) return 10+page.Value;
        if(foreground()!=page.Window) return 6;
        A target=page.Value==1 ? page.No : page.Yes;
        object p;
        if(target.TryGetCurrentPattern(ScrollItemPattern.Pattern,out p)) ((ScrollItemPattern)p).ScrollIntoView();
        var current=scan();
        if(current==null || current.Window!=page.Window || current.Value!=page.Value) return 6;
        target=current.Value==1 ? current.No : current.Yes;
        if(foreground()!=page.Window || State(Selected(current.Yes),Selected(current.No))!=page.Value) return 6;
        bool invoke=target.TryGetCurrentPattern(InvokePattern.Pattern,out p);
        if(!invoke && !target.TryGetCurrentPattern(SelectionItemPattern.Pattern,out p)) return 7;
        if(foreground()!=page.Window || !target.Current.IsEnabled) return 6;
        if(invoke) ((InvokePattern)p).Invoke();
        else ((SelectionItemPattern)p).Select();
        int expected=1-page.Value;
        for(int i=0;i<9;i++) {
            Thread.Sleep(300);
            var after=scan();
            if(after!=null && after.Window==page.Window && after.Value==expected) return 10+expected;
        }
        return 8;
    }
    [MTAThread] static int Main(string[] args) {
        if(args.Length!=1) return 1;
        if(args[0]=="--test")
            return State(true,false)==1 && State(false,true)==0 && State(true,true)<0 && State(null,false)<0 && State(false,false)<0 ? 0 : 1;
        if(args[0]!="--read" && args[0]!="--toggle") return 1;
        try {return Run(args[0]=="--toggle");} catch {return 9;}
    }
}
