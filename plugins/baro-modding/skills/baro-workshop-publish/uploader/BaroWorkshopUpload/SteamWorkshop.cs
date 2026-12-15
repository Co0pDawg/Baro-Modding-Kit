using System.Diagnostics;
using Steamworks;

namespace BaroWorkshopUpload;

/// <summary>A Steam API session for Barotrauma (app 602960). Only this class calls Steam.</summary>
internal sealed class SteamWorkshop : IDisposable
{
    public const uint BarotraumaAppId = 602960;

    private static readonly TimeSpan PollInterval = TimeSpan.FromMilliseconds(50);
    private bool disposed;

    private SteamWorkshop()
    {
    }

    /// <summary>
    /// Starts the Steam API as Barotrauma. Like the game (Facepunch SteamClient.Init, SteamClient.cs:23-24),
    /// the app id goes in the SteamAppId and SteamGameId environment variables of this process, so no
    /// steam_appid.txt is needed and the working folder does not matter.
    /// </summary>
    public static SteamWorkshop Start()
    {
        string appId = BarotraumaAppId.ToString(System.Globalization.CultureInfo.InvariantCulture);
        Environment.SetEnvironmentVariable("SteamAppId", appId);
        Environment.SetEnvironmentVariable("SteamGameId", appId);
        ESteamAPIInitResult init = SteamAPI.InitEx(out string message);
        if (init != ESteamAPIInitResult.k_ESteamAPIInitResult_OK)
        {
            throw new SteamException($"Steam API init failed ({init}): {message}. Is Steam running and logged in as an owner of Barotrauma?");
        }

        return new SteamWorkshop();
    }

    public static ulong UserSteamId => SteamUser.GetSteamID().m_SteamID;

    /// <summary>Reads one Workshop item. Read-only.</summary>
    public ItemInfo QueryItem(ulong itemId, TimeSpan timeout)
    {
        ObjectDisposedException.ThrowIf(disposed, this);
        UGCQueryHandle_t query = SteamUGC.CreateQueryUGCDetailsRequest([new PublishedFileId_t(itemId)], 1);
        if (query == UGCQueryHandle_t.Invalid)
        {
            throw new SteamException("CreateQueryUGCDetailsRequest returned an invalid handle.");
        }

        try
        {
            Require(SteamUGC.SetReturnMetadata(query, true), "SetReturnMetadata");
            Require(SteamUGC.SetReturnAdditionalPreviews(query, true), "SetReturnAdditionalPreviews");
            SteamUGCQueryCompleted_t done = Await<SteamUGCQueryCompleted_t>(SteamUGC.SendQueryUGCRequest(query), timeout, "SendQueryUGCRequest", null);
            if (done.m_eResult != EResult.k_EResultOK || done.m_unNumResultsReturned < 1)
            {
                throw new SteamException($"The item query failed: {done.m_eResult}, {done.m_unNumResultsReturned} result(s).");
            }

            Require(SteamUGC.GetQueryUGCResult(query, 0, out SteamUGCDetails_t details), "GetQueryUGCResult");
            if (details.m_eResult != EResult.k_EResultOK)
            {
                throw new SteamException($"Item {itemId}: {details.m_eResult}.");
            }

            if (!SteamUGC.GetQueryUGCMetadata(query, 0, out string metadata, 5000))
            {
                metadata = "";
            }

            return new ItemInfo
            {
                Id = itemId,
                Title = details.m_rgchTitle,
                Tags = details.m_rgchTags.Split(',', StringSplitOptions.RemoveEmptyEntries | StringSplitOptions.TrimEntries),
                Visibility = VisibilityName(details.m_eVisibility),
                TimeUpdated = DateTimeOffset.FromUnixTimeSeconds(details.m_rtimeUpdated),
                AdditionalPreviews = SteamUGC.GetQueryUGCNumAdditionalPreviews(query, 0),
                Metadata = metadata,
                OwnedByUser = details.m_ulSteamIDOwner == UserSteamId,
            };
        }
        finally
        {
            SteamUGC.ReleaseQueryUGCRequest(query);
        }
    }

    /// <summary>
    /// CreateItem(602960, Community), as the game's UgcEditor.SubmitAsync does for a new item
    /// (Facepunch Structs/UgcEditor.cs:144-180). Returns the id and the legal-agreement flag.
    /// </summary>
    public (ulong Id, bool NeedsLegalAgreement) CreateItem(TimeSpan timeout)
    {
        ObjectDisposedException.ThrowIf(disposed, this);
        CreateItemResult_t created = Await<CreateItemResult_t>(
            SteamUGC.CreateItem(new AppId_t(BarotraumaAppId), EWorkshopFileType.k_EWorkshopFileTypeCommunity), timeout, "CreateItem", null);
        if (created.m_eResult != EResult.k_EResultOK || created.m_nPublishedFileId.m_PublishedFileId == 0)
        {
            throw new SteamException($"CreateItem failed: {created.m_eResult}.", created.m_eResult);
        }

        return (created.m_nPublishedFileId.m_PublishedFileId, created.m_bUserNeedsToAcceptWorkshopLegalAgreement);
    }

    /// <summary>Starts an item update; every setter's result is checked by the caller through <see cref="Require"/>.</summary>
    public UGCUpdateHandle_t StartUpdate(ulong itemId)
    {
        ObjectDisposedException.ThrowIf(disposed, this);
        UGCUpdateHandle_t handle = SteamUGC.StartItemUpdate(new AppId_t(BarotraumaAppId), new PublishedFileId_t(itemId));
        if (handle == UGCUpdateHandle_t.Invalid)
        {
            throw new SteamException("StartItemUpdate returned an invalid handle.");
        }

        return handle;
    }

    /// <summary>SubmitItemUpdate and wait for it, printing progress to stderr about once a second.</summary>
    public SubmitItemUpdateResult_t Submit(UGCUpdateHandle_t handle, string changeNote, TimeSpan timeout)
    {
        ObjectDisposedException.ThrowIf(disposed, this);
        return Await<SubmitItemUpdateResult_t>(SteamUGC.SubmitItemUpdate(handle, changeNote), timeout, "SubmitItemUpdate", () =>
        {
            EItemUpdateStatus status = SteamUGC.GetItemUpdateProgress(handle, out ulong done, out ulong total);
            Console.Error.WriteLine(total > 0 ? $"  {status}: {done} of {total} bytes" : $"  {status}");
        });
    }

    public static ERemoteStoragePublishedFileVisibility ParseVisibility(string name) => name switch
    {
        "public" => ERemoteStoragePublishedFileVisibility.k_ERemoteStoragePublishedFileVisibilityPublic,
        "friends" => ERemoteStoragePublishedFileVisibility.k_ERemoteStoragePublishedFileVisibilityFriendsOnly,
        "private" => ERemoteStoragePublishedFileVisibility.k_ERemoteStoragePublishedFileVisibilityPrivate,
        "unlisted" => ERemoteStoragePublishedFileVisibility.k_ERemoteStoragePublishedFileVisibilityUnlisted,
        _ => throw new ArgumentOutOfRangeException(nameof(name), name, "Unknown visibility."),
    };

    public static void Require(bool ok, string call)
    {
        if (!ok)
        {
            throw new SteamException($"{call} returned false.");
        }
    }

    public void Dispose()
    {
        if (!disposed)
        {
            disposed = true;
            SteamAPI.Shutdown();
        }
    }

    private static string VisibilityName(ERemoteStoragePublishedFileVisibility visibility) => visibility switch
    {
        ERemoteStoragePublishedFileVisibility.k_ERemoteStoragePublishedFileVisibilityPublic => "public",
        ERemoteStoragePublishedFileVisibility.k_ERemoteStoragePublishedFileVisibilityFriendsOnly => "friends",
        ERemoteStoragePublishedFileVisibility.k_ERemoteStoragePublishedFileVisibilityPrivate => "private",
        ERemoteStoragePublishedFileVisibility.k_ERemoteStoragePublishedFileVisibilityUnlisted => "unlisted",
        _ => visibility.ToString(),
    };

    /// <summary>
    /// Waits for a call result, pumping SteamAPI.RunCallbacks (required for CallResult delivery).
    /// The CallResult stays referenced until it fires, so it is not collected.
    /// </summary>
    private static T Await<T>(SteamAPICall_t call, TimeSpan timeout, string name, Action? everySecond)
        where T : struct
    {
        if (call == SteamAPICall_t.Invalid)
        {
            throw new SteamException($"{name} returned an invalid call handle.");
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
            throw new SteamException($"{name}: Steam reported an I/O failure.");
        }

        return result.Value;
    }
}

/// <summary>What check --item prints about a Workshop item.</summary>
internal sealed class ItemInfo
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

/// <summary>A Steam call failed or returned a non-OK result.</summary>
internal sealed class SteamException : Exception
{
    public SteamException()
    {
    }

    public SteamException(string message)
        : base(message)
    {
    }

    public SteamException(string message, Exception innerException)
        : base(message, innerException)
    {
    }

    public SteamException(string message, EResult result)
        : base(message)
    {
        Result = result;
    }

    public EResult? Result { get; }
}
