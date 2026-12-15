using System.Globalization;
using System.Text.Json;

namespace BaroWorkshopUpload.Core;

/// <summary>What check --item prints about a Workshop item.</summary>
public sealed class ItemInfo
{
    public required ulong Id { get; init; }

    public required string Title { get; init; }

    public required IReadOnlyList<string> Tags { get; init; }

    public required string Visibility { get; init; }

    public required DateTimeOffset TimeUpdated { get; init; }

    public required uint AdditionalPreviews { get; init; }

    public required string Metadata { get; init; }

    public required bool OwnedByUser { get; init; }
}

/// <summary>The JSON result of a successful check command.</summary>
public sealed record CheckOutcome(bool Ok, string SteamId, ItemInfo? Item);

/// <summary>The JSON result of a usage error or unexpected failure.</summary>
public sealed record ErrorOutcome(bool Ok, string Error);

/// <summary>Serializes uploader results to the single-line camelCase JSON contract read by publish.py.</summary>
public static class ResultJson
{
    private static readonly JsonSerializerOptions JsonOptions = new() { PropertyNamingPolicy = JsonNamingPolicy.CamelCase };

    public static string Serialize(PublishOutcome outcome) => JsonSerializer.Serialize(outcome, JsonOptions);

    public static string Serialize(CheckOutcome outcome) => JsonSerializer.Serialize(outcome, JsonOptions);

    public static string Serialize(ErrorOutcome outcome) => JsonSerializer.Serialize(outcome, JsonOptions);
}

/// <summary>Parsed command-line invocation for BaroWorkshopUpload.</summary>
public abstract record CliCommand;

/// <summary>Run the read-only check command.</summary>
public sealed record CheckCommand(ulong? ItemId, TimeSpan Timeout) : CliCommand;

/// <summary>Run the publish command for a job JSON file.</summary>
public sealed record PublishCommand(string JobPath, TimeSpan Timeout) : CliCommand;

/// <summary>Invalid command-line arguments.</summary>
public sealed record UsageErrorCommand(string Message) : CliCommand;

/// <summary>Parses BaroWorkshopUpload command-line arguments.</summary>
public static class CommandLine
{
    public const double DefaultTimeoutMinutes = 60;

    private const string UsageText = "usage: BaroWorkshopUpload check [--item ID] | publish --job JOB.json [--timeout-minutes N]";

    public static CliCommand Parse(string[] args)
    {
        ArgumentNullException.ThrowIfNull(args);
        Dictionary<string, string> options = [];
        for (int i = 1; i + 1 < args.Length; i += 2)
        {
            options[args[i]] = args[i + 1];
        }

        bool pairs = args.Length > 0 && (args.Length - 1) % 2 == 0;
        TimeSpan timeout = TimeSpan.FromMinutes(DefaultTimeoutMinutes);
        if (options.TryGetValue("--timeout-minutes", out string? minutes))
        {
            if (!double.TryParse(minutes, NumberStyles.Float, CultureInfo.InvariantCulture, out double value) || !double.IsFinite(value) || value <= 0)
            {
                return new UsageErrorCommand("--timeout-minutes needs a positive number");
            }

            timeout = TimeSpan.FromMinutes(value);
        }

        switch (pairs ? args[0] : "")
        {
            case "check" when options.Keys.All(k => k is "--item" or "--timeout-minutes"):
                ulong? item = null;
                if (options.TryGetValue("--item", out string? text))
                {
                    if (!ulong.TryParse(text, NumberStyles.None, CultureInfo.InvariantCulture, out ulong parsed) || parsed == 0)
                    {
                        return new UsageErrorCommand($"--item {text} is not a Workshop item id");
                    }

                    item = parsed;
                }

                return new CheckCommand(item, timeout);
            case "publish" when options.ContainsKey("--job") && options.Keys.All(k => k is "--job" or "--timeout-minutes"):
                return new PublishCommand(options["--job"], timeout);
            default:
                return new UsageErrorCommand(UsageText);
        }
    }
}
