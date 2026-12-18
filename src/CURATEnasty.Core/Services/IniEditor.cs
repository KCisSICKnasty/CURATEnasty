using System.Text;
using CURATEnasty.Core.Models;

namespace CURATEnasty.Core.Services;

public static class IniEditor
{
    public static void Apply(string path, IniEditAction action)
    {
        var lines = File.Exists(path) ? File.ReadAllLines(path).ToList() : [];
        var sectionIndex = -1;
        var nextSection = lines.Count;
        for (var index = 0; index < lines.Count; index++)
        {
            var trimmed = lines[index].Trim();
            if (!trimmed.StartsWith('[') || !trimmed.EndsWith(']'))
                continue;
            if (sectionIndex < 0)
            {
                if (trimmed.Equals($"[{action.Section}]", StringComparison.OrdinalIgnoreCase))
                    sectionIndex = index;
            }
            else
            {
                nextSection = index;
                break;
            }
        }

        if (sectionIndex < 0)
        {
            if (action.Remove)
                return;
            if (lines.Count > 0 && lines[^1].Length > 0)
                lines.Add(string.Empty);
            lines.Add($"[{action.Section}]");
            sectionIndex = lines.Count - 1;
            nextSection = lines.Count;
        }

        var matches = Enumerable.Range(sectionIndex + 1, nextSection - sectionIndex - 1)
            .Where(index => IsKey(lines[index], action.Key)).ToArray();
        if (action.Remove)
        {
            foreach (var index in matches.Reverse())
                lines.RemoveAt(index);
        }
        else if (matches.Length > 0)
        {
            lines[matches[0]] = $"{action.Key}={action.Value}";
            foreach (var index in matches.Skip(1).Reverse())
                lines.RemoveAt(index);
        }
        else
            lines.Insert(nextSection, $"{action.Key}={action.Value}");

        Directory.CreateDirectory(Path.GetDirectoryName(path)!);
        File.WriteAllText(path, string.Join(Environment.NewLine, lines) + Environment.NewLine, new UTF8Encoding(false));
    }

    private static bool IsKey(string line, string key)
    {
        var split = line.IndexOf('=');
        return split > 0 && line[..split].Trim().Equals(key, StringComparison.OrdinalIgnoreCase);
    }
}
