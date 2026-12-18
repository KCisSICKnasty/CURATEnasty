using System.Text;
using System.Text.Json;
using CURATEnasty.Core.Models;

namespace CURATEnasty.Core.Services;

public sealed class CurateStateStore
{
    private static readonly JsonSerializerOptions JsonOptions = new(JsonSerializerDefaults.Web) { WriteIndented = true };

    public CurateState? Load(Mo2Instance instance)
    {
        var path = Path.Combine(instance.CurateStatePath, "state.json");
        return File.Exists(path) ? JsonSerializer.Deserialize<CurateState>(File.ReadAllText(path), JsonOptions) : null;
    }

    public void RecordChoice(Mo2Instance instance, string manifestVersion, IReadOnlyDictionary<string, string> answers)
    {
        var prior = Load(instance);
        var state = new CurateState
        {
            ManifestVersion = manifestVersion,
            Answers = new Dictionary<string, string>(answers, StringComparer.OrdinalIgnoreCase),
            LastTransactionId = prior?.LastTransactionId,
            AppliedVariantId = prior?.AppliedVariantId,
            AppliedProfile = prior?.AppliedProfile,
            MovedFiles = prior?.MovedFiles ?? [],
            UpdatedAt = DateTimeOffset.UtcNow
        };
        var path = Path.Combine(instance.CurateStatePath, "state.json");
        Directory.CreateDirectory(Path.GetDirectoryName(path)!);
        var temp = path + ".curatenasty.tmp";
        File.WriteAllText(temp, JsonSerializer.Serialize(state, JsonOptions), new UTF8Encoding(false));
        File.Move(temp, path, true);
    }
}
