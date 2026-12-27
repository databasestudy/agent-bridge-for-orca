// User-local warning. No access to the command line, prompts, or conversation.
using System;
using System.Drawing;
using System.Windows.Forms;
internal static class WorkerNotice {
    [STAThread]
    static void Main() {
        if (!Environment.UserInteractive) return;
        try {
            using (var tray=new NotifyIcon())
            using (var close=new Timer()) {
                tray.Icon=SystemIcons.Warning;
                tray.Text="Orca Codex Worker";
                tray.Visible=true;
                close.Interval=8500;
                close.Tick+=delegate { close.Stop(); tray.Visible=false; Application.ExitThread(); };
                close.Start();
                tray.ShowBalloonTip(7500,"Orca 轻量 Worker 暂未启用",
                    "已尝试保留完整配置。请查看启动器目录里的 DEGRADED.txt。",
                    ToolTipIcon.Warning);
                Application.Run();
            }
        } catch(Exception){}
    }
}
