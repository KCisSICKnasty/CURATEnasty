namespace CURATEnasty.Core.Models;

public sealed record CreationDetectionResult(
    int PluginCount,
    int ArchiveCount,
    IReadOnlyList<string> MissingExpectedFiles,
    IReadOnlyList<string> FoundFiles)
{
    public bool HasCreations => PluginCount > 0 || ArchiveCount > 0;
    public bool IsComplete => MissingExpectedFiles.Count == 0;
}
