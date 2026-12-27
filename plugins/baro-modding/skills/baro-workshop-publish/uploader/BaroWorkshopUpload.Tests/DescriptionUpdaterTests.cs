using System.Text;
using BaroWorkshopUpload.Core;

namespace BaroWorkshopUpload.Tests;

/// <summary>The description-only update of one mod item, against a fake that refuses every other setter.</summary>
public sealed class DescriptionUpdaterTests : IDisposable
{
    private const ulong ItemId = 3852996228UL;
    private readonly string root = Path.Combine(Path.GetTempPath(), "baro-describe-test-" + Guid.NewGuid().ToString("N"));

    public DescriptionUpdaterTests()
    {
        Directory.CreateDirectory(root);
    }

    public void Dispose() => Staging.TryDelete(root);

    [Fact]
    public void Run_OwnedMod_SetsOnlyTheDescriptionWithNoChangeNote()
    {
        FakeClient fake = new(Item());

        DescribeOutcome outcome = Run(fake, [.. Encoding.UTF8.GetPreamble(), .. "Line 1\r\nLine é\n"u8]);

        Assert.Equal(new DescribeOutcome(true, "3852996228", true, false, null), outcome);
        Assert.Equal([$"QueryItems {ItemId}", $"StartUpdate {ItemId}", "SetDescription Line 1\r\nLine é\n", "Submit <null>"], fake.Calls);
        Assert.True(fake.Disposed);
    }

    [Theory]
    [InlineData(false, false, null, "does not belong to the logged-in Steam account")]
    [InlineData(true, true, null, "is a Workshop collection")]
    [InlineData(true, false, "k_EResultFileNotFound", "k_EResultFileNotFound")]
    public void Run_ItemThatMayNotBeUpdated_RefusesWithoutWriting(bool owned, bool isCollection, string? error, string expected)
    {
        FakeClient fake = new(Item(owned, isCollection, error));

        DescribeOutcome outcome = Run(fake, "Text"u8.ToArray());

        Assert.False(outcome.Ok);
        Assert.Contains(expected, outcome.Error, StringComparison.Ordinal);
        Assert.Equal([$"QueryItems {ItemId}"], fake.Calls);
    }

    [Fact]
    public void Run_ItemNotFound_RefusesWithoutWriting()
    {
        FakeClient fake = new(null);

        DescribeOutcome outcome = Run(fake, "Text"u8.ToArray());

        Assert.Equal($"item {ItemId} was not found", outcome.Error);
        Assert.Equal([$"QueryItems {ItemId}"], fake.Calls);
    }

    [Fact]
    public void Run_AtTheLimitWithCrlfCountedAsTwoBytes_Succeeds()
    {
        byte[] text = Encoding.UTF8.GetBytes(new string('x', 7997) + "\r\n");

        Assert.True(Run(new FakeClient(Item()), text).Ok);
    }

    public static TheoryData<byte[], string> BadTexts => new()
    {
        { Encoding.UTF8.GetBytes(new string('x', 7998) + "\r\n"), "is 8000 bytes; Steam allows 7999" },
        { [0x68, 0x92], "is not UTF-8" },
        { "  \r\n"u8.ToArray(), "is empty" },
        { "a\0b"u8.ToArray(), "NUL" },
    };

    [Theory]
    [MemberData(nameof(BadTexts))]
    public void Run_BadText_RefusesBeforeConnecting(byte[] text, string expected)
    {
        FakeClient fake = new(Item());

        DescribeOutcome outcome = Run(fake, text);

        Assert.False(outcome.Ok);
        Assert.Contains(expected, outcome.Error, StringComparison.Ordinal);
        Assert.False(fake.Connected);
    }

    [Fact]
    public void Run_SubmitRefused_ReportsTheSteamResult()
    {
        FakeClient fake = new(Item()) { SubmitResult = new SubmitOutcome(false, "k_EResultLimitExceeded", true) };

        DescribeOutcome outcome = Run(fake, "Text"u8.ToArray());

        Assert.Equal(new DescribeOutcome(false, "3852996228", false, true, "SubmitItemUpdate failed: k_EResultLimitExceeded"), outcome);
    }

    private static ItemInfo Item(bool owned = true, bool isCollection = false, string? error = null) => new()
    {
        Id = ItemId,
        Title = "Mod",
        Tags = [],
        Visibility = "public",
        TimeUpdated = DateTimeOffset.UnixEpoch,
        AdditionalPreviews = 0,
        Metadata = "",
        OwnedByUser = owned,
        IsCollection = isCollection,
        Error = error,
    };

    private DescribeOutcome Run(FakeClient fake, byte[] text)
    {
        string path = Path.Combine(root, "description.txt");
        File.WriteAllBytes(path, text);
        return DescriptionUpdater.Run(
            new DescribeCommand(ItemId, path, TimeSpan.FromMinutes(1)),
            () =>
            {
                fake.Connected = true;
                return fake;
            },
            TextWriter.Null);
    }

    private sealed class FakeClient(ItemInfo? item) : IWorkshopClient, IWorkshopUpdate
    {
        public ulong UserSteamId => 1;

        public List<string> Calls { get; } = [];

        public bool Connected { get; set; }

        public bool Disposed { get; private set; }

        public SubmitOutcome SubmitResult { get; init; } = new(true, "k_EResultOK", false);

        public IReadOnlyList<ItemInfo> QueryItems(IReadOnlyList<ulong> itemIds)
        {
            Calls.Add("QueryItems " + string.Join(",", itemIds));
            return item is null ? [] : [item];
        }

        public IWorkshopUpdate StartUpdate(ulong itemId)
        {
            Calls.Add($"StartUpdate {itemId}");
            return this;
        }

        public void SetDescription(string description) => Calls.Add("SetDescription " + description);

        public SubmitOutcome Submit(string? changeNote)
        {
            Calls.Add("Submit " + (changeNote ?? "<null>"));
            return SubmitResult;
        }

        public void Dispose() => Disposed = true;

        public (ulong Id, bool NeedsLegalAgreement) CreateItem() => throw new NotSupportedException();

        public void AddDependency(ulong parentId, ulong childId) => throw new NotSupportedException();

        public void SetTitle(string title) => throw new NotSupportedException();

        public void SetLanguage(string language) => throw new NotSupportedException();

        public void SetMetadata(string metadata) => throw new NotSupportedException();

        public void SetTags(IReadOnlyList<string> tags) => throw new NotSupportedException();

        public void SetVisibility(string visibility) => throw new NotSupportedException();

        public void SetContent(string folder) => throw new NotSupportedException();

        public void SetPreview(string file) => throw new NotSupportedException();

        public void AddGalleryImage(string file) => throw new NotSupportedException();
    }
}
