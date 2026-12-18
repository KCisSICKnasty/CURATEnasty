using CURATEnasty.Core.Models;

namespace CURATEnasty.Core.Services;

public sealed class CreationDetector
{
    private static readonly HashSet<string> PluginExtensions = new(StringComparer.OrdinalIgnoreCase)
    {
        ".esl", ".esm", ".esp"
    };

    private static readonly HashSet<string> ArchiveExtensions = new(StringComparer.OrdinalIgnoreCase)
    {
        ".ba2", ".bsa"
    };

    public CreationDetectionResult Scan(IEnumerable<string> roots, IEnumerable<string>? expectedFiles = null, IEnumerable<string>? excludedPaths = null)
    {
        var found = new HashSet<string>(StringComparer.OrdinalIgnoreCase);
        var excluded = (excludedPaths ?? []).Where(Directory.Exists).Select(Path.GetFullPath).ToArray();
        foreach (var root in roots.Where(Directory.Exists))
        {
            foreach (var file in Directory.EnumerateFiles(root, "cc*", SearchOption.AllDirectories))
            {
                var fullPath = Path.GetFullPath(file);
                if (excluded.Any(path => fullPath.StartsWith(path.TrimEnd(Path.DirectorySeparatorChar) + Path.DirectorySeparatorChar, StringComparison.OrdinalIgnoreCase)))
                    continue;
                var name = Path.GetFileName(file);
                if (IsCreationFile(name))
                    found.Add(name);
            }
        }
        var expected = (expectedFiles ?? []).Distinct(StringComparer.OrdinalIgnoreCase).ToArray();
        var missing = expected.Where(name => !found.Contains(Path.GetFileName(name))).ToArray();
        return new CreationDetectionResult(
            found.Count(name => PluginExtensions.Contains(Path.GetExtension(name))),
            found.Count(name => ArchiveExtensions.Contains(Path.GetExtension(name))),
            missing,
            found.Order(StringComparer.OrdinalIgnoreCase).ToArray());
    }

    public CreationDetectionResult ScanFallout4(Mo2Instance instance, IEnumerable<string>? excludedPaths = null)
    {
        var cccPath = Path.Combine(instance.GamePath, "Fallout4.ccc");
        IEnumerable<string> expected = File.Exists(cccPath)
            ? File.ReadLines(cccPath).Select(line => line.Trim()).Where(line => line.Length > 0)
            : [];
        var roots = new List<string> { instance.GameDataPath, instance.OverwritePath };
        var modListPath = Path.Combine(instance.ProfilePath(instance.ProfileName), "modlist.txt");
        if (File.Exists(modListPath))
            foreach (var line in File.ReadLines(modListPath).Where(line => line.StartsWith('+')))
            {
                var name = line[1..].Trim();
                if (name.Length > 0)
                    roots.Add(Mo2Instance.ResolveUnder(instance.ModsPath, name));
            }
        return Scan(roots, expected, excludedPaths);
    }

    public static bool IsCreationFile(string name)
    {
        return name.StartsWith("cc", StringComparison.OrdinalIgnoreCase)
            && (PluginExtensions.Contains(Path.GetExtension(name)) || ArchiveExtensions.Contains(Path.GetExtension(name)));
    }
}
