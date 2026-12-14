// DLife-Setup.exe – Einstieg der Installation (E41).
// Enthält das komplette Paket (Python-Laufzeit + Programm) als eingebettete ZIP-Ressource. Ablauf:
//   1. Paket in einen frischen Ordner unter %TEMP% entpacken (Fortschrittsfenster),
//   2. den Installationsassistenten von DLife starten (python\pythonw.exe programm\src\installation\assistent.py),
//   3. nach dessen Ende den Temp-Ordner wieder entfernen.
// Es wird nichts aus dem Internet geladen und nichts ohne Klick im Assistenten installiert.
using System;
using System.Diagnostics;
using System.Drawing;
using System.IO;
using System.IO.Compression;
using System.Reflection;
using System.Threading;
using System.Windows.Forms;

[assembly: AssemblyTitle("DLife-Setup")]
[assembly: AssemblyProduct("DLife")]
[assembly: AssemblyDescription("Installation von DLife")]
[assembly: AssemblyCompany("DLife")]
[assembly: AssemblyVersion(DLifeVersion.Nummer)]
[assembly: AssemblyFileVersion(DLifeVersion.Nummer)]

static partial class DLifeVersion { }

static class DLifeSetup
{
    const string Ressource = "dlife_paket.zip";

    [STAThread]
    static int Main(string[] argumente)
    {
        Application.EnableVisualStyles();
        string temp = Path.Combine(Path.GetTempPath(), "DLife-Setup-" + Guid.NewGuid().ToString("N"));
        int ergebnis = 1;
        try
        {
            if (!Entpacken(temp))
                return 1;
            string python = Path.Combine(temp, "python", "pythonw.exe");
            string assistent = Path.Combine(temp, "programm", "src", "installation", "assistent.py");
            var start = new ProcessStartInfo(python, "\"" + assistent + "\" --quelle \"" + temp + "\"")
            {
                UseShellExecute = false,
                WorkingDirectory = Path.Combine(temp, "programm"),
            };
            start.EnvironmentVariables["PYTHONNOUSERSITE"] = "1";
            start.EnvironmentVariables["PYTHONUTF8"] = "1";
            start.EnvironmentVariables["PYTHONDONTWRITEBYTECODE"] = "1";
            start.EnvironmentVariables.Remove("PYTHONHOME");
            start.EnvironmentVariables.Remove("PYTHONPATH");
            using (var prozess = Process.Start(start))
            {
                prozess.WaitForExit();
                ergebnis = prozess.ExitCode;
            }
        }
        catch (Exception fehler)
        {
            MessageBox.Show("Die Installation konnte nicht gestartet werden:\n" + fehler.Message,
                            "DLife-Setup", MessageBoxButtons.OK, MessageBoxIcon.Error);
        }
        finally
        {
            for (int versuch = 0; versuch < 5 && Directory.Exists(temp); versuch++)
            {
                try { Directory.Delete(temp, true); }
                catch (Exception) { Thread.Sleep(600); }
            }
        }
        return ergebnis;
    }

    static bool Entpacken(string ziel)
    {
        var fenster = new Form
        {
            Text = "DLife-Setup",
            Width = 420,
            Height = 150,
            FormBorderStyle = FormBorderStyle.FixedDialog,
            StartPosition = FormStartPosition.CenterScreen,
            MaximizeBox = false,
            MinimizeBox = false,
            Icon = Icon.ExtractAssociatedIcon(Assembly.GetExecutingAssembly().Location),
        };
        var text = new Label { Text = "DLife-Setup wird vorbereitet …", Left = 20, Top = 18, Width = 370 };
        var balken = new ProgressBar { Left = 20, Top = 50, Width = 365, Height = 20, Minimum = 0, Maximum = 1000 };
        fenster.Controls.Add(text);
        fenster.Controls.Add(balken);
        Exception problem = null;
        var arbeit = new Thread(() =>
        {
            try
            {
                Directory.CreateDirectory(ziel);
                using (var strom = Assembly.GetExecutingAssembly().GetManifestResourceStream(Ressource))
                using (var archiv = new ZipArchive(strom, ZipArchiveMode.Read))
                {
                    int gesamt = archiv.Entries.Count, fertig = 0;
                    string wurzel = Path.GetFullPath(ziel) + Path.DirectorySeparatorChar;
                    foreach (var eintrag in archiv.Entries)
                    {
                        string pfad = Path.GetFullPath(Path.Combine(ziel, eintrag.FullName));
                        if (!pfad.StartsWith(wurzel, StringComparison.OrdinalIgnoreCase))
                            throw new InvalidDataException("Ungültiger Pfad im Paket: " + eintrag.FullName);
                        if (eintrag.FullName.EndsWith("/"))
                            Directory.CreateDirectory(pfad);
                        else
                        {
                            Directory.CreateDirectory(Path.GetDirectoryName(pfad));
                            eintrag.ExtractToFile(pfad, true);
                        }
                        fertig++;
                        if (fertig % 40 == 0 || fertig == gesamt)
                        {
                            int stand = (int)(1000L * fertig / gesamt);
                            fenster.BeginInvoke((Action)(() => balken.Value = stand));
                        }
                    }
                }
            }
            catch (Exception fehler)
            {
                problem = fehler;
            }
            fenster.BeginInvoke((Action)(() => fenster.Close()));
        });
        fenster.Shown += (s, e) => arbeit.Start();
        Application.Run(fenster);
        arbeit.Join();
        if (problem != null)
        {
            MessageBox.Show("Das Installationspaket konnte nicht entpackt werden:\n" + problem.Message +
                            "\n\nIst genug Speicherplatz frei? Bitte DLife-Setup erneut herunterladen bzw. kopieren.",
                            "DLife-Setup", MessageBoxButtons.OK, MessageBoxIcon.Error);
            return false;
        }
        return true;
    }
}
