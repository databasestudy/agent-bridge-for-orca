// Synthetic orchestration command. It can only print local responses.
using System;
using System.IO;
using System.Text;
using System.Threading;
class OrcaFixture {
    static readonly string Root=AppDomain.CurrentDomain.BaseDirectory;
    static string Read(string file) {return File.ReadAllText(Path.Combine(Root,file), Encoding.UTF8);}
    static void Mark(string method) {
        var path=Path.Combine(Root,"calls",method+"-"+Guid.NewGuid().ToString("N"));
        File.WriteAllText(path,"");
    }
    public static int Main(string[] args) {
        Console.OutputEncoding=new UTF8Encoding(false);
        if(args.Length==1 && args[0]=="--version") {
            Mark("version");Console.WriteLine(Read("version.txt"));return 0;
        }
        if(args.Length<3 || args[0]!="orchestration")return 2;
        string method=args[1];
        if(args.Length==3 && args[2]=="--help"){
            Mark("help-"+method);
            Console.WriteLine(Read(method+".help"));return 0;
        }
        if(Array.IndexOf(args,"--json")<0 || Array.IndexOf(args,"--full")<0 ||
           Array.IndexOf(args,"--environment")<0 || Array.IndexOf(args,"local")<0)return 3;
        if(method!="worker-list" && method!="task-list" && method!="run-current")return 4;
        Mark("call-"+method);
        // The coordinator checks for a previously used title before a new Task exists.
        if(method=="task-list" && String.IsNullOrEmpty(Environment.GetEnvironmentVariable("ORCA_TERMINAL_HANDLE"))){
            Console.WriteLine("{\"result\":{\"tasks\":[]}}");return 0;
        }
        int cursor=Array.IndexOf(args,"--cursor");
        if(method=="worker-list" && cursor>=0){
            if(cursor+1>=args.Length || args[cursor+1]!="opaque+/=100")return 5;
            Console.WriteLine(Read("worker-list-next.json"));return 0;
        }
        Console.WriteLine(Read(method+".json"));return 0;
    }
}
