using System.Text;
using System.Text.RegularExpressions;

namespace BaroWorkshopUpload.Core;

/// <summary>
/// Edits the root start tag of a Barotrauma filelist.xml as text, so comments, the BOM, line endings
/// and every other byte stay as they were (the same rules as publish.py's set_root_attributes).
/// </summary>
public static partial class FilelistEditor
{
    public const string FileName = "filelist.xml";

    private static readonly UTF8Encoding Utf8NoBom = new(encoderShouldEmitUTF8Identifier: false, throwOnInvalidBytes: true);

    [GeneratedRegex(@"\A(?:\uFEFF|\s|<\?.*?\?>|<!--.*?-->|<!DOCTYPE[^>]*>)*", RegexOptions.Singleline)]
    private static partial Regex PrologRegex();

    [GeneratedRegex("""\G<(?<tag>[\w:.-]+)(?<attrs>(?:\s+[\w:.-]+\s*=\s*(?:"[^"]*"|'[^']*'))*)(?<tail>\s*/?>)""")]
    private static partial Regex StartTagRegex();

    [GeneratedRegex("""(?<lead>\s+)(?<name>[\w:.-]+)(?<eq>\s*=\s*)(?<q>["'])(?<value>.*?)\k<q>""", RegexOptions.Singleline)]
    private static partial Regex AttributeRegex();

    /// <summary>
    /// Sets and removes attributes on the root element's start tag. Names match case-insensitively;
    /// an existing attribute keeps its place, spelling and quotes; a new one goes after the last.
    /// </summary>
    public static string SetRootAttributes(string xml, IReadOnlyList<KeyValuePair<string, string>> values, IReadOnlyCollection<string> remove)
    {
        ArgumentNullException.ThrowIfNull(xml);
        ArgumentNullException.ThrowIfNull(values);
        ArgumentNullException.ThrowIfNull(remove);
        int start = PrologRegex().Match(xml).Length;
        Match tag = StartTagRegex().Match(xml, start);
        if (!tag.Success)
        {
            throw new FormatException("filelist.xml has no root element start tag.");
        }

        List<KeyValuePair<string, string>> pending = [.. values];
        HashSet<string> drop = new(remove, StringComparer.OrdinalIgnoreCase);
        StringBuilder built = new();
        built.Append('<').Append(tag.Groups["tag"].Value);
        foreach (Match attr in AttributeRegex().Matches(tag.Groups["attrs"].Value))
        {
            string name = attr.Groups["name"].Value;
            if (drop.Contains(name))
            {
                continue;
            }

            int index = pending.FindIndex(p => string.Equals(p.Key, name, StringComparison.OrdinalIgnoreCase));
            if (index < 0)
            {
                built.Append(attr.Value);
                continue;
            }

            char quote = attr.Groups["q"].Value[0];
            built.Append(attr.Groups["lead"].Value).Append(name).Append(attr.Groups["eq"].Value)
                .Append(quote).Append(Escape(pending[index].Value, quote)).Append(quote);
            pending.RemoveAt(index);
        }

        foreach (KeyValuePair<string, string> added in pending)
        {
            built.Append(' ').Append(added.Key).Append("=\"").Append(Escape(added.Value, '"')).Append('"');
        }

        built.Append(tag.Groups["tail"].Value);
        return string.Concat(xml.AsSpan(0, tag.Index), built.ToString(), xml.AsSpan(tag.Index + tag.Length));
    }

    /// <summary>
    /// Sets name = title, modversion, and gameversion = the installed game's version on the staged
    /// copy's root, and drops installtime and expectedhash (unlike the game's CreatePublishStagingCopy,
    /// which writes a computed hash; an empty hash skips the load check while a wrong one is fatal,
    /// ContentPackage.cs:518-536). corepackage and steamworkshopid stay.
    /// </summary>
    public static string RewriteStaged(string xml, string title, string modVersion, string gameVersion)
        => SetRootAttributes(
            xml,
            [new("name", title), new("modversion", modVersion), new("gameversion", gameVersion)],
            ["expectedhash", "installtime"]);

    /// <summary>Sets steamworkshopid on the root start tag.</summary>
    public static string SetWorkshopId(string xml, ulong workshopId)
        => SetRootAttributes(xml, [new("steamworkshopid", workshopId.ToString(System.Globalization.CultureInfo.InvariantCulture))], []);

    /// <summary>Reads a filelist, applies <paramref name="edit"/> and writes it back atomically, keeping a BOM if it had one.</summary>
    public static void EditFile(string path, Func<string, string> edit)
    {
        ArgumentNullException.ThrowIfNull(edit);
        byte[] data = File.ReadAllBytes(path);
        byte[] preamble = Encoding.UTF8.GetPreamble();
        bool bom = data.AsSpan().StartsWith(preamble);
        string text;
        try
        {
            text = Utf8NoBom.GetString(data, bom ? preamble.Length : 0, data.Length - (bom ? preamble.Length : 0));
        }
        catch (DecoderFallbackException ex)
        {
            throw new FormatException($"{path} is not UTF-8", ex);
        }

        byte[] body = Utf8NoBom.GetBytes(edit(text));
        string temp = Path.Combine(Path.GetDirectoryName(path) ?? "", "." + Path.GetFileName(path) + ".tmp");
        bool moved = false;
        try
        {
            using (FileStream stream = new(temp, FileMode.Create, FileAccess.Write))
            {
                if (bom)
                {
                    stream.Write(preamble);
                }

                stream.Write(body);
            }

            File.Move(temp, path, overwrite: true);
            moved = true;
        }
        finally
        {
            if (!moved && File.Exists(temp))
            {
                try
                {
                    File.Delete(temp);
                }
                catch (Exception ex) when (ex is IOException or UnauthorizedAccessException)
                {
                    // Best-effort cleanup so the original failure is preserved.
                }
            }
        }
    }

    private static string Escape(string value, char quote)
    {
        string escaped = value.Replace("&", "&amp;", StringComparison.Ordinal)
            .Replace("<", "&lt;", StringComparison.Ordinal)
            .Replace(">", "&gt;", StringComparison.Ordinal);
        return quote == '"'
            ? escaped.Replace("\"", "&quot;", StringComparison.Ordinal)
            : escaped.Replace("'", "&apos;", StringComparison.Ordinal);
    }
}
