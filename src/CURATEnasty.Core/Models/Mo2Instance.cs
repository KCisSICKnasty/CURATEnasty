namespace CURATEnasty.Core.Models;

public sealed class Mo2Instance
{
    private Mo2Instance(string rootPath, string gamePath, string gameName, string profileName)
    {
        RootPath = Path.GetFullPath(rootPath);
        GamePath = Path.GetFullPath(gamePath);
        GameName = gameName;
        ProfileName = profileName;
    }

    public string RootPath { get; }
    public string GamePath { get; }
    public string GameDataPath => Path.Combine(GamePath, "Data");
    public string GameName { get; }
    public string ProfileName { get; }
    public string ProfilesPath => Path.Combine(RootPath, "profiles");
    public string ModsPath => Path.Combine(RootPath, "mods");
    public string OverwritePath => Path.Combine(RootPath, "overwrite");
    public string PluginDataPath => Path.Combine(RootPath, "plugins", "data");
    public string CurateStatePath => Path.Combine(RootPath, "CURATEnasty", "[NoDelete]");
    public string ProfilePath(string profileName) => ResolveUnder(ProfilesPath, profileName);

    public string ResolveEndpoint(FileEndpoint endpoint)
    {
        var root = endpoint.Root switch
        {
            FileRoot.GameData => GameDataPath,
            FileRoot.Overwrite => OverwritePath,
            FileRoot.Mod => ResolveUnder(ModsPath, endpoint.ModName ?? throw new InvalidDataException("Mod root requires a mod name.")),
            FileRoot.Profile => ProfilePath(endpoint.ProfileName ?? throw new InvalidDataException("Profile root requires a profile name.")),
            FileRoot.Instance => RootPath,
            FileRoot.Game => GamePath,
            _ => throw new InvalidDataException($"Unsupported file root: {endpoint.Root}.")
        };
        return ResolveUnder(root, endpoint.RelativePath);
    }

    public static Mo2Instance Open(string rootPath)
    {
        var root = Path.GetFullPath(rootPath);
        var iniPath = Path.Combine(root, "ModOrganizer.ini");
        if (!File.Exists(iniPath))
            throw new FileNotFoundException("ModOrganizer.ini was not found in the selected MO2 instance.", iniPath);

        var values = ReadGeneralSection(iniPath);
        var gameName = values.GetValueOrDefault("gameName") ?? throw new InvalidDataException("ModOrganizer.ini has no gameName value.");
        var profileName = DecodeValue(values.GetValueOrDefault("selected_profile") ?? "");
        var gamePath = DecodeValue(values.GetValueOrDefault("gamePath") ?? "");
        if (string.IsNullOrWhiteSpace(profileName) || string.IsNullOrWhiteSpace(gamePath))
            throw new InvalidDataException("ModOrganizer.ini must define selected_profile and gamePath.");
        var profilePath = ResolveUnder(Path.Combine(root, "profiles"), profileName);
        if (!Directory.Exists(profilePath))
            throw new DirectoryNotFoundException($"Selected MO2 profile was not found: {profileName}.");
        return new Mo2Instance(root, gamePath, gameName, profileName);
    }

    public static string ResolveUnder(string rootPath, string relativePath)
    {
        if (Path.IsPathRooted(relativePath))
            throw new InvalidDataException("Absolute paths are not allowed in MO2-relative paths.");
        var root = Path.GetFullPath(rootPath).TrimEnd(Path.DirectorySeparatorChar, Path.AltDirectorySeparatorChar);
        var result = Path.GetFullPath(Path.Combine(root, relativePath));
        var prefix = root + Path.DirectorySeparatorChar;
        if (!result.Equals(root, StringComparison.OrdinalIgnoreCase)
            && !result.StartsWith(prefix, StringComparison.OrdinalIgnoreCase))
            throw new InvalidDataException("The requested path escapes its allowed root.");
        return result;
    }

    private static Dictionary<string, string> ReadGeneralSection(string path)
    {
        var values = new Dictionary<string, string>(StringComparer.OrdinalIgnoreCase);
        var inGeneral = false;
        foreach (var raw in File.ReadLines(path))
        {
            var line = raw.Trim();
            if (line.StartsWith('[') && line.EndsWith(']'))
            {
                inGeneral = line.Equals("[General]", StringComparison.OrdinalIgnoreCase);
                continue;
            }
            if (!inGeneral || line.Length == 0 || line.StartsWith(';'))
                continue;
            var split = line.IndexOf('=');
            if (split > 0)
                values[line[..split].Trim()] = line[(split + 1)..].Trim();
        }
        return values;
    }

    private static string DecodeValue(string value)
    {
        if (value.StartsWith("@ByteArray(", StringComparison.Ordinal) && value.EndsWith(')'))
            value = value[11..^1];
        return value.Replace("\\\\", "\\", StringComparison.Ordinal).Replace('/', Path.DirectorySeparatorChar);
    }
}
