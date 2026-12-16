using System.Text;
using BaroWorkshopUpload.Core;

namespace BaroWorkshopUpload.Tests;

/// <summary>Steam-free check and collection flows tested against a fake <see cref="IWorkshopClient"/>.</summary>
public sealed class CollectionUpdaterTests : IDisposable
{
    private const ulong CollectionId = 3853003996UL;
    private const ulong UserId = 76561198000000000UL;
    private const string Crlf = "\r\n";
    private readonly string root = Path.Combine(Path.GetTempPath(), "baro-collection-test-" + Guid.NewGuid().ToString("N"));

    public CollectionUpdaterTests()
    {
        Directory.CreateDirectory(root);
    }

    public void Dispose() => Staging.TryDelete(root);

    [Fact]
    public void CheckerRun_NoItems_ReturnsSteamIdAndEmptyItems()
    {
        FakeClient fake = new();
        using StringWriter log = new();

        CheckOutcome outcome = Checker.Run(new CheckCommand([], TimeSpan.FromMinutes(1)), () => fake, log);

        Assert.True(outcome.Ok);
        Assert.Equal("76561198000000000", outcome.SteamId);
        Assert.Null(outcome.Item);
        Assert.Empty(outcome.Items);
        Assert.Empty(fake.Calls);
    }

    [Fact]
    public void CheckerRun_SingleCollectionItem_ReturnsItemAndChildren()
    {
        ItemInfo collection = MakeItem(CollectionId, "Cooper's Mods", owned: true, children: [10UL, 20UL], description: "Body", isCollection: true);
        FakeClient fake = new(collection);
        using StringWriter log = new();

        CheckOutcome outcome = Checker.Run(new CheckCommand([CollectionId], TimeSpan.FromMinutes(1)), () => fake, log);

        Assert.True(outcome.Ok);
        Assert.NotNull(outcome.Item);
        Assert.Equal([10UL, 20UL], outcome.Item.Children);
        Assert.Equal("Body", outcome.Item.Description);
        Assert.Single(outcome.Items);
        Assert.Equal([$"QueryItems {CollectionId}"], fake.Calls);
    }

    [Fact]
    public void CheckerRun_MultipleItems_ReturnsEveryItemInSingleOutcome()
    {
        ItemInfo collection = MakeItem(CollectionId, "Collection", owned: true, children: [10UL], isCollection: true);
        ItemInfo modA = MakeItem(10UL, "Mod A", owned: true);
        ItemInfo missing = MakeItem(99UL, "", owned: false, error: "k_EResultFileNotFound");
        FakeClient fake = new(collection, modA, missing);
        using StringWriter log = new();

        CheckOutcome outcome = Checker.Run(new CheckCommand([CollectionId, 10UL, 99UL], TimeSpan.FromMinutes(1)), () => fake, log);

        Assert.True(outcome.Ok);
        Assert.Null(outcome.Item);
        Assert.Equal(3, outcome.Items.Count);
        Assert.Equal([CollectionId, 10UL, 99UL], [.. outcome.Items.Select(i => i.Id)]);
        Assert.Equal([10UL], outcome.Items[0].Children);
        Assert.Equal("k_EResultFileNotFound", outcome.Items[2].Error);
        Assert.Contains("item 99: error k_EResultFileNotFound", log.ToString(), StringComparison.Ordinal);
    }

    [Fact]
    public void CheckerRun_IdNotReturnedBySteam_BecomesErrorItemInRequestedOrder()
    {
        ItemInfo collection = MakeItem(CollectionId, "Collection", owned: true, isCollection: true);
        ItemInfo modA = MakeItem(10UL, "Mod A", owned: true);
        FakeClient fake = new(collection, modA);
        using StringWriter log = new();

        CheckOutcome outcome = Checker.Run(new CheckCommand([CollectionId, 1UL, 10UL], TimeSpan.FromMinutes(1)), () => fake, log);

        Assert.True(outcome.Ok);
        Assert.Equal([CollectionId, 1UL, 10UL], [.. outcome.Items.Select(i => i.Id)]);
        Assert.Equal(Checker.NotReturned, outcome.Items[1].Error);
        Assert.Null(outcome.Items[2].Error);
        Assert.Contains("item 1: error not returned by Steam", log.ToString(), StringComparison.Ordinal);
    }

    [Fact]
    public void CheckerRun_ErrorResultForReadableId_KeepsReadableItem()
    {
        ItemInfo modA = MakeItem(10UL, "Mod A", owned: true);
        ItemInfo modAError = MakeItem(10UL, "", owned: false, error: "k_EResultFail");
        ItemInfo modB = MakeItem(20UL, "Mod B", owned: true);
        FakeClient fake = new(modA, modB) { ExtraResults = [modAError] };
        using StringWriter log = new();

        CheckOutcome outcome = Checker.Run(new CheckCommand([10UL, 20UL], TimeSpan.FromMinutes(1)), () => fake, log);

        Assert.Equal(2, outcome.Items.Count);
        Assert.Equal("Mod A", outcome.Items[0].Title);
        Assert.Null(outcome.Items[0].Error);
    }

    [Fact]
    public void CollectionRun_LockedDescriptionFile_ReturnsErrorWithoutConnecting()
    {
        string descPath = Path.Combine(root, "locked.txt");
        File.WriteAllText(descPath, "Locked text.");
        bool connected = false;
        using StringWriter log = new();
        CollectionCommand command = new(CollectionId, [20UL], descPath, TimeSpan.FromMinutes(1));
        using FileStream locker = new(descPath, FileMode.Open, FileAccess.ReadWrite, FileShare.None);

        CollectionOutcome outcome = CollectionUpdater.Run(
            command,
            () =>
            {
                connected = true;
                return new FakeClient();
            },
            log);

        Assert.False(outcome.Ok);
        Assert.False(connected);
        Assert.StartsWith($"cannot read descriptionFile {descPath}: ", outcome.Error, StringComparison.Ordinal);
    }

    [Fact]
    public void CollectionRun_AddsMissingAndSkipsExisting_DoesNotStartUpdateWithoutDescription()
    {
        ItemInfo collection = MakeItem(CollectionId, "Collection", owned: true, children: [10UL, 20UL], isCollection: true);
        FakeClient fake = new(collection);
        using StringWriter log = new();
        CollectionCommand command = new(CollectionId, [20UL, 30UL, 40UL], null, TimeSpan.FromMinutes(1));

        CollectionOutcome outcome = CollectionUpdater.Run(command, () => fake, log);

        Assert.True(outcome.Ok);
        Assert.Equal(["30", "40"], outcome.Added);
        Assert.Equal(["20"], outcome.AlreadyIn);
        Assert.False(outcome.DescriptionUpdated);
        Assert.Null(outcome.Error);
        Assert.Equal([$"QueryItems {CollectionId}", $"AddDependency {CollectionId} 30", $"AddDependency {CollectionId} 40"], fake.Calls);
    }

    [Fact]
    public void CollectionRun_DescriptionOnly_UpdatesDescriptionWithNullChangeNote()
    {
        string descPath = Path.Combine(root, "collection.txt");
        File.WriteAllBytes(descPath, [.. Encoding.UTF8.GetPreamble(), .. Encoding.UTF8.GetBytes("Line 1\r\nLine 2\r\n")]);
        ItemInfo collection = MakeItem(CollectionId, "Collection", owned: true, isCollection: true);
        FakeClient fake = new(collection);
        using StringWriter log = new();
        CollectionCommand command = new(CollectionId, [], descPath, TimeSpan.FromMinutes(1));

        CollectionOutcome outcome = CollectionUpdater.Run(command, () => fake, log);

        Assert.True(outcome.Ok);
        Assert.Empty(outcome.Added);
        Assert.Empty(outcome.AlreadyIn);
        Assert.True(outcome.DescriptionUpdated);
        Assert.Null(outcome.Error);
        Assert.Equal([$"QueryItems {CollectionId}", $"StartUpdate {CollectionId}", "SetDescription", "Submit"], fake.Calls);
        Assert.Equal("Line 1\r\nLine 2\r\n", fake.Description);
        Assert.True(fake.SubmitCalled);
        Assert.Null(fake.ChangeNote);
    }

    [Fact]
    public void CollectionRun_AddAndDescription_RunsBothInOrder()
    {
        string descPath = Path.Combine(root, "collection.txt");
        File.WriteAllText(descPath, "Updated collection description.");
        ItemInfo collection = MakeItem(CollectionId, "Collection", owned: true, children: [10UL], isCollection: true);
        FakeClient fake = new(collection);
        using StringWriter log = new();
        CollectionCommand command = new(CollectionId, [10UL, 20UL], descPath, TimeSpan.FromMinutes(1));

        CollectionOutcome outcome = CollectionUpdater.Run(command, () => fake, log);

        Assert.True(outcome.Ok);
        Assert.Equal(["20"], outcome.Added);
        Assert.Equal(["10"], outcome.AlreadyIn);
        Assert.True(outcome.DescriptionUpdated);
        Assert.Equal(
            [$"QueryItems {CollectionId}", $"AddDependency {CollectionId} 20", $"StartUpdate {CollectionId}", "SetDescription", "Submit"],
            fake.Calls);
        Assert.Null(fake.ChangeNote);
    }

    [Fact]
    public void CollectionRun_UnownedCollection_RefusesWithoutModifyingSteam()
    {
        string descPath = Path.Combine(root, "collection.txt");
        File.WriteAllText(descPath, "Should not be sent.");
        ItemInfo collection = MakeItem(CollectionId, "Someone Else's", owned: false, children: [], isCollection: true);
        FakeClient fake = new(collection);
        using StringWriter log = new();
        CollectionCommand command = new(CollectionId, [20UL], descPath, TimeSpan.FromMinutes(1));

        CollectionOutcome outcome = CollectionUpdater.Run(command, () => fake, log);

        Assert.False(outcome.Ok);
        Assert.Empty(outcome.Added);
        Assert.Empty(outcome.AlreadyIn);
        Assert.False(outcome.DescriptionUpdated);
        Assert.Contains("does not belong to the logged-in Steam account", outcome.Error, StringComparison.Ordinal);
        Assert.Equal([$"QueryItems {CollectionId}"], fake.Calls);
    }

    [Fact]
    public void CollectionRun_OwnedItemThatIsNotACollection_RefusesWithoutModifyingSteam()
    {
        string descPath = Path.Combine(root, "collection.txt");
        File.WriteAllText(descPath, "Should not be sent.");
        ItemInfo mod = MakeItem(CollectionId, "Assigned Suits", owned: true, children: [10UL]);
        FakeClient fake = new(mod);
        using StringWriter log = new();
        CollectionCommand command = new(CollectionId, [20UL], descPath, TimeSpan.FromMinutes(1));

        CollectionOutcome outcome = CollectionUpdater.Run(command, () => fake, log);

        Assert.False(outcome.Ok);
        Assert.Empty(outcome.Added);
        Assert.False(outcome.DescriptionUpdated);
        Assert.Contains("('Assigned Suits') is not a Workshop collection", outcome.Error, StringComparison.Ordinal);
        Assert.Equal([$"QueryItems {CollectionId}"], fake.Calls);
    }

    [Fact]
    public void CollectionRun_SelfReference_RefusesBeforeConnecting()
    {
        bool connected = false;
        using StringWriter log = new();
        CollectionCommand command = new(CollectionId, [CollectionId], null, TimeSpan.FromMinutes(1));

        CollectionOutcome outcome = CollectionUpdater.Run(
            command,
            () =>
            {
                connected = true;
                return new FakeClient();
            },
            log);

        Assert.False(outcome.Ok);
        Assert.False(connected);
        Assert.Contains("to itself", outcome.Error, StringComparison.Ordinal);
    }

    [Fact]
    public void CollectionRun_DescriptionOverLimitWithCrlf_RefusesBeforeConnecting()
    {
        string descPath = Path.Combine(root, "too-big.txt");
        string body = string.Concat(Enumerable.Repeat(new string('x', 99) + Crlf, 80));
        File.WriteAllText(descPath, body);
        bool connected = false;
        using StringWriter log = new();
        CollectionCommand command = new(CollectionId, [], descPath, TimeSpan.FromMinutes(1));

        CollectionOutcome outcome = CollectionUpdater.Run(
            command,
            () =>
            {
                connected = true;
                return new FakeClient();
            },
            log);

        Assert.False(outcome.Ok);
        Assert.False(connected);
        Assert.Contains("is 8080 bytes; Steam allows 8000", outcome.Error, StringComparison.Ordinal);
    }

    [Fact]
    public void CollectionRun_DescriptionAtExactLimit_Succeeds()
    {
        string descPath = Path.Combine(root, "exact.txt");
        File.WriteAllText(descPath, new string('x', PublishJob.MaxDescriptionBytes - 2) + Crlf);
        ItemInfo collection = MakeItem(CollectionId, "Collection", owned: true, isCollection: true);
        FakeClient fake = new(collection);
        using StringWriter log = new();
        CollectionCommand command = new(CollectionId, [], descPath, TimeSpan.FromMinutes(1));

        CollectionOutcome outcome = CollectionUpdater.Run(command, () => fake, log);

        Assert.True(outcome.Ok);
        Assert.True(outcome.DescriptionUpdated);
    }

    [Theory]
    [InlineData(false)]
    [InlineData(true)]
    public void CollectionRun_InvalidUtf8Description_RefusesBeforeConnecting(bool withBom)
    {
        byte[] prefix = withBom ? [0xEF, 0xBB, 0xBF] : [];
        string descPath = Path.Combine(root, $"bad-{withBom}.txt");
        File.WriteAllBytes(descPath, [.. prefix, 0x68, 0x69, 0x92, 0x21]);
        bool connected = false;
        using StringWriter log = new();
        CollectionCommand command = new(CollectionId, [], descPath, TimeSpan.FromMinutes(1));

        CollectionOutcome outcome = CollectionUpdater.Run(
            command,
            () =>
            {
                connected = true;
                return new FakeClient();
            },
            log);

        Assert.False(outcome.Ok);
        Assert.False(connected);
        Assert.Contains("is not UTF-8", outcome.Error, StringComparison.Ordinal);
    }

    [Fact]
    public void CollectionRun_MissingOrEmptyDescription_RefusesBeforeConnecting()
    {
        string missingPath = Path.Combine(root, "missing.txt");
        string emptyPath = Path.Combine(root, "empty.txt");
        File.WriteAllText(emptyPath, "   \r\n");
        bool connected = false;
        using StringWriter log = new();

        CollectionOutcome missing = CollectionUpdater.Run(
            new CollectionCommand(CollectionId, [], missingPath, TimeSpan.FromMinutes(1)),
            () =>
            {
                connected = true;
                return new FakeClient();
            },
            log);
        CollectionOutcome empty = CollectionUpdater.Run(
            new CollectionCommand(CollectionId, [], emptyPath, TimeSpan.FromMinutes(1)),
            () =>
            {
                connected = true;
                return new FakeClient();
            },
            log);

        Assert.False(missing.Ok);
        Assert.Contains("does not exist", missing.Error, StringComparison.Ordinal);
        Assert.False(empty.Ok);
        Assert.Contains("is empty", empty.Error, StringComparison.Ordinal);
        Assert.False(connected);
    }

    [Fact]
    public void CollectionRun_AddDependencyFailsMidway_PreservesAddedAndReportsError()
    {
        ItemInfo collection = MakeItem(CollectionId, "Collection", owned: true, children: [10UL], isCollection: true);
        FakeClient fake = new(collection)
        {
            FailAddFor = 30UL,
        };
        using StringWriter log = new();
        CollectionCommand command = new(CollectionId, [10UL, 20UL, 30UL, 40UL], null, TimeSpan.FromMinutes(1));

        CollectionOutcome outcome = CollectionUpdater.Run(command, () => fake, log);

        Assert.False(outcome.Ok);
        Assert.Equal(["20"], outcome.Added);
        Assert.Equal(["10"], outcome.AlreadyIn);
        Assert.False(outcome.DescriptionUpdated);
        Assert.Contains("k_EResultFail", outcome.Error, StringComparison.Ordinal);
    }

    [Fact]
    public void CollectionRun_SubmitFails_ReturnsNotOkAndPreservesAdded()
    {
        string descPath = Path.Combine(root, "desc.txt");
        File.WriteAllText(descPath, "New text.");
        ItemInfo collection = MakeItem(CollectionId, "Collection", owned: true, isCollection: true);
        FakeClient fake = new(collection)
        {
            SubmitResult = new SubmitOutcome(false, "k_EResultTimeout", false),
        };
        using StringWriter log = new();
        CollectionCommand command = new(CollectionId, [20UL], descPath, TimeSpan.FromMinutes(1));

        CollectionOutcome outcome = CollectionUpdater.Run(command, () => fake, log);

        Assert.False(outcome.Ok);
        Assert.Equal(["20"], outcome.Added);
        Assert.False(outcome.DescriptionUpdated);
        Assert.Contains("SubmitItemUpdate failed: k_EResultTimeout", outcome.Error, StringComparison.Ordinal);
    }

    private static ItemInfo MakeItem(
        ulong id,
        string title,
        bool owned,
        IReadOnlyList<ulong>? children = null,
        string description = "",
        string? error = null,
        bool isCollection = false)
        => new()
        {
            Id = id,
            Title = title,
            Tags = [],
            Visibility = "public",
            TimeUpdated = DateTimeOffset.UnixEpoch,
            AdditionalPreviews = 0,
            Metadata = "",
            OwnedByUser = owned,
            Description = description,
            Children = children ?? [],
            IsCollection = isCollection,
            Error = error,
        };

    private sealed class FakeClient(params ItemInfo[] items) : IWorkshopClient, IWorkshopUpdate
    {
        private readonly Dictionary<ulong, ItemInfo> itemsById = items.ToDictionary(i => i.Id);

        public ulong UserSteamId => UserId;

        public List<string> Calls { get; } = [];

        public ulong? FailAddFor { get; init; }

        public IReadOnlyList<ItemInfo> ExtraResults { get; init; } = [];

        public SubmitOutcome SubmitResult { get; init; } = new(true, "k_EResultOK", false);

        public string? Description { get; private set; }

        public bool SubmitCalled { get; private set; }

        public string? ChangeNote { get; private set; }

        public IReadOnlyList<ItemInfo> QueryItems(IReadOnlyList<ulong> itemIds)
        {
            Calls.Add("QueryItems " + string.Join(",", itemIds));
            List<ItemInfo> found = [];
            foreach (ulong id in itemIds)
            {
                if (itemsById.TryGetValue(id, out ItemInfo? item))
                {
                    found.Add(item);
                }
            }

            return [.. found, .. ExtraResults];
        }

        public (ulong Id, bool NeedsLegalAgreement) CreateItem() => throw new NotSupportedException();

        public IWorkshopUpdate StartUpdate(ulong itemId)
        {
            Calls.Add($"StartUpdate {itemId}");
            return this;
        }

        public void AddDependency(ulong parentId, ulong childId)
        {
            Calls.Add($"AddDependency {parentId} {childId}");
            if (FailAddFor == childId)
            {
                throw new WorkshopException($"AddDependency({parentId}, {childId}) failed: k_EResultFail.", "k_EResultFail");
            }
        }

        public void SetTitle(string title) => throw new NotSupportedException();

        public void SetDescription(string description)
        {
            Calls.Add("SetDescription");
            Description = description;
        }

        public void SetLanguage(string language) => throw new NotSupportedException();

        public void SetMetadata(string metadata) => throw new NotSupportedException();

        public void SetTags(IReadOnlyList<string> tags) => throw new NotSupportedException();

        public void SetVisibility(string visibility) => throw new NotSupportedException();

        public void SetContent(string folder) => throw new NotSupportedException();

        public void SetPreview(string file) => throw new NotSupportedException();

        public void AddGalleryImage(string file) => throw new NotSupportedException();

        public SubmitOutcome Submit(string? changeNote)
        {
            Calls.Add("Submit");
            SubmitCalled = true;
            ChangeNote = changeNote;
            return SubmitResult;
        }

        public void Dispose()
        {
        }
    }
}
