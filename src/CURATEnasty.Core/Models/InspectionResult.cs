namespace CURATEnasty.Core.Models;

public sealed record InspectionResult
{
    public string? ExecutableVersion { get; init; }
    public string? ExecutableSha256 { get; init; }
    public string? MatchedGameBuild { get; init; }
    public List<string> MissingRequiredFiles { get; init; } = [];
    public List<string> UnexpectedDataFiles { get; init; } = [];
    public List<string> Warnings { get; init; } = [];
}

public sealed record ValidationReport(List<string> Errors, List<string> Warnings)
{
    public bool IsValid => Errors.Count == 0;
}

public sealed record ProfileDiffReport
{
    public required string BaseProfile { get; init; }
    public required string VariantProfile { get; init; }
    public required List<string> AddedMods { get; init; }
    public required List<string> RemovedMods { get; init; }
    public required List<string> AddedPlugins { get; init; }
    public required List<string> RemovedPlugins { get; init; }
    public bool LoadOrderChanged { get; init; }
}
