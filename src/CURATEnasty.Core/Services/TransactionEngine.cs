using System.Security.Cryptography;
using System.Text;
using System.Text.Json;
using CURATEnasty.Core.Models;

namespace CURATEnasty.Core.Services;

public sealed class TransactionEngine
{
    private static readonly JsonSerializerOptions JsonOptions = new(JsonSerializerDefaults.Web) { WriteIndented = true };
    private readonly InstanceSafety _safety;
    private readonly ProfileSyncBridge _profileSync;
    private readonly CurateLogger _logger;

    public TransactionEngine(InstanceSafety? safety = null, ProfileSyncBridge? profileSync = null, CurateLogger? logger = null)
    {
        _safety = safety ?? new InstanceSafety();
        _profileSync = profileSync ?? new ProfileSyncBridge();
        _logger = logger ?? new CurateLogger();
    }

    public TransactionRecord Apply(Mo2Instance instance, ManifestDocument manifest, VariantDefinition variant, IReadOnlyDictionary<string, string> answers)
    {
        var validation = new ManifestValidator().Validate(manifest);
        if (validation.Count > 0)
            throw new InvalidDataException(string.Join(Environment.NewLine, validation));
        if (!manifest.BaseProfile.Equals(instance.ProfileName, StringComparison.OrdinalIgnoreCase))
            throw new InvalidOperationException($"Select the '{manifest.BaseProfile}' MO2 profile before running CURATEnasty.");
        var selectedVariant = manifest.Variants.SingleOrDefault(item => item.Id.Equals(variant.Id, StringComparison.OrdinalIgnoreCase))
            ?? throw new InvalidDataException($"Variant '{variant.Id}' is not in the manifest.");
        ValidateAnswers(variant, answers);
        _logger.Write(instance, "info", $"Preparing variant '{variant.Id}' for list version {manifest.List.Version}.");
        var issues = _safety.Check(instance, variant.MoveFiles);
        if (issues.Count > 0)
            throw new InvalidOperationException(string.Join(Environment.NewLine, issues));
        ValidateSnapshot(variant.Profile);

        var statePath = Path.Combine(instance.CurateStatePath, "state.json");
        var priorStateJson = File.Exists(statePath) ? File.ReadAllText(statePath) : null;
        var priorState = priorStateJson is null ? null : JsonSerializer.Deserialize<CurateState>(priorStateJson, JsonOptions);
        var appliedProfile = priorState?.ManifestVersion != manifest.List.Version && priorState?.AppliedProfile is not null
            ? new ProfileSnapshotMerger().MergeRetainedMods(instance, variant.Profile, priorState.AppliedProfile)
            : variant.Profile;
        ValidateSnapshot(appliedProfile);
        var priorMoves = priorState?.MovedFiles ?? [];
        var id = $"{DateTimeOffset.UtcNow:yyyyMMddTHHmmssfffZ}-{Guid.NewGuid():N}";
        var backupDirectory = Path.Combine(instance.CurateStatePath, "backups", id);
        Directory.CreateDirectory(backupDirectory);
        var changedFiles = new List<ChangedFileRecord>();
        var movedFiles = new List<MovedFileRecord>();
        var transaction = new TransactionRecord
        {
            Id = id,
            CreatedAt = DateTimeOffset.UtcNow,
            ManifestVersion = manifest.List.Version,
            ProfileName = manifest.BaseProfile,
            BackupDirectory = backupDirectory,
            Files = changedFiles,
            Moves = movedFiles,
            PreviousStateJson = priorStateJson
        };

        try
        {
            var profilePath = instance.ProfilePath(manifest.BaseProfile);
            var profileFiles = new[] { "modlist.txt", "plugins.txt", "loadorder.txt" }
                .Select(file => Path.Combine(profilePath, file)).ToList();
            profileFiles.AddRange(GetProfileSyncPaths(instance, manifest.BaseProfile, appliedProfile));
            profileFiles.AddRange(variant.IniEdits.Select(edit => instance.ResolveEndpoint(edit.File)));
            profileFiles.AddRange(variant.DeleteFiles.Select(deletion => instance.ResolveEndpoint(deletion.File)));
            profileFiles.Add(statePath);
            BackupFiles(profileFiles, backupDirectory, changedFiles);
            var transactionPath = Path.Combine(backupDirectory, "transaction.json");
            PersistTransaction(transactionPath, transaction);

            foreach (var move in variant.MoveFiles)
            {
                var source = instance.ResolveEndpoint(move.Source);
                var destination = instance.ResolveEndpoint(move.Destination);
                if (!File.Exists(source) && File.Exists(destination) && priorMoves.Any(prior =>
                    prior.Source.Equals(source, StringComparison.OrdinalIgnoreCase)
                    && prior.Destination.Equals(destination, StringComparison.OrdinalIgnoreCase)
                    && HashFile(destination).Equals(prior.Sha256, StringComparison.OrdinalIgnoreCase)))
                    continue;
                ApplyMove(source, destination, move.DeleteSourceAfterCopy, backupDirectory, movedFiles);
                PersistTransaction(transactionPath, transaction);
            }

            foreach (var edit in variant.IniEdits)
                IniEditor.Apply(instance.ResolveEndpoint(edit.File), edit);
            foreach (var deletion in variant.DeleteFiles)
            {
                var path = instance.ResolveEndpoint(deletion.File);
                if (File.Exists(path))
                    File.Delete(path);
            }

            try
            {
                var interop = new ModBackupInterop().Create(instance, manifest.List.Version, changedFiles, movedFiles);
                transaction.InteropBackupFiles.AddRange(interop.Files);
                if (interop.Warning is not null)
                {
                    transaction.Warnings.Add(interop.Warning);
                    _logger.Write(instance, "warning", interop.Warning);
                }
            }
            catch (Exception exception)
            {
                transaction.Warnings.Add($"Mod Backup Utility backup could not be created: {exception.Message}");
                _logger.Write(instance, "warning", transaction.Warnings[^1]);
            }

            WriteProfile(profilePath, "modlist.txt", appliedProfile.ModList);
            WriteProfile(profilePath, "plugins.txt", appliedProfile.Plugins);
            WriteProfile(profilePath, "loadorder.txt", appliedProfile.LoadOrder);
            _profileSync.FindGroupFiles(instance, manifest.BaseProfile, appliedProfile);

            var nextState = new CurateState
            {
                ManifestVersion = manifest.List.Version,
                Answers = new Dictionary<string, string>(answers, StringComparer.OrdinalIgnoreCase),
                LastTransactionId = id,
                AppliedVariantId = variant.Id,
                AppliedProfile = appliedProfile,
                MovedFiles = priorMoves.Concat(movedFiles).ToList(),
                UpdatedAt = DateTimeOffset.UtcNow
            };
            transaction.Completed = true;
            PersistTransaction(transactionPath, transaction);
            AtomicWrite(statePath, JsonSerializer.Serialize(nextState, JsonOptions));
            _logger.Write(instance, "info", $"Applied variant '{variant.Id}' in transaction {id}.");
            return transaction;
        }
        catch (Exception exception)
        {
            _logger.Write(instance, "error", $"Applying variant '{variant.Id}' failed: {exception.Message}");
            RollbackInternal(transaction);
            transaction.RolledBack = true;
            PersistTransaction(Path.Combine(backupDirectory, "transaction.json"), transaction);
            throw;
        }
    }

    public void RollbackLast(Mo2Instance instance)
    {
        var statePath = Path.Combine(instance.CurateStatePath, "state.json");
        var backupsRoot = Path.Combine(instance.CurateStatePath, "backups");
        var inProgress = Directory.Exists(backupsRoot)
            ? Directory.EnumerateFiles(backupsRoot, "transaction.json", SearchOption.AllDirectories)
                .Select(path => (Path: path, Record: JsonSerializer.Deserialize<TransactionRecord>(File.ReadAllText(path), JsonOptions)))
                .Where(item => item.Record is { Completed: false, RolledBack: false })
                .OrderByDescending(item => item.Record!.CreatedAt)
                .FirstOrDefault()
            : default;
        string transactionPath;
        TransactionRecord transaction;
        if (inProgress.Record is not null)
        {
            transactionPath = inProgress.Path;
            transaction = inProgress.Record;
        }
        else
        {
            if (!File.Exists(statePath))
                throw new InvalidOperationException("There is no CURATEnasty state to roll back.");
            var state = JsonSerializer.Deserialize<CurateState>(File.ReadAllText(statePath), JsonOptions)
                ?? throw new InvalidDataException("CURATEnasty state is invalid.");
            if (string.IsNullOrWhiteSpace(state.LastTransactionId))
                throw new InvalidOperationException("There is no completed transaction to roll back.");
            transactionPath = Path.Combine(backupsRoot, state.LastTransactionId, "transaction.json");
            transaction = JsonSerializer.Deserialize<TransactionRecord>(File.ReadAllText(transactionPath), JsonOptions)
                ?? throw new InvalidDataException("The last transaction record is invalid.");
        }
        var issues = _safety.Check(instance, []);
        if (issues.Count > 0)
            throw new InvalidOperationException(string.Join(Environment.NewLine, issues));
        RollbackInternal(transaction);
        transaction.RolledBack = true;
        PersistTransaction(transactionPath, transaction);
        _logger.Write(instance, "info", $"Rolled back transaction {transaction.Id}.");
    }

    private IReadOnlyList<string> GetProfileSyncPaths(Mo2Instance instance, string profile, ProfileSnapshot snapshot)
    {
        var probeRoot = Path.Combine(instance.PluginDataPath, "ProfileSync");
        if (!Directory.Exists(probeRoot))
            return [];
        var paths = new List<string>();
        foreach (var file in Directory.EnumerateFiles(probeRoot, "SyncGroups.json", SearchOption.AllDirectories))
        {
            using var document = JsonDocument.Parse(File.ReadAllText(file));
            foreach (var group in document.RootElement.EnumerateObject())
            {
                if (!GetArray(group.Value, "Profiles").Contains(profile, StringComparer.OrdinalIgnoreCase))
                    continue;
                var directory = Path.Combine(Path.GetDirectoryName(file)!, group.Name);
                paths.Add(Path.Combine(directory, group.Name + ".txt"));
                if (TryProperty(group.Value, "StateGroups", out var stateGroups) && stateGroups.ValueKind == JsonValueKind.Object)
                    foreach (var state in stateGroups.EnumerateObject())
                        if (GetArray(state.Value, "Profiles").Contains(profile, StringComparer.OrdinalIgnoreCase))
                            paths.Add(Path.Combine(directory, $"{group.Name}_{state.Name}.txt"));
            }
        }
        return paths;
    }


    private static void BackupFiles(IEnumerable<string> paths, string backupDirectory, ICollection<ChangedFileRecord> records)
    {
        foreach (var path in paths.Distinct(StringComparer.OrdinalIgnoreCase))
        {
            var backupPath = Path.Combine(backupDirectory, "files", $"{Guid.NewGuid():N}-{Path.GetFileName(path)}");
            var existed = File.Exists(path);
            if (existed)
            {
                Directory.CreateDirectory(Path.GetDirectoryName(backupPath)!);
                File.Copy(path, backupPath, true);
            }
            records.Add(new ChangedFileRecord
            {
                Path = path,
                BackupPath = backupPath,
                Sha256 = existed ? HashFile(path) : string.Empty,
                ExistedBefore = existed
            });
        }
    }

    private static void ApplyMove(string source, string destination, bool deleteSource, string backupDirectory, ICollection<MovedFileRecord> records)
    {
        if (!File.Exists(source))
            throw new FileNotFoundException("A file required by the variant is missing.", source);
        if (source.Equals(destination, StringComparison.OrdinalIgnoreCase))
            return;
        Directory.CreateDirectory(Path.GetDirectoryName(destination)!);
        var hash = HashFile(source);
        var backupPath = Path.Combine(backupDirectory, "moved", $"{Guid.NewGuid():N}-{Path.GetFileName(source)}");
        Directory.CreateDirectory(Path.GetDirectoryName(backupPath)!);
        File.Copy(source, backupPath);
        if (!HashFile(backupPath).Equals(hash, StringComparison.OrdinalIgnoreCase))
            throw new IOException($"Source backup verification failed: {source}");
        var existed = File.Exists(destination);
        if (existed && !HashFile(destination).Equals(hash, StringComparison.OrdinalIgnoreCase))
            throw new IOException($"Refusing to overwrite a different file: {destination}");
        if (!existed)
        {
            var temporary = destination + ".curatenasty.tmp";
            File.Copy(source, temporary, false);
            if (!HashFile(temporary).Equals(hash, StringComparison.OrdinalIgnoreCase))
            {
                File.Delete(temporary);
                throw new IOException($"Copied file verification failed: {destination}");
            }
            File.Move(temporary, destination);
        }
        var deleted = false;
        if (deleteSource)
        {
            if (!HashFile(source).Equals(hash, StringComparison.OrdinalIgnoreCase))
                throw new IOException($"Source changed during file move: {source}");
            File.Delete(source);
            deleted = true;
        }
        records.Add(new MovedFileRecord
        {
            Source = source,
            Destination = destination,
            BackupPath = backupPath,
            Sha256 = hash,
            SourceDeleted = deleted,
            DestinationCreated = !existed
        });
    }

    private static void WriteProfile(string profilePath, string fileName, IEnumerable<string> lines)
    {
        var target = Path.Combine(profilePath, fileName);
        AtomicWrite(target, string.Join(Environment.NewLine, lines) + Environment.NewLine);
    }

    private static void AtomicWrite(string path, string contents)
    {
        Directory.CreateDirectory(Path.GetDirectoryName(path)!);
        var temporary = path + ".curatenasty.tmp";
        File.WriteAllText(temporary, contents, new UTF8Encoding(false));
        File.Move(temporary, path, true);
    }

    private static void PersistTransaction(string path, TransactionRecord transaction)
    {
        AtomicWrite(path, JsonSerializer.Serialize(transaction, JsonOptions));
    }

    private static void ValidateAnswers(VariantDefinition variant, IReadOnlyDictionary<string, string> answers)
    {
        foreach (var (key, expected) in variant.When)
            if (!answers.TryGetValue(key, out var actual) || !actual.Equals(expected, StringComparison.OrdinalIgnoreCase))
                throw new InvalidOperationException($"Variant '{variant.Id}' does not match the recorded answer for '{key}'.");
    }

    private static void ValidateSnapshot(ProfileSnapshot snapshot)
    {
        var loadOrder = new HashSet<string>(snapshot.LoadOrder.Select(PluginName), StringComparer.OrdinalIgnoreCase);
        var enabledPlugins = snapshot.Plugins.Where(line => line.StartsWith('*')).Select(line => PluginName(line[1..]));
        var missing = enabledPlugins.Where(plugin => !loadOrder.Contains(plugin)).ToArray();
        if (missing.Length > 0)
            throw new InvalidDataException($"Enabled plugin(s) are missing from loadorder.txt: {string.Join(", ", missing)}.");
    }

    private static string PluginName(string value) => Path.GetFileName(value.Trim());

    private static void RollbackInternal(TransactionRecord transaction)
    {
        foreach (var move in transaction.Moves)
        {
            if (move.SourceDeleted && File.Exists(move.Source))
                throw new IOException($"Rollback stopped because the original path is occupied: {move.Source}");
            if (move.DestinationCreated && File.Exists(move.Destination)
                && !HashFile(move.Destination).Equals(move.Sha256, StringComparison.OrdinalIgnoreCase))
                throw new IOException($"Rollback stopped because a moved file changed after apply: {move.Destination}");
        }
        foreach (var move in transaction.Moves.AsEnumerable().Reverse())
        {
            if (!File.Exists(move.Destination) || !HashFile(move.Destination).Equals(move.Sha256, StringComparison.OrdinalIgnoreCase))
                continue;
            if (move.SourceDeleted)
            {
                Directory.CreateDirectory(Path.GetDirectoryName(move.Source)!);
                File.Copy(move.BackupPath, move.Source);
            }
            if (move.DestinationCreated)
                File.Delete(move.Destination);
        }
        foreach (var file in transaction.Files.AsEnumerable().Reverse())
        {
            if (!file.ExistedBefore)
            {
                if (File.Exists(file.Path))
                    File.Delete(file.Path);
                continue;
            }
            Directory.CreateDirectory(Path.GetDirectoryName(file.Path)!);
            File.Copy(file.BackupPath, file.Path, true);
        }
        var statePath = transaction.Files.FirstOrDefault(file => Path.GetFileName(file.Path).Equals("state.json", StringComparison.OrdinalIgnoreCase))?.Path;
        if (statePath is null)
            return;
        if (transaction.PreviousStateJson is null)
        {
            if (File.Exists(statePath))
                File.Delete(statePath);
        }
        else
            AtomicWrite(statePath, transaction.PreviousStateJson);
    }

    private static string HashFile(string path)
    {
        using var stream = File.OpenRead(path);
        return Convert.ToHexString(SHA256.HashData(stream));
    }

    private static IEnumerable<string> GetArray(JsonElement element, string name)
    {
        if (!TryProperty(element, name, out var array) || array.ValueKind != JsonValueKind.Array)
            return [];
        return array.EnumerateArray().Where(item => item.ValueKind == JsonValueKind.String).Select(item => item.GetString()!);
    }

    private static bool TryProperty(JsonElement element, string name, out JsonElement value)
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
}
