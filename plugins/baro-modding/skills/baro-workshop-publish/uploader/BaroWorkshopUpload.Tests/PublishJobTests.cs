using System.Text.Json;
using BaroWorkshopUpload.Core;

namespace BaroWorkshopUpload.Tests;

/// <summary>Job parsing and validation; validation reads the named files, so these use a temporary directory.</summary>
public sealed class PublishJobTests : IDisposable
{
    private const string Crlf = "\r\n";
    private readonly string root = Path.Combine(Path.GetTempPath(), "baro-job-test-" + Guid.NewGuid().ToString("N"));

    public PublishJobTests()
    {
        Directory.CreateDirectory(Path.Combine(root, "mod"));
        File.WriteAllText(Path.Combine(root, "mod", "filelist.xml"), "<contentpackage name=\"Mod\" />");
        File.WriteAllText(Path.Combine(root, "note.txt"), "First release.");
    }

    public void Dispose() => Directory.Delete(root, recursive: true);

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
        PublishJob job = MakeJob();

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

    [Fact]
    public void Validate_PreviewNotAnImage_IsRejected()
    {
        string path = Path.Combine(root, "preview.png");
        File.WriteAllText(path, "not a png");

        IReadOnlyList<string> errors = MakeJob(previewFile: path).Validate();

        Assert.Contains(errors, e => e.Contains("not a PNG or JPEG", StringComparison.Ordinal));
    }

    private PublishJob MakeJob(IReadOnlyList<string>? tags = null, string modVersion = "1.0.0", string? descriptionFile = null, string? previewFile = null)
        => new()
        {
            LocalModDir = Path.Combine(root, "mod"),
            Title = "Mod",
            ChangeNoteFile = Path.Combine(root, "note.txt"),
            DescriptionFile = descriptionFile,
            Tags = tags,
            PreviewFile = previewFile,
            GameVersion = "1.15.38.1",
            ModVersion = modVersion,
        };
}
