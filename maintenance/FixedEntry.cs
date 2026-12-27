using System;
using System.Collections.Generic;
using System.IO;
using System.Runtime.InteropServices;
using System.Security.Cryptography;
using System.Text;
using Microsoft.Win32.SafeHandles;

// Only the installation binds the destination. No command line, environment
// override, search path or helper script is allowed to supply an executable.
internal static class FixedEntry
{
    [StructLayout(LayoutKind.Sequential)]
    struct FileInfo {
        public uint Attributes, CreatedLow, CreatedHigh, AccessLow, AccessHigh,
            WriteLow, WriteHigh, Volume, SizeHigh, SizeLow, Links, IndexHigh, IndexLow;
    }
    [DllImport("kernel32.dll", CharSet=CharSet.Unicode, EntryPoint="CreateFileW")]
    static extern SafeFileHandle Open(string name, uint access, uint share, IntPtr security,
        uint disposition, uint flags, IntPtr template);
    [DllImport("kernel32.dll")]
    static extern bool GetFileInformationByHandle(SafeFileHandle handle, out FileInfo info);
    [DllImport("kernel32.dll")]
    static extern IntPtr GetConsoleWindow();
    [DllImport("kernel32.dll")]
    static extern IntPtr GetStdHandle(int number);
    [DllImport("kernel32.dll")]
    static extern IntPtr GetCurrentProcess();
    [DllImport("kernel32.dll")]
    static extern bool DuplicateHandle(IntPtr parent, IntPtr original, IntPtr process,
        out SafeFileHandle handle, uint access, bool inherit, uint flags);
    [StructLayout(LayoutKind.Sequential)]
    struct Startup {
        public int Size;
        public IntPtr Reserved, Desktop, Title;
        public uint X, Y, Width, Height, Cols, Rows, Attribute, Flags;
        public ushort Show, ReservedSize;
        public IntPtr ReservedData, Input, Output, Error;
    }
    [StructLayout(LayoutKind.Sequential)]
    struct Child {
        public IntPtr Process, Thread;
        public uint ProcessId, ThreadId;
    }
    [DllImport("kernel32.dll", CharSet=CharSet.Unicode, EntryPoint="CreateProcessW")]
    static extern bool Start(string exe, StringBuilder command, IntPtr pa, IntPtr ta,
        bool inherit, uint flags, IntPtr env, IntPtr cwd, ref Startup startup, out Child child);
    [DllImport("kernel32.dll")]
    static extern uint WaitForSingleObject(IntPtr handle, uint milliseconds);
    [DllImport("kernel32.dll")]
    static extern bool GetExitCodeProcess(IntPtr handle, out int result);
    [DllImport("kernel32.dll")]
    static extern bool CloseHandle(IntPtr handle);
    [DllImport("user32.dll", CharSet=CharSet.Unicode, EntryPoint="MessageBoxTimeoutW")]
    static extern int Notify(IntPtr window, string message, string title, uint flags, ushort lang, uint ms);

    // Pin every directory against renames before opening the next component.
    // The two bound files stay read-only until the child exits.
    static SafeFileHandle Pin(List<IDisposable> leases, string path, bool directory)
    {
        var handle = Open(path, directory ? 0U : 0x80000000U, directory ? 3U : 1U, IntPtr.Zero,
            3, directory ? 0x02200000U : 0x00200000U, IntPtr.Zero);
        leases.Add(handle);
        FileInfo info;
        if(handle.IsInvalid || !GetFileInformationByHandle(handle, out info)
            || (info.Attributes & 0x410U) != (directory ? 0x10U : 0U)
            || (!directory && info.Links != 1))
            throw new IOException();
        return handle;
    }

    static void Check(List<IDisposable> leases, string path, string expected)
    {
        var source = new FileStream(Pin(leases, path, false), FileAccess.Read);
        leases.Add(source);
        using(var hash = SHA256.Create()) {
            string actual = BitConverter.ToString(hash.ComputeHash(source)).Replace("-", "");
            if(!String.Equals(actual, expected, StringComparison.OrdinalIgnoreCase))
                throw new IOException();
        }
    }

    // Quote a single Windows argv value, including embedded quotes and final slashes.
    static string Arguments(string[] args)
    {
        var result = new StringBuilder();
        foreach(string value in args) {
            if(result.Length > 0) result.Append(' ');
            result.Append('"');
            int slashes = 0;
            foreach(char c in value) {
                if(c == '\\') { ++slashes; continue; }
                result.Append('\\', c == '"' ? 2 * slashes + 1 : slashes);
                result.Append(c);
                slashes = 0;
            }
            result.Append('\\', 2 * slashes).Append('"');
        }
        return result.ToString();
    }

    static void Write(Stream stream, string text)
    {
        byte[] data = Encoding.UTF8.GetBytes(text);
        stream.Write(data, 0, data.Length);
        stream.Flush();
    }

    static IntPtr Inherit(List<IDisposable> leases, int id)
    {
        IntPtr current = GetCurrentProcess(), source = GetStdHandle(id);
        if(source == IntPtr.Zero || source == new IntPtr(-1)) return IntPtr.Zero;
        SafeFileHandle copy;
        if(!DuplicateHandle(current, source, current, out copy, 0, true, 2)) throw new IOException();
        leases.Add(copy);
        return copy.DangerousGetHandle();
    }

    // STARTF_USESTDHANDLES matters with CREATE_NO_WINDOW: without it a hidden
    // console may replace stdin and keep the child waiting after pipe EOF.
    static int Forward(List<IDisposable> leases, string target, string[] args)
    {
        Startup startup = new Startup();
        startup.Size = Marshal.SizeOf(typeof(Startup));
        startup.Flags = 0x100;
        startup.Input = Inherit(leases, -10);
        startup.Output = Inherit(leases, -11);
        startup.Error = Inherit(leases, -12);
        var command = new StringBuilder("\"" + target + "\" " + Arguments(args));
        Child child;
        uint flags = GetConsoleWindow() == IntPtr.Zero ? 0x08000000U : 0U;
        if(!Start(target, command, IntPtr.Zero, IntPtr.Zero, true, flags, IntPtr.Zero,
            IntPtr.Zero, ref startup, out child)) throw new IOException();
        CloseHandle(child.Thread);
        try {
            int code;
            if(WaitForSingleObject(child.Process, UInt32.MaxValue) != 0 ||
                !GetExitCodeProcess(child.Process, out code)) throw new IOException();
            return code;
        } finally { CloseHandle(child.Process); }
    }

    public static int Main(string[] args)
    {
        string probe = Environment.GetEnvironmentVariable("ORCA_BRIDGE_ENTRY_PROBE");
        var leases = new List<IDisposable>();
        try {
            string entry = System.Reflection.Assembly.GetExecutingAssembly().Location;
            var folder = new DirectoryInfo(Path.GetDirectoryName(entry));
            if(!String.Equals(folder.Name, "worker-launcher", StringComparison.OrdinalIgnoreCase)
                || !String.Equals(folder.Parent.Name, ".codex", StringComparison.OrdinalIgnoreCase)
                || !String.Equals(Path.GetFileName(entry), "launcher-v2.exe", StringComparison.OrdinalIgnoreCase)
                || new DriveInfo(folder.Root.FullName).DriveType != DriveType.Fixed)
                throw new IOException();
            var parents = new Stack<string>();
            for(var d = folder; d.Parent != null; d = d.Parent) parents.Push(d.FullName);
            foreach(string path in parents) Pin(leases, path, true);
            Pin(leases, entry, false);
            string runtime = Path.Combine(folder.Parent.FullName, "orca-agent-bridge");
            Pin(leases, runtime, true);
            string target = Path.Combine(runtime, "launcher-v2.exe");
            Check(leases, target, Binding.Pin);
            Check(leases, Path.Combine(runtime, "policy.json"), Binding.Policy);
            if(probe != null) {
                Guid nonce;
                if(args.Length != 0 || !Guid.TryParseExact(probe, "N", out nonce)) throw new IOException();
                Write(Console.OpenStandardOutput(), probe + ":" + Binding.Pin + ":" + Binding.Policy);
                return 0;
            }
            // No stream readers or encoders: the child inherits the original handles.
            return Forward(leases, target, args);
        } catch {
            const string error = "固定入口、启动器或观察策略异常。请暂停协作，运行独立健康检查并核对恢复记录。";
            try { Write(Console.OpenStandardError(), error + "\r\n"); } catch {}
            if(probe == null && Environment.GetEnvironmentVariable("ORCA_BRIDGE_NO_UI") != "1") {
                try { Notify(IntPtr.Zero, error, "Orca Agent Bridge", 0x10010, 0, 8000); } catch {}
            }
            return 126;
        } finally {
            for(int i = leases.Count - 1; i >= 0; --i) leases[i].Dispose();
        }
    }
}
