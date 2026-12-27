// Built only into the isolated test runner. Never call Run, Scan or Open.
using System;
using System.Threading;
using System.Windows;
using System.Windows.Controls;
using System.Windows.Interop;
using System.Windows.Threading;

partial class FeishuBanner {
    static Window fixture;
    static CheckBox master;
    static RadioButton showRadio, hideRadio;
    static IntPtr own;
    static int changes;
    static ManualResetEvent ready = new ManualResetEvent(false);
    static void StartFixture() {
        master=new CheckBox {Content="横幅消息通知", IsChecked=true};
        showRadio=new RadioButton {Content=Show, IsChecked=true};
        hideRadio=new RadioButton {Content=Hide};
        showRadio.Checked+=delegate { changes++; };
        hideRadio.Checked+=delegate { changes++; };
        var stack=new StackPanel();
        stack.Children.Add(master);
        stack.Children.Add(showRadio);
        stack.Children.Add(hideRadio);
        fixture=new Window {Content=stack,Width=320,Height=180,ShowActivated=false,
                            ShowInTaskbar=false,Opacity=0,IsHitTestVisible=false};
        fixture.ContentRendered+=delegate {ready.Set();};
        fixture.Show();
        own=new WindowInteropHelper(fixture).Handle;
        Dispatcher.Run();
    }
    static Page ReadFixture() {return Probe(own,own);}
    static IntPtr OwnWindow() {return own;}
    static void Check(string name,int expected,int actual,int count) {
        if(expected!=actual || changes!=count)
            throw new Exception(name+" code="+actual+" events="+changes);
        Console.WriteLine("PASS "+name);
    }
    static void Edit(Action edit) {fixture.Dispatcher.Invoke(edit);}
    public static int Exercise() {
        var thread=new Thread(StartFixture);
        thread.IsBackground=true;
        thread.SetApartmentState(ApartmentState.STA);
        thread.Start();
        if(!ready.WaitOne(8000)) return 20;
        try {
            if(own==IntPtr.Zero) return 21;
            Check("read",11,Apply(ReadFixture(),false,OwnWindow,ReadFixture),0);
            Check("hide",10,Apply(ReadFixture(),true,OwnWindow,ReadFixture),1);
            Check("show",11,Apply(ReadFixture(),true,OwnWindow,ReadFixture),2);
            Edit(delegate {master.IsChecked=false;});
            Check("master off",4,Apply(ReadFixture(),true,OwnWindow,ReadFixture),2);
            Edit(delegate {master.IsChecked=true;hideRadio.IsEnabled=false;});
            Check("radio disabled",4,Apply(ReadFixture(),true,OwnWindow,ReadFixture),2);
            Edit(delegate {hideRadio.IsEnabled=true;});
            int checks=0;
            Check("lost focus",6,Apply(ReadFixture(),true,
                  delegate {return ++checks==1 ? own : IntPtr.Zero;},ReadFixture),2);
            checks=0;
            Check("late focus loss",6,Apply(ReadFixture(),true,
                  delegate {return ++checks<=2 ? own : IntPtr.Zero;},ReadFixture),2);
            Check("master changed",6,Apply(ReadFixture(),true,OwnWindow,
                  delegate {Edit(delegate {master.IsChecked=false;});return ReadFixture();}),2);
            Edit(delegate {master.IsChecked=true;showRadio.IsChecked=false;});
            Check("neither selected",5,Apply(ReadFixture(),true,OwnWindow,ReadFixture),2);
            Edit(delegate {showRadio.IsChecked=true;});
            int scans=0;
            Check("unconfirmed without replay",8,Apply(ReadFixture(),true,OwnWindow,
                  delegate {return ++scans==1 ? ReadFixture() : null;}),4);
            Check("verify final value",10,Apply(ReadFixture(),false,OwnWindow,ReadFixture),4);
            Edit(delegate {if(!fixture.IsVisible) throw new Exception("unexpected close");});
            return 0;
        } catch(Exception e) {
            Console.Error.WriteLine(e.ToString());
            return 22;
        } finally {
            Edit(delegate {fixture.Close();Dispatcher.CurrentDispatcher.InvokeShutdown();});
            thread.Join(2000);
        }
    }
}

class Fixture {
    [MTAThread] static int Main() { return FeishuBanner.Exercise(); }
}
