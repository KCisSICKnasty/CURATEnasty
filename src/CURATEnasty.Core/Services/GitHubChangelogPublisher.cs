using System.Net;
using System.Net.Http.Headers;
using System.Text;
using System.Text.Json;
using System.Text.RegularExpressions;

namespace CURATEnasty.Core.Services;

public sealed record GitHubPublishResult(string CommitSha, string FileUrl, string? ReleaseUrl);

public sealed partial class GitHubChangelogPublisher : IDisposable
{
    public const string TokenVariable = "CURATENASTY_GITHUB_TOKEN";
    private static readonly Uri ApiBase = new("https://api.github.com/");
    private readonly HttpClient _client;

    public GitHubChangelogPublisher(string token, HttpMessageHandler? handler = null)
    {
        if (string.IsNullOrWhiteSpace(token))
            throw new InvalidOperationException($"Set {TokenVariable} (or GITHUB_TOKEN) to a GitHub token with contents write access.");
        _client = handler is null ? new HttpClient() : new HttpClient(handler, false);
        _client.BaseAddress = ApiBase;
        _client.DefaultRequestHeaders.UserAgent.Add(new ProductInfoHeaderValue("CURATEnasty", "0.1.0"));
        _client.DefaultRequestHeaders.Accept.Add(new MediaTypeWithQualityHeaderValue("application/vnd.github+json"));
        _client.DefaultRequestHeaders.Add("X-GitHub-Api-Version", "2022-11-28");
        _client.DefaultRequestHeaders.Authorization = new AuthenticationHeaderValue("Bearer", token);
    }

    public static string? TokenFromEnvironment() =>
        Environment.GetEnvironmentVariable(TokenVariable) is { Length: > 0 } token ? token : Environment.GetEnvironmentVariable("GITHUB_TOKEN");

    public static (string Owner, string Repo) ParseRepository(string repository)
    {
        var match = RepoPattern().Match(repository.Trim());
        if (!match.Success)
            throw new InvalidDataException("Repository must look like owner/name.");
        return (match.Groups[1].Value, match.Groups[2].Value);
    }

    public async Task<GitHubPublishResult> PublishAsync(string repository, string branch, string repoPath, string content,
        string message, string? releaseTag, string? releaseBody, CancellationToken cancel = default)
    {
        var (owner, repo) = ParseRepository(repository);
        if (string.IsNullOrWhiteSpace(branch) || branch.Contains("..", StringComparison.Ordinal))
            throw new InvalidDataException("Branch name is invalid.");
        var path = string.Join('/', repoPath.Replace('\\', '/').Split('/', StringSplitOptions.RemoveEmptyEntries).Select(Uri.EscapeDataString));
        if (path.Length == 0 || repoPath.Contains("..", StringComparison.Ordinal))
            throw new InvalidDataException("Repository file path is invalid.");
        var contentsUri = $"repos/{owner}/{repo}/contents/{path}";
        string? sha = null;
        using (var get = await _client.GetAsync($"{contentsUri}?ref={Uri.EscapeDataString(branch)}", cancel))
        {
            if (get.StatusCode == HttpStatusCode.OK)
            {
                using var doc = JsonDocument.Parse(await get.Content.ReadAsStringAsync(cancel));
                sha = doc.RootElement.GetProperty("sha").GetString();
                if (doc.RootElement.TryGetProperty("content", out var existing) && existing.GetString() is { } encoded
                    && Encoding.UTF8.GetString(Convert.FromBase64String(encoded.Replace("\n", ""))) == content)
                    message = "";
            }
            else if (get.StatusCode != HttpStatusCode.NotFound)
                throw await Failure("read the existing changelog", get, cancel);
        }
        string commitSha = "", fileUrl = "";
        if (message.Length > 0)
        {
            var body = new Dictionary<string, object?>
            {
                ["message"] = message,
                ["content"] = Convert.ToBase64String(Encoding.UTF8.GetBytes(content)),
                ["branch"] = branch
            };
            if (sha is not null)
                body["sha"] = sha;
            using var put = await _client.PutAsync(contentsUri, Json(body), cancel);
            if (!put.IsSuccessStatusCode)
                throw await Failure("update the changelog", put, cancel);
            using var doc = JsonDocument.Parse(await put.Content.ReadAsStringAsync(cancel));
            commitSha = doc.RootElement.GetProperty("commit").GetProperty("sha").GetString() ?? "";
            fileUrl = doc.RootElement.GetProperty("content").GetProperty("html_url").GetString() ?? "";
        }
        string? releaseUrl = null;
        if (!string.IsNullOrWhiteSpace(releaseTag))
        {
            var release = new Dictionary<string, object?>
            {
                ["tag_name"] = releaseTag,
                ["target_commitish"] = branch,
                ["name"] = releaseTag,
                ["body"] = releaseBody ?? ""
            };
            using var post = await _client.PostAsync($"repos/{owner}/{repo}/releases", Json(release), cancel);
            if (post.StatusCode == HttpStatusCode.UnprocessableEntity)
                throw new InvalidOperationException($"GitHub refused release '{releaseTag}'; the tag may already exist.");
            if (!post.IsSuccessStatusCode)
                throw await Failure("create the release", post, cancel);
            using var doc = JsonDocument.Parse(await post.Content.ReadAsStringAsync(cancel));
            releaseUrl = doc.RootElement.GetProperty("html_url").GetString();
        }
        return new GitHubPublishResult(commitSha, fileUrl, releaseUrl);
    }

    public void Dispose() => _client.Dispose();

    private static StringContent Json(object value) =>
        new(JsonSerializer.Serialize(value), Encoding.UTF8, "application/json");

    private static async Task<Exception> Failure(string action, HttpResponseMessage response, CancellationToken cancel)
    {
        var text = await response.Content.ReadAsStringAsync(cancel);
        var detail = "";
        try
        {
            using var doc = JsonDocument.Parse(text);
            if (doc.RootElement.TryGetProperty("message", out var msg))
                detail = msg.GetString() ?? "";
        }
        catch (JsonException)
        {
        }
        return new InvalidOperationException($"GitHub could not {action}: {(int)response.StatusCode} {detail}".TrimEnd());
    }

    [GeneratedRegex(@"^([A-Za-z0-9-]{1,39})/([A-Za-z0-9._-]{1,100})$")]
    private static partial Regex RepoPattern();
}
