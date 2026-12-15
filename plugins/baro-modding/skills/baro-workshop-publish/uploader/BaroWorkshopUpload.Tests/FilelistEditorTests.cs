using System.Text;
using System.Text.Json;
using BaroWorkshopUpload.Core;

namespace BaroWorkshopUpload.Tests;

public sealed class FilelistEditorTests : IDisposable
{
    private const string Prolog = "<?xml version=\"1.0\" encoding=\"utf-8\"?>\r\n";
    private const string Body = "\r\n  <!-- keep <me> -->\r\n  <Item file=\"%ModDir%/Items/a.xml\" />\r\n</contentpackage>\r\n";

    private static readonly JsonSerializerOptions FixtureOptions = new() { PropertyNameCaseInsensitive = true };

    private readonly string root = Path.Combine(Path.GetTempPath(), "baro-filelist-test-" + Guid.NewGuid().ToString("N"));

    public void Dispose() => Staging.TryDelete(root);

    public static IEnumerable<object[]> SharedCases()
    {
        string fixturePath = Path.Combine(AppContext.BaseDirectory, "filelist-cases.json");
        List<FilelistCase> cases = JsonSerializer.Deserialize<List<FilelistCase>>(File.ReadAllText(fixturePath), FixtureOptions)!;
        return cases.Select(c => new object[] { c.Name, c.Bom, c.Input, c.Values, c.Remove, c.Expected });
    }

    [Theory]
    [MemberData(nameof(SharedCases))]
    public void EditFile_SharedFixture_ProducesExpectedBytes(
        string name,
        bool bom,
        string input,
        IReadOnlyList<IReadOnlyList<string>> values,
        IReadOnlyList<string> remove,
        string expected)
    {
        Directory.CreateDirectory(root);
        string path = Path.Combine(root, name + ".xml");
        byte[] preamble = bom ? Encoding.UTF8.GetPreamble() : [];
        UTF8Encoding utf8NoBom = new(encoderShouldEmitUTF8Identifier: false);
        File.WriteAllBytes(path, [.. preamble, .. utf8NoBom.GetBytes(input)]);
        List<KeyValuePair<string, string>> pairs = [.. values.Select(v => new KeyValuePair<string, string>(v[0], v[1]))];

        FilelistEditor.EditFile(path, xml => FilelistEditor.SetRootAttributes(xml, pairs, remove));

        byte[] expectedBytes = [.. preamble, .. utf8NoBom.GetBytes(expected)];
        Assert.Equal(expectedBytes, File.ReadAllBytes(path));
    }

    [Fact]
    public void RewriteStaged_FullRoot_SetsTitleVersionsAndDropsHashAndInstallTime()
    {
        string xml = Prolog + "<contentpackage name=\"Old\" modversion=\"1.0.0\" corepackage=\"false\" steamworkshopid=\"42\" gameversion=\"1.0.0.0\" expectedhash=\"abc\" installtime=\"123\">" + Body;

        string result = FilelistEditor.RewriteStaged(xml, "New & Shiny", "1.0.1", "1.15.38.1");

        Assert.Equal(
            Prolog + "<contentpackage name=\"New &amp; Shiny\" modversion=\"1.0.1\" corepackage=\"false\" steamworkshopid=\"42\" gameversion=\"1.15.38.1\">" + Body,
            result);
    }

    [Fact]
    public void RewriteStaged_MissingVersions_AddsThemAfterTheLastAttribute()
    {
        string xml = "\uFEFF" + Prolog + "<!-- a > comment -->\r\n<contentpackage name=\"Mod\" corepackage=\"false\">" + Body;

        string result = FilelistEditor.RewriteStaged(xml, "Mod", "0.1.0", "1.15.38.1");

        Assert.Equal(
            "\uFEFF" + Prolog + "<!-- a > comment -->\r\n<contentpackage name=\"Mod\" corepackage=\"false\" modversion=\"0.1.0\" gameversion=\"1.15.38.1\">" + Body,
            result);
    }

    [Fact]
    public void SetWorkshopId_ExistingAttributeOtherCase_ReplacesValueInPlace()
    {
        const string Xml = "<ContentPackage name='A' SteamWorkshopId='1' />";

        string result = FilelistEditor.SetWorkshopId(Xml, 3855123434);

        Assert.Equal("<ContentPackage name='A' SteamWorkshopId='3855123434' />", result);
    }

    [Fact]
    public void SetRootAttributes_NoElement_Throws()
    {
        Assert.Throws<FormatException>(() => FilelistEditor.SetRootAttributes("<!-- only -->", [], []));
    }

    [Fact]
    public void EditFile_InvalidUtf8_ThrowsFormatException()
    {
        Directory.CreateDirectory(root);
        string path = Path.Combine(root, "filelist.xml");
        File.WriteAllBytes(path, [0x3C, 0x63, 0x92, 0x3E]);

        FormatException ex = Assert.Throws<FormatException>(() => FilelistEditor.EditFile(path, xml => xml));

        Assert.Contains("is not UTF-8", ex.Message, StringComparison.Ordinal);
    }

    [Fact]
    public void EditFile_MoveFailsOnReadOnlyTarget_DeletesTempFile()
    {
        Directory.CreateDirectory(root);
        string path = Path.Combine(root, "filelist.xml");
        File.WriteAllText(path, "<contentpackage name=\"Mod\" />");
        File.SetAttributes(path, FileAttributes.ReadOnly);

        Assert.Throws<UnauthorizedAccessException>(() => FilelistEditor.EditFile(path, xml => FilelistEditor.SetWorkshopId(xml, 42)));

        Assert.False(File.Exists(Path.Combine(root, ".filelist.xml.tmp")));
        Assert.False(File.Exists(Path.Combine(root, "filelist.xml.tmp")));
    }

    private sealed record FilelistCase(
        string Name,
        bool Bom,
        string Input,
        IReadOnlyList<IReadOnlyList<string>> Values,
        IReadOnlyList<string> Remove,
        string Expected);
}
