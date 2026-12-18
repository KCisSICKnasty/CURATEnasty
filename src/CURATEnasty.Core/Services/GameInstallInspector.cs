using System.Diagnostics;
using System.Security.Cryptography;
using CURATEnasty.Core.Models;

namespace CURATEnasty.Core.Services;

public sealed class GameInstallInspector
{
    public InspectionResult Inspect(Mo2Instance instance, GameCheckRules? rules)
    {
        var result = new InspectionResult();
        if (rules is null)
            return result with { Warnings = ["No game-check rules are defined in this manifest."] };
        var executablePath = Mo2Instance.ResolveUnder(instance.GamePath, rules.Executable);
        string? version = null;
        string? sha256 = null;
        string? matchedBuild = null;
        var warnings = new List<string>();
        if (File.Exists(executablePath))
        {
            version = FileVersionInfo.GetVersionInfo(executablePath).FileVersion;
            using var stream = File.OpenRead(executablePath);
            sha256 = Convert.ToHexString(SHA256.HashData(stream));
            matchedBuild = rules.KnownExecutableHashes.FirstOrDefault(item => item.Key.Equals(sha256, StringComparison.OrdinalIgnoreCase)).Value;
            if (rules.KnownExecutableHashes.Count > 0 && matchedBuild is null)
                warnings.Add("The game executable hash is not in the curator's known-build list.");
        }
        else
            warnings.Add($"The game executable was not found: {rules.Executable}.");

        var missing = rules.RequiredFiles.Where(relative => !File.Exists(Mo2Instance.ResolveUnder(instance.GamePath, relative))).ToList();
        var unexpected = new List<string>();
        if (rules.AllowedLooseDataFiles.Count > 0 && Directory.Exists(instance.GameDataPath))
        {
            var allowed = new HashSet<string>(rules.AllowedLooseDataFiles.Select(NormalizeRelative), StringComparer.OrdinalIgnoreCase);
            unexpected = Directory.EnumerateFiles(instance.GameDataPath, "*", SearchOption.AllDirectories)
                .Select(path => Path.GetRelativePath(instance.GameDataPath, path))
                .Where(path => !allowed.Contains(NormalizeRelative(path)))
                .Order(StringComparer.OrdinalIgnoreCase)
                .ToList();
            if (unexpected.Count > 0)
                warnings.Add($"Found {unexpected.Count} loose Data file(s) outside the curator's allowlist.");
        }
        return new InspectionResult
        {
            ExecutableVersion = version,
            ExecutableSha256 = sha256,
            MatchedGameBuild = matchedBuild,
            MissingRequiredFiles = missing,
            UnexpectedDataFiles = unexpected,
            Warnings = warnings
        };
    }

    private static string NormalizeRelative(string value) => value.Replace('\\', '/').TrimStart('/');
}
