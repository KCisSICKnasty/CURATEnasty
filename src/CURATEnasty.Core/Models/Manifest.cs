using System.Text.Json.Serialization;

namespace CURATEnasty.Core.Models;

public sealed record ManifestDocument
{
    public int SchemaVersion { get; init; } = 1;
    public required ListInfo List { get; init; }
    public required string BaseProfile { get; init; }
    public List<QuestionDefinition> Questions { get; init; } = [];
    public List<VariantDefinition> Variants { get; init; } = [];
}

public sealed record ListInfo
{
    public required string Name { get; init; }
    public required string Version { get; init; }
    public string Game { get; init; } = "Fallout4";
    public List<string> ExpectedCreations { get; init; } = [];
    public GameCheckRules? GameChecks { get; init; }
}

public sealed record GameCheckRules
{
    public string Executable { get; init; } = "Fallout4.exe";
    public Dictionary<string, string> KnownExecutableHashes { get; init; } = new(StringComparer.OrdinalIgnoreCase);
    public List<string> RequiredFiles { get; init; } = [];
    public List<string> AllowedLooseDataFiles { get; init; } = [];
}

public sealed record QuestionDefinition
{
    public required string Id { get; init; }
    public required string Text { get; init; }
    public QuestionType Type { get; init; } = QuestionType.YesNo;
    public List<string> Choices { get; init; } = [];
    public string? Detection { get; init; }
    public Dictionary<string, string> ShowIf { get; init; } = new(StringComparer.OrdinalIgnoreCase);
}

[JsonConverter(typeof(JsonStringEnumConverter<QuestionType>))]
public enum QuestionType
{
    YesNo,
    Choice
}

public sealed record VariantDefinition
{
    public required string Id { get; init; }
    public required Dictionary<string, string> When { get; init; }
    public required ProfileSnapshot Profile { get; init; }
    public List<MoveFileAction> MoveFiles { get; init; } = [];
    public bool IsDefault { get; init; }
    public string? SourceProfile { get; init; }
    public List<IniEditAction> IniEdits { get; init; } = [];
    public List<DeleteFileAction> DeleteFiles { get; init; } = [];
    public List<PostSetupStep> PostSetup { get; init; } = [];
}

public sealed record ProfileSnapshot
{
    public required List<string> ModList { get; init; }
    public required List<string> Plugins { get; init; }
    public required List<string> LoadOrder { get; init; }
}

public sealed record MoveFileAction
{
    public required FileEndpoint Source { get; init; }
    public required FileEndpoint Destination { get; init; }
    public bool DeleteSourceAfterCopy { get; init; } = true;
}

public sealed record IniEditAction
{
    public required FileEndpoint File { get; init; }
    public required string Section { get; init; }
    public required string Key { get; init; }
    public string? Value { get; init; }
    public bool Remove { get; init; }
}

public sealed record DeleteFileAction
{
    public required FileEndpoint File { get; init; }
}

public sealed record PostSetupStep
{
    public required string Title { get; init; }
    public required string Instructions { get; init; }
    public List<RunApplicationAction> Applications { get; init; } = [];
}

public sealed record RunApplicationAction
{
    public required string Path { get; init; }
    public string Arguments { get; init; } = "";
    public bool WaitForExit { get; init; } = true;
}

public sealed record FileEndpoint
{
    public required FileRoot Root { get; init; }
    public string? ModName { get; init; }
    public string? ProfileName { get; init; }
    public required string RelativePath { get; init; }
}

[JsonConverter(typeof(JsonStringEnumConverter<FileRoot>))]
public enum FileRoot
{
    GameData,
    Overwrite,
    Mod,
    Profile,
    Instance,
    Game
}
