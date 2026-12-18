using System.Diagnostics;
using CURATEnasty.Core.Models;

namespace CURATEnasty.Core.Services;

public sealed class PostSetupRunner
{
    public async Task RunAsync(Mo2Instance instance, PostSetupStep step, CancellationToken cancellationToken = default)
    {
        foreach (var action in step.Applications)
        {
            var path = Mo2Instance.ResolveUnder(instance.RootPath, action.Path);
            if (!File.Exists(path))
                throw new FileNotFoundException($"Application for setup step '{step.Title}' was not found.", path);
            using var process = Process.Start(new ProcessStartInfo(path, action.Arguments)
            {
                WorkingDirectory = Path.GetDirectoryName(path)!,
                UseShellExecute = false
            }) ?? throw new InvalidOperationException($"Could not start {Path.GetFileName(path)}.");
            if (action.WaitForExit)
                await process.WaitForExitAsync(cancellationToken);
        }
    }
}
