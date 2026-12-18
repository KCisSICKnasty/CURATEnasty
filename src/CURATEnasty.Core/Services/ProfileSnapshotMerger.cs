using CURATEnasty.Core.Models;

namespace CURATEnasty.Core.Services;

public sealed class ProfileSnapshotMerger
{
    public ProfileSnapshot MergeRetainedMods(Mo2Instance instance, ProfileSnapshot target, ProfileSnapshot? previous)
    {
        var modList = target.ModList.ToList();
        var targetMods = ModNames(modList);
        var previousModLines = previous?.ModList ?? [];
        var previousModState = previousModLines.Where(IsModState).ToDictionary(ModName, line => line[0], StringComparer.OrdinalIgnoreCase);
        var retainedMods = Directory.Exists(instance.ModsPath)
            ? Directory.EnumerateDirectories(instance.ModsPath)
                .Select(Path.GetFileName)
                .Where(name => !string.IsNullOrWhiteSpace(name) && name.Contains("[NoDelete]", StringComparison.OrdinalIgnoreCase))
                .Cast<string>()
                .ToHashSet(StringComparer.OrdinalIgnoreCase)
            : new HashSet<string>(StringComparer.OrdinalIgnoreCase);
        var preserved = retainedMods.Where(name => !targetMods.Contains(name)).Order(StringComparer.OrdinalIgnoreCase).ToArray();
        foreach (var modName in preserved)
        {
            var line = $"{previousModState.GetValueOrDefault(modName, '-')}" + modName;
            InsertNearPriorNeighbors(modList, line, previousModLines, ModName);
        }

        var retainedPluginNames = retainedMods.SelectMany(modName => PluginFiles(Mo2Instance.ResolveUnder(instance.ModsPath, modName)))
            .ToHashSet(StringComparer.OrdinalIgnoreCase);
        var plugins = target.Plugins.ToList();
        var existingPluginNames = PluginAuthoringNames(plugins);
        if (previous is not null)
        {
            foreach (var line in previous.Plugins.Where(line => retainedPluginNames.Contains(PluginName(line))))
                if (existingPluginNames.Add(PluginName(line)))
                    plugins.Add(line);
        }
        var loadOrder = target.LoadOrder.ToList();
        var targetOrderNames = new HashSet<string>(loadOrder.Select(PluginName), StringComparer.OrdinalIgnoreCase);
        if (previous is not null)
            foreach (var line in previous.LoadOrder.Where(line => retainedPluginNames.Contains(PluginName(line))))
                if (targetOrderNames.Add(PluginName(line)))
                    InsertNearPriorNeighbors(loadOrder, line, previous.LoadOrder, PluginName);

        return new ProfileSnapshot { ModList = modList, Plugins = plugins, LoadOrder = loadOrder };
    }

    private static IEnumerable<string> PluginFiles(string folder)
    {
        if (!Directory.Exists(folder))
            return [];
        return Directory.EnumerateFiles(folder, "*", SearchOption.TopDirectoryOnly)
            .Where(path => Path.GetExtension(path) is var extension
                && (extension.Equals(".esp", StringComparison.OrdinalIgnoreCase)
                    || extension.Equals(".esl", StringComparison.OrdinalIgnoreCase)
                    || extension.Equals(".esm", StringComparison.OrdinalIgnoreCase)))
            .Select(path => Path.GetFileName(path)!);
    }

    private static void InsertNearPriorNeighbors(List<string> target, string value, IReadOnlyList<string> previous, Func<string, string> keySelector)
    {
        var key = keySelector(value);
        for (var index = 0; index < previous.Count; index++)
        {
            if (!keySelector(previous[index]).Equals(key, StringComparison.OrdinalIgnoreCase))
                continue;
            for (var next = index + 1; next < previous.Count; next++)
            {
                var anchor = keySelector(previous[next]);
                var targetIndex = target.FindIndex(line => keySelector(line).Equals(anchor, StringComparison.OrdinalIgnoreCase));
                if (targetIndex >= 0)
                {
                    target.Insert(targetIndex, value);
                    return;
                }
            }
            for (var prior = index - 1; prior >= 0; prior--)
            {
                var anchor = keySelector(previous[prior]);
                var targetIndex = target.FindLastIndex(line => keySelector(line).Equals(anchor, StringComparison.OrdinalIgnoreCase));
                if (targetIndex >= 0)
                {
                    target.Insert(targetIndex + 1, value);
                    return;
                }
            }
            break;
        }
        target.Add(value);
    }

    private static HashSet<string> ModNames(IEnumerable<string> lines) => lines.Where(IsModState).Select(ModName).ToHashSet(StringComparer.OrdinalIgnoreCase);
    private static bool IsModState(string line) => line.Length > 1 && line[0] is '+' or '-';
    private static string ModName(string line) => IsModState(line) ? line[1..].Trim() : line.Trim();
    private static string PluginName(string line) => Path.GetFileName(line.TrimStart('*').Trim());
    private static HashSet<string> PluginAuthoringNames(IEnumerable<string> lines) => lines.Select(PluginName).ToHashSet(StringComparer.OrdinalIgnoreCase);
}
