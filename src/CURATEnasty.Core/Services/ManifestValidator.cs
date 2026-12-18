using CURATEnasty.Core.Models;

namespace CURATEnasty.Core.Services;

public sealed class ManifestValidator
{
    public IReadOnlyList<string> Validate(ManifestDocument manifest)
    {
        var errors = new List<string>();
        if (manifest.SchemaVersion != 1)
            errors.Add($"Unsupported schemaVersion: {manifest.SchemaVersion}.");
        if (string.IsNullOrWhiteSpace(manifest.List.Name))
            errors.Add("list.name is required.");
        if (string.IsNullOrWhiteSpace(manifest.List.Version))
            errors.Add("list.version is required.");
        if (string.IsNullOrWhiteSpace(manifest.BaseProfile))
            errors.Add("baseProfile is required.");
        foreach (var expectedFile in manifest.List.ExpectedCreations)
            if (Path.IsPathRooted(expectedFile) || HasTraversal(expectedFile) || Path.GetFileName(expectedFile) != expectedFile)
                errors.Add($"Expected Creation Club entry must be a file name: {expectedFile}.");
        if (manifest.List.GameChecks is { } gameChecks)
        {
            ValidateRelativeFile(gameChecks.Executable, "game executable", errors);
            foreach (var path in gameChecks.RequiredFiles)
                ValidateRelativeFile(path, "required game file", errors);
            foreach (var path in gameChecks.AllowedLooseDataFiles)
                ValidateRelativeFile(path, "allowed Data file", errors);
        }

        var questionIds = new HashSet<string>(StringComparer.OrdinalIgnoreCase);
        foreach (var question in manifest.Questions)
        {
            if (string.IsNullOrWhiteSpace(question.Id) || string.IsNullOrWhiteSpace(question.Text))
                errors.Add("Every question needs an id and text.");
            if (!questionIds.Add(question.Id))
                errors.Add($"Duplicate question id: {question.Id}.");
            if (question.Type == QuestionType.Choice && question.Choices.Count < 2)
                errors.Add($"Choice question '{question.Id}' needs at least two choices.");
        }
        foreach (var question in manifest.Questions)
            foreach (var (conditionId, answer) in question.ShowIf)
                ValidateCondition(manifest.Questions, conditionId, answer, $"question '{question.Id}'", errors);

        var variantIds = new HashSet<string>(StringComparer.OrdinalIgnoreCase);
        var defaultVariants = 0;
        foreach (var variant in manifest.Variants)
        {
            if (string.IsNullOrWhiteSpace(variant.Id))
                errors.Add("Every variant needs an id.");
            if (!variantIds.Add(variant.Id))
                errors.Add($"Duplicate variant id: {variant.Id}.");
            if (variant.IsDefault)
                defaultVariants++;
            foreach (var (questionId, answer) in variant.When)
                ValidateCondition(manifest.Questions, questionId, answer, $"variant '{variant.Id}'", errors);
            ValidateUniqueNames(variant.Profile.ModList, $"variant '{variant.Id}' mod list", errors);
            ValidateUniqueNames(variant.Profile.Plugins, $"variant '{variant.Id}' plugins", errors);
            ValidateUniqueNames(variant.Profile.LoadOrder, $"variant '{variant.Id}' load order", errors);
            if (!variant.Profile.ModList.Any(line => line.Length > 0 && line[0] is '+' or '-'))
                errors.Add($"Variant '{variant.Id}' has an empty profile snapshot. Generate it from a real MO2 profile before applying.");
            foreach (var action in variant.MoveFiles)
            {
                ValidateEndpoint(action.Source, variant.Id, "source", errors);
                ValidateEndpoint(action.Destination, variant.Id, "destination", errors);
                if (action.DeleteSourceAfterCopy
                    && action.Source.Root is FileRoot.GameData or FileRoot.Overwrite
                    && action.Destination.Root == FileRoot.Mod
                    && action.Destination.ModName?.Contains("[NoDelete]", StringComparison.OrdinalIgnoreCase) != true)
                    errors.Add($"Variant '{variant.Id}' must put moved game files in a [NoDelete] MO2 mod so Wabbajack updates preserve them.");
            }
            foreach (var edit in variant.IniEdits)
            {
                ValidateEndpoint(edit.File, variant.Id, "INI file", errors);
                if (string.IsNullOrWhiteSpace(edit.Section) || string.IsNullOrWhiteSpace(edit.Key) || (!edit.Remove && edit.Value is null))
                    errors.Add($"Variant '{variant.Id}' has an incomplete INI edit.");
            }
            foreach (var deletion in variant.DeleteFiles)
                ValidateEndpoint(deletion.File, variant.Id, "deleted file", errors);
            foreach (var step in variant.PostSetup)
            {
                if (string.IsNullOrWhiteSpace(step.Title))
                    errors.Add($"Variant '{variant.Id}' contains a post-setup step without a title.");
                foreach (var application in step.Applications)
                    ValidateRelativeFile(application.Path, "post-setup application", errors);
            }
        }
        if (defaultVariants > 1)
            errors.Add("Only one variant may be marked as the default.");

        return errors;
    }

    private static void ValidateUniqueNames(IEnumerable<string> names, string label, ICollection<string> errors)
    {
        var seen = new HashSet<string>(StringComparer.OrdinalIgnoreCase);
        foreach (var name in names)
        {
            if (string.IsNullOrWhiteSpace(name))
                errors.Add($"The {label} contains an empty entry.");
            else if (!seen.Add(name))
                errors.Add($"The {label} contains duplicate '{name}'.");
        }
    }

    private static void ValidateCondition(IEnumerable<QuestionDefinition> questions, string questionId, string answer, string source, ICollection<string> errors)
    {
        var question = questions.SingleOrDefault(item => item.Id.Equals(questionId, StringComparison.OrdinalIgnoreCase));
        if (question is null)
        {
            errors.Add($"{source} references unknown question '{questionId}'.");
            return;
        }
        var accepted = question.Type == QuestionType.YesNo
            ? answer.Equals("yes", StringComparison.OrdinalIgnoreCase) || answer.Equals("no", StringComparison.OrdinalIgnoreCase)
            : question.Choices.Contains(answer, StringComparer.OrdinalIgnoreCase);
        if (!accepted)
            errors.Add($"{source} has invalid answer '{answer}' for '{questionId}'.");
    }

    private static bool HasTraversal(string path) => path.Replace('\\', '/').Split('/').Any(part => part == "..");

    private static void ValidateRelativeFile(string path, string label, ICollection<string> errors)
    {
        if (string.IsNullOrWhiteSpace(path) || Path.IsPathRooted(path) || HasTraversal(path))
            errors.Add($"{label} must stay inside its declared folder: {path}.");
    }

    private static void ValidateEndpoint(FileEndpoint endpoint, string variantId, string label, ICollection<string> errors)
    {
        if (string.IsNullOrWhiteSpace(endpoint.RelativePath) || Path.IsPathRooted(endpoint.RelativePath) || HasTraversal(endpoint.RelativePath))
            errors.Add($"Variant '{variantId}' file move {label} must stay inside its declared root.");
        if (endpoint.Root == FileRoot.Mod && string.IsNullOrWhiteSpace(endpoint.ModName))
            errors.Add($"Variant '{variantId}' file move {label} needs a modName for the Mod root.");
        if (endpoint.Root != FileRoot.Mod && endpoint.ModName is not null)
            errors.Add($"Variant '{variantId}' file move {label} cannot set modName for this root.");
        if (endpoint.Root == FileRoot.Profile && string.IsNullOrWhiteSpace(endpoint.ProfileName))
            errors.Add($"Variant '{variantId}' file move {label} needs a profileName for the Profile root.");
        if (endpoint.Root != FileRoot.Profile && endpoint.ProfileName is not null)
            errors.Add($"Variant '{variantId}' file move {label} cannot set profileName for this root.");
        if (!Enum.IsDefined(endpoint.Root))
            errors.Add($"Variant '{variantId}' file move {label} has an unsupported root.");
    }
}
