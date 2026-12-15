using System.Globalization;
using System.Text.Json;
using BaroWorkshopUpload.Core;
using Steamworks;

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
            using SteamWorkshop steam = SteamWorkshop.Start();
            ulong user = SteamWorkshop.UserSteamId;
            Console.Error.WriteLine($"Steam API started as Barotrauma ({SteamWorkshop.BarotraumaAppId}); user {user}");
            ItemInfo? info = itemId is ulong id ? steam.QueryItem(id, timeout) : null;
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

        ulong? workshopId = job.ParsedWorkshopId;
        bool created = false;
        bool needsLegalAgreement = false;
        string? staging = null;
        try
        {
            // Step 1-2: a staged copy without dot-files, with only filelist.xml rewritten.
            staging = Staging.Create(job.LocalModDir, Path.GetTempPath(), job.Title, job.ModVersion, job.GameVersion);
            using SteamWorkshop steam = SteamWorkshop.Start();
            if (workshopId is null)
            {
                // Step 3: create the item, then record its id in the LOCAL filelist at once, before the
                // content upload, so a failed upload is retried as an update and never makes a second item.
                (ulong newId, bool needs) = steam.CreateItem(timeout);
                workshopId = newId;
                created = true;
                needsLegalAgreement |= needs;
                Console.Error.WriteLine($"created Workshop item {newId}");
                FilelistEditor.EditFile(Path.Combine(job.LocalModDir, FilelistEditor.FileName), xml => FilelistEditor.SetWorkshopId(xml, newId));
                FilelistEditor.EditFile(Path.Combine(staging, FilelistEditor.FileName), xml => FilelistEditor.SetWorkshopId(xml, newId));
            }

            // Step 4: the same fields the game's UgcEditor sets (PublishTab.cs:333-346, UgcEditor.cs:182-240).
            UGCUpdateHandle_t handle = steam.StartUpdate(workshopId.Value);
            SteamWorkshop.Require(SteamUGC.SetItemTitle(handle, job.Title), "SetItemTitle");
            if (job.DescriptionFile is not null)
            {
                SteamWorkshop.Require(SteamUGC.SetItemDescription(handle, PublishJob.ReadText(job.DescriptionFile)), "SetItemDescription");
            }

            SteamWorkshop.Require(SteamUGC.SetItemUpdateLanguage(handle, job.Language), "SetItemUpdateLanguage");
            SteamWorkshop.Require(SteamUGC.SetItemMetadata(handle, $"gameversion={job.GameVersion};modversion={job.ModVersion}"), "SetItemMetadata");
            if (job.Tags is not null)
            {
                SteamWorkshop.Require(SteamUGC.SetItemTags(handle, [.. job.Tags], false), "SetItemTags");
            }

            if (job.Visibility is not null)
            {
                SteamWorkshop.Require(SteamUGC.SetItemVisibility(handle, SteamWorkshop.ParseVisibility(job.Visibility)), "SetItemVisibility");
            }

            SteamWorkshop.Require(SteamUGC.SetItemContent(handle, Path.GetFullPath(staging)), "SetItemContent");
            if (job.PreviewFile is not null)
            {
                SteamWorkshop.Require(SteamUGC.SetItemPreview(handle, Path.GetFullPath(job.PreviewFile)), "SetItemPreview");
            }

            // Gallery images are only added; existing additional previews are never removed.
            foreach (string image in job.GalleryFiles)
            {
                SteamWorkshop.Require(SteamUGC.AddItemPreviewFile(handle, Path.GetFullPath(image), EItemPreviewType.k_EItemPreviewType_Image), "AddItemPreviewFile");
            }

            // Step 5: submit with the change note and wait.
            SubmitItemUpdateResult_t submitted = steam.Submit(handle, PublishJob.ReadText(job.ChangeNoteFile), timeout);
            needsLegalAgreement |= submitted.m_bUserNeedsToAcceptWorkshopLegalAgreement;
            bool ok = submitted.m_eResult == EResult.k_EResultOK;
            Console.Error.WriteLine(ok ? $"published item {workshopId}" : $"SubmitItemUpdate failed: {submitted.m_eResult}");
            WriteResult(new
            {
                ok,
                workshopId = workshopId.Value.ToString(CultureInfo.InvariantCulture),
                created,
                needsLegalAgreement,
                result = submitted.m_eResult.ToString(),
            });
            return ok ? 0 : 1;
        }
        catch (Exception ex) when (IsExpected(ex))
        {
            Console.Error.WriteLine($"error: {ex.Message}");
            WriteResult(new
            {
                ok = false,
                workshopId = workshopId?.ToString(CultureInfo.InvariantCulture),
                created,
                needsLegalAgreement,
                result = (ex as SteamException)?.Result?.ToString(),
                error = ex.Message,
            });
            return 1;
        }
        finally
        {
            if (staging is not null && Directory.Exists(staging))
            {
                Directory.Delete(staging, recursive: true);
            }
        }
    }

    private static bool IsExpected(Exception ex)
        => ex is SteamException or TimeoutException or IOException or UnauthorizedAccessException
            or FormatException or DllNotFoundException or BadImageFormatException;

    private static void WriteResult(object result) => Console.Out.WriteLine(JsonSerializer.Serialize(result, JsonOptions));
}
