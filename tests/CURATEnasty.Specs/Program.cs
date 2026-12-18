using System.Text.Json;
using CURATEnasty.Core.Models;
using CURATEnasty.Core.Services;

var root = Path.Combine(AppContext.BaseDirectory, "fake-instances", Guid.NewGuid().ToString("N"));
Directory.CreateDirectory(root);
var passed = 0;
var failed = 0;

try
{
    Run("reads portable MO2 configuration", TestMo2Open);
    Run("scans CC plugins and archives across configured roots", TestCreationScan);
    Run("rejects manifest path traversal", TestManifestValidation);
    Run("applies and fully rolls back profile and file changes", TestApplyAndRollback);
    Run("blocks game-file changes while Root Builder data exists", TestRootBuilderGuard);
    Run("synchronizes Profile Sync group files", TestProfileSync);
    Run("preserves [NoDelete] custom mods and plugins across list updates", TestUpdateRetention);
    Run("edits game INI files with backup and rollback", TestIniEditRollback);
    Run("authors profile variants and checks compiler profiles", TestAuthoringAndCompilerCheck);
    Run("inspects game requirements and creates a support bundle", TestGameInspectionAndSupportBundle);
    Run("records a modlist changelog from profile snapshots", TestChangelogRecord);
    Run("publishes the changelog and a release to GitHub", TestChangelogPublish);
}
finally
{
    if (Directory.Exists(root))
        Directory.Delete(root, true);
}

Console.WriteLine($"{passed} passed, {failed} failed.");
return failed == 0 ? 0 : 1;

void Run(string name, Action test)
{
    try
    {
        test();
        Console.WriteLine($"PASS {name}");
        passed++;
    }
    catch (Exception exception)
    {
        Console.WriteLine($"FAIL {name}: {exception.Message}");
        failed++;
    }
}

void TestMo2Open()
{
    var instanceRoot = CreateFakeInstance("parse");
    var instance = Mo2Instance.Open(instanceRoot);
    Equal("Fallout 4", instance.GameName);
    Equal("Default", instance.ProfileName);
    Equal(Path.Combine(instanceRoot, "game"), instance.GamePath);
}

void TestCreationScan()
{
    var instanceRoot = CreateFakeInstance("scan");
    var instance = Mo2Instance.Open(instanceRoot);
    File.WriteAllText(Path.Combine(instance.GameDataPath, "ccDummy.esl"), "p");
    File.WriteAllText(Path.Combine(instance.OverwritePath, "ccDummy - Main.ba2"), "a");
    File.WriteAllText(Path.Combine(instance.OverwritePath, "ccDummy.txt"), "ignore");
    File.WriteAllText(Path.Combine(instance.GamePath, "Fallout4.ccc"), "ccDummy.esl\nccMissing.esl\n");
    var result = new CreationDetector().ScanFallout4(instance);
    Equal(1, result.PluginCount);
    Equal(1, result.ArchiveCount);
    Equal(1, result.MissingExpectedFiles.Count);
    Equal("ccMissing.esl", result.MissingExpectedFiles[0]);
}

void TestManifestValidation()
{
    var manifest = CreateManifest("Validate", "1.0.0", [new VariantDefinition
    {
        Id = "base",
        When = new Dictionary<string, string>(),
        IsDefault = true,
        Profile = new ProfileSnapshot { ModList = [], Plugins = [], LoadOrder = [] }
    }]);
    var action = new MoveFileAction
    {
        Source = new FileEndpoint { Root = FileRoot.GameData, RelativePath = "..\\Fallout4.exe" },
        Destination = new FileEndpoint { Root = FileRoot.Mod, ModName = "Unsafe", RelativePath = "Fallout4.exe" }
    };
    var variant = manifest.Variants[0] with { MoveFiles = [action] };
    var result = new ManifestValidator().Validate(manifest with { Variants = [variant] });
    True(result.Any(error => error.Contains("parent-directory", StringComparison.OrdinalIgnoreCase)
        || error.Contains("stay inside", StringComparison.OrdinalIgnoreCase)));
    Throws<InvalidDataException>(() => Mo2Instance.ResolveUnder(root, "..\\escape"));
}

void TestApplyAndRollback()
{
    var instanceRoot = CreateFakeInstance("transaction");
    var instance = Mo2Instance.Open(instanceRoot);
    var dataFile = Path.Combine(instance.GameDataPath, "ccMoved.esl");
    File.WriteAllText(dataFile, "creation-content");
    var movedAction = new MoveFileAction
    {
        Source = new FileEndpoint { Root = FileRoot.GameData, RelativePath = "ccMoved.esl" },
        Destination = new FileEndpoint { Root = FileRoot.Mod, ModName = "[NoDelete] Creation Bundle", RelativePath = "ccMoved.esl" }
    };
    var snapshot = new ProfileSnapshot
    {
        ModList = ["+[NoDelete] Creation Bundle"],
        Plugins = ["*ccMoved.esl"],
        LoadOrder = ["ccMoved.esl"]
    };
    var manifest = CreateManifest("Transaction", "1.0.1", [new VariantDefinition
    {
        Id = "ae",
        When = new Dictionary<string, string> { ["ae_bundle"] = "yes", ["ae_tailored"] = "yes" },
        Profile = snapshot,
        MoveFiles = [movedAction]
    }]) with
    {
        Questions =
        [
            new QuestionDefinition { Id = "ae_bundle", Text = "Have AE?" },
            new QuestionDefinition { Id = "ae_tailored", Text = "Use AE?", ShowIf = new Dictionary<string, string> { ["ae_bundle"] = "yes" } }
        ]
    };
    var engine = new TransactionEngine();
    var transaction = engine.Apply(instance, manifest, manifest.Variants[0], new Dictionary<string, string>
    {
        ["ae_bundle"] = "yes",
        ["ae_tailored"] = "yes"
    });
    var destination = instance.ResolveEndpoint(movedAction.Destination);
    True(!File.Exists(dataFile));
    Equal("creation-content", File.ReadAllText(destination));
    Equal("+[NoDelete] Creation Bundle", File.ReadAllLines(Path.Combine(instance.ProfilePath("Default"), "modlist.txt")).Single());
    True(File.Exists(Path.Combine(transaction.BackupDirectory, "transaction.json")));
    engine.RollbackLast(instance);
    Equal("creation-content", File.ReadAllText(dataFile));
    True(!File.Exists(destination));
    Equal("+Base Mod", File.ReadAllLines(Path.Combine(instance.ProfilePath("Default"), "modlist.txt")).Single());
    True(!File.Exists(Path.Combine(instance.CurateStatePath, "state.json")));
}

void TestRootBuilderGuard()
{
    var instanceRoot = CreateFakeInstance("root-builder");
    var instance = Mo2Instance.Open(instanceRoot);
    var builderPath = Path.Combine(instance.PluginDataPath, "RootBuilder", "game", "BuildData.json");
    Directory.CreateDirectory(Path.GetDirectoryName(builderPath)!);
    File.WriteAllText(builderPath, "{}");
    var issues = new InstanceSafety().Check(instance, []);
    True(issues.Any(issue => issue.Contains("Root Builder", StringComparison.Ordinal)));
}

void TestProfileSync()
{
    var instanceRoot = CreateFakeInstance("profile-sync");
    var instance = Mo2Instance.Open(instanceRoot);
    var syncRoot = Path.Combine(instance.PluginDataPath, "ProfileSync", "Portable");
    var groupDir = Path.Combine(syncRoot, "Shared");
    Directory.CreateDirectory(groupDir);
    File.WriteAllText(Path.Combine(syncRoot, "SyncGroups.json"), """
        {"Shared":{"Profiles":["Default"],"StateGroups":{"Core":{"Profiles":["Default"],"Categories":["Core"]}}}}
        """);
    var snapshot = new ProfileSnapshot
    {
        ModList = ["+Core_separator", "+Base Mod", "-Optional Mod"],
        Plugins = [],
        LoadOrder = []
    };
    var paths = new ProfileSyncBridge().FindGroupFiles(instance, "Default", snapshot);
    Equal(2, paths.Count);
    Equal("Core_separator\nBase Mod\nOptional Mod", string.Join("\n", File.ReadAllLines(Path.Combine(groupDir, "Shared.txt"))));
    Equal(string.Join("\n", snapshot.ModList), string.Join("\n", File.ReadAllLines(Path.Combine(groupDir, "Shared_Core.txt"))));
}

void TestUpdateRetention()
{
    var instanceRoot = CreateFakeInstance("retention");
    var instance = Mo2Instance.Open(instanceRoot);
    var retainedMod = "[NoDelete] My Custom Mod";
    var retainedPath = Path.Combine(instance.ModsPath, retainedMod);
    Directory.CreateDirectory(retainedPath);
    File.WriteAllText(Path.Combine(retainedPath, "custom.esp"), "plugin");
    var prior = new ProfileSnapshot
    {
        ModList = ["+Base Mod", "+" + retainedMod],
        Plugins = ["*custom.esp"],
        LoadOrder = ["custom.esp"]
    };
    var updated = new ProfileSnapshot
    {
        ModList = ["+Updated Base Mod"],
        Plugins = ["*Fallout4.esm"],
        LoadOrder = ["Fallout4.esm"]
    };
    var merged = new ProfileSnapshotMerger().MergeRetainedMods(instance, updated, prior);
    True(merged.ModList.Contains("+" + retainedMod));
    True(merged.Plugins.Contains("*custom.esp"));
    True(merged.LoadOrder.Contains("custom.esp"));
}

void TestIniEditRollback()
{
    var instanceRoot = CreateFakeInstance("ini-edit");
    var instance = Mo2Instance.Open(instanceRoot);
    var iniPath = Path.Combine(instance.GamePath, "Fallout4Custom.ini");
    File.WriteAllText(iniPath, "[Display]\niSize W=1920\n");
    var snapshot = new ProfileSnapshot { ModList = ["+Base Mod"], Plugins = [], LoadOrder = [] };
    var variant = new VariantDefinition
    {
        Id = "resolution",
        When = new Dictionary<string, string>(),
        IsDefault = true,
        Profile = snapshot,
        IniEdits = [new IniEditAction
        {
            File = new FileEndpoint { Root = FileRoot.Game, RelativePath = "Fallout4Custom.ini" },
            Section = "Display",
            Key = "iSize W",
            Value = "2560"
        }]
    };
    var manifest = CreateManifest("Ini", "1.0.0", [variant]);
    var engine = new TransactionEngine();
    engine.Apply(instance, manifest, variant, new Dictionary<string, string>());
    True(File.ReadAllText(iniPath).Contains("iSize W=2560", StringComparison.Ordinal));
    engine.RollbackLast(instance);
    True(File.ReadAllText(iniPath).Contains("iSize W=1920", StringComparison.Ordinal));
}

void TestAuthoringAndCompilerCheck()
{
    var instanceRoot = CreateFakeInstance("authoring");
    var instance = Mo2Instance.Open(instanceRoot);
    var extraProfile = Path.Combine(instance.ProfilesPath, "AE");
    Directory.CreateDirectory(extraProfile);
    File.WriteAllText(Path.Combine(extraProfile, "modlist.txt"), "+Base Mod\n+AE Mod\n");
    File.WriteAllText(Path.Combine(extraProfile, "plugins.txt"), "*Fallout4.esm\n*ccExtra.esl\n");
    File.WriteAllText(Path.Combine(extraProfile, "loadorder.txt"), "Fallout4.esm\nccExtra.esl\n");
    Directory.CreateDirectory(Path.Combine(instance.ModsPath, "AE Mod"));
    Directory.CreateDirectory(Path.Combine(instance.ModsPath, "Base Mod"));
    var manifest = CreateManifest("Author", "1.0.0", [new VariantDefinition
    {
        Id = "base",
        When = new Dictionary<string, string>(),
        IsDefault = true,
        Profile = new ProfileSnapshot { ModList = ["+Base Mod"], Plugins = ["*Fallout4.esm"], LoadOrder = ["Fallout4.esm"] }
    }]) with
    {
        Questions = [new QuestionDefinition { Id = "ae", Text = "Use AE?" }]
    };
    var authoring = new ProfileAuthoring();
    var baseline = authoring.ReadSnapshot(instance.ProfilePath("Default"));
    var variantSnapshot = authoring.ReadSnapshot(extraProfile);
    var updated = authoring.AddVariant(manifest, "ae", "ae", "yes", "AE", variantSnapshot);
    Equal(1, authoring.Compare("Default", baseline, "AE", variantSnapshot).AddedMods.Count);
    var settings = Path.Combine(instanceRoot, "TheList.compiler_settings");
    File.WriteAllText(settings, "{\"Profile\":\"Default\",\"AdditionalProfiles\":[\"AE\"]}");
    True(new CompilerSettingsInspector().Check(instance, updated, settings).IsValid);
    File.WriteAllText(settings, "{\"Profile\":\"Default\",\"AdditionalProfiles\":[]}");
    True(!new CompilerSettingsInspector().Check(instance, updated, settings).IsValid);
}

void TestGameInspectionAndSupportBundle()
{
    var instanceRoot = CreateFakeInstance("support");
    var instance = Mo2Instance.Open(instanceRoot);
    File.WriteAllText(Path.Combine(instance.GamePath, "Fallout4.exe"), "executable");
    File.WriteAllText(Path.Combine(instance.GameDataPath, "stray.bin"), "loose");
    var result = new GameInstallInspector().Inspect(instance, new GameCheckRules
    {
        RequiredFiles = ["Data\\missing.ba2"],
        AllowedLooseDataFiles = ["vanilla.bin"]
    });
    Equal(1, result.MissingRequiredFiles.Count);
    Equal(1, result.UnexpectedDataFiles.Count);
    var manifestPath = Path.Combine(instanceRoot, "CURATEnasty", "curatenasty.json");
    Directory.CreateDirectory(Path.GetDirectoryName(manifestPath)!);
    File.WriteAllText(manifestPath, "{}");
    var output = Path.Combine(root, "support.zip");
    new SupportBundleBuilder().Create(instance, manifestPath, output);
    using var archive = System.IO.Compression.ZipFile.OpenRead(output);
    True(archive.Entries.Any(entry => entry.FullName == "environment.json"));
    Throws<IOException>(() => new SupportBundleBuilder().Create(instance, manifestPath, output));
}

void TestChangelogRecord()
{
    var instanceRoot = CreateFakeInstance("changelog");
    var instance = Mo2Instance.Open(instanceRoot);
    var profile = instance.ProfilePath("Default");
    void Mod(string name, string version, string id)
    {
        var dir = Path.Combine(instance.ModsPath, name);
        Directory.CreateDirectory(dir);
        File.WriteAllText(Path.Combine(dir, "meta.ini"), $"[General]\nmodid={id}\nversion={version}\ninstallationFile={name}-{version}.zip\n");
    }
    Mod("Base Mod", "1.0", "100");
    Mod("Old Mod", "2.0", "200");
    Mod("Toggle Mod", "1.0", "300");
    File.WriteAllText(Path.Combine(profile, "modlist.txt"), "+Toggle Mod\n+Old Mod\n+Base Mod\n+Stuff_separator\n");
    File.WriteAllText(Path.Combine(profile, "plugins.txt"), "*Fallout4.esm\n*a.esp\n*b.esp\n*c.esp\n*old.esp\n");
    File.WriteAllText(Path.Combine(profile, "loadorder.txt"), "Fallout4.esm\na.esp\nb.esp\nc.esp\nold.esp\n");
    var changelog = new ModlistChangelog();
    var baseline = changelog.Baseline(instance, "Default", "1.0.0");
    Equal(3, baseline.Mods.Count);
    Throws<InvalidDataException>(() => changelog.Record(instance, "Default", " ", null));
    Mod("Base Mod", "1.1", "100");
    Mod("New Mod", "0.5", "400");
    File.WriteAllText(Path.Combine(profile, "modlist.txt"), "+New Mod\n-Toggle Mod\n+Base Mod\n");
    File.WriteAllText(Path.Combine(profile, "plugins.txt"), "*Fallout4.esm\n*c.esp\n*a.esp\n*b.esp\n*new.esp\n");
    File.WriteAllText(Path.Combine(profile, "loadorder.txt"), "Fallout4.esm\nc.esp\na.esp\nb.esp\nnew.esp\n");
    var (diff, section) = changelog.Record(instance, "Default", "1.1.0", "Spooky update.", new DateTimeOffset(2026, 10, 23, 12, 0, 0, TimeSpan.Zero));
    Equal("New Mod", diff.Added.Single().Name);
    Equal("Old Mod", diff.Removed.Single().Name);
    Equal("1.1", diff.Updated.Single().NewVersion);
    Equal("Toggle Mod", diff.Disabled.Single());
    Equal("new.esp", diff.PluginsAdded.Single());
    Equal("old.esp", diff.PluginsRemoved.Single());
    Equal(1, diff.PluginsMoved.Count);
    True(diff.PluginsMoved[0].StartsWith("c.esp", StringComparison.Ordinal));
    True(section.StartsWith("## [1.1.0] - 2026-10-23", StringComparison.Ordinal));
    True(section.Contains("- Base Mod (1.0 → 1.1) [Nexus 100]", StringComparison.Ordinal));
    var text = File.ReadAllText(changelog.ChangelogPath(instance));
    True(text.StartsWith("# Changelog", StringComparison.Ordinal));
    True(text.Contains("Spooky update.", StringComparison.Ordinal));
    Throws<InvalidOperationException>(() => changelog.Record(instance, "Default", "1.1.0", null));
    var (second, _) = changelog.Record(instance, "Default", "1.1.1", null);
    True(second.IsEmpty);
    var final = File.ReadAllText(changelog.ChangelogPath(instance));
    True(final.IndexOf("## [1.1.1]", StringComparison.Ordinal) < final.IndexOf("## [1.1.0]", StringComparison.Ordinal));
    True(changelog.ExtractSection(final, "1.1.0").Contains("New Mod", StringComparison.Ordinal));
    True(Directory.GetFiles(Path.Combine(changelog.ChangelogDirectory(instance), "history")).Length >= 2);
}

void TestChangelogPublish()
{
    var handler = new FakeGitHub();
    using var publisher = new GitHubChangelogPublisher("test-token", handler);
    var result = publisher.PublishAsync("kcissicknasty/sicknasty-suite", "main", "CHANGELOG.md", "# Changelog\n", "Changelog 1.1.0", "1.1.0", "notes").GetAwaiter().GetResult();
    Equal("abc123", result.CommitSha);
    Equal("https://github.com/r/1", result.ReleaseUrl);
    Equal(3, handler.Requests.Count);
    True(handler.Requests[1].StartsWith("PUT repos/kcissicknasty/sicknasty-suite/contents/CHANGELOG.md", StringComparison.Ordinal));
    True(handler.Requests[1].Contains("\"sha\":\"old\"", StringComparison.Ordinal));
    True(handler.Requests.All(request => !request.Contains("test-token", StringComparison.Ordinal)));
    True(handler.Authorized);
    Throws<InvalidDataException>(() => GitHubChangelogPublisher.ParseRepository("not a repo"));
    Throws<InvalidOperationException>(() => new GitHubChangelogPublisher(""));
}

string CreateFakeInstance(string name)
{
    var instanceRoot = Path.Combine(root, name);
    var gameRoot = Path.Combine(instanceRoot, "game");
    var profile = Path.Combine(instanceRoot, "profiles", "Default");
    Directory.CreateDirectory(Path.Combine(gameRoot, "Data"));
    Directory.CreateDirectory(Path.Combine(instanceRoot, "mods"));
    Directory.CreateDirectory(Path.Combine(instanceRoot, "overwrite"));
    Directory.CreateDirectory(Path.Combine(instanceRoot, "plugins", "data"));
    Directory.CreateDirectory(profile);
    File.WriteAllText(Path.Combine(instanceRoot, "ModOrganizer.ini"), $"[General]\ngameName=Fallout 4\nselected_profile=@ByteArray(Default)\ngamePath=@ByteArray({gameRoot.Replace("\\", "\\\\")})\n");
    File.WriteAllText(Path.Combine(profile, "modlist.txt"), "+Base Mod\n");
    File.WriteAllText(Path.Combine(profile, "plugins.txt"), "*Fallout4.esm\n");
    File.WriteAllText(Path.Combine(profile, "loadorder.txt"), "Fallout4.esm\n");
    return instanceRoot;
}

ManifestDocument CreateManifest(string name, string version, List<VariantDefinition> variants) => new()
{
    List = new ListInfo { Name = name, Version = version },
    BaseProfile = "Default",
    Variants = variants
};

void Equal<T>(T expected, T actual)
{
    if (!EqualityComparer<T>.Default.Equals(expected, actual))
        throw new InvalidOperationException($"Expected '{expected}', got '{actual}'.");
}

void True(bool condition)
{
    if (!condition)
        throw new InvalidOperationException("Condition was false.");
}

void Throws<T>(Action action) where T : Exception
{
    try
    {
        action();
    }
    catch (T)
    {
        return;
    }
    throw new InvalidOperationException($"Expected {typeof(T).Name}.");
}

sealed class FakeGitHub : HttpMessageHandler
{
    public List<string> Requests { get; } = [];
    public bool Authorized { get; private set; } = true;

    protected override async Task<HttpResponseMessage> SendAsync(HttpRequestMessage request, CancellationToken cancellationToken)
    {
        var body = request.Content is null ? "" : await request.Content.ReadAsStringAsync(cancellationToken);
        Requests.Add($"{request.Method} {request.RequestUri!.PathAndQuery.TrimStart('/')} {body}");
        Authorized &= request.Headers.Authorization?.Scheme == "Bearer" && request.Headers.Authorization.Parameter == "test-token";
        var json = request.Method.Method switch
        {
            "GET" => "{\"sha\":\"old\",\"content\":\"" + Convert.ToBase64String(System.Text.Encoding.UTF8.GetBytes("# Old\n")) + "\"}",
            "PUT" => "{\"commit\":{\"sha\":\"abc123\"},\"content\":{\"html_url\":\"https://github.com/f\"}}",
            _ => "{\"html_url\":\"https://github.com/r/1\"}"
        };
        return new HttpResponseMessage(request.Method == HttpMethod.Post ? System.Net.HttpStatusCode.Created : System.Net.HttpStatusCode.OK)
        {
            Content = new StringContent(json)
        };
    }
}