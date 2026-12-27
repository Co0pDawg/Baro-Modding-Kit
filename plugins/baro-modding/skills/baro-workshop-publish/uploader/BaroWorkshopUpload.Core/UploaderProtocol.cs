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

    public string Description { get; init; } = "";

    public IReadOnlyList<ulong> Children { get; init; } = [];

    /// <summary>True when the item's file type is a Workshop collection, not a mod.</summary>
    public bool IsCollection { get; init; }

    public string? Error { get; init; }

    /// <summary>An item Steam could not read: only its id and the error are set.</summary>
    public static ItemInfo ErrorItem(ulong id, string error) => new()
    {
        Id = id,
        Title = "",
        Tags = [],
        Visibility = "",
        TimeUpdated = DateTimeOffset.UnixEpoch,
        AdditionalPreviews = 0,
        Metadata = "",
        OwnedByUser = false,
        Error = error,
    };
}

/// <summary>The JSON result of a successful check command.</summary>
public sealed record CheckOutcome(bool Ok, string SteamId, ItemInfo? Item, IReadOnlyList<ItemInfo> Items)
{
    public CheckOutcome(bool ok, string steamId, ItemInfo? item)
        : this(ok, steamId, item, item is not null ? [item] : [])
    {
    }
}

/// <summary>The JSON result of a collection command.</summary>
public sealed record CollectionOutcome(
    bool Ok,
    IReadOnlyList<string> Added,
    IReadOnlyList<string> AlreadyIn,
    bool DescriptionUpdated,
    string? Error);

/// <summary>The JSON result of a describe command.</summary>
public sealed record DescribeOutcome(
    bool Ok,
    string ItemId,
    bool DescriptionUpdated,
    bool NeedsLegalAgreement,
    string? Error);

/// <summary>The JSON result of a usage error or unexpected failure.</summary>
public sealed record ErrorOutcome(bool Ok, string Error);

/// <summary>Serializes uploader results to the single-line camelCase JSON contract read by Python scripts.</summary>
public static class ResultJson
{
    private static readonly JsonSerializerOptions JsonOptions = new() { PropertyNamingPolicy = JsonNamingPolicy.CamelCase };

    public static string Serialize(PublishOutcome outcome) => JsonSerializer.Serialize(outcome, JsonOptions);

    public static string Serialize(CheckOutcome outcome) => JsonSerializer.Serialize(outcome, JsonOptions);

    public static string Serialize(CollectionOutcome outcome) => JsonSerializer.Serialize(outcome, JsonOptions);

    public static string Serialize(DescribeOutcome outcome) => JsonSerializer.Serialize(outcome, JsonOptions);

    public static string Serialize(ErrorOutcome outcome) => JsonSerializer.Serialize(outcome, JsonOptions);
}

/// <summary>Parsed command-line invocation for BaroWorkshopUpload.</summary>
public abstract record CliCommand;

/// <summary>Run the read-only check command.</summary>
public sealed record CheckCommand(IReadOnlyList<ulong> ItemIds, TimeSpan Timeout) : CliCommand;

/// <summary>Run the publish command for a job JSON file.</summary>
public sealed record PublishCommand(string JobPath, TimeSpan Timeout) : CliCommand;

/// <summary>Add items to a collection and/or replace its description.</summary>
public sealed record CollectionCommand(
    ulong CollectionId,
    IReadOnlyList<ulong> AddIds,
    string? DescriptionFile,
    TimeSpan Timeout) : CliCommand;

/// <summary>Replace only the description of one mod item.</summary>
public sealed record DescribeCommand(ulong ItemId, string DescriptionFile, TimeSpan Timeout) : CliCommand;

/// <summary>Invalid command-line arguments.</summary>
public sealed record UsageErrorCommand(string Message) : CliCommand;

/// <summary>Parses BaroWorkshopUpload command-line arguments.</summary>
public static class CommandLine
{
    public const double DefaultTimeoutMinutes = 60;

    private const string UsageText =
        "usage: BaroWorkshopUpload check [--item ID ...] | publish --job JOB.json | collection --id ID [--add ID ...] [--description-file PATH] | describe --id ID --description-file PATH [--timeout-minutes N]";

    public static CliCommand Parse(string[] args)
    {
        ArgumentNullException.ThrowIfNull(args);
        if (args.Length == 0)
        {
            return new UsageErrorCommand(UsageText);
        }

        return args[0] switch
        {
            "check" => ParseCheck(args),
            "publish" => ParsePublish(args),
            "collection" => ParseCollection(args),
            "describe" => ParseDescribe(args),
            _ => new UsageErrorCommand(UsageText),
        };
    }

    private static CliCommand ParseCheck(string[] args)
    {
        List<ulong> items = [];
        HashSet<ulong> seen = [];
        TimeSpan timeout = TimeSpan.FromMinutes(DefaultTimeoutMinutes);
        bool hasTimeout = false;

        int i = 1;
        while (i < args.Length)
        {
            switch (args[i])
            {
                case "--item":
                    i++;
                    int start = i;
                    while (i < args.Length && !args[i].StartsWith("--", StringComparison.Ordinal))
                    {
                        if (!TryParseWorkshopId(args[i], out ulong id))
                        {
                            return new UsageErrorCommand($"--item {args[i]} is not a Workshop item id");
                        }

                        if (seen.Add(id))
                        {
                            items.Add(id);
                        }

                        i++;
                    }

                    if (i == start)
                    {
                        return new UsageErrorCommand(UsageText);
                    }

                    break;
                case "--timeout-minutes":
                    if (hasTimeout || i + 1 >= args.Length)
                    {
                        return new UsageErrorCommand(UsageText);
                    }

                    if (!TryParseTimeout(args[i + 1], out timeout))
                    {
                        return new UsageErrorCommand("--timeout-minutes needs a positive number");
                    }

                    hasTimeout = true;
                    i += 2;
                    break;
                default:
                    return new UsageErrorCommand(UsageText);
            }
        }

        return new CheckCommand(items, timeout);
    }

    private static CliCommand ParsePublish(string[] args)
    {
        string? jobPath = null;
        TimeSpan timeout = TimeSpan.FromMinutes(DefaultTimeoutMinutes);
        bool hasTimeout = false;

        int i = 1;
        while (i < args.Length)
        {
            switch (args[i])
            {
                case "--job":
                    if (jobPath is not null || i + 1 >= args.Length)
                    {
                        return new UsageErrorCommand(UsageText);
                    }

                    jobPath = args[i + 1];
                    i += 2;
                    break;
                case "--timeout-minutes":
                    if (hasTimeout || i + 1 >= args.Length)
                    {
                        return new UsageErrorCommand(UsageText);
                    }

                    if (!TryParseTimeout(args[i + 1], out timeout))
                    {
                        return new UsageErrorCommand("--timeout-minutes needs a positive number");
                    }

                    hasTimeout = true;
                    i += 2;
                    break;
                default:
                    return new UsageErrorCommand(UsageText);
            }
        }

        return jobPath is null ? new UsageErrorCommand(UsageText) : new PublishCommand(jobPath, timeout);
    }

    private static CliCommand ParseCollection(string[] args)
    {
        ulong? collectionId = null;
        List<ulong> addIds = [];
        HashSet<ulong> seen = [];
        string? descriptionFile = null;
        TimeSpan timeout = TimeSpan.FromMinutes(DefaultTimeoutMinutes);
        bool hasTimeout = false;

        int i = 1;
        while (i < args.Length)
        {
            switch (args[i])
            {
                case "--id":
                    if (collectionId is not null || i + 1 >= args.Length)
                    {
                        return new UsageErrorCommand(UsageText);
                    }

                    if (!TryParseWorkshopId(args[i + 1], out ulong parsedId))
                    {
                        return new UsageErrorCommand($"--id {args[i + 1]} is not a Workshop item id");
                    }

                    collectionId = parsedId;
                    i += 2;
                    break;
                case "--add":
                    i++;
                    int start = i;
                    while (i < args.Length && !args[i].StartsWith("--", StringComparison.Ordinal))
                    {
                        if (!TryParseWorkshopId(args[i], out ulong addId))
                        {
                            return new UsageErrorCommand($"--add {args[i]} is not a Workshop item id");
                        }

                        if (seen.Add(addId))
                        {
                            addIds.Add(addId);
                        }

                        i++;
                    }

                    if (i == start)
                    {
                        return new UsageErrorCommand(UsageText);
                    }

                    break;
                case "--description-file":
                    if (descriptionFile is not null || i + 1 >= args.Length || string.IsNullOrWhiteSpace(args[i + 1]))
                    {
                        return new UsageErrorCommand(UsageText);
                    }

                    descriptionFile = args[i + 1];
                    i += 2;
                    break;
                case "--timeout-minutes":
                    if (hasTimeout || i + 1 >= args.Length)
                    {
                        return new UsageErrorCommand(UsageText);
                    }

                    if (!TryParseTimeout(args[i + 1], out timeout))
                    {
                        return new UsageErrorCommand("--timeout-minutes needs a positive number");
                    }

                    hasTimeout = true;
                    i += 2;
                    break;
                default:
                    return new UsageErrorCommand(UsageText);
            }
        }

        if (collectionId is null || (addIds.Count == 0 && descriptionFile is null))
        {
            return new UsageErrorCommand(UsageText);
        }

        return new CollectionCommand(collectionId.Value, addIds, descriptionFile, timeout);
    }

    private static CliCommand ParseDescribe(string[] args)
    {
        // The same options as collection, without --add and with the description file required.
        CliCommand parsed = args.Contains("--add", StringComparer.Ordinal) ? new UsageErrorCommand(UsageText) : ParseCollection(args);
        return parsed is CollectionCommand { DescriptionFile: string file } command
            ? new DescribeCommand(command.CollectionId, file, command.Timeout)
            : parsed;
    }

    private static bool TryParseWorkshopId(string text, out ulong id)
        => ulong.TryParse(text, NumberStyles.None, CultureInfo.InvariantCulture, out id) && id != 0 && text[0] != '0';

    private static bool TryParseTimeout(string text, out TimeSpan timeout)
    {
        if (double.TryParse(text, NumberStyles.Float, CultureInfo.InvariantCulture, out double value)
            && double.IsFinite(value)
            && value > 0)
        {
            timeout = TimeSpan.FromMinutes(value);
            return true;
        }

        timeout = default;
        return false;
    }
}
