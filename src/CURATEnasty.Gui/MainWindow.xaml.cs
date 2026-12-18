using System.Diagnostics;
using System.IO;
using System.Linq;
using System.Threading.Tasks;
using System.Text.Json;
using System.Windows;
using System.Windows.Controls;
using CURATEnasty.Core.Models;
using CURATEnasty.Core.Services;
using Microsoft.Win32;

namespace CURATEnasty.Gui;

public partial class MainWindow : Window
{
    private static readonly JsonSerializerOptions JsonOptions = new(JsonSerializerDefaults.Web) { WriteIndented = true };
    private readonly string? _requestedRoot;
    private readonly int? _hookProcessId;
    private bool _workflowResumed;
    private Mo2Instance? _instance;
    private ManifestDocument? _manifest;
    private CreationDetectionResult? _detection;
    private InspectionResult? _inspection;
    private CurateState? _previousState;
    private bool _isUpdate;
    private readonly Dictionary<string, string> _answers = new(StringComparer.OrdinalIgnoreCase);
    private readonly CurateStateStore _stateStore = new();
    private int _questionIndex;
    private IReadOnlyList<PostSetupStep> _postSetupSteps = [];
    private int _postSetupIndex;
    private string _postSetupCompletion = "";
    private Action? _continueAction;
    private string? _choice;

    public MainWindow(string? requestedRoot, int? hookProcessId)
    {
        _requestedRoot = requestedRoot;
        _hookProcessId = hookProcessId;
        InitializeComponent();
        Loaded += MainWindow_Loaded;
        Closing += MainWindow_Closing;
    }

    private async void MainWindow_Loaded(object sender, RoutedEventArgs e)
    {
        try
        {
            if (_hookProcessId is int processId)
            {
                PromptText.Text = "Finishing Mod Organizer startup";
                DetailText.Text = "CURATEnasty will continue as soon as Mod Organizer closes.";
                using var organizerProcess = Process.GetProcessById(processId);
                await organizerProcess.WaitForExitAsync();
            }
            _instance = Mo2Instance.Open(SelectRoot());
            var manifestPath = Path.Combine(_instance.RootPath, "CURATEnasty", "curatenasty.json");
            _manifest = JsonSerializer.Deserialize<ManifestDocument>(File.ReadAllText(manifestPath), JsonOptions)
                ?? throw new InvalidDataException("The CURATEnasty manifest is empty.");
            var errors = new ManifestValidator().Validate(_manifest);
            if (errors.Count > 0)
                throw new InvalidDataException(string.Join(Environment.NewLine, errors));
            if (!await ConfirmUpdateAsync())
            {
                Close();
                return;
            }
            _detection = _manifest.List.Game.Equals("Fallout4", StringComparison.OrdinalIgnoreCase)
                ? new CreationDetector().ScanFallout4(_instance, [Path.Combine(_instance.ModsPath, "[NoDelete] CURATEnasty - Quarantined Creations")])
                : new CreationDetectionResult(0, 0, [], []);
            _inspection = new GameInstallInspector().Inspect(_instance, _manifest.List.GameChecks);
            if (_manifest.List.GameChecks is not null && (_inspection.Warnings.Count > 0 || _inspection.MissingRequiredFiles.Count > 0))
            {
                ShowChoices("Game install check", ["Continue"], FormatInspection(_inspection), _ => ContinueAfterPreflight());
                return;
            }
            ContinueAfterPreflight();
        }
        catch (Exception exception)
        {
            RecordGateStatus("failed", exception.Message);
            ShowMessage("Setup couldn't continue", exception.Message);
        }
    }

    private string SelectRoot()
    {
        if (!string.IsNullOrWhiteSpace(_requestedRoot))
            return _requestedRoot;
        var picker = new OpenFileDialog
        {
            Title = "Select ModOrganizer.exe",
            Filter = "Mod Organizer|ModOrganizer.exe",
            CheckFileExists = true
        };
        if (picker.ShowDialog(this) != true)
            throw new OperationCanceledException("Select your Mod Organizer instance to continue.");
        return Path.GetDirectoryName(picker.FileName)!;
    }

    private Task<bool> ConfirmUpdateAsync()
    {
        var statePath = Path.Combine(_instance!.CurateStatePath, "state.json");
        if (!File.Exists(statePath))
            return Task.FromResult(true);
        var state = JsonSerializer.Deserialize<CurateState>(File.ReadAllText(statePath), JsonOptions);
        if (state is null || state.ManifestVersion == _manifest!.List.Version)
            return Task.FromResult(true);
        var result = MessageBox.Show(this,
            "This looks like an update to a list you've already customized. Before continuing, add [NoDelete] to anything you added yourself so Wabbajack keeps it. CURATEnasty will back up the current profile and reapply the saved choices.",
            "Modlist update", MessageBoxButton.OKCancel, MessageBoxImage.Information);
        _previousState = state;
        _isUpdate = result == MessageBoxResult.OK;
        return Task.FromResult(_isUpdate);
    }

    private void ContinueAfterPreflight()
    {
        if (_isUpdate && _previousState is not null)
        {
            foreach (var answer in _previousState.Answers)
                _answers[answer.Key] = answer.Value;
            ContinueFromAnswers();
            return;
        }
        _questionIndex = 0;
        ShowNextQuestion();
    }

    private void ShowNextQuestion()
    {
        while (_questionIndex < _manifest!.Questions.Count)
        {
            var question = _manifest.Questions[_questionIndex++];
            if (!question.ShowIf.All(condition => _answers.TryGetValue(condition.Key, out var answer) && answer.Equals(condition.Value, StringComparison.OrdinalIgnoreCase)))
                continue;
            ShowChoices(question.Text, question.Type == QuestionType.YesNo ? ["yes", "no"] : question.Choices, "Choose an answer to continue.", choice =>
            {
                _answers[question.Id] = choice;
                ShowNextQuestion();
            });
            return;
        }
        ContinueFromAnswers();
    }

    private void ContinueFromAnswers()
    {
        var expectedMissing = _detection!.MissingExpectedFiles.Concat(_manifest!.List.ExpectedCreations.Where(expected =>
            !_detection.FoundFiles.Contains(Path.GetFileName(expected), StringComparer.OrdinalIgnoreCase)))
            .Distinct(StringComparer.OrdinalIgnoreCase).ToArray();
        var creationQuestion = _manifest.Questions.FirstOrDefault(question => question.Detection?.Equals("fallout4:creations", StringComparison.OrdinalIgnoreCase) == true)
            ?? _manifest.Questions.FirstOrDefault();
        var creationAnswer = creationQuestion is not null && _answers.TryGetValue(creationQuestion.Id, out var value) ? value : null;
        var answeredYes = creationAnswer?.Equals("yes", StringComparison.OrdinalIgnoreCase) == true;
        var answeredNo = creationAnswer?.Equals("no", StringComparison.OrdinalIgnoreCase) == true;
        var tailoredQuestion = creationQuestion is null ? null : _manifest.Questions.FirstOrDefault(question =>
            question.ShowIf.TryGetValue(creationQuestion.Id, out var condition) && condition.Equals("yes", StringComparison.OrdinalIgnoreCase));
        var tailoredAnswer = tailoredQuestion is not null && _answers.TryGetValue(tailoredQuestion.Id, out var tailoring) ? tailoring : null;
        var wantsTailored = tailoredAnswer is null ? answeredYes : tailoredAnswer.Equals("yes", StringComparison.OrdinalIgnoreCase);
        if (wantsTailored && (_detection.FoundFiles.Count == 0 || expectedMissing.Length > 0))
        {
            var detail = expectedMissing.Length > 0
                ? $"{expectedMissing.Length} expected file(s) are missing."
                : "No Creation Club files were found in the game Data folder, MO2 Overwrite, or mod content.";
            ShowChoices("The Creations files don't match your answer", ["Continue anyway", "Go back"], detail, choice =>
            {
                if (choice == "Continue anyway")
                    FinishAnswers();
                else
                {
                    _questionIndex = 0;
                    _answers.Clear();
                    ShowNextQuestion();
                }
            });
            return;
        }
        var declinedTailoring = creationAnswer?.Equals("no", StringComparison.OrdinalIgnoreCase) == true
            || tailoredAnswer?.Equals("no", StringComparison.OrdinalIgnoreCase) == true;
        if (declinedTailoring && _detection!.HasCreations)
        {
            ShowChoices("Creation Club files were found", ["Quarantine files", "Continue without changing files"],
                "You said you don't want the Creations version, but files are present. A clean Steam reinstall is the recommended route. You can also move loose CC files into a disabled, protected MO2 mod.",
                choice =>
                {
                    if (choice == "Quarantine files")
                        ApplyQuarantine();
                    else
                        ShowCompletion("No files were changed. For a clean reinstall, follow The Midnight Ride setup instructions.", true);
                });
            return;
        }
        if (declinedTailoring && !answeredNo)
        {
            _stateStore.RecordChoice(_instance!, _manifest!.List.Version, _answers);
            ShowCompletion("You chose the standard list setup. If you want a clean game install, follow The Midnight Ride setup instructions.", true);
            return;
        }
        FinishAnswers();
    }

    private void FinishAnswers()
    {
        var matches = _manifest!.Variants.Where(variant => variant.When.Count > 0 && variant.When.All(condition =>
            _answers.TryGetValue(condition.Key, out var value) && value.Equals(condition.Value, StringComparison.OrdinalIgnoreCase))).ToArray();
        var bestMatches = matches.Where(item => item.When.Count == matches.Max(match => match.When.Count)).ToArray();
        var variant = bestMatches.Length == 1 ? bestMatches[0] : bestMatches.Length > 1
            ? throw new InvalidDataException("More than one variant equally matches those answers.")
            : _manifest.Variants.SingleOrDefault(item => item.IsDefault || item.When.Count == 0);
        if (variant is null)
        {
            _stateStore.RecordChoice(_instance!, _manifest.List.Version, _answers);
            ShowCompletion("Your answers don't require a profile change. Setup can continue.", false);
            return;
        }
        ShowChoices("Ready to apply your choices", ["Apply changes", "Cancel"],
            $"CURATEnasty will back up your profile first, then apply '{variant.Id}'.", choice =>
            {
                if (choice != "Apply changes")
                {
                    _stateStore.RecordChoice(_instance!, _manifest!.List.Version, _answers);
                    Close();
                    return;
                }
                var record = new TransactionEngine().Apply(_instance!, _manifest!, variant, _answers);
                var details = $"Your choices are applied. A backup was saved here:\n{record.BackupDirectory}";
                if (record.InteropBackupFiles.Count > 0)
                    details += "\nA Mod Backup Utility compatible backup was also created.";
                if (record.Warnings.Count > 0)
                    details += "\n\n" + string.Join(Environment.NewLine, record.Warnings);
                RunPostSetup(variant.PostSetup, details);
            });
    }

    private void ApplyQuarantine()
    {
        var profile = _instance!.ProfilePath(_manifest!.BaseProfile);
        var quarantineMod = "[NoDelete] CURATEnasty - Quarantined Creations";
        var modList = File.ReadAllLines(Path.Combine(profile, "modlist.txt")).ToList();
        if (!modList.Any(line => line.Length > 1 && line[1..].Equals(quarantineMod, StringComparison.OrdinalIgnoreCase)))
            modList.Add("-" + quarantineMod);
        var snapshot = new ProfileSnapshot
        {
            ModList = modList,
            Plugins = File.ReadAllLines(Path.Combine(profile, "plugins.txt")).ToList(),
            LoadOrder = File.ReadAllLines(Path.Combine(profile, "loadorder.txt")).ToList()
        };
        var moves = new List<MoveFileAction>();
        var index = 0;
        foreach (var (root, kind) in new[] { (_instance.GameDataPath, FileRoot.GameData), (_instance.OverwritePath, FileRoot.Overwrite) })
        {
            if (!Directory.Exists(root))
                continue;
            foreach (var file in Directory.EnumerateFiles(root, "cc*", SearchOption.AllDirectories).Where(file => CreationDetector.IsCreationFile(Path.GetFileName(file))))
            {
                moves.Add(new MoveFileAction
                {
                    Source = new FileEndpoint { Root = kind, RelativePath = Path.GetRelativePath(root, file) },
                    Destination = new FileEndpoint { Root = FileRoot.Mod, ModName = quarantineMod, RelativePath = $"quarantined-{index++}-{Path.GetFileName(file)}" }
                });
            }
        }
        if (moves.Count == 0)
        {
            ShowCompletion("No loose Creation Club files in Data or Overwrite need quarantine. Files already in mods were left alone.", true);
            return;
        }
        var variant = new VariantDefinition { Id = "quarantine-no-ae", When = _answers, Profile = snapshot, MoveFiles = moves };
        var quarantineManifest = _manifest with { Variants = _manifest.Variants.Append(variant).ToList() };
        var record = new TransactionEngine().Apply(_instance, quarantineManifest, variant, _answers);
        ShowCompletion($"Moved {moves.Count} loose file(s) into a disabled [NoDelete] mod. You can undo this from the Rollback command. For the clean reinstall path, see The Midnight Ride setup instructions.\nBackup: {record.BackupDirectory}", true);
    }

    private void ShowChoices(string prompt, IReadOnlyList<string> choices, string detail, Action<string> onContinue)
    {
        PromptText.Text = prompt;
        DetailText.Text = detail;
        StatusText.Text = _instance is null ? "" : $"{_manifest?.List.Name} · {_instance.GameName}";
        ChoicesPanel.Children.Clear();
        _choice = null;
        foreach (var choice in choices)
        {
            var button = new RadioButton
            {
                Content = choice,
                Tag = choice,
                Margin = new Thickness(0, 6, 0, 6),
                Padding = new Thickness(12, 8, 12, 8),
                FontSize = 15,
                GroupName = "curatenasty-answers"
            };
            button.Checked += (_, _) => _choice = (string)button.Tag;
            ChoicesPanel.Children.Add(button);
        }
        _continueAction = () => onContinue(_choice ?? throw new InvalidOperationException("Choose an answer first."));
        ContinueButton.IsEnabled = true;
        ContinueButton.Content = "Continue";
    }

    private void ShowMessage(string prompt, string detail)
    {
        PromptText.Text = prompt;
        DetailText.Text = detail;
        ChoicesPanel.Children.Clear();
        ContinueButton.IsEnabled = true;
        ContinueButton.Content = "Close";
        _continueAction = () =>
        {
            RecordGateStatus("deferred", "User closed the setup window.");
            Close();
        };
    }

    private void ShowCompletion(string detail, bool showLink)
    {
        PromptText.Text = "Setup is ready";
        DetailText.Text = detail;
        ChoicesPanel.Children.Clear();
        if (showLink)
        {
            var link = new Button
            {
                Content = "Open The Midnight Ride setup instructions",
                HorizontalAlignment = HorizontalAlignment.Left,
                Margin = new Thickness(0, 12, 0, 0),
                Padding = new Thickness(12, 8, 12, 8)
            };
            link.Click += (_, _) => Process.Start(new ProcessStartInfo("https://themidnightride.moddinglinked.com/setup.html") { UseShellExecute = true });
            ChoicesPanel.Children.Add(link);
        }
        StatusText.Text = "You can now open Mod Organizer.";
        ContinueButton.Content = "Finish";
        RecordGateStatus("complete", string.Empty);
        _continueAction = ResumeWorkflow;
        AddSupportBundleButton();
    }

    private void RunPostSetup(IReadOnlyList<PostSetupStep> steps, string completionText)
    {
        if (steps.Count == 0)
        {
            ShowCompletion(completionText, false);
            return;
        }
        _postSetupSteps = steps;
        _postSetupIndex = 0;
        _postSetupCompletion = completionText;
        ShowPostSetupStep();
    }

    private void ShowPostSetupStep()
    {
        if (_postSetupIndex >= _postSetupSteps.Count)
        {
            ShowCompletion(_postSetupCompletion, false);
            return;
        }
        var step = _postSetupSteps[_postSetupIndex];
        ShowChoices(step.Title, step.Applications.Count > 0 ? ["Run applications", "Skip this step"] : ["Continue"], step.Instructions, choice =>
        {
            if (choice == "Run applications")
                ExecutePostSetupStep(step);
            else
            {
                _postSetupIndex++;
                ShowPostSetupStep();
            }
        });
    }

    private async void ExecutePostSetupStep(PostSetupStep step)
    {
        ContinueButton.IsEnabled = false;
        StatusText.Text = "Running setup application(s)…";
        try
        {
            await new PostSetupRunner().RunAsync(_instance!, step);
            _postSetupIndex++;
            ShowPostSetupStep();
        }
        catch (Exception exception)
        {
            ShowMessage("Setup step couldn't finish", exception.Message);
        }
    }

    private void AddSupportBundleButton()
    {
        if (_instance is null || _manifest is null)
            return;
        var button = new Button
        {
            Content = "Create support bundle",
            HorizontalAlignment = HorizontalAlignment.Left,
            Margin = new Thickness(0, 12, 0, 0),
            Padding = new Thickness(12, 8, 12, 8)
        };
        button.Click += (_, _) =>
        {
            var dialog = new SaveFileDialog
            {
                Title = "Save CURATEnasty support bundle",
                FileName = "CURATEnasty-support.zip",
                Filter = "ZIP archive|*.zip",
                AddExtension = true,
                DefaultExt = ".zip"
            };
            if (dialog.ShowDialog(this) == true)
            {
                try
                {
                    var manifestPath = Path.Combine(_instance.RootPath, "CURATEnasty", "curatenasty.json");
                    var path = new SupportBundleBuilder().Create(_instance, manifestPath, dialog.FileName);
                    StatusText.Text = $"Support bundle saved: {path}";
                }
                catch (Exception exception)
                {
                    MessageBox.Show(this, exception.Message, "Support bundle", MessageBoxButton.OK, MessageBoxImage.Error);
                }
            }
        };
        ChoicesPanel.Children.Add(button);
    }

    private static string FormatInspection(InspectionResult result)
    {
        var lines = new List<string>();
        if (result.MatchedGameBuild is not null)
            lines.Add($"Recognized game build: {result.MatchedGameBuild}.");
        else if (result.ExecutableVersion is not null)
            lines.Add($"Game executable version: {result.ExecutableVersion}.");
        if (result.MissingRequiredFiles.Count > 0)
            lines.Add("Missing required files: " + string.Join(", ", result.MissingRequiredFiles));
        if (result.UnexpectedDataFiles.Count > 0)
            lines.Add("Loose Data files outside the curator allowlist: " + string.Join(", ", result.UnexpectedDataFiles.Take(12)));
        lines.AddRange(result.Warnings);
        return string.Join(Environment.NewLine + Environment.NewLine, lines);
    }

    private void ContinueButton_Click(object sender, RoutedEventArgs e)
    {
        try
        {
            _continueAction?.Invoke();
        }
        catch (Exception exception)
        {
            ShowMessage("Setup couldn't continue", exception.Message);
        }
    }

    private void MainWindow_Closing(object? sender, System.ComponentModel.CancelEventArgs e)
    {
        if (!_workflowResumed && _hookProcessId.HasValue)
        {
            RecordGateStatus("deferred", "Setup window closed before finishing.");
            LaunchNextProcess();
        }
    }

    private void ResumeWorkflow()
    {
        if (_workflowResumed || _instance is null || !_hookProcessId.HasValue)
        {
            Close();
            return;
        }
        LaunchNextProcess();
        Close();
    }

    private void LaunchNextProcess()
    {
        if (_workflowResumed || _instance is null || !_hookProcessId.HasValue)
            return;
        _workflowResumed = true;
        var setupExe = Path.Combine(_instance.RootPath, "ModSetup.exe");
        var setupSteps = Path.Combine(_instance.RootPath, "setup_steps.json");
        var target = File.Exists(setupExe) && File.Exists(setupSteps) ? setupExe : Path.Combine(_instance.RootPath, "ModOrganizer.exe");
        Process.Start(new ProcessStartInfo(target) { WorkingDirectory = _instance.RootPath, UseShellExecute = false });
    }

    private void RecordGateStatus(string status, string detail)
    {
        if (_instance is null)
            return;
        try
        {
            var folder = _instance.CurateStatePath;
            Directory.CreateDirectory(folder);
            var record = JsonSerializer.Serialize(new { manifestVersion = _manifest?.List.Version, status, detail, updatedAt = DateTimeOffset.UtcNow }, JsonOptions);
            var path = Path.Combine(folder, "gate.json");
            File.WriteAllText(path + ".tmp", record);
            File.Move(path + ".tmp", path, true);
        }
        catch
        {
        }
    }
}
