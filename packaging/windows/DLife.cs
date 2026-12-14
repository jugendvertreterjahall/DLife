// DLife.exe – Starter für die installierte und die tragbare Fassung (E41).
// Startet DLife ohne Konsolenfenster: python\pythonw.exe programm\launcher.py (Systemprüfung → Anmeldung → App).
// Gebaut mit dem C#-Compiler von .NET Framework 4 (Teil von Windows) durch packaging\installer_bauen.py.
using System;
using System.Diagnostics;
using System.IO;
using System.Reflection;
using System.Windows.Forms;

[assembly: AssemblyTitle("DLife")]
[assembly: AssemblyProduct("DLife")]
[assembly: AssemblyDescription("DLife – Dive in your Life")]
[assembly: AssemblyCompany("DLife")]
[assembly: AssemblyVersion(DLifeVersion.Nummer)]
[assembly: AssemblyFileVersion(DLifeVersion.Nummer)]

static partial class DLifeVersion { }

static class DLifeStarter
{
    [STAThread]
    static int Main(string[] argumente)
    {
        string basis = AppDomain.CurrentDomain.BaseDirectory;
        string python = Path.Combine(basis, "python", "pythonw.exe");
        string programm = Path.Combine(basis, "programm");
        string starter = Path.Combine(programm, "launcher.py");
        if (!File.Exists(python) || !File.Exists(starter))
        {
            MessageBox.Show(
                "DLife ist unvollständig: Es fehlen Teile im Ordner\n" + basis + "\n\n" +
                "Bitte DLife neu installieren (bzw. das tragbare Paket neu kopieren). Deine Daten bleiben dabei erhalten.",
                "DLife kann nicht starten", MessageBoxButtons.OK, MessageBoxIcon.Error);
            return 2;
        }
        var start = new ProcessStartInfo(python, "\"" + starter + "\"")
        {
            UseShellExecute = false,
            WorkingDirectory = programm,
        };
        // Wie in „DLife starten.bat“: nur die mitgelieferte Laufzeit, keine fremden Python-Einstellungen.
        start.EnvironmentVariables["PYTHONNOUSERSITE"] = "1";
        start.EnvironmentVariables["PYTHONUTF8"] = "1";
        start.EnvironmentVariables.Remove("PYTHONHOME");
        start.EnvironmentVariables.Remove("PYTHONPATH");
        try
        {
            Process.Start(start);
            return 0;
        }
        catch (Exception fehler)
        {
            MessageBox.Show("DLife konnte nicht gestartet werden:\n" + fehler.Message +
                            "\n\nFür Details „DLife (mit Fehlerausgabe)“ im Startmenü bzw. im Programmordner verwenden.",
                            "DLife", MessageBoxButtons.OK, MessageBoxIcon.Error);
            return 1;
        }
    }
}
