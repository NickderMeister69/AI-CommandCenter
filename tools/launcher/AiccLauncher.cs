// Starter für das AI Command Center (C# 5, kompiliert mit dem csc.exe von .NET Framework 4.x –
// auf jedem Windows 10/11 vorhanden). Baut nichts selbst, sondern startet:
//   uv run --frozen python -m aicc desktop [Argumente]
// im Ordner "backend" neben der .exe, ohne Konsolenfenster. Das Backend öffnet dann das App-Fenster
// auf dem gewünschten Monitor (Standard: links). Läuft es schon, wird nur das Fenster geöffnet.
using System;
using System.Diagnostics;
using System.IO;
using System.Reflection;
using System.Text;
using System.Windows.Forms;

[assembly: AssemblyTitle("AI Command Center")]
[assembly: AssemblyProduct("AI Command Center")]
[assembly: AssemblyVersion("0.11.0.0")]

static class Program
{
    [STAThread]
    static int Main(string[] args)
    {
        string root = AppDomain.CurrentDomain.BaseDirectory;
        string backend = Path.Combine(root, "backend");
        if (!File.Exists(Path.Combine(backend, "pyproject.toml")))
        {
            Fail("Der Ordner \"backend\" wurde neben der .exe nicht gefunden:\n" + root +
                 "\n\nDie .exe muss im Projektordner des AI Command Centers liegen.");
            return 1;
        }
        string uv = FindUv();
        if (uv == null)
        {
            Fail("uv wurde nicht gefunden.\n\nBitte einmal im Projektordner ausführen:\n" +
                 "powershell -ExecutionPolicy Bypass -File .\\scripts\\setup.ps1 -InstallMissing");
            return 1;
        }
        var arguments = new StringBuilder("run --frozen python -m aicc desktop");
        foreach (string a in args)
        {
            arguments.Append(' ').Append(Quote(a));
        }
        var psi = new ProcessStartInfo(uv, arguments.ToString());
        psi.WorkingDirectory = backend;
        psi.UseShellExecute = false;
        psi.CreateNoWindow = true;
        try
        {
            Process.Start(psi);
        }
        catch (Exception ex)
        {
            Fail("Start fehlgeschlagen: " + ex.Message);
            return 1;
        }
        return 0;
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

    static void Fail(string message)
    {
        MessageBox.Show(message, "AI Command Center", MessageBoxButtons.OK, MessageBoxIcon.Error);
    }
}
