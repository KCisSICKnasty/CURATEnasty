using System.Diagnostics;
using System.Text.Json;
using CURATEnasty.Core.Models;

namespace CURATEnasty.Core.Services;

public sealed class InstanceSafety
{
    public IReadOnlyList<string> Check(Mo2Instance instance, IEnumerable<MoveFileAction> moves)
    {
        var issues = new List<string>();
        if (IsMo2Running(instance.RootPath))
            issues.Add("Close Mod Organizer before applying changes.");

        var rootBuilderData = Path.Combine(instance.PluginDataPath, "RootBuilder");
        if (Directory.Exists(rootBuilderData) && Directory.EnumerateFiles(rootBuilderData, "BuildData.json", SearchOption.AllDirectories).Any())
            issues.Add("Root Builder build data exists. Clear Root Builder in MO2 before changing game files.");

        var tracked = ReadCurationClubPaths(instance.RootPath);
        foreach (var action in moves)
        {
            var source = instance.ResolveEndpoint(action.Source);
            var destination = instance.ResolveEndpoint(action.Destination);
            if (tracked.Contains(Normalize(source)) || tracked.Contains(Normalize(destination)))
                issues.Add($"A file move touches a file tracked by Curation Club: {Path.GetFileName(source)}.");
        }
        return issues;
    }

    private static bool IsMo2Running(string instanceRoot)
    {
        foreach (var process in Process.GetProcessesByName("ModOrganizer"))
        {
            try
            {
                if (process.MainModule?.FileName is { } path
                    && Path.GetFullPath(path).StartsWith(Path.GetFullPath(instanceRoot).TrimEnd(Path.DirectorySeparatorChar) + Path.DirectorySeparatorChar, StringComparison.OrdinalIgnoreCase))
                    return true;
            }
            catch (Exception ex) when (ex is InvalidOperationException or System.ComponentModel.Win32Exception)
            {
                return true;
            }
            finally
            {
                process.Dispose();
            }
        }
        return false;
    }

    private static HashSet<string> ReadCurationClubPaths(string instanceRoot)
    {
        var tracked = new HashSet<string>(StringComparer.OrdinalIgnoreCase);
        var path = Path.Combine(instanceRoot, "CurationClub", "curation_state.json");
        if (!File.Exists(path))
            return tracked;
        using var doc = JsonDocument.Parse(File.ReadAllText(path));
        Walk(doc.RootElement, tracked);
        return tracked;
    }

    private static void Walk(JsonElement element, ISet<string> tracked, string? property = null)
    {
        if (element.ValueKind == JsonValueKind.Object)
        {
            foreach (var child in element.EnumerateObject())
                Walk(child.Value, tracked, child.Name);
        }
        else if (element.ValueKind == JsonValueKind.Array)
        {
            foreach (var child in element.EnumerateArray())
                Walk(child, tracked, property);
        }
        else if (element.ValueKind == JsonValueKind.String
            && property is "sourceFiles" or "destFiles"
            && Path.IsPathRooted(element.GetString()))
        {
            tracked.Add(Normalize(element.GetString()!));
        }
    }

    private static string Normalize(string path) => Path.GetFullPath(path).TrimEnd(Path.DirectorySeparatorChar, Path.AltDirectorySeparatorChar);
}
