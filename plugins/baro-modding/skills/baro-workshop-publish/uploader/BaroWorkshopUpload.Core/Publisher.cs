using System.Text;

namespace BaroWorkshopUpload.Core;

/// <summary>The Steam side of Workshop operations. The exe implements it with Steamworks.NET.</summary>
public interface IWorkshopClient : IDisposable
{
    /// <summary>The logged-in user's 64-bit Steam id.</summary>
    ulong UserSteamId { get; }

    /// <summary>Reads one or more Workshop items. Read-only.</summary>
    IReadOnlyList<ItemInfo> QueryItems(IReadOnlyList<ulong> itemIds);

    /// <summary>Creates a new Community item for Barotrauma; throws <see cref="WorkshopException"/> on failure.</summary>
    (ulong Id, bool NeedsLegalAgreement) CreateItem();

    /// <summary>Starts an update of an item; throws <see cref="WorkshopException"/> on failure.</summary>
    IWorkshopUpdate StartUpdate(ulong itemId);

    /// <summary>Adds a child item to a collection or dependency; throws <see cref="WorkshopException"/> on failure.</summary>
    void AddDependency(ulong parentId, ulong childId);
}

/// <summary>One item update. Every setter throws <see cref="WorkshopException"/> when Steam refuses it.</summary>
public interface IWorkshopUpdate
{
    void SetTitle(string title);

    void SetDescription(string description);

    void SetLanguage(string language);

    void SetMetadata(string metadata);

    void SetTags(IReadOnlyList<string> tags);

    void SetVisibility(string visibility);

    void SetContent(string folder);

    void SetPreview(string file);

    void AddGalleryImage(string file);

    SubmitOutcome Submit(string? changeNote);
}

/// <summary>What SubmitItemUpdate returned.</summary>
public sealed record SubmitOutcome(bool Ok, string Result, bool NeedsLegalAgreement);

/// <summary>The uploader's result line.</summary>
public sealed record PublishOutcome(bool Ok, string? WorkshopId, bool Created, bool NeedsLegalAgreement, string? Result, string? Error);

/// <summary>A Steam call failed or returned a non-OK result.</summary>
public sealed class WorkshopException : Exception
{
    public WorkshopException()
    {
    }

    public WorkshopException(string message)
        : base(message)
    {
    }

    public WorkshopException(string message, Exception innerException)
        : base(message, innerException)
    {
    }

    public WorkshopException(string message, string result)
        : base(message)
    {
        Result = result;
    }

    /// <summary>The Steam EResult name, when Steam gave one.</summary>
    public string? Result { get; }
}

/// <summary>The publish flow, mirroring the game's Publish tab; Steam is reached only through <see cref="IWorkshopClient"/>.</summary>
public static class Publisher
{
    /// <summary>
    /// Stages the package, creates the item when the job has no id, records the new id in the LOCAL
    /// filelist before anything is uploaded, sets the item's fields, adds gallery images and submits.
    /// A new item whose id cannot be recorded locally is not uploaded: the outcome names the id.
    /// </summary>
    public static PublishOutcome Run(PublishJob job, Func<IWorkshopClient> connect, string stagingParent, TextWriter log)
    {
        ArgumentNullException.ThrowIfNull(job);
        ArgumentNullException.ThrowIfNull(connect);
        ArgumentNullException.ThrowIfNull(log);
        ulong? workshopId = job.ParsedWorkshopId;
        bool created = false;
        bool needsLegalAgreement = false;
        string? staging = null;
        try
        {
            // Stage a copy without dot-files or *.tmp files, with only filelist.xml rewritten.
            staging = Staging.Create(job.LocalModDir, stagingParent, job.Title, job.ModVersion, job.GameVersion);
            using IWorkshopClient client = connect();
            if (workshopId is null)
            {
                // Create the item, then record its id in the LOCAL filelist at once, before the
                // content upload, so a failed upload is retried as an update and never makes a second item.
                (ulong newId, bool needs) = client.CreateItem();
                workshopId = newId;
                created = true;
                needsLegalAgreement |= needs;
                log.WriteLine($"created Workshop item {newId}");
                log.Flush();
                string localFilelist = Path.Combine(job.LocalModDir, FilelistEditor.FileName);
                try
                {
                    FilelistEditor.EditFile(localFilelist, xml => FilelistEditor.SetWorkshopId(xml, newId));
                }
                catch (Exception ex) when (ex is IOException or UnauthorizedAccessException or FormatException)
                {
                    string error = $"item {newId} was created but could not be recorded in {localFilelist}: {ex.Message}. Nothing was uploaded.";
                    log.WriteLine(error);
                    return new PublishOutcome(false, Id(newId), created, needsLegalAgreement, null, error);
                }

                FilelistEditor.EditFile(Path.Combine(staging, FilelistEditor.FileName), xml => FilelistEditor.SetWorkshopId(xml, newId));
            }

            // Set the fields the game's UgcEditor sets (PublishTab.cs:333-346, UgcEditor.cs:182-240).
            IWorkshopUpdate update = client.StartUpdate(workshopId.Value);
            update.SetTitle(job.Title);
            if (job.DescriptionFile is not null)
            {
                update.SetDescription(PublishJob.ReadText(job.DescriptionFile));
            }

            update.SetLanguage(job.Language);
            update.SetMetadata($"gameversion={job.GameVersion};modversion={job.ModVersion}");
            if (job.Tags is not null)
            {
                update.SetTags(job.Tags);
            }

            if (job.Visibility is not null)
            {
                update.SetVisibility(job.Visibility);
            }

            update.SetContent(Path.GetFullPath(staging));
            if (job.PreviewFile is not null)
            {
                update.SetPreview(Path.GetFullPath(job.PreviewFile));
            }

            // Gallery images are only added; existing additional previews are never removed.
            foreach (string image in job.GalleryFiles)
            {
                update.AddGalleryImage(Path.GetFullPath(image));
            }

            // Submit with the change note.
            SubmitOutcome submitted = update.Submit(PublishJob.ReadText(job.ChangeNoteFile));
            needsLegalAgreement |= submitted.NeedsLegalAgreement;
            log.WriteLine(submitted.Ok ? $"published item {workshopId}" : $"SubmitItemUpdate failed: {submitted.Result}");
            return new PublishOutcome(submitted.Ok, Id(workshopId.Value), created, needsLegalAgreement, submitted.Result, null);
        }
        catch (Exception ex) when (ex is WorkshopException or TimeoutException or IOException or UnauthorizedAccessException or FormatException or DecoderFallbackException)
        {
            log.WriteLine($"error: {ex.Message}");
            return new PublishOutcome(false, workshopId is ulong id ? Id(id) : null, created, needsLegalAgreement, (ex as WorkshopException)?.Result, ex.Message);
        }
        finally
        {
            if (staging is not null)
            {
                Staging.TryDelete(staging, log);
            }
        }
    }

    private static string Id(ulong id) => id.ToString(System.Globalization.CultureInfo.InvariantCulture);
}
