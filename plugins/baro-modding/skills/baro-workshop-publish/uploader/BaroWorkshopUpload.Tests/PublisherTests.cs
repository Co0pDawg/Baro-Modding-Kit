using System.Text;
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

    public void Dispose() => Staging.TryDelete(root);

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
        Assert.Empty(Directory.GetDirectories(root, "WorkshopStaging-*"));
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
        Assert.Empty(Directory.GetDirectories(root, "WorkshopStaging-*"));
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

    [Fact]
    public void Run_FullJobWithDescriptionPreviewAndGallery_RecordsEveryArgument()
    {
        string desc = Path.Combine(root, "desc.txt");
        string preview = Path.Combine(root, "preview.png");
        string g1 = Path.Combine(root, "g1.jpg");
        string g2 = Path.Combine(root, "g2.jpg");
        File.WriteAllBytes(desc, [.. Encoding.UTF8.GetPreamble(), .. Encoding.UTF8.GetBytes("Mod description.\r\n")]);
        File.WriteAllBytes(preview, [0x89, 0x50, 0x4E, 0x47, 0x0D, 0x0A, 0x1A, 0x0A]);
        File.WriteAllBytes(g1, [0xFF, 0xD8, 0xFF, 0x01]);
        File.WriteAllBytes(g2, [0xFF, 0xD8, 0xFF, 0x02]);
        PublishJob job = new()
        {
            LocalModDir = Path.Combine(root, "mod"),
            Title = "My Mod",
            DescriptionFile = desc,
            ChangeNoteFile = Path.Combine(root, "note.txt"),
            Tags = ["qol", "item"],
            PreviewFile = preview,
            GalleryFiles = [g1, g2],
            Visibility = "private",
            GameVersion = "1.15.38.1",
            ModVersion = "0.2.0",
        };
        FakeWorkshop fake = new(LocalFilelist);
        using StringWriter log = new();

        PublishOutcome outcome = Publisher.Run(job, () => fake, root, log);

        Assert.True(outcome.Ok);
        Assert.Equal("My Mod", fake.Title);
        Assert.Equal("Mod description.\r\n", fake.Description);
        Assert.Equal("english", fake.Language);
        Assert.Equal("gameversion=1.15.38.1;modversion=0.2.0", fake.Metadata);
        Assert.Equal(["qol", "item"], fake.Tags);
        Assert.Equal("private", fake.Visibility);
        Assert.Equal(Path.GetFullPath(preview), fake.PreviewFile);
        Assert.Equal([Path.GetFullPath(g1), Path.GetFullPath(g2)], fake.GalleryFiles);
        Assert.NotNull(fake.ContentFolder);
        Assert.True(Path.IsPathFullyQualified(fake.ContentFolder));
        Assert.Equal("First release.", fake.ChangeNote);
    }

    [Fact]
    public void Run_SubmitReturnsNotOkAfterCreate_ReturnsCreatedIdAndCleansStaging()
    {
        FakeWorkshop fake = new(LocalFilelist) { SubmitResult = new SubmitOutcome(false, "k_EResultTimeout", true) };
        using StringWriter log = new();

        PublishOutcome outcome = Publisher.Run(MakeJob(), () => fake, root, log);

        Assert.Equal(new PublishOutcome(false, "77", true, true, "k_EResultTimeout", null), outcome);
        Assert.Empty(Directory.GetDirectories(root, "WorkshopStaging-*"));
    }

    [Fact]
    public void Run_SetterThrowsAfterCreate_ReturnsCreatedIdAndCleansStaging()
    {
        FakeWorkshop fake = new(LocalFilelist) { OnStartUpdate = () => throw new WorkshopException("denied", "k_EResultAccessDenied") };
        using StringWriter log = new();

        PublishOutcome outcome = Publisher.Run(MakeJob(), () => fake, root, log);

        Assert.Equal(new PublishOutcome(false, "77", true, false, "k_EResultAccessDenied", "denied"), outcome);
        Assert.Empty(Directory.GetDirectories(root, "WorkshopStaging-*"));
    }

    [Fact]
    public void Run_ReadOnlyFileInMod_CleansStagingAndSucceeds()
    {
        string itemDir = Path.Combine(root, "mod", "Items");
        Directory.CreateDirectory(itemDir);
        string itemFile = Path.Combine(itemDir, "locked.xml");
        File.WriteAllText(itemFile, "<Items />");
        File.SetAttributes(itemFile, FileAttributes.ReadOnly);
        FakeWorkshop fake = new(LocalFilelist);
        using StringWriter log = new();

        PublishOutcome outcome = Publisher.Run(MakeJob(), () => fake, root, log);

        Assert.True(outcome.Ok);
        Assert.Empty(Directory.GetDirectories(root, "WorkshopStaging-*"));
    }

    [Fact]
    public void Run_LockedStagingFileDuringCleanup_LogsStagingLeftAndKeepsOutcome()
    {
        FileStream? lockHandle = null;
        FakeWorkshop fake = new(LocalFilelist);
        fake.OnSetContent = folder =>
        {
            string marker = Path.Combine(folder, "lock.dat");
            File.WriteAllText(marker, "busy");
            lockHandle = new FileStream(marker, FileMode.Open, FileAccess.Read, FileShare.None);
        };
        using StringWriter log = new();

        PublishOutcome outcome;
        try
        {
            outcome = Publisher.Run(MakeJob(), () => fake, root, log);
        }
        finally
        {
            lockHandle?.Dispose();
        }

        Assert.Equal(new PublishOutcome(true, "77", true, false, "k_EResultOK", null), outcome);
        Assert.Contains("staging left at ", log.ToString(), StringComparison.Ordinal);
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

        public Action? OnStartUpdate { get; init; }

        public Action<string>? OnSetContent { get; set; }

        public SubmitOutcome SubmitResult { get; init; } = new(true, "k_EResultOK", false);

        public string? Title { get; private set; }

        public string? Description { get; private set; }

        public string? Language { get; private set; }

        public string? Metadata { get; private set; }

        public IReadOnlyList<string>? Tags { get; private set; }

        public string? Visibility { get; private set; }

        public string? ContentFolder { get; private set; }

        public string? PreviewFile { get; private set; }

        public List<string> GalleryFiles { get; } = [];

        public string? ChangeNote { get; private set; }

        public bool LocalHadIdAtContent { get; private set; }

        public bool StagedHadIdAtContent { get; private set; }

        public bool LocalHadIdAtSubmit { get; private set; }

        public ulong UserSteamId => 76561198000000000UL;

        public IReadOnlyList<ItemInfo> QueryItems(IReadOnlyList<ulong> itemIds) => [];

        public (ulong Id, bool NeedsLegalAgreement) CreateItem()
        {
            Calls.Add("CreateItem");
            OnCreate?.Invoke();
            return (NewId, false);
        }

        public IWorkshopUpdate StartUpdate(ulong itemId)
        {
            Calls.Add($"StartUpdate {itemId}");
            OnStartUpdate?.Invoke();
            return this;
        }

        public void AddDependency(ulong parentId, ulong childId) => Calls.Add($"AddDependency {parentId} {childId}");

        public void SetTitle(string title)
        {
            Calls.Add("SetTitle");
            Title = title;
        }

        public void SetDescription(string description)
        {
            Calls.Add("SetDescription");
            Description = description;
        }

        public void SetLanguage(string language)
        {
            Calls.Add("SetLanguage");
            Language = language;
        }

        public void SetMetadata(string metadata)
        {
            Calls.Add("SetMetadata");
            Metadata = metadata;
        }

        public void SetTags(IReadOnlyList<string> tags)
        {
            Calls.Add("SetTags");
            Tags = [.. tags];
        }

        public void SetVisibility(string visibility)
        {
            Calls.Add("SetVisibility");
            Visibility = visibility;
        }

        public void SetContent(string folder)
        {
            Calls.Add("SetContent");
            ContentFolder = folder;
            LocalHadIdAtContent = File.ReadAllText(localFilelist).Contains(IdAttribute, StringComparison.Ordinal);
            StagedHadIdAtContent = File.ReadAllText(Path.Combine(folder, "filelist.xml")).Contains(IdAttribute, StringComparison.Ordinal);
            OnSetContent?.Invoke(folder);
        }

        public void SetPreview(string file)
        {
            Calls.Add("SetPreview");
            PreviewFile = file;
        }

        public void AddGalleryImage(string file)
        {
            Calls.Add("AddGalleryImage");
            GalleryFiles.Add(file);
        }

        public SubmitOutcome Submit(string? changeNote)
        {
            Calls.Add("Submit");
            ChangeNote = changeNote;
            LocalHadIdAtSubmit = File.ReadAllText(localFilelist).Contains(IdAttribute, StringComparison.Ordinal);
            return SubmitResult;
        }

        public void Dispose()
        {
        }
    }
}
