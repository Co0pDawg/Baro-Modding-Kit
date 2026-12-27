using System.Globalization;
using System.Text;

namespace BaroWorkshopUpload.Core;

/// <summary>Steam-free description-only update of one mod item; Steam is reached only through <see cref="IWorkshopClient"/>.</summary>
public static class DescriptionUpdater
{
    /// <summary>
    /// One byte under Steam's 8000: Steam returns a description in an 8000-byte buffer that includes the
    /// terminating NUL, so a longer text could not be read back whole.
    /// </summary>
    public const int MaxBytes = PublishJob.MaxDescriptionBytes - 1;

    /// <summary>
    /// Replaces the description of an owned item that is not a collection. Nothing else is set
    /// (no title, language, metadata, tags, visibility, content or preview) and there is no change note.
    /// </summary>
    public static DescribeOutcome Run(DescribeCommand command, Func<IWorkshopClient> connect, TextWriter log)
    {
        ArgumentNullException.ThrowIfNull(command);
        ArgumentNullException.ThrowIfNull(connect);
        ArgumentNullException.ThrowIfNull(log);
        string itemId = command.ItemId.ToString(CultureInfo.InvariantCulture);

        DescribeOutcome Fail(string error)
        {
            log.WriteLine($"error: {error}");
            return new DescribeOutcome(false, itemId, false, false, error);
        }

        string description;
        try
        {
            if (PublishJob.ValidateTextFile(command.DescriptionFile, "descriptionFile", MaxBytes) is string textError)
            {
                return Fail(textError);
            }

            description = PublishJob.ReadText(command.DescriptionFile);
        }
        catch (Exception ex) when (ex is IOException or UnauthorizedAccessException or DecoderFallbackException)
        {
            return Fail($"cannot read descriptionFile {command.DescriptionFile}: {ex.Message}");
        }

        if (description.Contains('\0', StringComparison.Ordinal))
        {
            return Fail($"descriptionFile {command.DescriptionFile} contains a NUL character");
        }

        try
        {
            using IWorkshopClient client = connect();
            IReadOnlyList<ItemInfo> queried = client.QueryItems([command.ItemId]);
            if (queried.Count == 0)
            {
                return Fail($"item {itemId} was not found");
            }

            ItemInfo item = queried[0];
            if (item.Error is not null)
            {
                return Fail($"Item {itemId}: {item.Error}.");
            }

            if (!item.OwnedByUser)
            {
                return Fail($"item {itemId} ('{item.Title}') does not belong to the logged-in Steam account");
            }

            if (item.IsCollection)
            {
                return Fail($"item {itemId} ('{item.Title}') is a Workshop collection; use the collection command");
            }

            IWorkshopUpdate update = client.StartUpdate(command.ItemId);
            update.SetDescription(description);
            SubmitOutcome submitted = update.Submit(null);
            if (!submitted.Ok)
            {
                return Fail($"SubmitItemUpdate failed: {submitted.Result}") with { NeedsLegalAgreement = submitted.NeedsLegalAgreement };
            }

            log.WriteLine($"updated description of item {itemId}");
            return new DescribeOutcome(true, itemId, true, submitted.NeedsLegalAgreement, null);
        }
        catch (Exception ex) when (ex is WorkshopException or TimeoutException or IOException or UnauthorizedAccessException)
        {
            return Fail(ex.Message);
        }
    }
}
