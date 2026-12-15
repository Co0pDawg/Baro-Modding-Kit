using System.Globalization;
using System.Text.Json;
using BaroWorkshopUpload.Core;

namespace BaroWorkshopUpload;

/// <summary>
/// BaroWorkshopUpload check [--item ID]
/// BaroWorkshopUpload publish --job JOB.json [--timeout-minutes N]
/// Prints one JSON result line on stdout; everything for people goes to stderr.
/// Exit codes: 0 OK, 1 Steam or file failure, 2 usage or invalid job.
/// </summary>
internal static class Program
{
    private static readonly JsonSerializerOptions JsonOptions = new() { PropertyNamingPolicy = JsonNamingPolicy.CamelCase };

    public static int Main(string[] args)
    {
        Dictionary<string, string> options = [];
        for (int i = 1; i + 1 < args.Length; i += 2)
        {
            options[args[i]] = args[i + 1];
        }

        bool pairs = args.Length > 0 && (args.Length - 1) % 2 == 0;
        TimeSpan timeout = TimeSpan.FromMinutes(15);
        if (options.TryGetValue("--timeout-minutes", out string? minutes))
        {
            if (!double.TryParse(minutes, NumberStyles.Float, CultureInfo.InvariantCulture, out double value) || value <= 0)
            {
                return Usage("--timeout-minutes needs a positive number");
            }

            timeout = TimeSpan.FromMinutes(value);
        }

        switch (pairs ? args[0] : "")
        {
            case "check" when options.Keys.All(k => k is "--item" or "--timeout-minutes"):
                ulong? item = null;
                if (options.TryGetValue("--item", out string? text))
                {
                    if (!ulong.TryParse(text, NumberStyles.None, CultureInfo.InvariantCulture, out ulong parsed))
                    {
                        return Usage($"--item {text} is not a Workshop item id");
                    }

                    item = parsed;
                }

                return Check(item, timeout);
            case "publish" when options.ContainsKey("--job") && options.Keys.All(k => k is "--job" or "--timeout-minutes"):
                return Publish(options["--job"], timeout);
            default:
                return Usage("usage: BaroWorkshopUpload check [--item ID] | publish --job JOB.json [--timeout-minutes N]");
        }
    }

    private static int Usage(string message)
    {
        Console.Error.WriteLine(message);
        WriteResult(new { ok = false, error = message });
        return 2;
    }

    private static int Check(ulong? itemId, TimeSpan timeout)
    {
        try
        {
            using SteamWorkshop steam = SteamWorkshop.Start(timeout);
            ulong user = SteamWorkshop.UserSteamId;
            Console.Error.WriteLine($"Steam API started as Barotrauma ({SteamWorkshop.BarotraumaAppId}); user {user}");
            ItemInfo? info = itemId is ulong id ? steam.QueryItem(id) : null;
            if (info is not null)
            {
                Console.Error.WriteLine($"item {info.Id}: '{info.Title}', tags [{string.Join(", ", info.Tags)}], {info.Visibility}, updated {info.TimeUpdated:u}, {info.AdditionalPreviews} additional preview(s), metadata '{info.Metadata}'");
            }

            WriteResult(new { ok = true, steamId = user.ToString(CultureInfo.InvariantCulture), item = info });
            return 0;
        }
        catch (Exception ex) when (IsExpected(ex))
        {
            Console.Error.WriteLine($"error: {ex.Message}");
            WriteResult(new { ok = false, error = ex.Message });
            return 1;
        }
    }

    private static int Publish(string jobPath, TimeSpan timeout)
    {
        PublishJob job;
        try
        {
            job = PublishJob.Parse(File.ReadAllText(jobPath));
        }
        catch (Exception ex) when (ex is JsonException or IOException or UnauthorizedAccessException)
        {
            return Usage($"cannot read the job {jobPath}: {ex.Message}");
        }

        IReadOnlyList<string> errors = job.Validate();
        if (errors.Count > 0)
        {
            return Usage("invalid job: " + string.Join("; ", errors));
        }

        try
        {
            PublishOutcome outcome = Publisher.Run(job, () => SteamWorkshop.Start(timeout), Path.GetTempPath(), Console.Error);
            WriteResult(outcome);
            return outcome.Ok ? 0 : 1;
        }
        catch (Exception ex) when (ex is DllNotFoundException or BadImageFormatException)
        {
            Console.Error.WriteLine($"error: {ex.Message}");
            WriteResult(new { ok = false, error = ex.Message });
            return 1;
        }
    }

    private static bool IsExpected(Exception ex)
        => ex is WorkshopException or TimeoutException or IOException or UnauthorizedAccessException
            or FormatException or DllNotFoundException or BadImageFormatException;

    private static void WriteResult(object result) => Console.Out.WriteLine(JsonSerializer.Serialize(result, JsonOptions));
}
