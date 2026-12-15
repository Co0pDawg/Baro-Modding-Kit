using System.Text;
using BaroWorkshopUpload.Core;

namespace BaroWorkshopUpload.Tests;

/// <summary>Staging works on real folders, so these tests use a temporary directory.</summary>
public sealed class StagingTests : IDisposable
{
    private const string Filelist = "\uFEFF<?xml version=\"1.0\" encoding=\"utf-8\"?>\r\n<contentpackage name=\"Mod\" modversion=\"1.0.0\" corepackage=\"false\" expectedhash=\"abc\" installtime=\"5\">\r\n  <Item file=\"%ModDir%/Items/a.xml\" />\r\n</contentpackage>\r\n";
    private const string OtherXml = "<Items>\r\n    <Item   identifier=\"a\"/>\r\n</Items>";

    private readonly string root = Path.Combine(Path.GetTempPath(), "baro-staging-test-" + Guid.NewGuid().ToString("N"));

    public void Dispose() => Staging.TryDelete(root);

    [Fact]
    public void Create_ModWithDotAndTmpEntries_SkipsThemAndKeepsOtherFilesByteForByte()
    {
        string mod = MakeMod();
        File.WriteAllText(Path.Combine(mod, "filelist.xml.tmp"), "leftover");
        File.WriteAllText(Path.Combine(mod, "Items", "scratch.TMP"), "leftover");

        string staged = Staging.Create(mod, root, "Mod", "1.0.1", "1.15.38.1");

        string[] files = [.. Directory.GetFiles(staged, "*", SearchOption.AllDirectories).Select(f => Path.GetRelativePath(staged, f).Replace('\\', '/')).Order(StringComparer.Ordinal)];
        Assert.Equal(["Items/a.xml", "filelist.xml"], files);
        Assert.Equal(OtherXml, File.ReadAllText(Path.Combine(staged, "Items", "a.xml")));
    }

    [Fact]
    public void Create_Filelist_IsRewrittenWithBomAndWithoutHashOrInstallTime()
    {
        string mod = MakeMod();

        string staged = Staging.Create(mod, root, "Mod", "1.0.1", "1.15.38.1");

        byte[] bytes = File.ReadAllBytes(Path.Combine(staged, "filelist.xml"));
        Assert.Equal(Encoding.UTF8.GetPreamble(), bytes[..3]);
        Assert.Equal(
            "<?xml version=\"1.0\" encoding=\"utf-8\"?>\r\n<contentpackage name=\"Mod\" modversion=\"1.0.1\" corepackage=\"false\" gameversion=\"1.15.38.1\">\r\n  <Item file=\"%ModDir%/Items/a.xml\" />\r\n</contentpackage>\r\n",
            Encoding.UTF8.GetString(bytes, 3, bytes.Length - 3));
        Assert.Equal(new UTF8Encoding(false).GetBytes(Filelist), File.ReadAllBytes(Path.Combine(mod, "filelist.xml")));
    }

    [Fact]
    public void Create_UpperCaseFilelist_Throws()
    {
        string mod = Path.Combine(root, "upper");
        Directory.CreateDirectory(mod);
        File.WriteAllText(Path.Combine(mod, "FileList.xml"), "<contentpackage name=\"Mod\" />");

        Assert.Throws<FileNotFoundException>(() => Staging.Create(mod, root, "Mod", "1.0.0", "1.15.38.1"));
    }

    [Fact]
    public void Create_MalformedFilelist_CleansPartialStagingFolder()
    {
        string mod = Path.Combine(root, "broken");
        Directory.CreateDirectory(Path.Combine(mod, "Items"));
        File.WriteAllText(Path.Combine(mod, "filelist.xml"), "<!-- no root -->");
        File.WriteAllText(Path.Combine(mod, "Items", "a.xml"), OtherXml);
        File.SetAttributes(Path.Combine(mod, "Items", "a.xml"), FileAttributes.ReadOnly);

        Assert.Throws<FormatException>(() => Staging.Create(mod, root, "Mod", "1.0.0", "1.15.38.1"));

        Assert.Empty(Directory.GetDirectories(root, "WorkshopStaging-*"));
    }

    private string MakeMod()
    {
        string mod = Path.Combine(root, "mod");
        Directory.CreateDirectory(Path.Combine(mod, "Items"));
        Directory.CreateDirectory(Path.Combine(mod, ".git"));
        File.WriteAllText(Path.Combine(mod, "filelist.xml"), Filelist, new UTF8Encoding(false));
        File.WriteAllText(Path.Combine(mod, "Items", "a.xml"), OtherXml);
        File.WriteAllText(Path.Combine(mod, ".git", "HEAD"), "ref");
        File.WriteAllText(Path.Combine(mod, ".gitignore"), "*.bak");
        File.WriteAllText(Path.Combine(mod, "Items", ".notes"), "x");
        return mod;
    }
}
