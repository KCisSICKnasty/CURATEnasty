using System.IO.Compression;
using System.Text.Json;
using CURATEnasty.Core.Models;

namespace CURATEnasty.Core.Services;

public sealed class SupportBundleBuilder
{
    public string Create(Mo2Instance instance, string manifestPath, string outputPath)
    {
        var output = Path.GetFullPath(outputPath);
        Directory.CreateDirectory(Path.GetDirectoryName(output)!);
        if (File.Exists(output))
            throw new IOException($"Support bundle already exists: {output}");
        using var archive = ZipFile.Open(output, ZipArchiveMode.Create);
        AddFileIfExists(archive, manifestPath, "curatenasty/curatenasty.json");
        var statePath = Path.Combine(instance.CurateStatePath, "state.json");
        AddFileIfExists(archive, statePath, "curatenasty/state.json");
        var logsPath = Path.Combine(instance.CurateStatePath, "logs");
        AddFolder(archive, logsPath, "curatenasty/logs");
        var backups = Path.Combine(instance.CurateStatePath, "backups");
        if (Directory.Exists(backups))
            foreach (var file in Directory.EnumerateFiles(backups, "transaction.json", SearchOption.AllDirectories))
                AddFileIfExists(archive, file, Path.Combine("curatenasty", "transactions", Path.GetFileName(Path.GetDirectoryName(file)!) + ".json"));
        var environment = new
        {
            createdAt = DateTimeOffset.UtcNow,
            game = instance.GameName,
            profile = instance.ProfileName,
            gamePathExists = Directory.Exists(instance.GamePath),
            gameVersion = File.Exists(Path.Combine(instance.GamePath, "Fallout4.exe"))
                ? System.Diagnostics.FileVersionInfo.GetVersionInfo(Path.Combine(instance.GamePath, "Fallout4.exe")).FileVersion
                : null
        };
        var entry = archive.CreateEntry("environment.json", CompressionLevel.Optimal);
        using var writer = new StreamWriter(entry.Open());
        writer.Write(JsonSerializer.Serialize(environment, new JsonSerializerOptions(JsonSerializerDefaults.Web) { WriteIndented = true }));
        return output;
    }

    private static void AddFolder(ZipArchive archive, string folder, string entryRoot)
    {
        if (!Directory.Exists(folder))
            return;
        foreach (var file in Directory.EnumerateFiles(folder, "*", SearchOption.AllDirectories))
            AddFileIfExists(archive, file, Path.Combine(entryRoot, Path.GetRelativePath(folder, file)));
    }

    private static void AddFileIfExists(ZipArchive archive, string source, string entryName)
    {
        if (!File.Exists(source))
            return;
        archive.CreateEntryFromFile(source, entryName.Replace('\\', '/'), CompressionLevel.Optimal);
    }
}
