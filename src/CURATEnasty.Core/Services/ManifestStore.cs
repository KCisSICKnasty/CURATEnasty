using System.Text;
using System.Text.Json;
using CURATEnasty.Core.Models;

namespace CURATEnasty.Core.Services;

public sealed class ManifestStore
{
    private static readonly JsonSerializerOptions JsonOptions = new(JsonSerializerDefaults.Web) { WriteIndented = true };

    public ManifestDocument Load(string path)
    {
        return JsonSerializer.Deserialize<ManifestDocument>(File.ReadAllText(path), JsonOptions)
            ?? throw new InvalidDataException("Manifest could not be read.");
    }

    public void Save(string path, ManifestDocument manifest)
    {
        var errors = new ManifestValidator().Validate(manifest);
        if (errors.Count > 0)
            throw new InvalidDataException(string.Join(Environment.NewLine, errors));
        Directory.CreateDirectory(Path.GetDirectoryName(Path.GetFullPath(path))!);
        var temporary = path + ".curatenasty.tmp";
        File.WriteAllText(temporary, JsonSerializer.Serialize(manifest, JsonOptions), new UTF8Encoding(false));
        File.Move(temporary, path, true);
    }
}
