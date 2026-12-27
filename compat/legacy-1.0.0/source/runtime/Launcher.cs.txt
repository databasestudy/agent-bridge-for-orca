using System;
using System.Diagnostics;
using System.IO;
using System.Runtime.InteropServices;
using Microsoft.Win32.SafeHandles;
using System.Text;

// Forward pipes as raw bytes. There is no message parsing, buffering of whole turns or logging.
internal static class Launcher
{
    internal static readonly string Root = AppDomain.CurrentDomain.BaseDirectory;

    internal static string Quote(string value)
    {
        // MS CRT argument quoting, including empty strings, trailing slashes and embedded quotes.
        var s = new StringBuilder("\"");
        int slashes=0;
        foreach (var c in value) {
            if (c=='\\') { slashes++; continue; }
            if (c=='"') s.Append('\\',slashes*2+1);
            else s.Append('\\',slashes);
            s.Append(c); slashes=0;
        }
        return s.Append('\\',slashes*2).Append('"').ToString();
    }

    static int ServerIndex(string[] args)
    {
        int end=args.Length-1;
        if(end>=1 && (args[end]=="--stdio" || args[end]=="--listen=stdio://")) end--;
        else if(end>=2 && args[end]=="stdio://" && args[end-1]=="--listen")end-=2;
        return end>=0 && args[end]=="app-server" ? end : -1;
    }
    static void Warn()
    {
        try {
            string note=Path.Combine(Root,"DEGRADED.txt");
            if(File.Exists(note) && File.GetLastWriteTimeUtc(note)>DateTime.UtcNow.AddHours(-6))return;
            File.WriteAllText(note,"Orca Worker: routing helper unavailable. Check local CLI locations and the launcher.",Encoding.UTF8);
            string n=Path.Combine(Root,"notify.exe");
            if(File.Exists(n)) {
                var psi=new ProcessStartInfo(n);
                psi.UseShellExecute=false;psi.CreateNoWindow=true;psi.WorkingDirectory=Root;
                using(var notification=Process.Start(psi)){}
            }
        } catch(Exception){}
    }
    // Assign before sending the fixed bootstrap. Only the routing helper and its
    // descendants join this anonymous job, never the forwarded Codex process.
    [DllImport("kernel32.dll", EntryPoint="CreateJobObjectW")]
    static extern SafeFileHandle CreateJobObject(IntPtr attributes, IntPtr name);
    [DllImport("kernel32.dll")]
    static extern bool AssignProcessToJobObject(SafeFileHandle job, IntPtr process);
    [DllImport("kernel32.dll")]
    static extern bool TerminateJobObject(SafeFileHandle job, uint code);

    [StructLayout(LayoutKind.Sequential)]
    struct Accounting {
        public long UserTime, KernelTime, PeriodUserTime, PeriodKernelTime;
        public uint PageFaults, Total, Active, Terminated;
    }
    [DllImport("kernel32.dll")]
    static extern bool QueryInformationJobObject(SafeFileHandle job, int kind,
        out Accounting info, int size, IntPtr returned);

    static void StopHelper(SafeFileHandle job, Process decision, bool assigned)
    {
        var elapsed=Stopwatch.StartNew();
        if(!assigned || !TerminateJobObject(job,1)) {
            try { decision.Kill(); } catch(InvalidOperationException) {}
        }
        if(!decision.WaitForExit(200) || !assigned)return;
        Accounting info;
        while(elapsed.ElapsedMilliseconds<200 &&
              QueryInformationJobObject(job,1,out info,Marshal.SizeOf(typeof(Accounting)),IntPtr.Zero) &&
              info.Active!=0) System.Threading.Thread.Sleep(5);
    }

    static string Helper(string command,int timeout)
    {
        var psi=new ProcessStartInfo(Binding.Python,"-I -S -B -X utf8 - "+Quote(Path.Combine(Root,"profile_gate.py"))+" "+command);
        psi.UseShellExecute=false;psi.CreateNoWindow=true;
        psi.RedirectStandardInput=true;psi.RedirectStandardOutput=true;psi.RedirectStandardError=true;
        using(var job=CreateJobObject(IntPtr.Zero,IntPtr.Zero)) {
            if(job.IsInvalid) { Warn();return ""; }
            using(var decision=Process.Start(psi)) {
                bool assigned=false, exited=false;
                try {
                    assigned=AssignProcessToJobObject(job,decision.Handle);
                    if(assigned) {
                        var read=decision.StandardOutput.ReadToEndAsync();
                        var error=decision.StandardError.ReadToEndAsync();
                        decision.StandardInput.WriteLine("import runpy,sys; sys.argv.pop(0); runpy.run_path(sys.argv[0],run_name='__main__')");
                        decision.StandardInput.Close();
                        exited=decision.WaitForExit(timeout);
                        if(exited && decision.ExitCode==0 && read.Wait(40) && error.Wait(40) && error.Result.Length==0)
                            return read.Result.TrimEnd('\r','\n');
                    }
                } finally {
                    if(!exited)StopHelper(job,decision,assigned);
                }
                Warn();return "";
            }
        }
    }
    static string Native()
    {
        if(File.Exists(Binding.Codex))return Binding.Codex;
        try {
            var found=Encoding.UTF8.GetString(Convert.FromBase64String(Helper("resolve",850)));
            if(found.Length>3 && char.IsLetter(found[0]) && found[1]==':' && found[2]=='\\' &&
                String.Equals(Path.GetFileName(found),"codex.exe",StringComparison.OrdinalIgnoreCase) &&
                found==Path.GetFullPath(found) && File.Exists(found))return found;
        } catch(Exception){}
        Warn();return "";
    }
    static bool ShouldApply(string[] args,int server,string native)
    {
        if(server<0 || native.Length==0)return false;
        // Never reinterpret exec prompts, profile selections or competing plugin/MCP choices.
        for (int i=0; i<server; ++i) {
            string token=args[i], key="";
            if(token=="-c" || token=="--config") {
                if(++i>=server)return false;
                key=args[i];
            } else if (token.StartsWith("--config=",StringComparison.Ordinal)) key=token.Substring(9);
            else if (token=="--model" || token=="-m") { if(++i>=server)return false; continue; }
            else return false;
            string root=key.TrimStart().Split('.','=')[0].Trim().Trim('"','\'');
            if(root=="mcp_servers"||root=="plugins"||root=="features"||root=="web_search")return false;
        }
        // Only a structured worker can even ask the router. Its live dispatch is verified there.
        var handle=Environment.GetEnvironmentVariable("ORCA_TERMINAL_HANDLE")??"";
        if(!handle.StartsWith("structworker_",StringComparison.Ordinal) ||
            Environment.GetEnvironmentVariable("ORCA_STRUCTURED_SESSION")!="1" ||
            String.IsNullOrEmpty(Environment.GetEnvironmentVariable("ORCA_AGENT_SESSION_ID")))return false;
        // The approved size is not pinned. Reject a replacement during this single decision.
        var file=new FileInfo(native);
        long bytes=file.Length;DateTime modified=file.LastWriteTimeUtc;
        if(Helper("decide "+Quote(native),940)!="local")return false;
        file.Refresh();
        return file.Exists && file.Length==bytes && file.LastWriteTimeUtc==modified;
    }

    static System.Threading.Thread Pump(Stream source, Stream target, bool close)
    {
        var t=new System.Threading.Thread(delegate() {
            try {
                var block=new byte[32768]; int count;
                while((count=source.Read(block,0,block.Length))>0) {
                    target.Write(block,0,count); target.Flush();
                }
            } catch(IOException) {} catch(ObjectDisposedException) {}
            finally { if(close) { try { target.Close(); } catch(IOException){} } }
        });
        t.IsBackground=true;
        t.Start();
        return t;
    }

    public static int Main(string[] args)
    {
        var watch=Stopwatch.StartNew();
        bool light=false;
        int server=ServerIndex(args);
        var dest=Native();
        try { light=ShouldApply(args,server,dest); } catch { light=false; Warn(); }
        long ms=watch.ElapsedMilliseconds;
        // Short diagnostic entries during observation and isolated trials only.
        if (args.Length>0 && args[args.Length-1]=="app-server" && File.Exists(Path.Combine(Root,"observe.flag"))) {
            try {
                var label=(Environment.GetEnvironmentVariable("ORCA_TERMINAL_HANDLE")??"").StartsWith("structworker_",StringComparison.Ordinal)?"worker":"other";
                var file=Path.Combine(Root,"logs","observation.log");
                var line=DateTime.UtcNow.ToString("o")+" "+label+" args="+args.Length+" apply="+light+" ms="+ms+Environment.NewLine;
                for(int n=0;n<5;n++) {
                    try { File.AppendAllText(file,line); break; }
                    catch(IOException){System.Threading.Thread.Sleep(2+n);}
                }
            } catch(Exception) {}
        }
        var argv=new StringBuilder();
        if (!File.Exists(dest)) {
            dest=Binding.Node;
            argv.Append(Quote(Binding.CliJs)).Append(' ');
            light=false;
        }
        for(int i=0; i<args.Length; i++) {
            if (light && i==server) foreach(var extra in Binding.Flags) argv.Append(Quote(extra)).Append(' ');
            argv.Append(Quote(args[i])).Append(' ');
        }
        try {
            var psi = new ProcessStartInfo(dest,argv.ToString());
            psi.UseShellExecute=false;
            bool pipes=Console.IsInputRedirected || Console.IsOutputRedirected || Console.IsErrorRedirected;
            psi.CreateNoWindow=pipes;
            psi.RedirectStandardInput=pipes;
            psi.RedirectStandardOutput=pipes;
            psi.RedirectStandardError=pipes;
            using(var child=Process.Start(psi)) {
                if(!pipes) { child.WaitForExit(); return child.ExitCode; }
                Pump(Console.OpenStandardInput(),child.StandardInput.BaseStream,true);
                var output=Pump(child.StandardOutput.BaseStream,Console.OpenStandardOutput(),false);
                var errors=Pump(child.StandardError.BaseStream,Console.OpenStandardError(),false);
                child.WaitForExit(); output.Join(); errors.Join(); return child.ExitCode;
            }
        } catch { Warn();Console.Error.WriteLine("Codex launch failed. Check the local Codex installation and the saved Orca command."); return 126; }
    }
}
