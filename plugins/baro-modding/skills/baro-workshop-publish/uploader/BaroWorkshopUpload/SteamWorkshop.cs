using System.Diagnostics;
using BaroWorkshopUpload.Core;
using Steamworks;

namespace BaroWorkshopUpload;

/// <summary>A Steam API session for Barotrauma (app 602960). Only this file calls Steam.</summary>
internal sealed class SteamWorkshop : IWorkshopClient
{
    public const uint BarotraumaAppId = 602960;

    private static readonly TimeSpan PollInterval = TimeSpan.FromMilliseconds(50);
    private readonly TimeSpan timeout;
    private bool disposed;

    private SteamWorkshop(TimeSpan timeout)
    {
        this.timeout = timeout;
    }

    /// <summary>
    /// Starts the Steam API as Barotrauma. Like the game (Facepunch SteamClient.Init, SteamClient.cs:23-24),
    /// the app id goes in the SteamAppId and SteamGameId environment variables of this process, so no
    /// steam_appid.txt is needed and the working folder does not matter.
    /// </summary>
    public static SteamWorkshop Start(TimeSpan timeout)
    {
        string appId = BarotraumaAppId.ToString(System.Globalization.CultureInfo.InvariantCulture);
        Environment.SetEnvironmentVariable("SteamAppId", appId);
        Environment.SetEnvironmentVariable("SteamGameId", appId);
        ESteamAPIInitResult init = SteamAPI.InitEx(out string message);
        if (init != ESteamAPIInitResult.k_ESteamAPIInitResult_OK)
        {
            throw new WorkshopException($"Steam API init failed ({init}): {message}. Is Steam running and logged in as an owner of Barotrauma?");
        }

        return new SteamWorkshop(timeout);
    }

    public ulong UserSteamId
    {
        get
        {
            ObjectDisposedException.ThrowIf(disposed, this);
            return SteamUser.GetSteamID().m_SteamID;
        }
    }

    /// <summary>Reads one or more Workshop items, including long descriptions and children. Read-only.</summary>
    public IReadOnlyList<ItemInfo> QueryItems(IReadOnlyList<ulong> itemIds)
    {
        ArgumentNullException.ThrowIfNull(itemIds);
        ObjectDisposedException.ThrowIf(disposed, this);
        if (itemIds.Count == 0)
        {
            return [];
        }

        ulong userId = UserSteamId;
        bool single = itemIds.Count == 1;
        List<ItemInfo> results = new(itemIds.Count);
        int pageSize = (int)Constants.kNumUGCResultsPerPage;

        for (int offset = 0; offset < itemIds.Count; offset += pageSize)
        {
            int count = Math.Min(pageSize, itemIds.Count - offset);
            PublishedFileId_t[] batch = new PublishedFileId_t[count];
            for (int j = 0; j < count; j++)
            {
                batch[j] = new PublishedFileId_t(itemIds[offset + j]);
            }

            UGCQueryHandle_t query = SteamUGC.CreateQueryUGCDetailsRequest(batch, (uint)count);
            if (query == UGCQueryHandle_t.Invalid)
            {
                throw new WorkshopException("CreateQueryUGCDetailsRequest returned an invalid handle.");
            }

            try
            {
                Require(SteamUGC.SetReturnMetadata(query, true), "SetReturnMetadata");
                Require(SteamUGC.SetReturnAdditionalPreviews(query, true), "SetReturnAdditionalPreviews");
                Require(SteamUGC.SetReturnLongDescription(query, true), "SetReturnLongDescription");
                Require(SteamUGC.SetReturnChildren(query, true), "SetReturnChildren");
                SteamUGCQueryCompleted_t done = Await<SteamUGCQueryCompleted_t>(
                    SteamUGC.SendQueryUGCRequest(query),
                    timeout,
                    "SendQueryUGCRequest",
                    null);
                if (done.m_eResult != EResult.k_EResultOK || (single && done.m_unNumResultsReturned < 1))
                {
                    throw new WorkshopException($"The item query failed: {done.m_eResult}, {done.m_unNumResultsReturned} result(s).");
                }

                for (uint i = 0; i < done.m_unNumResultsReturned; i++)
                {
                    Require(SteamUGC.GetQueryUGCResult(query, i, out SteamUGCDetails_t details), "GetQueryUGCResult");
                    ulong id = details.m_nPublishedFileId.m_PublishedFileId != 0
                        ? details.m_nPublishedFileId.m_PublishedFileId
                        : (i < (uint)count ? itemIds[offset + (int)i] : 0);
                    if (details.m_eResult != EResult.k_EResultOK)
                    {
                        if (single)
                        {
                            throw new WorkshopException($"Item {id}: {details.m_eResult}.", details.m_eResult.ToString());
                        }

                        results.Add(new ItemInfo
                        {
                            Id = id,
                            Title = "",
                            Tags = [],
                            Visibility = "",
                            TimeUpdated = DateTimeOffset.UnixEpoch,
                            AdditionalPreviews = 0,
                            Metadata = "",
                            OwnedByUser = false,
                            Error = details.m_eResult.ToString(),
                        });
                        continue;
                    }

                    if (!SteamUGC.GetQueryUGCMetadata(query, i, out string metadata, 5000))
                    {
                        metadata = "";
                    }

                    ulong[] children = [];
                    if (details.m_unNumChildren > 0)
                    {
                        PublishedFileId_t[] rawChildren = new PublishedFileId_t[details.m_unNumChildren];
                        Require(SteamUGC.GetQueryUGCChildren(query, i, rawChildren, details.m_unNumChildren), "GetQueryUGCChildren");
                        children = [.. rawChildren.Select(c => c.m_PublishedFileId)];
                    }

                    results.Add(new ItemInfo
                    {
                        Id = id,
                        Title = details.m_rgchTitle ?? "",
                        Tags = (details.m_rgchTags ?? "").Split(',', StringSplitOptions.RemoveEmptyEntries | StringSplitOptions.TrimEntries),
                        Visibility = VisibilityName(details.m_eVisibility),
                        TimeUpdated = DateTimeOffset.FromUnixTimeSeconds(details.m_rtimeUpdated),
                        AdditionalPreviews = SteamUGC.GetQueryUGCNumAdditionalPreviews(query, i),
                        Metadata = metadata,
                        OwnedByUser = details.m_ulSteamIDOwner == userId,
                        Description = details.m_rgchDescription ?? "",
                        Children = children,
                        IsCollection = details.m_eFileType == EWorkshopFileType.k_EWorkshopFileTypeCollection,
                    });
                }
            }
            finally
            {
                SteamUGC.ReleaseQueryUGCRequest(query);
            }
        }

        return results;
    }

    /// <summary>Adds a child item to a collection or dependency via SteamUGC.AddDependency.</summary>
    public void AddDependency(ulong parentId, ulong childId)
    {
        ObjectDisposedException.ThrowIf(disposed, this);
        AddUGCDependencyResult_t done = Await<AddUGCDependencyResult_t>(
            SteamUGC.AddDependency(new PublishedFileId_t(parentId), new PublishedFileId_t(childId)),
            timeout,
            "AddDependency",
            null);
        if (done.m_eResult != EResult.k_EResultOK)
        {
            throw new WorkshopException($"AddDependency({parentId}, {childId}) failed: {done.m_eResult}.", done.m_eResult.ToString());
        }
    }

    /// <summary>
    /// CreateItem(602960, Community), as the game's UgcEditor.SubmitAsync does for a new item
    /// (Facepunch Structs/UgcEditor.cs:144-180).
    /// </summary>
    public (ulong Id, bool NeedsLegalAgreement) CreateItem()
    {
        ObjectDisposedException.ThrowIf(disposed, this);
        CreateItemResult_t created = Await<CreateItemResult_t>(
            SteamUGC.CreateItem(new AppId_t(BarotraumaAppId), EWorkshopFileType.k_EWorkshopFileTypeCommunity), timeout, "CreateItem", null);
        if (created.m_eResult != EResult.k_EResultOK || created.m_nPublishedFileId.m_PublishedFileId == 0)
        {
            throw new WorkshopException($"CreateItem failed: {created.m_eResult}.", created.m_eResult.ToString());
        }

        return (created.m_nPublishedFileId.m_PublishedFileId, created.m_bUserNeedsToAcceptWorkshopLegalAgreement);
    }

    public IWorkshopUpdate StartUpdate(ulong itemId)
    {
        ObjectDisposedException.ThrowIf(disposed, this);
        UGCUpdateHandle_t handle = SteamUGC.StartItemUpdate(new AppId_t(BarotraumaAppId), new PublishedFileId_t(itemId));
        if (handle == UGCUpdateHandle_t.Invalid)
        {
            throw new WorkshopException("StartItemUpdate returned an invalid handle.");
        }

        return new SteamUpdate(handle, timeout);
    }

    public void Dispose()
    {
        if (!disposed)
        {
            disposed = true;
            SteamAPI.Shutdown();
        }
    }

    internal static void Require(bool ok, string call)
    {
        if (!ok)
        {
            throw new WorkshopException($"{call} returned false.");
        }
    }

    /// <summary>
    /// Waits for a call result, pumping SteamAPI.RunCallbacks (required for CallResult delivery).
    /// The CallResult stays referenced until it fires, so it is not collected.
    /// </summary>
    internal static T Await<T>(SteamAPICall_t call, TimeSpan timeout, string name, Action? everySecond)
        where T : struct
    {
        if (call == SteamAPICall_t.Invalid)
        {
            throw new WorkshopException($"{name} returned an invalid call handle.");
        }

        T? result = null;
        bool ioFailure = false;
        using CallResult<T> callResult = CallResult<T>.Create((value, failed) =>
        {
            result = value;
            ioFailure = failed;
        });
        callResult.Set(call);
        Stopwatch clock = Stopwatch.StartNew();
        TimeSpan nextTick = TimeSpan.FromSeconds(1);
        while (result is null)
        {
            SteamAPI.RunCallbacks();
            if (result is not null)
            {
                break;
            }

            if (clock.Elapsed > timeout)
            {
                throw new TimeoutException($"{name} did not finish within {timeout.TotalMinutes:0.#} minutes.");
            }

            if (everySecond is not null && clock.Elapsed >= nextTick)
            {
                everySecond();
                nextTick += TimeSpan.FromSeconds(1);
            }

            Thread.Sleep(PollInterval);
        }

        if (ioFailure)
        {
            throw new WorkshopException($"{name}: Steam reported an I/O failure.");
        }

        return result.Value;
    }

    private static string VisibilityName(ERemoteStoragePublishedFileVisibility visibility) => visibility switch
    {
        ERemoteStoragePublishedFileVisibility.k_ERemoteStoragePublishedFileVisibilityPublic => "public",
        ERemoteStoragePublishedFileVisibility.k_ERemoteStoragePublishedFileVisibilityFriendsOnly => "friends",
        ERemoteStoragePublishedFileVisibility.k_ERemoteStoragePublishedFileVisibilityPrivate => "private",
        ERemoteStoragePublishedFileVisibility.k_ERemoteStoragePublishedFileVisibilityUnlisted => "unlisted",
        _ => visibility.ToString(),
    };
}

/// <summary>One Steamworks item update; every setter's return value is checked.</summary>
internal sealed class SteamUpdate(UGCUpdateHandle_t handle, TimeSpan timeout) : IWorkshopUpdate
{
    public void SetTitle(string title) => SteamWorkshop.Require(SteamUGC.SetItemTitle(handle, title), "SetItemTitle");

    public void SetDescription(string description) => SteamWorkshop.Require(SteamUGC.SetItemDescription(handle, description), "SetItemDescription");

    public void SetLanguage(string language) => SteamWorkshop.Require(SteamUGC.SetItemUpdateLanguage(handle, language), "SetItemUpdateLanguage");

    public void SetMetadata(string metadata) => SteamWorkshop.Require(SteamUGC.SetItemMetadata(handle, metadata), "SetItemMetadata");

    public void SetTags(IReadOnlyList<string> tags) => SteamWorkshop.Require(SteamUGC.SetItemTags(handle, [.. tags], false), "SetItemTags");

    public void SetVisibility(string visibility) => SteamWorkshop.Require(SteamUGC.SetItemVisibility(handle, ParseVisibility(visibility)), "SetItemVisibility");

    public void SetContent(string folder) => SteamWorkshop.Require(SteamUGC.SetItemContent(handle, folder), "SetItemContent");

    public void SetPreview(string file) => SteamWorkshop.Require(SteamUGC.SetItemPreview(handle, file), "SetItemPreview");

    public void AddGalleryImage(string file)
        => SteamWorkshop.Require(SteamUGC.AddItemPreviewFile(handle, file, EItemPreviewType.k_EItemPreviewType_Image), "AddItemPreviewFile");

    /// <summary>SubmitItemUpdate and wait for it, printing progress to stderr about once a second.</summary>
    public SubmitOutcome Submit(string? changeNote)
    {
        SubmitItemUpdateResult_t submitted = SteamWorkshop.Await<SubmitItemUpdateResult_t>(SteamUGC.SubmitItemUpdate(handle, changeNote), timeout, "SubmitItemUpdate", () =>
        {
            EItemUpdateStatus status = SteamUGC.GetItemUpdateProgress(handle, out ulong done, out ulong total);
            Console.Error.WriteLine(total > 0 ? $"  {status}: {done} of {total} bytes" : $"  {status}");
        });
        return new SubmitOutcome(submitted.m_eResult == EResult.k_EResultOK, submitted.m_eResult.ToString(), submitted.m_bUserNeedsToAcceptWorkshopLegalAgreement);
    }

    private static ERemoteStoragePublishedFileVisibility ParseVisibility(string name) => name switch
    {
        "public" => ERemoteStoragePublishedFileVisibility.k_ERemoteStoragePublishedFileVisibilityPublic,
        "friends" => ERemoteStoragePublishedFileVisibility.k_ERemoteStoragePublishedFileVisibilityFriendsOnly,
        "private" => ERemoteStoragePublishedFileVisibility.k_ERemoteStoragePublishedFileVisibilityPrivate,
        "unlisted" => ERemoteStoragePublishedFileVisibility.k_ERemoteStoragePublishedFileVisibilityUnlisted,
        _ => throw new ArgumentOutOfRangeException(nameof(name), name, "Unknown visibility."),
    };
}
