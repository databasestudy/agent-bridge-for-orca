// An incompatible future CLI fixture. Only the read-only probe starts it.
using System;
using System.Diagnostics;
using System.IO;
using System.Threading;
class ChangedCli {
    static Thread Pipe(Stream src,Stream dst,bool close) {
        var t=new Thread(delegate(){
            try {
                var data=new byte[16384];int n;
                while((n=src.Read(data,0,data.Length))>0) {dst.Write(data,0,n);dst.Flush();}
            }
            catch(IOException){}
            finally { if(close)dst.Close(); }
        });
        t.IsBackground=true;t.Start();return t;
    }
    public static int Main(string[] args) {
        var root=AppDomain.CurrentDomain.BaseDirectory;
        var mode=File.ReadAllText(Path.Combine(root,"simulation.txt")).Trim();
        if(args.Length==1 && args[0]=="--version"){
            Console.WriteLine("codex-cli 0.999.0-sim");return 0;
        }
        if(args.Length==1 && args[0]=="--fixture-hold") {
            using(var f=File.Open(Path.Combine(root,"child.lock"),FileMode.Create,FileAccess.Write,FileShare.None))
                Thread.Sleep(11000);
            return 0;
        }
        if(args.Length<1 || args[args.Length-1]!="app-server")return 9;
        if(mode=="hang"){
            var sleeper=new ProcessStartInfo(Path.Combine(root,"codex.exe"),"--fixture-hold");
            sleeper.UseShellExecute=false;sleeper.CreateNoWindow=true;
            using(var child=Process.Start(sleeper))child.WaitForExit();return 10;
        }
        if(mode=="exit")return 12;
        if(mode!="ignore")return 14;
        var native=File.ReadAllText(Path.Combine(root,"installed.txt")).Trim();
        // Delegate only the bare server. The changed CLI ignores all tool flags.
        var p=new ProcessStartInfo(native,"app-server");
        p.UseShellExecute=false;p.CreateNoWindow=true;
        p.RedirectStandardInput=true;p.RedirectStandardOutput=true;p.RedirectStandardError=true;
        using(var child=Process.Start(p)){
            Pipe(Console.OpenStandardInput(),child.StandardInput.BaseStream,true);
            var o=Pipe(child.StandardOutput.BaseStream,Console.OpenStandardOutput(),false);
            var e=Pipe(child.StandardError.BaseStream,Console.OpenStandardError(),false);
            child.WaitForExit();o.Join();e.Join();return child.ExitCode;
        }
    }
}
