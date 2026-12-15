using BaroWorkshopUpload.Core;

namespace BaroWorkshopUpload.Tests;

public class FilelistEditorTests
{
    private const string Prolog = "<?xml version=\"1.0\" encoding=\"utf-8\"?>\r\n";
    private const string Body = "\r\n  <!-- keep <me> -->\r\n  <Item file=\"%ModDir%/Items/a.xml\" />\r\n</contentpackage>\r\n";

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
}
