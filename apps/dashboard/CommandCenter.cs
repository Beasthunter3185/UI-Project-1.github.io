// CommandCenter.exe: opens the dashboard in its own window (Microsoft Edge, app mode).
// It holds no token and no password. Signing in is Tailscale's job, on this PC.
// Built by build.ps1 with the C# compiler that is part of Windows, so C# 5 only.
using System;
using System.Diagnostics;
using System.Drawing;
using System.IO;
using System.Net;
using System.Windows.Forms;
using Microsoft.Win32;

[assembly: System.Reflection.AssemblyTitle("Agent Command Center")]
[assembly: System.Reflection.AssemblyVersion("1.0.0.0")]

static class Program
{
    static readonly string Folder = Path.Combine(
        Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData), "AgentCommandCenter");
    static readonly string Saved = Path.Combine(Folder, "address.txt");

    [STAThread]
    static int Main(string[] args)
    {
        Application.EnableVisualStyles();
        if (args.Length == 2 && args[0] == "--check")  // Used by the tests: prints nothing, opens nothing.
            return Clean(args[1]) == null ? 1 : 0;
        string address = File.Exists(Saved) ? Clean(File.ReadAllText(Saved)) : null;
        bool change = args.Length > 0 && args[0] == "--setup";
        string problem = null;
        while (true)
        {
            if (address == null || change || problem != null)
            {
                using (var form = new SetupForm(address, problem))
                {
                    if (form.ShowDialog() != DialogResult.OK) return 0;
                    address = form.Address;
                }
                change = false;
            }
            problem = Reach(address);
            if (problem != null) continue;
            Directory.CreateDirectory(Folder);
            File.WriteAllText(Saved, address);
            return Open(address);
        }
    }

    // Only https on a real name, or this PC itself. Rebuilt from its parts, so nothing typed
    // here can turn into another option on Edge's command line.
    public static string Clean(string text)
    {
        Uri uri;
        text = (text ?? "").Trim();
        if (text.Length == 0) return null;
        if (!text.Contains("://")) text = "https://" + text;
        if (!Uri.TryCreate(text, UriKind.Absolute, out uri)) return null;
        bool local = uri.Scheme == "http" && (uri.Host == "localhost" || uri.Host == "127.0.0.1");
        if (!local && (uri.Scheme != "https" || uri.HostNameType != UriHostNameType.Dns || !uri.Host.Contains("."))) return null;
        if (uri.UserInfo.Length > 0) return null;
        return uri.Scheme + "://" + uri.IdnHost + (uri.IsDefaultPort ? "" : ":" + uri.Port) + "/";
    }

    // null when the dashboard answers and lets this PC in.
    static string Reach(string address)
    {
        ServicePointManager.SecurityProtocol = SecurityProtocolType.Tls12 | (SecurityProtocolType)12288;
        try
        {
            var request = (HttpWebRequest)WebRequest.Create(address + "signin");
            request.Timeout = 10000;
            request.AllowAutoRedirect = false;
            using (var reply = (HttpWebResponse)request.GetResponse())
                return reply.StatusCode == HttpStatusCode.OK ? null : "This address does not belong to the dashboard.";
        }
        catch (WebException error)
        {
            var reply = error.Response as HttpWebResponse;
            if (reply != null && reply.StatusCode == HttpStatusCode.Forbidden)
                return "The dashboard answered, but this PC's Tailscale account may not use it.";
            if (reply != null)
                return "The dashboard is not answering properly (" + (int)reply.StatusCode + "). Is it running on the coordinator?";
            if (SetupForm.Tailscale() == null)
                return "The dashboard cannot be reached. Install Tailscale on this PC and sign in, then try again.";
            return "The dashboard cannot be reached. Open Tailscale, check that you are signed in and connected, then try again.";
        }
    }

    static int Open(string address)
    {
        string edge = null;
        foreach (string root in new[] { "HKEY_LOCAL_MACHINE", "HKEY_CURRENT_USER" })
            edge = edge ?? Registry.GetValue(root + @"\SOFTWARE\Microsoft\Windows\CurrentVersion\App Paths\msedge.exe", "", null) as string;
        try
        {
            if (edge != null && File.Exists(edge))
                Process.Start(new ProcessStartInfo(edge, "--app=" + address) { UseShellExecute = false });
            else
                Process.Start(new ProcessStartInfo(address) { UseShellExecute = true });  // The usual browser.
            return 0;
        }
        catch (Exception error)
        {
            MessageBox.Show("No browser could be started: " + error.Message, "Agent Command Center");
            return 1;
        }
    }
}

class SetupForm : Form
{
    readonly TextBox box = new TextBox();
    public string Address { get; private set; }

    public static string Tailscale()
    {
        string path = Path.Combine(Environment.GetEnvironmentVariable("ProgramW6432") ?? @"C:\Program Files", @"Tailscale\tailscale-ipn.exe");
        return File.Exists(path) ? path : null;
    }

    public SetupForm(string address, string problem)
    {
        Text = "Agent Command Center";
        Font = new Font("Segoe UI", 10);
        AutoScaleMode = AutoScaleMode.Dpi;
        FormBorderStyle = FormBorderStyle.FixedDialog;
        StartPosition = FormStartPosition.CenterScreen;
        MaximizeBox = MinimizeBox = false;
        AutoSize = true;
        AutoSizeMode = AutoSizeMode.GrowAndShrink;
        var page = new FlowLayoutPanel { FlowDirection = FlowDirection.TopDown, AutoSize = true, Padding = new Padding(16), WrapContents = false };
        var width = new Size(430, 0);
        page.Controls.Add(new Label { Text = "Dashboard address", AutoSize = true });
        box.Width = 430;
        box.Text = address ?? "";
        page.Controls.Add(box);
        page.Controls.Add(new Label { Text = "For example https://coordinator.your-network.ts.net. This PC must be signed in to Tailscale with your account.", AutoSize = true, MaximumSize = width, ForeColor = SystemColors.GrayText });
        var note = new Label { Text = problem ?? "", AutoSize = true, MaximumSize = width, ForeColor = Color.Firebrick, Margin = new Padding(3, 10, 3, 6) };
        page.Controls.Add(note);
        var row = new FlowLayoutPanel { AutoSize = true };
        var open = new Button { Text = problem == null ? "Open" : "Try again", AutoSize = true, Padding = new Padding(8, 2, 8, 2) };
        open.Click += delegate
        {
            Address = Program.Clean(box.Text);
            if (Address == null) { note.Text = "This is not a usable address. It starts with https:// and has a name, not only numbers."; return; }
            DialogResult = DialogResult.OK;
        };
        string tailscale = Tailscale();
        var help = new Button { Text = tailscale != null ? "Open Tailscale" : "Get Tailscale", AutoSize = true, Padding = new Padding(8, 2, 8, 2) };
        help.Click += delegate
        {
            try { Process.Start(new ProcessStartInfo(tailscale ?? "https://tailscale.com/download/windows") { UseShellExecute = true }); }
            catch (Exception error) { note.Text = error.Message; }
        };
        row.Controls.Add(open);
        row.Controls.Add(help);
        page.Controls.Add(row);
        Controls.Add(page);
        AcceptButton = open;
    }
}
