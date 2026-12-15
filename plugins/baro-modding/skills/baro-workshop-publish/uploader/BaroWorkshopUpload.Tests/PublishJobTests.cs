using System.Text.Json;
using BaroWorkshopUpload.Core;

namespace BaroWorkshopUpload.Tests;

/// <summary>Job parsing and validation; validation reads the named files, so these use a temporary directory.</summary>
public sealed class PublishJobTests : IDisposable
{
    private const string Crlf = "\r\n";
    private static readonly byte[] ValidPng = [0x89, 0x50, 0x4E, 0x47, 0x0D, 0x0A, 0x1A, 0x0A, 0x00];
    private static readonly byte[] ValidJpg = [0xFF, 0xD8, 0xFF, 0xE0, 0x00];

    private readonly string root = Path.Combine(Path.GetTempPath(), "baro-job-test-" + Guid.NewGuid().ToString("N"));

    public PublishJobTests()
    {
        Directory.CreateDirectory(Path.Combine(root, "mod"));
        File.WriteAllText(Path.Combine(root, "mod", "filelist.xml"), "<contentpackage name=\"Mod\" />");
        File.WriteAllText(Path.Combine(root, "note.txt"), "First release.");
    }

    public void Dispose() => Staging.TryDelete(root);

    [Fact]
    public void Parse_PublishPyShape_ReadsEveryField()
    {
        string json = """
            {"localModDir": "C:/m", "workshopId": "3855123434", "title": "T", "descriptionFile": null,
             "changeNoteFile": "c.txt", "tags": null, "previewFile": null, "galleryFiles": ["g.jpg"],
             "visibility": null, "gameVersion": "1.15.38.1", "modVersion": "1.1.1", "language": "english"}
            """;

        PublishJob job = PublishJob.Parse(json);

        Assert.Equal(3855123434UL, job.ParsedWorkshopId);
        Assert.Null(job.Tags);
        Assert.Equal(["g.jpg"], job.GalleryFiles);
        Assert.Equal("1.1.1", job.ModVersion);
    }

    [Fact]
    public void Parse_UnknownField_Throws()
    {
        const string Json = """{"localModDir": "m", "title": "T", "changeNoteFile": "c", "gameVersion": "1", "modVersion": "1", "extra": 1}""";

        Assert.Throws<JsonException>(() => PublishJob.Parse(Json));
    }

    [Fact]
    public void Validate_GoodJob_HasNoErrors()
    {
        string preview = WriteImage("preview.png", ValidPng);
        string gallery = WriteImage("g1.jpg", ValidJpg);
        PublishJob job = MakeJob(previewFile: preview, galleryFiles: [gallery], visibility: "public");

        Assert.Empty(job.Validate());
    }

    [Fact]
    public void Validate_UnknownTagAndBadVersion_ReportsBoth()
    {
        PublishJob job = MakeJob(tags: ["qol", "QOL"], modVersion: "1;2");

        IReadOnlyList<string> errors = job.Validate();

        Assert.Equal(2, errors.Count);
        Assert.Contains(errors, e => e.Contains("'QOL'", StringComparison.Ordinal));
        Assert.Contains(errors, e => e.Contains("modVersion", StringComparison.Ordinal));
    }

    [Fact]
    public void Validate_EmptyTagList_IsRejected()
    {
        IReadOnlyList<string> errors = MakeJob(tags: []).Validate();

        Assert.Single(errors);
        Assert.Contains("tags is empty", errors[0], StringComparison.Ordinal);
    }

    [Fact]
    public void Validate_DescriptionOverLimitOnlyWithCrlf_IsRejected()
    {
        string line = new('x', 99);
        string description = string.Concat(Enumerable.Repeat(line + Crlf, 80));
        string path = Path.Combine(root, "desc.txt");
        File.WriteAllText(path, description);

        IReadOnlyList<string> errors = MakeJob(descriptionFile: path).Validate();

        Assert.Single(errors);
        Assert.Contains("is 8080 bytes; Steam allows 8000", errors[0], StringComparison.Ordinal);
    }

    [Fact]
    public void Validate_DescriptionAtLimit_IsAccepted()
    {
        string path = Path.Combine(root, "desc.txt");
        File.WriteAllText(path, new string('x', PublishJob.MaxDescriptionBytes - 2) + Crlf);

        Assert.Empty(MakeJob(descriptionFile: path).Validate());
    }

    [Theory]
    [InlineData(false)]
    [InlineData(true)]
    public void Validate_InvalidUtf8DescriptionAndChangeNote_AreRejected(bool withBom)
    {
        byte[] prefix = withBom ? [0xEF, 0xBB, 0xBF] : [];
        byte[] invalid = [.. prefix, 0x68, 0x69, 0x92, 0x21];
        string desc = Path.Combine(root, "bad-desc.txt");
        string note = Path.Combine(root, "bad-note.txt");
        File.WriteAllBytes(desc, invalid);
        File.WriteAllBytes(note, invalid);

        IReadOnlyList<string> errors = MakeJob(descriptionFile: desc, changeNoteFile: note).Validate();

        Assert.Equal(2, errors.Count);
        Assert.Contains(errors, e => e.Contains("descriptionFile", StringComparison.Ordinal) && e.Contains("is not UTF-8", StringComparison.Ordinal));
        Assert.Contains(errors, e => e.Contains("changeNoteFile", StringComparison.Ordinal) && e.Contains("is not UTF-8", StringComparison.Ordinal));
    }

    [Theory]
    [InlineData("workshopId", "0", "is not a Workshop item id")]
    [InlineData("workshopId", "abc", "is not a Workshop item id")]
    [InlineData("title", "   ", "title must be 1 to 128 bytes")]
    [InlineData("modVersion", "   ", "modVersion must be set")]
    [InlineData("modVersion", "1=2", "modVersion must be set")]
    [InlineData("gameVersion", "   ", "gameVersion must be set")]
    [InlineData("gameVersion", "1;2", "gameVersion must be set")]
    [InlineData("language", "   ", "language must be set")]
    [InlineData("visibility", "hidden", "visibility 'hidden' must be one of")]
    public void Validate_InvalidScalarField_ReportsExpectedError(string field, string value, string expected)
    {
        PublishJob job = MakeJob(
            workshopId: field == "workshopId" ? value : null,
            title: field == "title" ? value : "Mod",
            modVersion: field == "modVersion" ? value : "1.0.0",
            gameVersion: field == "gameVersion" ? value : "1.15.38.1",
            language: field == "language" ? value : "english",
            visibility: field == "visibility" ? value : null);

        IReadOnlyList<string> errors = job.Validate();

        Assert.Contains(errors, e => e.Contains(expected, StringComparison.Ordinal));
    }

    [Fact]
    public void Validate_TitleOverMaxBytes_IsRejected()
    {
        PublishJob job = MakeJob(title: new string('a', PublishJob.MaxTitleBytes + 1));

        IReadOnlyList<string> errors = job.Validate();

        Assert.Contains(errors, e => e.Contains("title must be 1 to 128 bytes", StringComparison.Ordinal));
    }

    [Fact]
    public void Validate_MissingLocalModDir_IsRejected()
    {
        PublishJob job = MakeJob(localModDir: Path.Combine(root, "missing-mod"));

        IReadOnlyList<string> errors = job.Validate();

        Assert.Contains(errors, e => e.Contains("has no filelist.xml", StringComparison.Ordinal));
    }

    [Theory]
    [InlineData("missing")]
    [InlineData("empty")]
    [InlineData("whitespace")]
    [InlineData("tooLong")]
    public void Validate_InvalidChangeNote_IsRejected(string scenario)
    {
        string path = Path.Combine(root, $"note-{scenario}.txt");
        if (scenario == "empty")
        {
            File.WriteAllText(path, "");
        }
        else if (scenario == "whitespace")
        {
            File.WriteAllText(path, "   \r\n");
        }
        else if (scenario == "tooLong")
        {
            File.WriteAllText(path, new string('x', PublishJob.MaxChangeNoteBytes + 1));
        }

        IReadOnlyList<string> errors = MakeJob(changeNoteFile: path).Validate();

        Assert.Single(errors);
        Assert.Contains("changeNoteFile", errors[0], StringComparison.Ordinal);
    }

    [Fact]
    public void Validate_PreviewNotAnImage_IsRejected()
    {
        string path = Path.Combine(root, "preview.png");
        File.WriteAllText(path, "not a png");

        IReadOnlyList<string> errors = MakeJob(previewFile: path).Validate();

        Assert.Contains(errors, e => e.Contains("not a PNG or JPEG", StringComparison.Ordinal));
    }

    [Fact]
    public void Validate_PreviewAndGalleryMissingOrOversized_AreRejected()
    {
        string big = WriteImage("big.png", [.. ValidPng, .. new byte[PublishJob.MaxImageBytes]]);
        string missing = Path.Combine(root, "missing.jpg");

        IReadOnlyList<string> errors = MakeJob(previewFile: missing, galleryFiles: [big, missing]).Validate();

        Assert.Contains(errors, e => e.Contains("previewFile", StringComparison.Ordinal) && e.Contains("does not exist", StringComparison.Ordinal));
        Assert.Contains(errors, e => e.Contains("galleryFiles", StringComparison.Ordinal) && e.Contains("Steam needs it under", StringComparison.Ordinal));
        Assert.Contains(errors, e => e.Contains("galleryFiles", StringComparison.Ordinal) && e.Contains("does not exist", StringComparison.Ordinal));
    }

    private string WriteImage(string name, byte[] bytes)
    {
        string path = Path.Combine(root, name);
        File.WriteAllBytes(path, bytes);
        return path;
    }

    private PublishJob MakeJob(
        string? localModDir = null,
        string? workshopId = null,
        string title = "Mod",
        string? changeNoteFile = null,
        string? descriptionFile = null,
        IReadOnlyList<string>? tags = null,
        string? previewFile = null,
        IReadOnlyList<string>? galleryFiles = null,
        string? visibility = null,
        string gameVersion = "1.15.38.1",
        string modVersion = "1.0.0",
        string language = "english")
        => new()
        {
            LocalModDir = localModDir ?? Path.Combine(root, "mod"),
            WorkshopId = workshopId,
            Title = title,
            ChangeNoteFile = changeNoteFile ?? Path.Combine(root, "note.txt"),
            DescriptionFile = descriptionFile,
            Tags = tags,
            PreviewFile = previewFile,
            GalleryFiles = galleryFiles ?? [],
            Visibility = visibility,
            GameVersion = gameVersion,
            ModVersion = modVersion,
            Language = language,
        };
}
