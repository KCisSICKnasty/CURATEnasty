using System.Windows;

namespace CURATEnasty.Gui;

public partial class App : Application
{
    private void App_OnStartup(object sender, StartupEventArgs e)
    {
        var instanceRoot = e.Args.FirstOrDefault(argument => !argument.StartsWith("--", StringComparison.Ordinal));
        var hookIndex = Array.FindIndex(e.Args, argument => argument.Equals("--hook-pid", StringComparison.OrdinalIgnoreCase));
        var hookPid = hookIndex >= 0 && hookIndex + 1 < e.Args.Length && int.TryParse(e.Args[hookIndex + 1], out var pid) ? pid : (int?)null;
        var window = new MainWindow(instanceRoot, hookPid);
        MainWindow = window;
        window.Show();
    }
}
