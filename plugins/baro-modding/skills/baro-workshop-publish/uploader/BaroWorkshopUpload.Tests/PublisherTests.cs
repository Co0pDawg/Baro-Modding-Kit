using BaroWorkshopUpload.Core;

namespace BaroWorkshopUpload.Tests;

/// <summary>The publish flow against a fake Workshop; staging needs real folders, so these use a temporary directory.</summary>
public sealed class PublisherTests : IDisposable
{
    private const ulong NewId = 77;
    private const string IdAttribute = "steamworkshopid=\"77\"";
    private readonly string root = Path.Combine(Path.GetTempPath(), "baro-publisher-test-" + Guid.NewGuid().ToString("N"));

    public PublisherTests()
    {
        Directory.CreateDirectory(Path.Combine(root, "mod"));
        File.WriteAllText(LocalFilelist, "<contentpackage name=\"Mod\" modversion=\"0.1.0\" corepackage=\"false\">\n</contentpackage>\n");
        File.WriteAllText(Path.Combine(root, "note.txt"), "First release.");
    }

    private string LocalFilelist => Path.Combine(root, "mod", "filelist.xml");

    public void Dispose() => Directory.Delete(root, recursive: true);

    [Fact]
    public void Run_NewItem_RecordsIdLocallyBeforeContentAndSubmit()
    {
        FakeWorkshop fake = new(LocalFilelist);
        using StringWriter log = new();

        PublishOutcome outcome = Publisher.Run(MakeJob(), () => fake, root, log);

        Assert.Equal(new PublishOutcome(true, "77", true, false, "k_EResultOK", null), outcome);
        Assert.Equal(["CreateItem", "StartUpdate 77", "SetTitle", "SetLanguage", "SetMetadata", "SetTags", "SetVisibility", "SetContent", "Submit"], fake.Calls);
        Assert.True(fake.LocalHadIdAtContent);
        Assert.True(fake.StagedHadIdAtContent);
        Assert.True(fake.LocalHadIdAtSubmit);
        Assert.Contains("created Workshop item 77", log.ToString(), StringComparison.Ordinal);
    }

    [Fact]
    public void Run_LocalIdWriteFails_StopsBeforeUploadAndNamesTheId()
    {
        FakeWorkshop fake = new(LocalFilelist) { OnCreate = () => File.Delete(Path.Combine(Path.GetDirectoryName(LocalFilelist)!, "filelist.xml")) };
        using StringWriter log = new();

        PublishOutcome outcome = Publisher.Run(MakeJob(), () => fake, root, log);

        Assert.False(outcome.Ok);
        Assert.True(outcome.Created);
        Assert.Equal("77", outcome.WorkshopId);
        Assert.Contains("item 77 was created but could not be recorded", outcome.Error, StringComparison.Ordinal);
        Assert.Equal(["CreateItem"], fake.Calls);
        Assert.Contains("created Workshop item 77", log.ToString(), StringComparison.Ordinal);
    }

    [Fact]
    public void Run_Update_DoesNotCreateAndKeepsTagsAndVisibility()
    {
        FakeWorkshop fake = new(LocalFilelist);
        using StringWriter log = new();
        PublishJob job = new()
        {
            LocalModDir = Path.Combine(root, "mod"),
            WorkshopId = "5",
            Title = "Mod",
            ChangeNoteFile = Path.Combine(root, "note.txt"),
            GameVersion = "1.15.38.1",
            ModVersion = "0.1.1",
        };

        PublishOutcome outcome = Publisher.Run(job, () => fake, root, log);

        Assert.Equal(new PublishOutcome(true, "5", false, false, "k_EResultOK", null), outcome);
        Assert.Equal(["StartUpdate 5", "SetTitle", "SetLanguage", "SetMetadata", "SetContent", "Submit"], fake.Calls);
    }

    private PublishJob MakeJob() => new()
    {
        LocalModDir = Path.Combine(root, "mod"),
        Title = "Mod",
        ChangeNoteFile = Path.Combine(root, "note.txt"),
        Tags = ["qol"],
        Visibility = "public",
        GameVersion = "1.15.38.1",
        ModVersion = "0.1.0",
    };

    private sealed class FakeWorkshop(string localFilelist) : IWorkshopClient, IWorkshopUpdate
    {
        public List<string> Calls { get; } = [];

        public Action? OnCreate { get; init; }

        public bool LocalHadIdAtContent { get; private set; }

        public bool StagedHadIdAtContent { get; private set; }

        public bool LocalHadIdAtSubmit { get; private set; }

        public (ulong Id, bool NeedsLegalAgreement) CreateItem()
        {
            Calls.Add("CreateItem");
            OnCreate?.Invoke();
            return (NewId, false);
        }

        public IWorkshopUpdate StartUpdate(ulong itemId)
        {
            Calls.Add($"StartUpdate {itemId}");
            return this;
        }

        public void SetTitle(string title) => Calls.Add("SetTitle");

        public void SetDescription(string description) => Calls.Add("SetDescription");

        public void SetLanguage(string language) => Calls.Add("SetLanguage");

        public void SetMetadata(string metadata) => Calls.Add("SetMetadata");

        public void SetTags(IReadOnlyList<string> tags) => Calls.Add("SetTags");

        public void SetVisibility(string visibility) => Calls.Add("SetVisibility");

        public void SetContent(string folder)
        {
            Calls.Add("SetContent");
            LocalHadIdAtContent = File.ReadAllText(localFilelist).Contains(IdAttribute, StringComparison.Ordinal);
            StagedHadIdAtContent = File.ReadAllText(Path.Combine(folder, "filelist.xml")).Contains(IdAttribute, StringComparison.Ordinal);
        }

        public void SetPreview(string file) => Calls.Add("SetPreview");

        public void AddGalleryImage(string file) => Calls.Add("AddGalleryImage");

        public SubmitOutcome Submit(string changeNote)
        {
            Calls.Add("Submit");
            LocalHadIdAtSubmit = File.ReadAllText(localFilelist).Contains(IdAttribute, StringComparison.Ordinal);
            return new SubmitOutcome(true, "k_EResultOK", false);
        }

        public void Dispose()
        {
        }
    }
}
