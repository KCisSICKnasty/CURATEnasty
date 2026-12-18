using System.Text.Json;
using CURATEnasty.Core.Models;

namespace CURATEnasty.Core.Services;

public sealed class ProfileSyncBridge
{
    public IReadOnlyList<string> FindGroupFiles(Mo2Instance instance, string profileName, ProfileSnapshot snapshot)
    {
        var syncRoot = Path.Combine(instance.PluginDataPath, "ProfileSync");
        if (!Directory.Exists(syncRoot))
            return [];
        var changed = new List<string>();
        foreach (var settings in Directory.EnumerateFiles(syncRoot, "SyncGroups.json", SearchOption.AllDirectories))
        {
            using var document = JsonDocument.Parse(File.ReadAllText(settings));
            foreach (var group in document.RootElement.EnumerateObject())
            {
                var data = group.Value;
                if (!GetStringArray(data, "Profiles").Contains(profileName, StringComparer.OrdinalIgnoreCase))
                    continue;
                var groupDir = Path.Combine(Path.GetDirectoryName(settings)!, group.Name);
                var groupFile = Path.Combine(groupDir, group.Name + ".txt");
                WriteLinesIfDifferent(groupFile, snapshot.ModList.Select(StripModState));
                changed.Add(groupFile);
                if (!data.TryGetProperty("StateGroups", out var states) || states.ValueKind != JsonValueKind.Object)
                    continue;
                foreach (var state in states.EnumerateObject())
                {
                    if (!GetStringArray(state.Value, "Profiles").Contains(profileName, StringComparer.OrdinalIgnoreCase))
                        continue;
                    var stateFile = Path.Combine(groupDir, $"{group.Name}_{state.Name}.txt");
                    WriteLinesIfDifferent(stateFile, snapshot.ModList);
                    changed.Add(stateFile);
                }
            }
        }
        return changed;
    }

    private static IEnumerable<string> GetStringArray(JsonElement element, string name)
    {
        if (!TryGetPropertyIgnoreCase(element, name, out var array) || array.ValueKind != JsonValueKind.Array)
            return [];
        return array.EnumerateArray().Where(value => value.ValueKind == JsonValueKind.String).Select(value => value.GetString()!);
    }

    private static bool TryGetPropertyIgnoreCase(JsonElement element, string name, out JsonElement value)
    {
        if (element.ValueKind == JsonValueKind.Object)
            foreach (var property in element.EnumerateObject())
                if (property.Name.Equals(name, StringComparison.OrdinalIgnoreCase))
                {
                    value = property.Value;
                    return true;
                }
        value = default;
        return false;
    }

    private static string StripModState(string line) => line.Length > 0 && line[0] is '+' or '-' ? line[1..] : line;

    private static void WriteLinesIfDifferent(string path, IEnumerable<string> lines)
    {
        Directory.CreateDirectory(Path.GetDirectoryName(path)!);
        var values = lines.ToArray();
        if (File.Exists(path) && File.ReadAllLines(path).SequenceEqual(values, StringComparer.Ordinal))
            return;
        File.WriteAllLines(path, values);
    }
}
