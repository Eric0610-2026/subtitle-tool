using System;
using System.Diagnostics;
using System.IO;
using System.Windows.Forms;

[assembly: System.Reflection.AssemblyTitle("本地字幕生成工具")]
[assembly: System.Reflection.AssemblyProduct("本地字幕生成工具")]

internal static class Launcher
{
    [STAThread]
    private static int Main()
    {
        string root = AppDomain.CurrentDomain.BaseDirectory;
        string runner = Path.Combine(root, "desktop", "build", "windows", "x64", "runner", "Release", "subtitle_tool.exe");
        try
        {
            if (!File.Exists(runner))
                throw new FileNotFoundException("未找到 Flutter 版字幕工具。请在 desktop 目录运行 flutter build windows --release。", runner);

            Process.Start(new ProcessStartInfo
            {
                FileName = runner,
                WorkingDirectory = root,
                UseShellExecute = false,
                CreateNoWindow = true
            });
            return 0;
        }
        catch (Exception error)
        {
            MessageBox.Show(error.Message, "字幕工具启动失败", MessageBoxButtons.OK, MessageBoxIcon.Error);
            return 1;
        }
    }

}
