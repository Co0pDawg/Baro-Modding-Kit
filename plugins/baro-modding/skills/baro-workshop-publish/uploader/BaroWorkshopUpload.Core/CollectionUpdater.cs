using System.Globalization;
using System.Text;

namespace BaroWorkshopUpload.Core;

/// <summary>Steam-free check flow; Steam is reached only through <see cref="IWorkshopClient"/>.</summary>
public static class Checker
{
    /// <summary>Queries zero, one, or many Workshop items and returns a single <see cref="CheckOutcome"/>.</summary>
    public static CheckOutcome Run(CheckCommand command, Func<IWorkshopClient> connect, TextWriter log)
    {
        ArgumentNullException.ThrowIfNull(command);
        ArgumentNullException.ThrowIfNull(connect);
        ArgumentNullException.ThrowIfNull(log);
        using IWorkshopClient client = connect();
        ulong user = client.UserSteamId;
        log.WriteLine($"Steam API started as Barotrauma; user {user}");
        IReadOnlyList<ItemInfo> items = command.ItemIds.Count > 0 ? client.QueryItems(command.ItemIds) : [];
        foreach (ItemInfo info in items)
        {
            if (info.Error is not null)
            {
                log.WriteLine($"item {info.Id}: error {info.Error}");
            }
            else
            {
                log.WriteLine(
                    $"item {info.Id}: '{info.Title}', tags [{string.Join(", ", info.Tags)}], {info.Visibility}, " +
                    $"updated {info.TimeUpdated:u}, {info.AdditionalPreviews} additional preview(s), " +
                    $"{info.Children.Count} child(ren), {(info.IsCollection ? "collection" : "not a collection")}, " +
                    $"metadata '{info.Metadata}'");
            }
        }

        ItemInfo? single = items.Count == 1 ? items[0] : null;
        return new CheckOutcome(true, user.ToString(CultureInfo.InvariantCulture), single, items);
    }
}

/// <summary>Steam-free collection update flow; Steam is reached only through <see cref="IWorkshopClient"/>.</summary>
public static class CollectionUpdater
{
    /// <summary>
    /// Checks collection ownership, adds items not already among its children with AddDependency,
    /// and optionally replaces its description in a description-only update with no change note.
    /// </summary>
    public static CollectionOutcome Run(CollectionCommand command, Func<IWorkshopClient> connect, TextWriter log)
    {
        ArgumentNullException.ThrowIfNull(command);
        ArgumentNullException.ThrowIfNull(connect);
        ArgumentNullException.ThrowIfNull(log);

        if (command.AddIds.Contains(command.CollectionId))
        {
            string error = $"cannot add collection {command.CollectionId} to itself";
            log.WriteLine($"error: {error}");
            return new CollectionOutcome(false, [], [], false, error);
        }

        string? description = null;
        if (command.DescriptionFile is not null)
        {
            string? textError = PublishJob.ValidateTextFile(
                command.DescriptionFile,
                "descriptionFile",
                PublishJob.MaxDescriptionBytes);
            if (textError is not null)
            {
                log.WriteLine($"error: {textError}");
                return new CollectionOutcome(false, [], [], false, textError);
            }

            try
            {
                description = PublishJob.ReadText(command.DescriptionFile);
            }
            catch (Exception ex) when (ex is IOException or UnauthorizedAccessException or DecoderFallbackException)
            {
                log.WriteLine($"error: {ex.Message}");
                return new CollectionOutcome(false, [], [], false, ex.Message);
            }
        }

        List<string> added = [];
        List<string> alreadyIn = [];
        bool descriptionUpdated = false;

        try
        {
            using IWorkshopClient client = connect();
            IReadOnlyList<ItemInfo> queried = client.QueryItems([command.CollectionId]);
            if (queried.Count == 0)
            {
                string error = $"collection {command.CollectionId} was not found";
                log.WriteLine($"error: {error}");
                return new CollectionOutcome(false, added, alreadyIn, descriptionUpdated, error);
            }

            ItemInfo collection = queried[0];
            if (collection.Error is not null)
            {
                string error = $"Item {command.CollectionId}: {collection.Error}.";
                log.WriteLine($"error: {error}");
                return new CollectionOutcome(false, added, alreadyIn, descriptionUpdated, error);
            }

            if (!collection.OwnedByUser)
            {
                string error = $"collection {command.CollectionId} does not belong to the logged-in Steam account";
                log.WriteLine($"error: {error}");
                return new CollectionOutcome(false, added, alreadyIn, descriptionUpdated, error);
            }

            if (!collection.IsCollection)
            {
                string error = $"item {command.CollectionId} ('{collection.Title}') is not a Workshop collection";
                log.WriteLine($"error: {error}");
                return new CollectionOutcome(false, added, alreadyIn, descriptionUpdated, error);
            }

            HashSet<ulong> existing = [.. collection.Children];
            HashSet<ulong> handled = [];
            foreach (ulong childId in command.AddIds)
            {
                if (!handled.Add(childId))
                {
                    continue;
                }

                if (existing.Contains(childId))
                {
                    alreadyIn.Add(Id(childId));
                    log.WriteLine($"already in collection {command.CollectionId}: {childId}");
                }
                else
                {
                    client.AddDependency(command.CollectionId, childId);
                    existing.Add(childId);
                    added.Add(Id(childId));
                    log.WriteLine($"added {childId} to collection {command.CollectionId}");
                }
            }

            if (description is not null)
            {
                IWorkshopUpdate update = client.StartUpdate(command.CollectionId);
                update.SetDescription(description);
                SubmitOutcome submitted = update.Submit(null);
                if (!submitted.Ok)
                {
                    string error = $"SubmitItemUpdate failed: {submitted.Result}";
                    log.WriteLine($"error: {error}");
                    return new CollectionOutcome(false, added, alreadyIn, false, error);
                }

                descriptionUpdated = true;
                log.WriteLine($"updated description of collection {command.CollectionId}");
            }

            return new CollectionOutcome(true, added, alreadyIn, descriptionUpdated, null);
        }
        catch (Exception ex) when (ex is WorkshopException or TimeoutException or IOException or UnauthorizedAccessException or FormatException or DecoderFallbackException)
        {
            log.WriteLine($"error: {ex.Message}");
            return new CollectionOutcome(false, added, alreadyIn, descriptionUpdated, ex.Message);
        }
    }

    private static string Id(ulong id) => id.ToString(CultureInfo.InvariantCulture);
}
