namespace CURATEnasty.Core.Models;

public sealed record TransactionRecord
{
    public required string Id { get; init; }
    public required DateTimeOffset CreatedAt { get; init; }
    public required string ManifestVersion { get; init; }
    public required string ProfileName { get; init; }
    public required string BackupDirectory { get; init; }
    public required List<ChangedFileRecord> Files { get; init; }
    public required List<MovedFileRecord> Moves { get; init; }
    public List<ChangedFileRecord> DeletedFiles { get; init; } = [];
    public List<string> InteropBackupFiles { get; init; } = [];
    public List<string> Warnings { get; init; } = [];
    public bool Completed { get; set; }
    public bool RolledBack { get; set; }
    public string? PreviousStateJson { get; init; }
}

public sealed record ChangedFileRecord
{
    public required string Path { get; init; }
    public required string BackupPath { get; init; }
    public required string Sha256 { get; init; }
    public required bool ExistedBefore { get; init; }
}

public sealed record MovedFileRecord
{
    public required string Source { get; init; }
    public required string Destination { get; init; }
    public required string BackupPath { get; init; }
    public required string Sha256 { get; init; }
    public required bool SourceDeleted { get; init; }
    public required bool DestinationCreated { get; init; }
}

public sealed record CurateState
{
    public int SchemaVersion { get; init; } = 1;
    public string? ManifestVersion { get; init; }
    public Dictionary<string, string> Answers { get; init; } = new(StringComparer.OrdinalIgnoreCase);
    public string? LastTransactionId { get; init; }
    public string? AppliedVariantId { get; init; }
    public ProfileSnapshot? AppliedProfile { get; init; }
    public List<MovedFileRecord> MovedFiles { get; init; } = [];
    public DateTimeOffset? UpdatedAt { get; init; }
}
