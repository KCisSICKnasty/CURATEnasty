using System.Text.Json;
using CURATEnasty.Core.Models;
using CURATEnasty.Core.Services;

var options = new JsonSerializerOptions(JsonSerializerDefaults.Web) { WriteIndented = true };
if (args.Length == 0)
{
    PrintUsage();
    return 2;
}

try
{
    switch (args[0].ToLowerInvariant())
    {
        case "validate" when args.Length == 2:
        {
            var manifest = LoadManifest(args[1]);
            var errors = new ManifestValidator().Validate(manifest);
            foreach (var error in errors)
                Console.Error.WriteLine(error);
            Console.WriteLine(errors.Count == 0 ? "Manifest is valid." : $"Manifest has {errors.Count} error(s).");
            return errors.Count == 0 ? 0 : 1;
        }
        case "detect" when args.Length == 2:
        {
            var instance = Mo2Instance.Open(args[1]);
            var result = new CreationDetector().Scan([instance.GameDataPath, instance.OverwritePath, instance.ModsPath]);
            Console.WriteLine(JsonSerializer.Serialize(result, options));
            return result.HasCreations ? 0 : 1;
        }
        case "author-diff" when args.Length == 8:
        {
            var instance = Mo2Instance.Open(args[1]);
            var authoring = new ProfileAuthoring();
            var baseline = authoring.ReadSnapshot(instance.ProfilePath(args[2]));
            var variantProfile = authoring.ReadSnapshot(instance.ProfilePath(args[3]));
            var diff = authoring.Compare(args[2], baseline, args[3], variantProfile);
            Console.WriteLine(JsonSerializer.Serialize(diff, options));
            var store = new ManifestStore();
            var manifest = store.Load(args[7]);
            if (!manifest.BaseProfile.Equals(args[2], StringComparison.OrdinalIgnoreCase))
                throw new InvalidDataException($"Manifest base profile is '{manifest.BaseProfile}', not '{args[2]}'.");
            if (File.Exists(args[7]))
            {
                var backupPath = args[7] + "." + DateTimeOffset.UtcNow.ToString("yyyyMMddTHHmmssfffZ") + ".bak";
                File.Copy(args[7], backupPath, false);
                Console.WriteLine($"Manifest backup: {backupPath}");
            }
            var updated = authoring.AddVariant(manifest, args[4], args[5], args[6], args[3], variantProfile);
            store.Save(args[7], updated);
            Console.WriteLine($"Variant '{args[4]}' saved from profile '{args[3]}'. Add that profile to compiler_settings AdditionalProfiles.");
            return 0;
        }
        case "compile-check" when args.Length == 4:
        {
            var instance = Mo2Instance.Open(args[1]);
            var manifest = new ManifestStore().Load(args[2]);
            var report = new CompilerSettingsInspector().Check(instance, manifest, args[3]);
            foreach (var error in report.Errors)
                Console.Error.WriteLine("ERROR " + error);
            foreach (var warning in report.Warnings)
                Console.WriteLine("WARN " + warning);
            Console.WriteLine(report.IsValid ? "Compile configuration is valid." : $"Compile configuration has {report.Errors.Count} error(s).");
            return report.IsValid ? 0 : 1;
        }
        case "inspect-game" when args.Length == 3:
        {
            var instance = Mo2Instance.Open(args[1]);
            var manifest = new ManifestStore().Load(args[2]);
            var result = new GameInstallInspector().Inspect(instance, manifest.List.GameChecks);
            Console.WriteLine(JsonSerializer.Serialize(result, options));
            return result.MissingRequiredFiles.Count == 0 ? 0 : 1;
        }
        case "support-bundle" when args.Length == 4:
        {
            var instance = Mo2Instance.Open(args[1]);
            var bundle = new SupportBundleBuilder().Create(instance, args[2], args[3]);
            Console.WriteLine($"Support bundle created: {bundle}");
            return 0;
        }
        case "apply" when args.Length == 5:
        {
            var instance = Mo2Instance.Open(args[1]);
            var manifest = LoadManifest(args[2]);
            var variant = manifest.Variants.Single(item => item.Id.Equals(args[3], StringComparison.OrdinalIgnoreCase));
            var answers = JsonSerializer.Deserialize<Dictionary<string, string>>(File.ReadAllText(args[4]), options)
                ?? throw new InvalidDataException("Answers file must contain a JSON object of question ids and answers.");
            var transaction = new TransactionEngine().Apply(instance, manifest, variant, answers);
            Console.WriteLine($"Applied '{variant.Id}'. Backup: {transaction.BackupDirectory}");
            return 0;
        }
        case "changelog-baseline" when args.Length is 3 or 4:
        {
            var instance = Mo2Instance.Open(args[1]);
            var changelog = new ModlistChangelog();
            var snapshot = changelog.Baseline(instance, args[2], args.Length == 4 ? args[3] : "");
            Console.WriteLine($"Baseline recorded for '{args[2]}': {snapshot.Mods.Count} mods, {snapshot.Plugins.Count} plugins.");
            Console.WriteLine($"Changelog: {changelog.ChangelogPath(instance)}");
            return 0;
        }
        case "changelog-record" when args.Length is 4 or 5:
        {
            var instance = Mo2Instance.Open(args[1]);
            var notes = args.Length == 5 ? File.ReadAllText(args[4]) : null;
            var changelog = new ModlistChangelog();
            var (diff, section) = changelog.Record(instance, args[2], args[3], notes);
            Console.WriteLine(section);
            Console.WriteLine($"{diff.Added.Count} added, {diff.Updated.Count} updated, {diff.Removed.Count} removed, {diff.PluginsMoved.Count} load order moves.");
            Console.WriteLine($"Changelog: {changelog.ChangelogPath(instance)}");
            return 0;
        }
        case "changelog-publish" when args.Length >= 4:
        {
            var instance = Mo2Instance.Open(args[1]);
            var changelog = new ModlistChangelog();
            var path = changelog.ChangelogPath(instance);
            if (!File.Exists(path))
                throw new FileNotFoundException("No CHANGELOG.md yet. Run changelog-baseline and changelog-record first.", path);
            var flags = args.Skip(4).ToList();
            var release = flags.Remove("--release");
            var branch = flags.FirstOrDefault(flag => !flag.StartsWith("--", StringComparison.Ordinal)) ?? "main";
            var content = File.ReadAllText(path);
            var section = changelog.ExtractSection(content, args[3]);
            using var publisher = new GitHubChangelogPublisher(GitHubChangelogPublisher.TokenFromEnvironment() ?? "");
            var result = publisher.PublishAsync(args[2], branch, "CHANGELOG.md", content, $"Changelog {args[3]}",
                release ? args[3] : null, section).GetAwaiter().GetResult();
            Console.WriteLine(result.CommitSha.Length > 0 ? $"Pushed CHANGELOG.md: {result.FileUrl}" : "CHANGELOG.md already up to date on GitHub.");
            if (result.ReleaseUrl is not null)
                Console.WriteLine($"Release: {result.ReleaseUrl}");
            return 0;
        }
        case "rollback" when args.Length == 2:
        {
            var instance = Mo2Instance.Open(args[1]);
            new TransactionEngine().RollbackLast(instance);
            Console.WriteLine("Last CURATEnasty transaction rolled back.");
            return 0;
        }
        default:
            PrintUsage();
            return 2;
    }
}
catch (Exception exception)
{
    Console.Error.WriteLine(exception.Message);
    return 1;
}

ManifestDocument LoadManifest(string path)
{
    return JsonSerializer.Deserialize<ManifestDocument>(File.ReadAllText(path), options)
        ?? throw new InvalidDataException("Manifest could not be read.");
}

void PrintUsage()
{
    Console.WriteLine("CURATEnasty CLI 0.1.0");
    Console.WriteLine("  curatenasty-cli validate <manifest.json>");
    Console.WriteLine("  curatenasty-cli detect <mo2-instance>");
    Console.WriteLine("  curatenasty-cli author-diff <mo2-instance> <base-profile> <variant-profile> <variant-id> <question-id> <answer> <manifest.json>");
    Console.WriteLine("  curatenasty-cli compile-check <mo2-instance> <manifest.json> <compiler_settings>");
    Console.WriteLine("  curatenasty-cli inspect-game <mo2-instance> <manifest.json>");
    Console.WriteLine("  curatenasty-cli support-bundle <mo2-instance> <manifest.json> <output.zip>");
    Console.WriteLine("  curatenasty-cli apply <mo2-instance> <manifest.json> <variant-id> <answers.json>");
    Console.WriteLine("  curatenasty-cli rollback <mo2-instance>");
    Console.WriteLine("  curatenasty-cli changelog-baseline <mo2-instance> <profile> [list-version]");
    Console.WriteLine("  curatenasty-cli changelog-record <mo2-instance> <profile> <list-version> [notes.md]");
    Console.WriteLine("  curatenasty-cli changelog-publish <mo2-instance> <owner/repo> <list-version> [branch] [--release]");
    Console.WriteLine("    (publish reads the token from CURATENASTY_GITHUB_TOKEN or GITHUB_TOKEN)");
}
