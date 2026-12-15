namespace BaroWorkshopUpload.Core;

/// <summary>
/// Builds the folder that is uploaded: a copy of the LocalMods package as the game's
/// CreatePublishStagingCopy makes it (client Steam/Workshop.cs:176-206, shared Workshop.cs:617-641).
/// </summary>
public static class Staging
{
    /// <summary>
    /// Copies <paramref name="source"/> into the empty or missing folder <paramref name="destination"/>,
    /// skipping every file and folder whose name starts with '.', as the game does. Files are copied
    /// byte for byte: unlike the game, no XML is re-saved, except filelist.xml by <see cref="Create"/>.
    /// </summary>
    public static void CopyTree(string source, string destination)
    {
        Directory.CreateDirectory(destination);
        foreach (string file in Directory.GetFiles(source))
        {
            string name = Path.GetFileName(file);
            if (name.StartsWith('.'))
            {
                continue;
            }

            File.Copy(file, Path.Combine(destination, name));
        }

        foreach (string dir in Directory.GetDirectories(source))
        {
            string name = Path.GetFileName(dir);
            if (name.StartsWith('.'))
            {
                continue;
            }

            CopyTree(dir, Path.Combine(destination, name));
        }
    }

    /// <summary>
    /// Makes a fresh staging folder under <paramref name="parent"/> holding the package, with its
    /// filelist.xml rewritten by <see cref="FilelistEditor.RewriteStaged"/>. Returns its path.
    /// </summary>
    public static string Create(string localModDir, string parent, string title, string modVersion, string gameVersion)
    {
        if (!HasLowerCaseFilelist(localModDir))
        {
            throw new FileNotFoundException($"{localModDir} has no filelist.xml (the name must be lower case).");
        }

        string staging = Path.Combine(parent, "WorkshopStaging-" + Guid.NewGuid().ToString("N"));
        CopyTree(localModDir, staging);
        FilelistEditor.EditFile(
            Path.Combine(staging, FilelistEditor.FileName),
            xml => FilelistEditor.RewriteStaged(xml, title, modVersion, gameVersion));
        return staging;
    }

    /// <summary>True when the folder holds a file named exactly filelist.xml (ContentPackage.cs:566 rejects other casing).</summary>
    public static bool HasLowerCaseFilelist(string folder)
        => Directory.Exists(folder)
            && Directory.GetFiles(folder).Any(f => string.Equals(Path.GetFileName(f), FilelistEditor.FileName, StringComparison.Ordinal));
}
