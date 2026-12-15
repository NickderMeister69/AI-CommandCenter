// Tests für den Starter (ADR 0032). Wird mit AiccLauncher.cs zu einem eigenen Testprogramm kompiliert
// (scripts/test-launcher.ps1), nie zur echten exe. Kein echtes Backend: ein Mini-HTTP-Server auf einem
// freien Port spielt "bereit", cmd.exe/ping spielen den Backend-Prozess. MessageBox wird ersetzt.
using System;
using System.Collections.Generic;
using System.Diagnostics;
using System.IO;
using System.Net;
using System.Net.Sockets;
using System.Text;
using System.Threading;

static class LauncherTests
{
    static int failures;
    static readonly List<string> messages = new List<string>();

    static int Main()
    {
        Program.Fail = m => { lock (messages) messages.Add(m); };
        Program.backend = Path.GetTempPath();

        Run("bereit: kein Fehler", ReadyNoFail);
        Run("bereit: kein zweiter Prozess (Autostart bei laufendem Backend)", RunningBackendStartsNothing);
        Run("Exitcode 3: Schema-Meldung", Exit3ShowsSchemaMessage);
        Run("Exitcode 3: sofort, ohne Wartezeit", Exit3WithoutGrace);
        Run("Exitcode 1: allgemeine Meldung", Exit1ShowsGenericMessage);
        Run("Exitcode 4, anderer Start wird bereit: keine Meldung", LostLockButOtherReady);
        Run("Exitcode 4, nichts wird bereit: Sperr-Meldung", Exit4ShowsLockMessage);
        Run("Zeitlimit, Prozess läuft noch: Fehler, Prozess bleibt", TimeoutWhileAlive);
        Run("Zeitmessung: Zeitlimit in echten Sekunden", TimeoutIsWallClock);
        Run("Zeitmessung: Wartezeit bei Exitcode 4 in echten Sekunden", GraceIsWallClock);
        Run("Zeitmessung: Grenzfälle (Wartezeit > Zeitlimit, Wartezeit 0)", GraceBoundedByTimeout);
        Run("Erststart: ohne .venv 5 min, mit .venv 60 s", FirstStartTimeoutFromVenv);
        Run("Erststart: bereit innerhalb des Zeitlimits", FirstStartReady);
        Run("Erststart: Zeitlimit ohne Antwort ist Fehler", FirstStartTimeout);
        Run("Open: Fehlstart liefert false, kein Browser", OpenFailsWithoutBrowser);
        Run("Open: bereit öffnet Browser einmal", OpenReadyBrowsesOnce);
        Run("Doppelstart verhindert", NoSecondProcessWhileFirstAlive);
        Run("Fehlermeldung aus Pool-Thread, kein Hängen", FailFromPoolThread);

        Console.WriteLine(failures == 0 ? "OK Launcher-Tests bestanden." : failures + " Launcher-Test(s) fehlgeschlagen.");
        return failures == 0 ? 0 : 1;
    }

    static void Run(string name, Action test)
    {
        lock (messages) messages.Clear();
        Program.backendProcess = null;
        Program.Browse = u => { throw new Exception("Browser in Tests nicht erlaubt"); };
        try
        {
            test();
            Console.WriteLine("  ok   " + name);
        }
        catch (Exception ex)
        {
            failures++;
            Console.WriteLine("  FEHL " + name + ": " + ex.Message);
        }
    }

    static void Check(bool condition, string what)
    {
        if (!condition) throw new Exception(what);
    }

    static int MessageCount()
    {
        lock (messages) return messages.Count;
    }

    // ---- Fälle ----

    static void ReadyNoFail()
    {
        using (var server = new FakeBackend())
        {
            UseFakeProcess("/c exit 0");
            Check(Program.EnsureBackend(), "EnsureBackend sollte true liefern");
            Check(MessageCount() == 0, "keine Meldung erwartet");
        }
    }

    static void RunningBackendStartsNothing()
    {
        using (var server = new FakeBackend())
        {
            UseFakeProcess("/c exit 3");
            Check(Program.EnsureBackend(), "EnsureBackend sollte true liefern");
            Check(Program.backendProcess == null, "es darf kein Prozess gestartet werden");
        }
    }

    static void Exit3ShowsSchemaMessage()
    {
        PointAtClosedPort();
        UseFakeProcess("/c exit 3");
        Check(Program.StartBackend(), "Start");
        Check(!Program.WaitUntilReady(10000, 1000), "WaitUntilReady sollte false liefern");
        Check(MessageCount() == 1 && messages[0].Contains("migrate --status"), "Schema-Meldung erwartet");
    }

    static void Exit3WithoutGrace()
    {
        PointAtClosedPort();
        UseFakeProcess("/c exit 3");
        Check(Program.StartBackend(), "Start");
        var sw = Stopwatch.StartNew();
        Check(!Program.WaitUntilReady(10000, 10000), "WaitUntilReady sollte false liefern");
        Check(sw.ElapsedMilliseconds < 4000, "Exitcode 3 darf die Wartezeit (10 s) nicht abwarten");
        Check(MessageCount() == 1 && messages[0].Contains("migrate --status"), "Schema-Meldung erwartet");
    }

    static void Exit4ShowsLockMessage()
    {
        PointAtClosedPort();
        UseFakeProcess("/c exit 4");
        Check(Program.StartBackend(), "Start");
        Check(!Program.WaitUntilReady(10000, 1000), "WaitUntilReady sollte false liefern");
        Check(MessageCount() == 1 && messages[0].Contains("Sperre"), "Sperr-Meldung erwartet");
        Check(!messages[0].Contains("migrate --status"), "keine Schema-Meldung bei Exitcode 4");
    }

    static void Exit1ShowsGenericMessage()
    {
        PointAtClosedPort();
        UseFakeProcess("/c exit 1");
        Check(!Program.EnsureBackend(10000, 1000), "EnsureBackend sollte false liefern");
        Check(MessageCount() == 1 && messages[0].Contains("Exitcode 1"), "allgemeine Meldung erwartet");
        Check(!messages[0].Contains("migrate"), "keine Schema-Meldung bei Exitcode 1");
    }

    static void LostLockButOtherReady()
    {
        int port = FreePort();
        Program.baseUrl = "http://127.0.0.1:" + port + "/api/";
        UseFakeProcess("/c exit 4");
        Check(Program.StartBackend(), "Start");
        FakeBackend late = null;
        var t = new Thread(() => { Thread.Sleep(1500); late = new FakeBackend(port); });
        t.Start();
        try
        {
            Check(Program.WaitUntilReady(10000, 5000), "WaitUntilReady sollte true liefern");
            Check(MessageCount() == 0, "keine irreführende Meldung erwartet");
        }
        finally
        {
            t.Join();
            if (late != null) late.Dispose();
        }
    }

    static void TimeoutWhileAlive()
    {
        PointAtClosedPort();
        // Lange genug: Jede Health-Anfrage an einen geschlossenen Port kann unter Windows ~1 s dauern.
        UseFake("ping", "-n 30 127.0.0.1");
        Check(Program.StartBackend(), "Start");
        Check(!Program.WaitUntilReady(2000, 1000), "WaitUntilReady sollte nach Zeitlimit false liefern");
        Check(MessageCount() == 1 && messages[0].Contains("antwortet seit 2 s nicht") && messages[0].Contains("läuft noch"),
            "Zeitlimit-Meldung erwartet");
        Check(!Program.backendProcess.HasExited, "der Prozess darf nicht beendet werden");
        Program.backendProcess.Kill();  // eigener Test-Prozess (ping), nicht das Backend
        Program.backendProcess.WaitForExit();
    }

    // Zeitmessung (ADR 0032): Das Zeitlimit gilt in echten Sekunden, auch wenn jede Health-Anfrage an einen
    // geschlossenen Port unter Windows ~1 s dauert (früher: 4 Durchgänge = über 5 s statt 2 s).
    static void TimeoutIsWallClock()
    {
        PointAtClosedPort();
        UseFake("ping", "-n 30 127.0.0.1");
        Check(Program.StartBackend(), "Start");
        var sw = Stopwatch.StartNew();
        Check(!Program.WaitUntilReady(3000, 1000), "WaitUntilReady sollte false liefern");
        long ms = sw.ElapsedMilliseconds;
        Check(ms >= 2900 && ms <= 3600, "Zeitlimit 3 s erwartet, gemessen " + ms + " ms");
        Check(MessageCount() == 1 && messages[0].Contains("antwortet seit 3 s nicht"), "Zeitlimit-Meldung erwartet");
        Program.backendProcess.Kill();  // eigener Test-Prozess (ping)
        Program.backendProcess.WaitForExit();
    }

    static void GraceIsWallClock()
    {
        PointAtClosedPort();
        UseFakeProcess("/c exit 4");
        Check(Program.StartBackend(), "Start");
        Program.backendProcess.WaitForExit();
        var sw = Stopwatch.StartNew();
        Check(!Program.WaitUntilReady(10000, 2000), "WaitUntilReady sollte false liefern");
        long ms = sw.ElapsedMilliseconds;
        Check(ms >= 1900 && ms <= 2600, "Wartezeit 2 s erwartet, gemessen " + ms + " ms");
        Check(MessageCount() == 1 && messages[0].Contains("Sperre"), "Sperr-Meldung erwartet");
    }

    // Grenzfälle: Wartezeit länger als Zeitlimit -> das Zeitlimit gewinnt; Wartezeit 0 -> sofort.
    static void GraceBoundedByTimeout()
    {
        PointAtClosedPort();
        UseFakeProcess("/c exit 4");
        Check(Program.StartBackend(), "Start");
        Program.backendProcess.WaitForExit();
        var sw = Stopwatch.StartNew();
        Check(!Program.WaitUntilReady(1500, 10000), "WaitUntilReady sollte false liefern");
        long ms = sw.ElapsedMilliseconds;
        Check(ms >= 1400 && ms <= 2100, "Zeitlimit 1,5 s erwartet, gemessen " + ms + " ms");
        Check(MessageCount() == 1 && messages[0].Contains("Sperre"), "Sperr-Meldung erwartet");
        lock (messages) messages.Clear();
        sw.Restart();
        Check(!Program.WaitUntilReady(10000, 0), "WaitUntilReady sollte false liefern");
        Check(sw.ElapsedMilliseconds <= 1300, "Wartezeit 0: nur eine Health-Prüfung erwartet");
        Check(MessageCount() == 1 && messages[0].Contains("Sperre"), "Sperr-Meldung erwartet");
    }

    static void FirstStartTimeoutFromVenv()
    {
        WithBackendDir(dir =>
        {
            PointAtClosedPort();
            UseFake("ping", "-n 2 127.0.0.1");
            Check(Program.StartBackend() && Program.readyMs == 300000, "ohne .venv: 5 min erwartet");
            Program.backendProcess.WaitForExit();
            Directory.CreateDirectory(Path.Combine(dir, ".venv"));
            Check(Program.StartBackend() && Program.readyMs == 60000, "mit .venv: 60 s erwartet");
            Program.backendProcess.WaitForExit();
        });
    }

    static void FirstStartReady()
    {
        WithBackendDir(dir =>
        {
            int port = FreePort();
            Program.baseUrl = "http://127.0.0.1:" + port + "/api/";
            UseFake("ping", "-n 4 127.0.0.1");
            Check(Program.StartBackend() && Program.readyMs == 300000, "Erststart erwartet");
            FakeBackend late = null;
            var t = new Thread(() => { Thread.Sleep(1500); late = new FakeBackend(port); });
            t.Start();
            try
            {
                Check(Program.WaitUntilReady(), "WaitUntilReady sollte true liefern");
                Check(MessageCount() == 0, "keine Meldung erwartet");
            }
            finally
            {
                t.Join();
                if (late != null) late.Dispose();
                Program.backendProcess.WaitForExit();
            }
        });
    }

    // Echte 5 min abzuwarten lohnt nicht: Das Zeitlimit wird nach dem Erststart-Nachweis verkürzt;
    // geprüft wird, dass der Standardpfad readyMs nutzt und danach scheitert.
    static void FirstStartTimeout()
    {
        WithBackendDir(dir =>
        {
            PointAtClosedPort();
            UseFake("ping", "-n 6 127.0.0.1");
            Check(Program.StartBackend() && Program.readyMs == 300000, "Erststart erwartet");
            Program.readyMs = 2000;
            Check(!Program.WaitUntilReady(), "WaitUntilReady sollte false liefern");
            Check(MessageCount() == 1 && messages[0].Contains("antwortet seit"), "Zeitlimit-Meldung erwartet");
            Program.backendProcess.WaitForExit();
        });
    }

    static void OpenFailsWithoutBrowser()
    {
        int browsed = 0;
        Program.Browse = u => browsed++;
        PointAtClosedPort();
        UseFakeProcess("/c exit 1");
        Check(!Program.Open(), "Open sollte false liefern");
        Check(browsed == 0, "kein Browser nach Fehlstart");
        Check(MessageCount() == 1, "eine Meldung erwartet");
    }

    static void OpenReadyBrowsesOnce()
    {
        int browsed = 0;
        Program.Browse = u => browsed++;
        using (var server = new FakeBackend())
        {
            Check(Program.Open(), "Open sollte true liefern");
            Check(browsed == 1 && MessageCount() == 0, "Browser genau einmal, keine Meldung");
        }
    }

    static void NoSecondProcessWhileFirstAlive()
    {
        PointAtClosedPort();
        UseFake("ping", "-n 3 127.0.0.1");
        Check(Program.StartBackend(), "erster Start");
        var first = Program.backendProcess;
        Check(Program.StartBackend(), "zweiter Start");
        Check(ReferenceEquals(first, Program.backendProcess), "es darf kein zweiter Prozess entstehen");
        first.WaitForExit();
        Check(Program.StartBackend(), "Start nach Ende");
        Check(!ReferenceEquals(first, Program.backendProcess), "nach Ende darf neu gestartet werden");
        Program.backendProcess.WaitForExit();
    }

    static void FailFromPoolThread()
    {
        PointAtClosedPort();
        UseFakeProcess("/c exit 3");
        bool onPool = false, result = true;
        var done = new ManualResetEvent(false);
        Action<string> original = Program.Fail;
        Program.Fail = m => { onPool = Thread.CurrentThread.IsThreadPoolThread; original(m); };
        try
        {
            ThreadPool.QueueUserWorkItem(delegate { result = Program.EnsureBackend(10000, 1000); done.Set(); });
            Check(done.WaitOne(15000), "Pool-Thread hängt");
            Check(!result && onPool && MessageCount() == 1, "Meldung im Pool-Thread erwartet");
        }
        finally
        {
            Program.Fail = original;
        }
    }

    // ---- Hilfen ----

    // Eigener leerer Backend-Ordner (ohne .venv) im Temp-Verzeichnis, danach wieder entfernt.
    static void WithBackendDir(Action<string> test)
    {
        string old = Program.backend;
        string dir = Path.Combine(Path.GetTempPath(), "aicc-launcher-test-" + Guid.NewGuid().ToString("N"));
        Directory.CreateDirectory(dir);
        Program.backend = dir;
        try { test(dir); }
        finally
        {
            Program.backend = old;
            Program.readyMs = 60000;
            try { Directory.Delete(dir, true); } catch (IOException) { }
        }
    }

    static void UseFakeProcess(string cmdArgs)
    {
        UseFake("cmd.exe", cmdArgs);
    }

    static void UseFake(string exe, string args)
    {
        Program.uv = exe;
        Program.desktopArgs = args;
    }

    static void PointAtClosedPort()
    {
        Program.baseUrl = "http://127.0.0.1:" + FreePort() + "/api/";
    }

    static int FreePort()
    {
        var l = new TcpListener(IPAddress.Loopback, 0);
        l.Start();
        int port = ((IPEndPoint)l.LocalEndpoint).Port;
        l.Stop();
        if (port == 8765) throw new Exception("Port 8765 ist dem echten Backend vorbehalten");
        return port;
    }

    // Antwortet auf jede Anfrage mit 200 OK – mehr prüft IsRunning() nicht.
    sealed class FakeBackend : IDisposable
    {
        readonly TcpListener listener;

        public FakeBackend() : this(FreePort()) { }

        public FakeBackend(int port)
        {
            listener = new TcpListener(IPAddress.Loopback, port);
            listener.Start();
            Program.baseUrl = "http://127.0.0.1:" + port + "/api/";
            new Thread(Serve) { IsBackground = true }.Start();
        }

        void Serve()
        {
            try
            {
                while (true)
                {
                    using (var client = listener.AcceptTcpClient())
                    using (var stream = client.GetStream())
                    {
                        var buffer = new byte[4096];
                        stream.Read(buffer, 0, buffer.Length);
                        var reply = Encoding.ASCII.GetBytes("HTTP/1.1 200 OK\r\nContent-Length: 0\r\nConnection: close\r\n\r\n");
                        stream.Write(reply, 0, reply.Length);
                    }
                }
            }
            catch (SocketException) { }
            catch (ObjectDisposedException) { }
            catch (InvalidOperationException) { }
        }

        public void Dispose()
        {
            listener.Stop();
        }
    }
}
