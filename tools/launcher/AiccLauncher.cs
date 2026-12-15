// Starter für das AI Command Center (C# 5, kompiliert mit dem csc.exe von .NET Framework 4.x –
// auf jedem Windows 10/11 vorhanden). Baut nichts selbst, sondern startet:
//   uv run --frozen python -m aicc desktop --no-window
// im Ordner "backend" neben der .exe, unsichtbar. Die Oberfläche öffnet sich im Standardbrowser
// (http://127.0.0.1:<Port>/) – außer mit --autostart (Anmeldung): dann läuft nur das Backend still.
//
// Danach bleibt der Starter als Symbol im Infobereich der Taskleiste: Öffnen, Ein-/Ausschalten, Beenden.
// Der Zustand kommt aus GET /api/health, Ausschalten nutzt POST /api/system/shutdown (wie die Oberfläche).
using System;
using System.Diagnostics;
using System.Drawing;
using System.IO;
using System.Net;
using System.Reflection;
using System.Text;
using System.Threading;
using System.Windows.Forms;

[assembly: AssemblyTitle("AI Command Center")]
[assembly: AssemblyProduct("AI Command Center")]
[assembly: AssemblyVersion("0.11.0.0")]

static class Program
{
    const string Title = "AI Command Center";
    // internal statt private: LauncherTests.cs setzt diese Werte (Testprogramm, nie die echte exe)
    internal static string backend;
    internal static string uv;
    internal static string desktopArgs;
    internal static string baseUrl;
    static string uiUrl;
    internal static Process backendProcess;
    // Zeitlimit für die Bereitschaft in ms: 60 s, beim Erststart ohne backend\.venv 5 min
    // (uv richtet dann erst die Umgebung ein). Wird in StartBackend() vor dem Start festgelegt.
    internal static int readyMs = 60000;
    internal static Action<string> Browse = url => Process.Start(url);

    [STAThread]
    static int Main(string[] args)
    {
        string root = AppDomain.CurrentDomain.BaseDirectory;
        backend = Path.Combine(root, "backend");
        if (!File.Exists(Path.Combine(backend, "pyproject.toml")))
        {
            Fail("Der Ordner \"backend\" wurde neben der .exe nicht gefunden:\n" + root +
                 "\n\nDie .exe muss im Projektordner des AI Command Centers liegen.");
            return 1;
        }
        uv = FindUv();
        if (uv == null)
        {
            Fail("uv wurde nicht gefunden.\n\nBitte einmal im Projektordner ausführen:\n" +
                 "powershell -ExecutionPolicy Bypass -File .\\scripts\\setup.ps1 -InstallMissing");
            return 1;
        }
        // --autostart (nur für die Autostart-Verknüpfung): Backend still starten, keinen Browser öffnen
        bool autostart = false;
        var arguments = new StringBuilder("run --frozen python -m aicc desktop --no-window");
        foreach (string a in args)
        {
            if (a == "--autostart") autostart = true;
            else arguments.Append(' ').Append(Quote(a));
        }
        desktopArgs = arguments.ToString();
        string port = ReadPort();
        uiUrl = "http://127.0.0.1:" + port + "/";
        baseUrl = uiUrl + "api/";

        bool first;
        using (var mutex = new Mutex(true, "AiccLauncherTray", out first))
        {
            if (!first)
            {
                // Tray-Symbol läuft schon: kein zweites Symbol; Backend sicherstellen, ggf. Browser öffnen.
                // Synchron warten, damit ein Startfehler gemeldet wird und der Exitcode stimmt.
                if (autostart) return EnsureBackend() ? 0 : 1;
                return Open() ? 0 : 1;
            }
            if (!IsRunning() && !StartBackend()) return 1;
            ThreadPool.QueueUserWorkItem(delegate { if (autostart) WaitUntilReady(); else OpenBrowserWhenReady(); });
            Application.EnableVisualStyles();
            Application.Run(new TrayContext());
            GC.KeepAlive(mutex);
        }
        return 0;
    }

    // Startet das Backend (falls nötig) und öffnet danach die Oberfläche im Standardbrowser.
    internal static bool Open()
    {
        if (!IsRunning() && !StartBackend()) return false;
        return OpenBrowserWhenReady();
    }

    // Öffnet den Browser nur, wenn das Backend bereit ist; liefert den tatsächlichen Erfolg.
    internal static bool OpenBrowserWhenReady()
    {
        if (!WaitUntilReady()) return false;
        try
        {
            Browse(uiUrl);
            return true;
        }
        catch (Exception ex)
        {
            Fail("Browser konnte nicht geöffnet werden: " + ex.Message + "\n\nAdresse: " + uiUrl);
            return false;
        }
    }

    // Backend sicherstellen und auf Bereitschaft warten; ein Fehler wird gemeldet (Autostart, "Einschalten").
    internal static bool EnsureBackend(int timeoutMs = 0, int graceMs = 10000)
    {
        return IsRunning() || (StartBackend() && WaitUntilReady(timeoutMs, graceMs));
    }

    // Wartet bis zu timeoutMs (Standard: readyMs) auf /api/health (ADR 0032), gemessen mit Stopwatch:
    // Die Dauer der Health-Anfragen zählt mit, und keine Anfrage läuft über die Frist hinaus. Antwortet ein
    // Backend, ist es bereit – auch ein anderes. Endet unser Prozess mit 4 (Sperre belegt), wird noch bis zu
    // graceMs gewartet, weil ein paralleler Start gleich bereit sein kann; jeder andere Fehler wird sofort
    // gemeldet. Nach Ablauf ohne Antwort: Meldung und false; der Prozess wird nicht beendet.
    internal static bool WaitUntilReady(int timeoutMs = 0, int graceMs = 10000)
    {
        if (timeoutMs <= 0) timeoutMs = readyMs;
        var sw = Stopwatch.StartNew();
        long deadline = timeoutMs;
        bool locked = false;
        while (true)
        {
            var p = backendProcess;
            // Wartezeit ab Erkennung von Exitcode 4, vor der Health-Anfrage (die selbst bis 1 s dauern kann).
            if (!locked && p != null && p.HasExited && p.ExitCode == 4)
            {
                locked = true;
                deadline = Math.Min(deadline, sw.ElapsedMilliseconds + graceMs);
            }
            if (IsRunning((int)Math.Max(100, Math.Min(1000, deadline - sw.ElapsedMilliseconds)))) return true;
            long now = sw.ElapsedMilliseconds;
            bool failed = p != null && p.HasExited && p.ExitCode != 0;
            if (failed && (p.ExitCode != 4 || now >= deadline))
            {
                Fail(ExitMessage(p.ExitCode));
                return false;
            }
            if (now >= deadline)
            {
                Fail(TimeoutMessage(timeoutMs / 1000, p != null && !p.HasExited));
                return false;
            }
            Thread.Sleep((int)Math.Min(500, deadline - now));
        }
    }

    internal static string ExitMessage(int exitCode)
    {
        if (exitCode == 3) return SchemaMessage;
        if (exitCode == 4) return LockMessage;
        return "Das Backend hat sich mit Exitcode " + exitCode + " beendet (Port belegt oder Startfehler).\n\n"
              + "Details: backend\\data\\logs\\desktop.log";
    }

    internal static string TimeoutMessage(int seconds, bool stillRunning)
    {
        return "Das Backend antwortet seit " + seconds + " s nicht"
            + (stillRunning ? " (der Prozess läuft noch und wurde nicht beendet)" : "") + ".\n\n"
            + "Details: backend\\data\\logs\\desktop.log";
    }

    const string LockMessage =
        "Das AI Command Center wurde nicht gestartet.\n\n"
        + "Die Sperre der Datenbank ist belegt: Gerade läuft eine Migration oder ein anderes Backend, "
        + "das nicht antwortet. Es wurde nichts verändert.\n\n"
        + "Details: backend\\data\\logs\\desktop.log";

    const string SchemaMessage =
        "Das AI Command Center wurde nicht gestartet.\n\n"
        + "Die Datenbank passt nicht zu diesem Programmstand (Schema fehlt, ist veraltet oder unbekannt). "
        + "Es wurde nichts verändert.\n\n"
        + "Details: backend\\data\\logs\\desktop.log\n\n"
        + "Status prüfen (im Ordner backend):\n  uv run python -m aicc migrate --status\n\n"
        + "Migrieren erst nach Prüfung:\n  uv run python -m aicc migrate --target <Revision>";

    // Startet "aicc desktop --no-window" unsichtbar; läuft das Backend schon, beendet sich der Aufruf sofort.
    internal static bool StartBackend()
    {
        var running = backendProcess;
        if (running != null && !running.HasExited) return true; // unser Start läuft noch: kein zweiter Prozess
        readyMs = Directory.Exists(Path.Combine(backend, ".venv")) ? 60000 : 300000;
        var psi = new ProcessStartInfo(uv, desktopArgs);
        psi.WorkingDirectory = backend;
        psi.UseShellExecute = false;
        psi.CreateNoWindow = true;
        try
        {
            backendProcess = Process.Start(psi);
            return true;
        }
        catch (Exception ex)
        {
            Fail("Start fehlgeschlagen: " + ex.Message);
            return false;
        }
    }

    internal static bool IsRunning(int timeoutMs = 1000)
    {
        try
        {
            var req = (HttpWebRequest)WebRequest.Create(baseUrl + "health");
            req.Timeout = timeoutMs;
            req.Proxy = null;
            using (var resp = (HttpWebResponse)req.GetResponse())
            {
                return resp.StatusCode == HttpStatusCode.OK;
            }
        }
        catch (WebException)
        {
            return false;
        }
    }

    // Liefert null bei Erfolg, sonst eine Fehlermeldung für den Benutzer.
    internal static string Shutdown()
    {
        try
        {
            var req = (HttpWebRequest)WebRequest.Create(baseUrl + "system/shutdown");
            req.Method = "POST";
            req.Timeout = 5000;
            req.Proxy = null;
            req.Headers.Add("X-AICC-Client", "tray");
            req.ContentLength = 0;
            using (req.GetResponse()) { }
            return null;
        }
        catch (WebException ex)
        {
            var resp = ex.Response as HttpWebResponse;
            if (resp != null && resp.StatusCode == HttpStatusCode.Conflict)
            {
                return "Das Command Center wurde nicht über die .exe gestartet (z. B. mit start.ps1).\n" +
                       "Bitte dort das Konsolenfenster schließen.";
            }
            return "Ausschalten fehlgeschlagen: " + ex.Message;
        }
    }

    // Port wie im Backend: Umgebungsvariable AICC_PORT, sonst backend\.env, sonst 8765.
    static string ReadPort()
    {
        string port = Environment.GetEnvironmentVariable("AICC_PORT");
        string envFile = Path.Combine(backend, ".env");
        if (string.IsNullOrEmpty(port) && File.Exists(envFile))
        {
            foreach (string line in File.ReadAllLines(envFile))
            {
                string t = line.Trim();
                if (t.StartsWith("AICC_PORT=")) port = t.Substring("AICC_PORT=".Length).Trim().Trim('"', '\'');
            }
        }
        int value;
        return int.TryParse(port, out value) && value > 0 && value < 65536 ? value.ToString() : "8765";
    }

    static string FindUv()
    {
        string path = Environment.GetEnvironmentVariable("PATH") ?? "";
        foreach (string dir in path.Split(Path.PathSeparator))
        {
            try
            {
                string candidate = Path.Combine(dir.Trim().Trim('"'), "uv.exe");
                if (File.Exists(candidate)) return candidate;
            }
            catch (ArgumentException)
            {
                // ungültiger PATH-Eintrag – überspringen
            }
        }
        string home = Environment.GetFolderPath(Environment.SpecialFolder.UserProfile);
        string[] known =
        {
            Path.Combine(home, ".local", "bin", "uv.exe"),
            Path.Combine(home, ".cargo", "bin", "uv.exe"),
        };
        foreach (string candidate in known)
        {
            if (File.Exists(candidate)) return candidate;
        }
        return null;
    }

    static string Quote(string arg)
    {
        if (arg.Length > 0 && arg.IndexOfAny(new[] { ' ', '\t', '"' }) < 0) return arg;
        return "\"" + arg.Replace("\"", "\\\"") + "\"";
    }

    // Wird auch aus Pool-Threads aufgerufen: MessageBox ohne Besitzerfenster hat eine eigene modale
    // Nachrichtenschleife im aufrufenden Thread und blockiert den UI-Thread des Tray-Symbols nicht.
    // Feld statt Methode, damit LauncherTests.cs die Anzeige ersetzen kann.
    internal static Action<string> Fail = message =>
        MessageBox.Show(message, Title, MessageBoxButtons.OK, MessageBoxIcon.Error);

    sealed class TrayContext : ApplicationContext
    {
        readonly NotifyIcon icon = new NotifyIcon();
        readonly ToolStripMenuItem openItem = new ToolStripMenuItem("Öffnen");
        readonly ToolStripMenuItem onItem = new ToolStripMenuItem("Einschalten");
        readonly ToolStripMenuItem offItem = new ToolStripMenuItem("Ausschalten");
        readonly System.Windows.Forms.Timer timer = new System.Windows.Forms.Timer();
        readonly Control ui = new Control(); // unsichtbar; nur für den Rücksprung in den UI-Thread
        int polling; // verhindert überlappende Abfragen

        public TrayContext()
        {
            IntPtr handle = ui.Handle; // Handle sofort anlegen, sonst scheitert BeginInvoke
            GC.KeepAlive(handle);
            openItem.Font = new Font(openItem.Font, FontStyle.Bold);
            openItem.Text = "Im Browser öffnen";
            openItem.Click += delegate { OpenAsync(); };
            onItem.Click += delegate { ThreadPool.QueueUserWorkItem(delegate { EnsureBackend(); }); };
            offItem.Click += delegate { TurnOff(false); };
            var exitItem = new ToolStripMenuItem("Beenden (ausschalten und Symbol entfernen)");
            exitItem.Click += delegate { TurnOff(true); };

            var menu = new ContextMenuStrip();
            menu.Items.AddRange(new ToolStripItem[] { openItem, new ToolStripSeparator(), onItem, offItem,
                                                      new ToolStripSeparator(), exitItem });
            icon.ContextMenuStrip = menu;
            icon.Icon = Icon.ExtractAssociatedIcon(Application.ExecutablePath);
            icon.DoubleClick += delegate { OpenAsync(); };
            ShowState(null);
            icon.Visible = true;

            timer.Interval = 3000;
            timer.Tick += delegate { Poll(); };
            timer.Start();
            Poll();
        }

        static void OpenAsync()
        {
            // Warten auf das Backend nicht im UI-Thread, sonst friert das Menü ein
            ThreadPool.QueueUserWorkItem(delegate { Open(); });
        }

        void Poll()
        {
            if (Interlocked.Exchange(ref polling, 1) == 1) return;
            ThreadPool.QueueUserWorkItem(delegate
            {
                bool running = IsRunning();
                Interlocked.Exchange(ref polling, 0);
                try
                {
                    ui.BeginInvoke((MethodInvoker)delegate { ShowState(running); });
                }
                catch (InvalidOperationException)
                {
                    // Symbol schon entfernt (Beenden) – nichts mehr anzeigen
                }
            });
        }

        void ShowState(bool? running)
        {
            onItem.Enabled = running != true;
            offItem.Enabled = running != false;
            icon.Text = Title + (running == null ? " – prüfe …" : running.Value ? " – läuft" : " – aus");
        }

        void TurnOff(bool exit)
        {
            if (IsRunning())
            {
                string error = Shutdown();
                if (error != null && !exit)
                {
                    icon.ShowBalloonTip(5000, Title, error, ToolTipIcon.Warning);
                    return;
                }
            }
            if (exit)
            {
                timer.Stop();
                icon.Visible = false;
                icon.Dispose();
                ui.Dispose();
                ExitThread();
                return;
            }
            ShowState(false);
        }
    }
}
