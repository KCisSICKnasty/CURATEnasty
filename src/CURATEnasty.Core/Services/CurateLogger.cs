using System.Text.Json;
using CURATEnasty.Core.Models;

namespace CURATEnasty.Core.Services;

public sealed class CurateLogger
{
    public string Write(Mo2Instance instance, string level, string message)
    {
        var folder = Path.Combine(instance.CurateStatePath, "logs");
        Directory.CreateDirectory(folder);
        var path = Path.Combine(folder, $"curatenasty-{DateTimeOffset.UtcNow:yyyyMMdd}.jsonl");
        var entry = JsonSerializer.Serialize(new { timestamp = DateTimeOffset.UtcNow, level, message }, new JsonSerializerOptions(JsonSerializerDefaults.Web));
        File.AppendAllText(path, entry + Environment.NewLine);
        return path;
    }
}
