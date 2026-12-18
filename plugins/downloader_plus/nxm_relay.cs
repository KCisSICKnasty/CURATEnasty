using System;
using System.Diagnostics;
using System.IO;
using System.Net.Sockets;
using System.Text;
using System.Text.RegularExpressions;

namespace DownloaderPlusRelay
{
    internal static class Program
    {
        private static readonly Regex NxmDownloadRegex = new Regex(
            @"^nxm://[^/\s]+/mods/\d+/files/\d+",
            RegexOptions.IgnoreCase | RegexOptions.Compiled
        );

        private static readonly Regex ModlDownloadRegex = new Regex(
            @"^modl://",
            RegexOptions.IgnoreCase | RegexOptions.Compiled
        );

        [STAThread]
        private static int Main(string[] args)
        {
            string url = FindDownloadUrl(args);
            if (string.IsNullOrEmpty(url))
            {
                return 0;
            }

            string exeDir = Path.GetDirectoryName(typeof(Program).Assembly.Location) ?? "";
            string mo2Fallback = Path.GetFullPath(Path.Combine(exeDir, "..", "..", "ModOrganizer.exe"));
            string ipcFile = Path.Combine(exeDir, ".nxm_ipc.txt");

            bool isNxm = NxmDownloadRegex.IsMatch(url);
            bool isModl = ModlDownloadRegex.IsMatch(url);

            // Forward standard Nexus or MODL links directly to Downloader+ IPC when active.
            if ((isNxm || isModl) && TryForwardToPlugin(ipcFile, url))
            {
                return 0;
            }

            if (isModl)
            {
                LaunchModlFallback(exeDir, url);
            }
            else
            {
                LaunchMo2Fallback(ipcFile, mo2Fallback, url);
            }
            return 0;
        }

        private static string FindDownloadUrl(string[] args)
        {
            if (args == null)
            {
                return "";
            }

            foreach (string raw in args)
            {
                if (string.IsNullOrWhiteSpace(raw))
                {
                    continue;
                }
                string trimmed = raw.Trim();
                int idxNxm = trimmed.IndexOf("nxm://", StringComparison.OrdinalIgnoreCase);
                if (idxNxm >= 0)
                {
                    return trimmed.Substring(idxNxm);
                }
                int idxModl = trimmed.IndexOf("modl://", StringComparison.OrdinalIgnoreCase);
                if (idxModl >= 0)
                {
                    return trimmed.Substring(idxModl);
                }
            }
            return "";
        }

        private static bool TryForwardToPlugin(string ipcFile, string nxmUrl)
        {
            try
            {
                if (!File.Exists(ipcFile))
                {
                    return false;
                }

                int port = 0;
                int pid = 0;
                string token = "";

                foreach (string line in File.ReadAllLines(ipcFile, Encoding.UTF8))
                {
                    int eq = line.IndexOf('=');
                    if (eq <= 0)
                    {
                        continue;
                    }
                    string k = line.Substring(0, eq).Trim().ToLowerInvariant();
                    string v = line.Substring(eq + 1).Trim();
                    if (k == "port")
                    {
                        int.TryParse(v, out port);
                    }
                    else if (k == "pid")
                    {
                        int.TryParse(v, out pid);
                    }
                    else if (k == "token")
                    {
                        token = v;
                    }
                }

                if (port <= 0 || pid <= 0 || string.IsNullOrEmpty(token))
                {
                    return false;
                }

                try
                {
                    using (Process p = Process.GetProcessById(pid))
                    {
                        if (p.HasExited)
                        {
                            return false;
                        }
                    }
                }
                catch
                {
                    return false;
                }

                using (var client = new TcpClient())
                {
                    IAsyncResult ar = client.BeginConnect("127.0.0.1", port, null, null);
                    if (!ar.AsyncWaitHandle.WaitOne(1200, false))
                    {
                        return false;
                    }
                    client.EndConnect(ar);
                    client.ReceiveTimeout = 2000;
                    client.SendTimeout = 2000;

                    using (NetworkStream ns = client.GetStream())
                    {
                        byte[] payload = Encoding.UTF8.GetBytes(token + " " + nxmUrl + "\n");
                        ns.Write(payload, 0, payload.Length);
                        ns.Flush();

                        using (var reader = new StreamReader(ns, Encoding.UTF8))
                        {
                            string reply = reader.ReadLine();
                            return string.Equals(reply, "OK", StringComparison.Ordinal);
                        }
                    }
                }
            }
            catch
            {
                return false;
            }
        }

        private static void LaunchMo2Fallback(string ipcFile, string defaultMo2Exe, string nxmUrl)
        {
            string mo2Exe = defaultMo2Exe;
            try
            {
                if (File.Exists(ipcFile))
                {
                    foreach (string line in File.ReadAllLines(ipcFile, Encoding.UTF8))
                    {
                        if (line.StartsWith("mo2=", StringComparison.OrdinalIgnoreCase))
                        {
                            string candidate = line.Substring(4).Trim();
                            if (!string.IsNullOrEmpty(candidate) && File.Exists(candidate))
                            {
                                mo2Exe = candidate;
                            }
                            break;
                        }
                    }
                }
            }
            catch
            {
            }

            if (!File.Exists(mo2Exe))
            {
                return;
            }

            try
            {
                var psi = new ProcessStartInfo
                {
                    FileName = mo2Exe,
                    Arguments = "\"" + nxmUrl.Replace("\"", "") + "\"",
                    UseShellExecute = false,
                    WorkingDirectory = Path.GetDirectoryName(mo2Exe) ?? ""
                };
                Process.Start(psi);
            }
            catch
            {
            }
        }

        private static void LaunchModlFallback(string exeDir, string modlUrl)
        {
            string rootDir = Path.GetFullPath(Path.Combine(exeDir, "..", ".."));
            string modlHandler = Path.Combine(rootDir, "modlhandler.exe");
            if (File.Exists(modlHandler))
            {
                try
                {
                    var psi = new ProcessStartInfo
                    {
                        FileName = modlHandler,
                        Arguments = "\"" + modlUrl.Replace("\"", "") + "\"",
                        UseShellExecute = true,
                        WorkingDirectory = rootDir
                    };
                    Process.Start(psi);
                    return;
                }
                catch
                {
                }
            }

            string mo2Exe = Path.Combine(rootDir, "ModOrganizer.exe");
            LaunchMo2Fallback("", mo2Exe, modlUrl);
        }
    }
}

