using System.Globalization;
using System.Text;

namespace BaroWorkshopUpload.Core;

/// <summary>Steam-free check flow; Steam is reached only through <see cref="IWorkshopClient"/>.</summary>
public static class Checker
{
    /// <summary>The error of an item Steam did not return.</summary>
    public const string NotReturned = "not returned by Steam";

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
        if (command.ItemIds.Count > 1)
        {
            items = InRequestedOrder(command.ItemIds, items);
        }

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

    /// <summary>
    /// One item per requested id, keyed by the id Steam returned: an id Steam did not return becomes
    /// an error item, and an error result never replaces a readable one for the same id.
    /// </summary>
    private static List<ItemInfo> InRequestedOrder(IReadOnlyList<ulong> requested, IReadOnlyList<ItemInfo> returned)
    {
        Dictionary<ulong, ItemInfo> byId = [];
        foreach (ItemInfo item in returned)
        {
            if (!byId.TryGetValue(item.Id, out ItemInfo? seen) || (seen.Error is not null && item.Error is null))
            {
                byId[item.Id] = item;
            }
        }

        return [.. requested.Select(id => byId.TryGetValue(id, out ItemInfo? item) ? item : ItemInfo.ErrorItem(id, NotReturned))];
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

        List<string> added = [];
        List<string> alreadyIn = [];
        bool descriptionUpdated = false;

        CollectionOutcome Fail(string error)
        {
            log.WriteLine($"error: {error}");
            return new CollectionOutcome(false, added, alreadyIn, descriptionUpdated, error);
        }

        if (command.AddIds.Contains(command.CollectionId))
        {
            return Fail($"cannot add collection {command.CollectionId} to itself");
        }

        string? description = null;
        if (command.DescriptionFile is not null)
        {
            try
            {
                string? textError = PublishJob.ValidateTextFile(
                    command.DescriptionFile,
                    "descriptionFile",
                    PublishJob.MaxDescriptionBytes);
                if (textError is not null)
                {
                    return Fail(textError);
                }

                description = PublishJob.ReadText(command.DescriptionFile);
            }
            catch (Exception ex) when (ex is IOException or UnauthorizedAccessException or DecoderFallbackException)
            {
                return Fail($"cannot read descriptionFile {command.DescriptionFile}: {ex.Message}");
            }
        }

        try
        {
            using IWorkshopClient client = connect();
            IReadOnlyList<ItemInfo> queried = client.QueryItems([command.CollectionId]);
            if (queried.Count == 0)
            {
                return Fail($"collection {command.CollectionId} was not found");
            }

            ItemInfo collection = queried[0];
            if (collection.Error is not null)
            {
                return Fail($"Item {command.CollectionId}: {collection.Error}.");
            }

            if (!collection.OwnedByUser)
            {
                return Fail($"collection {command.CollectionId} does not belong to the logged-in Steam account");
            }

            if (!collection.IsCollection)
            {
                return Fail($"item {command.CollectionId} ('{collection.Title}') is not a Workshop collection");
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
                    return Fail($"SubmitItemUpdate failed: {submitted.Result}");
                }

                descriptionUpdated = true;
                log.WriteLine($"updated description of collection {command.CollectionId}");
            }

            return new CollectionOutcome(true, added, alreadyIn, descriptionUpdated, null);
        }
        catch (Exception ex) when (ex is WorkshopException or TimeoutException or IOException or UnauthorizedAccessException or FormatException or DecoderFallbackException)
        {
            return Fail(ex.Message);
        }
    }

    private static string Id(ulong id) => id.ToString(CultureInfo.InvariantCulture);
}
