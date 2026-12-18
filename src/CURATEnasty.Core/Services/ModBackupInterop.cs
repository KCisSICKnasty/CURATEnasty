using System.IO.Compression;
using System.Text.Json;
using CURATEnasty.Core.Models;

namespace CURATEnasty.Core.Services;

public sealed class ModBackupInterop
{
    private static readonly JsonSerializerOptions JsonOptions = new() { WriteIndented = true };

    public ModBackupInteropResult Create(Mo2Instance instance, string version, IEnumerable<ChangedFileRecord> changedFiles, IEnumerable<MovedFileRecord> moves)
    {
        var executable = FindExecutable(instance.RootPath);
        if (executable is null)
            return new ModBackupInteropResult([], null);
        var backupRoot = Path.Combine(Path.GetDirectoryName(executable)!, "Backups");
        var settings = LoadMatchingGameSettings(backupRoot, instance.GamePath);
        if (settings is null)
            return new ModBackupInteropResult([], "Mod Backup Utility is present, but no scanned game configuration matches this game folder.");

        var candidates = changedFiles.Where(file => file.ExistedBefore).Select(file => (Path: file.Path, BackupPath: file.BackupPath))
            .Concat(moves.Select(move => (Path: move.Source, BackupPath: move.BackupPath)))
            .GroupBy(item => Path.GetFullPath(item.Path), StringComparer.OrdinalIgnoreCase)
            .Select(group => group.First());
        var entries = new Dictionary<string, List<(string Source, string Entry)>>(StringComparer.OrdinalIgnoreCase);
        foreach (var candidate in candidates)
        {
            var folder = settings.Folders.FirstOrDefault(item => IsUnder(candidate.Path, item.Path));
            if (folder is null || !File.Exists(candidate.BackupPath))
                continue;
            var relative = Path.GetRelativePath(folder.Path, candidate.Path);
            var entryPath = Path.Combine(folder.Name.Replace(' ', '_'), relative).Replace('\\', '/');
            if (!entries.TryGetValue(folder.Name, out var files))
                entries[folder.Name] = files = [];
            files.Add((candidate.BackupPath, entryPath));
        }
        if (entries.Count == 0)
            return new ModBackupInteropResult([], "Mod Backup Utility has no configured folder covering the game files changed by CURATEnasty.");

        var backupId = Guid.NewGuid().ToString();
        var modSettings = new ModBackupSettings
        {
            GameGuid = settings.Guid,
            ModGuid = backupId,
            Name = $"CURATEnasty {version}",
            Description = "Pre-change backup created by CURATEnasty.",
            Folders = entries.Keys.ToList(),
            BackupDate = DateTime.Now
        };
        Directory.CreateDirectory(backupRoot);
        var metadataPath = Path.Combine(backupRoot, $"{settings.Guid}_{backupId}_Backup.json");
        var archivePath = Path.Combine(backupRoot, $"{settings.Guid}_{backupId}_Backup.zip");
        using (var archive = new ZipArchive(new FileStream(archivePath, FileMode.CreateNew, FileAccess.ReadWrite, FileShare.None), ZipArchiveMode.Create))
        {
            foreach (var file in entries.Values.SelectMany(value => value))
            {
                var entry = archive.CreateEntry(file.Entry, CompressionLevel.Optimal);
                using var source = File.OpenRead(file.Source);
                using var destination = entry.Open();
                source.CopyTo(destination);
            }
        }
        try
        {
            File.WriteAllText(metadataPath, JsonSerializer.Serialize(modSettings, JsonOptions));
        }
        catch
        {
            File.Delete(archivePath);
            throw;
        }
        return new ModBackupInteropResult([metadataPath, archivePath], null);
    }

    private static string? FindExecutable(string instanceRoot)
    {
        var candidates = new[]
        {
            Path.Combine(instanceRoot, "ModBackup.exe"),
            Path.Combine(instanceRoot, "modding tools", "ModBackup.exe")
        };
        return candidates.FirstOrDefault(File.Exists);
    }

    private static ModBackupGameSettings? LoadMatchingGameSettings(string backupRoot, string gamePath)
    {
        if (!Directory.Exists(backupRoot))
            return null;
        foreach (var path in Directory.EnumerateFiles(backupRoot, "*_Config.json"))
        {
            try
            {
                using var document = JsonDocument.Parse(File.ReadAllText(path));
                var guid = GetString(document.RootElement, "Guid") ?? Path.GetFileName(path).Split('_')[0];
                var folders = GetFolders(document.RootElement);
                if (folders.Any(folder => IsUnder(gamePath, folder.Path) || IsUnder(folder.Path, gamePath)))
                    return new ModBackupGameSettings(guid, folders);
            }
            catch (JsonException)
            {
            }
        }
        return null;
    }

    private static List<ModBackupFolder> GetFolders(JsonElement root)
    {
        if (!TryGetProperty(root, "Folders", out var array) || array.ValueKind != JsonValueKind.Array)
            return [];
        var result = new List<ModBackupFolder>();
        foreach (var item in array.EnumerateArray())
        {
            var name = GetString(item, "Name");
            var path = GetString(item, "Path");
            if (!string.IsNullOrWhiteSpace(name) && !string.IsNullOrWhiteSpace(path))
                result.Add(new ModBackupFolder(name, path));
        }
        return result;
    }

    private static string? GetString(JsonElement element, string name) =>
        TryGetProperty(element, name, out var value) && value.ValueKind == JsonValueKind.String ? value.GetString() : null;

    private static bool TryGetProperty(JsonElement element, string name, out JsonElement value)
    {
        if (element.ValueKind == JsonValueKind.Object)
            foreach (var property in element.EnumerateObject())
                if (property.Name.Equals(name, StringComparison.OrdinalIgnoreCase))
                {
                    value = property.Value;
                    return true;
                }
        value = default;
        return false;
    }

    private static bool IsUnder(string child, string parent)
    {
        var childPath = Path.GetFullPath(child).TrimEnd(Path.DirectorySeparatorChar, Path.AltDirectorySeparatorChar);
        var parentPath = Path.GetFullPath(parent).TrimEnd(Path.DirectorySeparatorChar, Path.AltDirectorySeparatorChar);
        return childPath.Equals(parentPath, StringComparison.OrdinalIgnoreCase)
            || childPath.StartsWith(parentPath + Path.DirectorySeparatorChar, StringComparison.OrdinalIgnoreCase);
    }

    private sealed record ModBackupGameSettings(string Guid, List<ModBackupFolder> Folders);
    private sealed record ModBackupFolder(string Name, string Path);
    private sealed record ModBackupSettings
    {
        public required string GameGuid { get; init; }
        public required string ModGuid { get; init; }
        public required string Name { get; init; }
        public required string Description { get; init; }
        public required List<string> Folders { get; init; }
        public required DateTime BackupDate { get; init; }
    }
}

public sealed record ModBackupInteropResult(List<string> Files, string? Warning);
