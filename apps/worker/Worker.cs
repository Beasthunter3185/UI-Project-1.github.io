// Worker.exe: starts the worker app with the Python that is installed next to it.
// Everything else is in worker_app/. Started again, that app only opens its control panel.
using System;
using System.Diagnostics;
using System.IO;
using System.Windows.Forms;

[assembly: System.Reflection.AssemblyTitle("Agent Worker")]
[assembly: System.Reflection.AssemblyVersion("1.0.0.0")]

static class Program
{
    static readonly string[] Known = { "--background", "--quit", "--remove" };

    [STAThread]
    static int Main(string[] args)
    {
        string folder = AppDomain.CurrentDomain.BaseDirectory;
        string python = Path.Combine(folder, @"runtime\pythonw.exe");
        string option = args.Length == 1 && Array.IndexOf(Known, args[0]) >= 0 ? " " + args[0] : "";
        try
        {
            var start = new ProcessStartInfo(python, "-m worker_app" + option)
            {
                UseShellExecute = false,
                WorkingDirectory = Path.Combine(folder, "app")
            };
            using (var app = Process.Start(start))
            {
                // The installer must wait until the worker has really stopped.
                if (option == " --quit" || option == " --remove") app.WaitForExit(60000);
            }
            return 0;
        }
        catch (Exception error)
        {
            if (option == "") MessageBox.Show("The worker could not start: " + error.Message + "\nRun the setup again.", "Agent Worker");
            return 1;
        }
    }
}
