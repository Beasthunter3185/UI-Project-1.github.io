// Publisher.exe: a small window around "python -m publisher --app", which sends finished work to
// GitHub when you ask for it in the dashboard. The tokens go to that program through its input,
// never through a command line. Built by apps/worker/build.py for C# 5.
using System;
using System.Collections.Generic;
using System.IO;
using System.Security.Cryptography;
using System.Text;
using System.Threading;
using System.Windows.Forms;

[assembly: System.Reflection.AssemblyTitle("Agent Publisher")]
[assembly: System.Reflection.AssemblyVersion("1.0.0.0")]

static class Program
{
    public static readonly string Folder = Path.Combine(
        Environment.GetEnvironmentVariable("LOCALAPPDATA") ?? Path.GetTempPath(), "AgentPublisher");

    [STAThread]
    static int Main(string[] args)
    {
        string option = args.Length == 1 ? args[0] : "";
        bool leave = option == "--quit" || option == "--remove";
        bool first;
        using (var one = new Mutex(true, @"Local\AgentPublisher", out first))
        using (var show = new EventWaitHandle(false, EventResetMode.AutoReset, @"Local\AgentPublisherShow"))
        using (var quit = new EventWaitHandle(false, EventResetMode.AutoReset, @"Local\AgentPublisherQuit"))
        {
            if (!first)
            {
                if (!leave) { show.Set(); return 0; }
                quit.Set();  // It finishes the request at hand before it goes.
                try { if (!one.WaitOne(60000)) return 1; } catch (AbandonedMutexException) { }
            }
            if (option == "--remove") Forget();
            if (leave) return 0;
            Application.EnableVisualStyles();
            using (var window = new Window())
            {
                var watch = new System.Windows.Forms.Timer { Interval = 300 };
                watch.Tick += delegate
                {
                    if (show.WaitOne(0)) { window.WindowState = FormWindowState.Normal; window.Activate(); }
                    if (quit.WaitOne(0)) window.Close();
                };
                watch.Start();
                Application.Run(window);
            }
        }
        return 0;
    }

    // Settings, tokens and the copies of repos that the publisher made. Your own repos are elsewhere.
    static void Forget()
    {
        if (!Directory.Exists(Folder)) return;
        try
        {
            foreach (string file in Directory.GetFiles(Folder, "*", SearchOption.AllDirectories))
                File.SetAttributes(file, FileAttributes.Normal);  // git makes its files read-only.
            Directory.Delete(Folder, true);
        }
        catch (IOException) { }
        catch (UnauthorizedAccessException) { }
    }
}

// name=value lines. Tokens are encrypted by Windows for this account.
static class Saved
{
    static readonly string Name = Path.Combine(Program.Folder, "settings.txt");

    public static Dictionary<string, string> Read()
    {
        var found = new Dictionary<string, string>();
        if (!File.Exists(Name)) return found;
        foreach (string line in File.ReadAllLines(Name))
        {
            int at = line.IndexOf('=');
            if (at < 1) continue;
            try
            {
                byte[] secret = ProtectedData.Unprotect(Convert.FromBase64String(line.Substring(at + 1)), null, DataProtectionScope.CurrentUser);
                found[line.Substring(0, at)] = Encoding.UTF8.GetString(secret);
            }
            catch (FormatException) { }
            catch (CryptographicException) { }
        }
        return found;
    }

    public static void Write(Dictionary<string, string> values)
    {
        var lines = new List<string>();
        foreach (var pair in values)
            lines.Add(pair.Key + "=" + Convert.ToBase64String(ProtectedData.Protect(Encoding.UTF8.GetBytes(pair.Value), null, DataProtectionScope.CurrentUser)));
        Directory.CreateDirectory(Program.Folder);
        File.WriteAllLines(Name, lines.ToArray());
    }
}
