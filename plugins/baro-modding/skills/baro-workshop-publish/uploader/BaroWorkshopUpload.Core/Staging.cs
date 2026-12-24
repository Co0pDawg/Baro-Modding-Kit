namespace BaroWorkshopUpload.Core;

/// <summary>
/// Builds the folder that is uploaded: a copy of the LocalMods package as the game's
/// CreatePublishStagingCopy makes it (client Steam/Workshop.cs:176-206, shared Workshop.cs:617-641).
/// </summary>
public static class Staging
{
    /// <summary>
    /// Copies <paramref name="source"/> into the empty or missing folder <paramref name="destination"/>,
    /// skipping every file and folder whose name starts with '.' (as the game does) and any *.tmp file.
    /// Files are copied byte for byte: unlike the game, no XML is re-saved, except filelist.xml by <see cref="Create"/>.
    /// staged_files in scripts/checks.py hashes the same files for the release gate: change both together.
    /// </summary>
    public static void CopyTree(string source, string destination)
    {
        Directory.CreateDirectory(destination);
        foreach (string file in Directory.GetFiles(source))
        {
            string name = Path.GetFileName(file);
            if (name.StartsWith('.') || name.EndsWith(".tmp", StringComparison.OrdinalIgnoreCase))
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
        bool completed = false;
        try
        {
            CopyTree(localModDir, staging);
            FilelistEditor.EditFile(
                Path.Combine(staging, FilelistEditor.FileName),
                xml => FilelistEditor.RewriteStaged(xml, title, modVersion, gameVersion));
            completed = true;
            return staging;
        }
        finally
        {
            if (!completed)
            {
                TryDelete(staging);
            }
        }
    }

    /// <summary>
    /// Clears read-only attributes under <paramref name="path"/> and deletes it.
    /// Never throws on <see cref="IOException"/> or <see cref="UnauthorizedAccessException"/>;
    /// logs where the staging folder was left when <paramref name="log"/> is provided.
    /// </summary>
    public static void TryDelete(string path, TextWriter? log = null)
    {
        if (!Directory.Exists(path))
        {
            return;
        }

        try
        {
            ClearReadOnly(path);
            Directory.Delete(path, recursive: true);
        }
        catch (Exception ex) when (ex is IOException or UnauthorizedAccessException)
        {
            log?.WriteLine($"staging left at {path}: {ex.Message}");
        }
    }

    private static void ClearReadOnly(string root)
    {
        foreach (string file in Directory.EnumerateFiles(root, "*", SearchOption.AllDirectories))
        {
            ClearReadOnlyAttribute(file);
        }

        foreach (string dir in Directory.EnumerateDirectories(root, "*", SearchOption.AllDirectories))
        {
            ClearReadOnlyAttribute(dir);
        }

        ClearReadOnlyAttribute(root);
    }

    private static void ClearReadOnlyAttribute(string path)
    {
        FileAttributes attrs = File.GetAttributes(path);
        if ((attrs & FileAttributes.ReadOnly) != 0)
        {
            File.SetAttributes(path, attrs & ~FileAttributes.ReadOnly);
        }
    }

    /// <summary>True when the folder holds a file named exactly filelist.xml (ContentPackage.cs:566 rejects other casing).</summary>
    public static bool HasLowerCaseFilelist(string folder)
        => Directory.Exists(folder)
            && Directory.GetFiles(folder).Any(f => string.Equals(Path.GetFileName(f), FilelistEditor.FileName, StringComparison.Ordinal));
}
