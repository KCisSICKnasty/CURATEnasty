using System.Text.Json;
using CURATEnasty.Core.Models;

namespace CURATEnasty.Core.Services;

public sealed class ProfileAuthoring
{
    public ProfileSnapshot ReadSnapshot(string profilePath)
    {
        var modList = ReadRequired(profilePath, "modlist.txt");
        var plugins = ReadRequired(profilePath, "plugins.txt");
        var loadOrder = ReadRequired(profilePath, "loadorder.txt");
        return new ProfileSnapshot { ModList = modList, Plugins = plugins, LoadOrder = loadOrder };
    }

    public ProfileDiffReport Compare(string baseProfile, ProfileSnapshot baseline, string variantProfile, ProfileSnapshot variant)
    {
        var baseMods = EnabledMods(baseline.ModList);
        var variantMods = EnabledMods(variant.ModList);
        var basePlugins = EnabledPlugins(baseline.Plugins);
        var variantPlugins = EnabledPlugins(variant.Plugins);
        return new ProfileDiffReport
        {
            BaseProfile = baseProfile,
            VariantProfile = variantProfile,
            AddedMods = variantMods.Except(baseMods, StringComparer.OrdinalIgnoreCase).Order(StringComparer.OrdinalIgnoreCase).ToList(),
            RemovedMods = baseMods.Except(variantMods, StringComparer.OrdinalIgnoreCase).Order(StringComparer.OrdinalIgnoreCase).ToList(),
            AddedPlugins = variantPlugins.Except(basePlugins, StringComparer.OrdinalIgnoreCase).Order(StringComparer.OrdinalIgnoreCase).ToList(),
            RemovedPlugins = basePlugins.Except(variantPlugins, StringComparer.OrdinalIgnoreCase).Order(StringComparer.OrdinalIgnoreCase).ToList(),
            LoadOrderChanged = !baseline.LoadOrder.SequenceEqual(variant.LoadOrder, StringComparer.OrdinalIgnoreCase)
        };
    }

    public ManifestDocument AddVariant(ManifestDocument manifest, string variantId, string questionId, string answer, string sourceProfile, ProfileSnapshot profile)
    {
        var question = manifest.Questions.SingleOrDefault(item => item.Id.Equals(questionId, StringComparison.OrdinalIgnoreCase))
            ?? throw new InvalidDataException($"Question '{questionId}' is not defined in the manifest.");
        var allowed = question.Type == QuestionType.YesNo
            ? answer.Equals("yes", StringComparison.OrdinalIgnoreCase) || answer.Equals("no", StringComparison.OrdinalIgnoreCase)
            : question.Choices.Contains(answer, StringComparer.OrdinalIgnoreCase);
        if (!allowed)
            throw new InvalidDataException($"'{answer}' is not a valid answer for '{questionId}'.");
        var variant = new VariantDefinition
        {
            Id = variantId,
            When = new Dictionary<string, string> { [questionId] = answer },
            SourceProfile = sourceProfile,
            Profile = profile
        };
        var variants = manifest.Variants.Where(item => !item.Id.Equals(variantId, StringComparison.OrdinalIgnoreCase)).Append(variant).ToList();
        var updated = manifest with { Variants = variants };
        var errors = new ManifestValidator().Validate(updated);
        if (errors.Count > 0)
            throw new InvalidDataException(string.Join(Environment.NewLine, errors));
        return updated;
    }

    public static IReadOnlyList<string> EnabledMods(IEnumerable<string> modList)
    {
        return modList.Where(line => line.StartsWith('+')).Select(line => line[1..].Trim()).Where(name => name.Length > 0).ToArray();
    }

    public static IReadOnlyList<string> EnabledPlugins(IEnumerable<string> plugins)
    {
        return plugins.Where(line => line.StartsWith('*')).Select(line => Path.GetFileName(line[1..].Trim())).Where(name => name.Length > 0).ToArray();
    }

    private static List<string> ReadRequired(string folder, string fileName)
    {
        var path = Path.Combine(folder, fileName);
        if (!File.Exists(path))
            throw new FileNotFoundException($"Profile file was not found: {fileName}.", path);
        return File.ReadAllLines(path).ToList();
    }
}

public sealed class CompilerSettingsInspector
{
    public ValidationReport Check(Mo2Instance instance, ManifestDocument manifest, string settingsPath)
    {
        var errors = new List<string>();
        var warnings = new List<string>();
        using var document = JsonDocument.Parse(File.ReadAllText(settingsPath));
        var root = document.RootElement;
        var baseProfile = GetString(root, "Profile");
        if (!manifest.BaseProfile.Equals(baseProfile, StringComparison.OrdinalIgnoreCase))
            errors.Add($"Compiler profile '{baseProfile}' does not match manifest base profile '{manifest.BaseProfile}'.");
        var additional = GetStringArray(root, "AdditionalProfiles");
        foreach (var sourceProfile in manifest.Variants.Select(item => item.SourceProfile).Where(name => !string.IsNullOrWhiteSpace(name)).Distinct(StringComparer.OrdinalIgnoreCase))
        {
            if (!additional.Contains(sourceProfile!, StringComparer.OrdinalIgnoreCase))
                errors.Add($"Variant profile '{sourceProfile}' is not listed in AdditionalProfiles.");
            if (!Directory.Exists(instance.ProfilePath(sourceProfile!)))
                errors.Add($"Variant profile '{sourceProfile}' does not exist in this MO2 instance.");
        }
        foreach (var variant in manifest.Variants)
        {
            foreach (var mod in ProfileAuthoring.EnabledMods(variant.Profile.ModList).Where(name => !name.EndsWith("_separator", StringComparison.OrdinalIgnoreCase)))
                if (!Directory.Exists(Mo2Instance.ResolveUnder(instance.ModsPath, mod)))
                    errors.Add($"Variant '{variant.Id}' enables '{mod}', but that mod folder is missing from MO2.");
        }
        if (manifest.Variants.All(item => item.SourceProfile is null) && manifest.Variants.Any(item => item.When.Count > 0))
            warnings.Add("No variant source profiles are recorded. Variant-only mods may be omitted from the Wabbajack compile.");
        return new ValidationReport(errors, warnings);
    }

    private static string GetString(JsonElement element, string name)
    {
        foreach (var property in element.EnumerateObject())
            if (property.Name.Equals(name, StringComparison.OrdinalIgnoreCase) && property.Value.ValueKind == JsonValueKind.String)
                return property.Value.GetString() ?? "";
        return "";
    }

    private static IEnumerable<string> GetStringArray(JsonElement element, string name)
    {
        foreach (var property in element.EnumerateObject())
            if (property.Name.Equals(name, StringComparison.OrdinalIgnoreCase) && property.Value.ValueKind == JsonValueKind.Array)
                return property.Value.EnumerateArray().Where(value => value.ValueKind == JsonValueKind.String).Select(value => value.GetString()!);
        return [];
    }
}
