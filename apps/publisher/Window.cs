// The publisher's window: settings, Start and Stop, and what the program reports.
using System;
using System.Collections.Generic;
using System.Diagnostics;
using System.Drawing;
using System.IO;
using System.Text;
using System.Windows.Forms;

class Window : Form
{
    const int Wide = 460;
    readonly TextBox address = new TextBox(), own = new TextBox(), folder = new TextBox(), github = new TextBox(), log = new TextBox();
    readonly CheckBox remember = new CheckBox();
    readonly Button start = new Button(), browse = new Button(), get = new Button();
    readonly Label state = new Label();
    Process child;
    bool closing;

    public Window()
    {
        Text = "Agent Publisher";
        Icon = Icon.ExtractAssociatedIcon(typeof(Window).Assembly.Location);
        Font = new Font("Segoe UI", 10);
        AutoScaleMode = AutoScaleMode.Dpi;
        FormBorderStyle = FormBorderStyle.FixedSingle;
        StartPosition = FormStartPosition.CenterScreen;
        MaximizeBox = false;
        AutoSize = true;
        AutoSizeMode = AutoSizeMode.GrowAndShrink;
        var page = new FlowLayoutPanel { FlowDirection = FlowDirection.TopDown, AutoSize = true, Padding = new Padding(16), WrapContents = false };
        Field(page, "Coordinator address, for example http://100.x.y.z:8000", address);
        Field(page, "Publisher token (PUBLISHER_AUTH_TOKEN on the coordinator)", own);
        Field(page, "Folder that holds the repos on this PC", folder);
        Small(browse, "Choose folder");
        browse.Click += delegate
        {
            using (var pick = new FolderBrowserDialog { SelectedPath = folder.Text })
                if (pick.ShowDialog(this) == DialogResult.OK)
                {
                    // The publisher needs the folder that holds the repos, so a repo itself means its parent.
                    DirectoryInfo parent = Directory.GetParent(pick.SelectedPath);
                    bool repo = parent != null && Directory.Exists(Path.Combine(pick.SelectedPath, ".git"));
                    folder.Text = repo ? parent.FullName : pick.SelectedPath;
                }
        };
        page.Controls.Add(browse);
        Field(page, "GitHub token", github);
        Note(page, "Fine-grained, for one repo only, with Contents and Pull requests set to read and write, and a short expiry.");
        Small(get, "Make a token on GitHub");
        get.Click += delegate { Process.Start(new ProcessStartInfo("https://github.com/settings/personal-access-tokens/new") { UseShellExecute = true }); };
        page.Controls.Add(get);
        remember.Text = "Remember the GitHub token on this PC";
        remember.AutoSize = true;
        page.Controls.Add(remember);
        Note(page, "Saved encrypted for your Windows account. Tests that agents wrote run under the same account and could read it, so leave this off on a PC that runs them.");
        own.UseSystemPasswordChar = github.UseSystemPasswordChar = true;
        Small(start, "Start");
        start.Click += delegate { if (child == null) Begin(); else End(); };
        page.Controls.Add(start);
        state.AutoSize = true;
        state.MaximumSize = new Size(Wide, 0);
        state.Text = "Stopped. Nothing is published while this is stopped.";
        page.Controls.Add(state);
        log.Multiline = log.ReadOnly = true;
        log.ScrollBars = ScrollBars.Vertical;
        log.Size = new Size(Wide, 130);
        log.AccessibleName = "Log";
        page.Controls.Add(log);
        Controls.Add(page);

        var saved = Saved.Read();
        foreach (var pair in new[] { Tuple.Create("address", address), Tuple.Create("own", own), Tuple.Create("folder", folder), Tuple.Create("github", github) })
            if (saved.ContainsKey(pair.Item1)) pair.Item2.Text = saved[pair.Item1];
        remember.Checked = saved.ContainsKey("github");
        FormClosing += Closes;
        Load += delegate { Fit(Screen.FromControl(this).WorkingArea); };
    }

    // On a small screen the window scrolls instead of reaching below the taskbar.
    void Fit(Rectangle room)
    {
        if (Height <= room.Height) return;
        int width = Width + SystemInformation.VerticalScrollBarWidth;
        AutoSize = false;
        AutoScroll = true;
        Size = new Size(width, room.Height);
        Top = room.Top;
    }

    static void Field(Control page, string text, TextBox box)
    {
        page.Controls.Add(new Label { Text = text, AutoSize = true, Margin = new Padding(3, 10, 3, 2) });
        box.Width = Wide;
        box.AccessibleName = text;
        page.Controls.Add(box);
    }

    static void Note(Control page, string text)
    {
        page.Controls.Add(new Label { Text = text, AutoSize = true, MaximumSize = new Size(Wide, 0), ForeColor = SystemColors.GrayText });
    }

    static void Small(Button button, string text)
    {
        button.Text = text;
        button.AutoSize = true;
        button.Padding = new Padding(8, 2, 8, 2);
    }

    string Problem()
    {
        Uri uri;
        if (!Uri.TryCreate(address.Text.Trim(), UriKind.Absolute, out uri) || (uri.Scheme != "http" && uri.Scheme != "https"))
            return "The coordinator address must start with http:// or https://.";
        if (own.Text.Trim() == "") return "The publisher token is missing.";
        if (!Directory.Exists(folder.Text.Trim())) return "The repo folder does not exist.";
        return github.Text.Trim() == "" ? "The GitHub token is missing." : null;
    }

    void Begin()
    {
        string problem = Problem();
        if (problem != null) { state.Text = problem; return; }
        var values = new Dictionary<string, string> { { "address", address.Text.Trim() }, { "own", own.Text.Trim() }, { "folder", folder.Text.Trim() } };
        if (remember.Checked) values["github"] = github.Text.Trim();
        string here = AppDomain.CurrentDomain.BaseDirectory;
        try
        {
            Saved.Write(values);
            var run = new Process { EnableRaisingEvents = true, SynchronizingObject = this };
            run.StartInfo = new ProcessStartInfo(Path.Combine(here, @"runtime\python.exe"), "-u -m publisher --app")
            {
                UseShellExecute = false, CreateNoWindow = true, WorkingDirectory = Path.Combine(here, "app"),
                RedirectStandardInput = true, RedirectStandardError = true, StandardErrorEncoding = Encoding.UTF8
            };
            run.ErrorDataReceived += delegate(object sender, DataReceivedEventArgs line) { if (line.Data != null) Say(line.Data); };
            run.Exited += delegate { Ended(run); };
            run.Start();
            run.BeginErrorReadLine();
            string text = "{\"url\":" + Json(address.Text.Trim()) + ",\"own\":" + Json(own.Text.Trim()) + ",\"root\":" + Json(folder.Text.Trim())
                + ",\"token\":" + Json(github.Text.Trim()) + ",\"state\":" + Json(Path.Combine(Program.Folder, "state")) + "}\n";
            byte[] bytes = Encoding.UTF8.GetBytes(text);
            run.StandardInput.BaseStream.Write(bytes, 0, bytes.Length);
            run.StandardInput.BaseStream.Flush();
            child = run;
        }
        catch (Exception error) { state.Text = "It could not start: " + error.Message; return; }
        Lock(true);
        start.Text = "Stop";
        state.Text = "Running. Press Publish in the dashboard, Settings, GitHub. You may minimize this window, but do not close it.";
    }

    static string Json(string text)
    {
        var made = new StringBuilder("\"");
        foreach (char c in text)
            if (c == '"' || c == '\\' || c < ' ' || c > '~') made.Append("\\u" + ((int)c).ToString("x4")); else made.Append(c);
        return made.Append('"').ToString();
    }

    void End()
    {
        start.Enabled = false;
        state.Text = "Stopping. A request that has started is finished first.";
        try { child.StandardInput.Close(); } catch (IOException) { }
    }

    void Ended(Process run)
    {
        if (run != child) return;
        child = null;
        Lock(false);
        start.Text = "Start";
        start.Enabled = true;
        state.Text = run.ExitCode == 0 ? "Stopped. Nothing is published while this is stopped." : "It stopped by itself. The reason is in the log below.";
        run.Dispose();
        if (closing) Close();
    }

    void Lock(bool on)
    {
        foreach (var box in new[] { address, own, folder, github }) box.ReadOnly = on;
        browse.Enabled = remember.Enabled = !on;
    }

    void Say(string line)
    {
        if (log.TextLength > 20000) log.Text = log.Text.Substring(10000);
        log.AppendText(line + Environment.NewLine);
    }

    void Closes(object sender, FormClosingEventArgs args)
    {
        if (child == null) return;
        if (closing || args.CloseReason == CloseReason.WindowsShutDown)  // Closed a second time: do not wait.
        {
            try { child.Kill(); } catch (InvalidOperationException) { }
            return;
        }
        closing = args.Cancel = true;
        End();
    }
}
