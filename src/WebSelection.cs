using System;
using System.Diagnostics;
using System.Runtime.InteropServices;
using System.Text;
using System.Windows.Automation;

// Started only by an explicit clip request. No keyboard or clipboard access.
class WebSelection {
    sealed class Refused : Exception {
        public readonly int Code;
        public Refused(int code) { Code=code; }
    }
    [DllImport("user32.dll")] static extern int GetWindowThreadProcessId(IntPtr hwnd,out int pid);
    [DllImport("user32.dll")] static extern bool IsWindowVisible(IntPtr hwnd);
    [DllImport("user32.dll")] static extern bool IsIconic(IntPtr hwnd);
    static bool Valid(IntPtr hwnd,int expected) {
        int pid;
        if(GetWindowThreadProcessId(hwnd,out pid)==0 || pid!=expected || !IsWindowVisible(hwnd) || IsIconic(hwnd)) return false;
        string name=Process.GetProcessById(pid).ProcessName.ToLowerInvariant();
        return name=="chrome" || name=="msedge";
    }
    static AutomationElement Document(AutomationElement root) {
        var docs=root.FindAll(TreeScope.Descendants,new PropertyCondition(AutomationElement.ControlTypeProperty,ControlType.Document));
        AutomationElement result=null;
        foreach(AutomationElement e in docs) {
            if(e.Current.IsOffscreen || e.Current.BoundingRectangle.IsEmpty) continue;
            if(result!=null) throw new Refused(7);
            if(e.Current.IsPassword) throw new Refused(8);
            result=e;
        }
        return result;
    }
    static string Read(AutomationElement doc) {
        object provider;
        if(!doc.TryGetCurrentPattern(TextPattern.Pattern,out provider)) throw new Refused(9);
        var ranges=((TextPattern)provider).GetSelection();
        if(ranges.Length!=1) return null;
        var element=ranges[0].GetEnclosingElement();
        if(element==null) return null;
        if(element.Current.IsPassword || element.Current.ControlType==ControlType.Edit) throw new Refused(8);
        string value=ranges[0].GetText(65536);
        if(value.Length>=65536) throw new Refused(10);
        if(String.IsNullOrWhiteSpace(value) || value.IndexOf('\0')>=0) return null;
        return value;
    }
    static string Source(AutomationElement doc) {
        object p;
        if(!doc.TryGetCurrentPattern(ValuePattern.Pattern,out p)) return "";
        var value=((ValuePattern)p).Current.Value ?? "";
        return value;
    }
    [MTAThread] static int Main(string[] args) {
        try {
            var hwnd=new IntPtr(long.Parse(args[0]));
            int pid=int.Parse(args[1]);
            if(!Valid(hwnd,pid)) return 2;
            var root=AutomationElement.FromHandle(hwnd);
            var doc=Document(root);
            // Chromium may activate its accessibility provider only on first query.
            for(int i=0;doc==null && i<8;i++) {
                System.Threading.Thread.Sleep(150);
                if(!Valid(hwnd,pid)) return 2;
                doc=Document(root);
            }
            if(doc==null) return 3;
            var source=Source(doc);
            var text=Read(doc);
            if(text==null) return 4;
            var again=Document(root);
            if(again==null || !Automation.Compare(doc,again) || source!=Source(again) || text!=Read(again) || !Valid(hwnd,pid)) return 5;
            // Compare complete URLs in memory before stripping private components.
            source=source.Length<=2048 && source.IndexOfAny(new[]{'\r','\n','\0'})<0 ? source.Split('?','#')[0] : "";
            byte[] data=new UTF8Encoding(false,true).GetBytes(source+"\n"+text);
            using(var stream=Console.OpenStandardOutput()) stream.Write(data,0,data.Length);
            return 0;
        } catch(Refused e) {return e.Code;}
          catch(ElementNotAvailableException) {return 5;}
          catch {return 6;}
    }
}
