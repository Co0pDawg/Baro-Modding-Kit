using System.Globalization;
using System.Text;
using System.Text.Json;
using System.Text.Json.Serialization;

namespace BaroWorkshopUpload.Core;

/// <summary>What publish.py asks the uploader to send for one mod (the job JSON).</summary>
public sealed class PublishJob
{
    public const int MaxTitleBytes = 128;
    public const int MaxDescriptionBytes = 8000;
    public const int MaxChangeNoteBytes = 8000;
    public const int MaxImageBytes = 1_000_000;

    /// <summary>Barotrauma's Workshop tags (client Steam/Workshop.cs, SteamManager.Workshop.Tags).</summary>
    public static readonly IReadOnlyList<string> AllowedTags =
    [
        "submarine", "item", "monster", "mission", "outpost", "beacon station", "wreck", "ruin",
        "weapons", "medical", "equipment", "art", "event set", "total conversion", "game mode",
        "gameplay mechanics", "environment", "item assembly", "language", "qol", "client-side",
        "server-side", "outdated", "library",
    ];

    public static readonly IReadOnlyList<string> Visibilities = ["public", "friends", "private", "unlisted"];

    private static readonly UTF8Encoding StrictUtf8 = new(encoderShouldEmitUTF8Identifier: false, throwOnInvalidBytes: true);

    private static readonly JsonSerializerOptions JsonOptions = new()
    {
        PropertyNamingPolicy = JsonNamingPolicy.CamelCase,
        UnmappedMemberHandling = JsonUnmappedMemberHandling.Disallow,
    };

    public required string LocalModDir { get; init; }

    public string? WorkshopId { get; init; }

    public required string Title { get; init; }

    public string? DescriptionFile { get; init; }

    public required string ChangeNoteFile { get; init; }

    public IReadOnlyList<string>? Tags { get; init; }

    public string? PreviewFile { get; init; }

    public IReadOnlyList<string> GalleryFiles { get; init; } = [];

    public string? Visibility { get; init; }

    public required string GameVersion { get; init; }

    public required string ModVersion { get; init; }

    public string Language { get; init; } = "english";

    /// <summary>Parses a job; throws <see cref="JsonException"/> when it is not one.</summary>
    public static PublishJob Parse(string json)
        => JsonSerializer.Deserialize<PublishJob>(json, JsonOptions) ?? throw new JsonException("The job is null.");

    /// <summary>The Workshop item id, or null for a new item.</summary>
    public ulong? ParsedWorkshopId
        => ulong.TryParse(WorkshopId, NumberStyles.None, CultureInfo.InvariantCulture, out ulong id) && id != 0 ? id : null;

    /// <summary>Returns every reason the job cannot be sent; an empty list means it can.</summary>
    public IReadOnlyList<string> Validate()
    {
        List<string> errors = [];
        if (!Staging.HasLowerCaseFilelist(LocalModDir))
        {
            errors.Add($"localModDir {LocalModDir} has no filelist.xml");
        }

        if (WorkshopId is not null && ParsedWorkshopId is null)
        {
            errors.Add($"workshopId {WorkshopId} is not a Workshop item id");
        }

        if (string.IsNullOrWhiteSpace(Title) || Encoding.UTF8.GetByteCount(Title) > MaxTitleBytes)
        {
            errors.Add($"title must be 1 to {MaxTitleBytes} bytes");
        }

        if (string.IsNullOrWhiteSpace(ModVersion) || ModVersion.Contains(';', StringComparison.Ordinal) || ModVersion.Contains('=', StringComparison.Ordinal))
        {
            errors.Add("modVersion must be set and may not contain ';' or '='");
        }

        if (string.IsNullOrWhiteSpace(GameVersion) || GameVersion.Contains(';', StringComparison.Ordinal))
        {
            errors.Add("gameVersion must be set");
        }

        if (string.IsNullOrWhiteSpace(Language))
        {
            errors.Add("language must be set");
        }

        if (DescriptionFile is not null)
        {
            CheckText(DescriptionFile, "descriptionFile", MaxDescriptionBytes, errors);
        }

        CheckText(ChangeNoteFile, "changeNoteFile", MaxChangeNoteBytes, errors);
        if (Tags is { Count: 0 })
        {
            errors.Add("tags is empty: give at least one tag, or null to keep the item's tags");
        }

        foreach (string tag in Tags ?? [])
        {
            if (!AllowedTags.Contains(tag, StringComparer.Ordinal))
            {
                errors.Add($"tag '{tag}' is not one of Barotrauma's Workshop tags");
            }
        }

        if (Visibility is not null && !Visibilities.Contains(Visibility, StringComparer.Ordinal))
        {
            errors.Add($"visibility '{Visibility}' must be one of {string.Join(", ", Visibilities)}");
        }

        if (PreviewFile is not null)
        {
            CheckImage(PreviewFile, "previewFile", errors);
        }

        foreach (string image in GalleryFiles)
        {
            CheckImage(image, "galleryFiles", errors);
        }

        return errors;
    }

    /// <summary>Reads a text file as Steam receives it: strict UTF-8, BOM dropped, line endings kept.</summary>
    public static string ReadText(string path)
    {
        byte[] data = File.ReadAllBytes(path);
        byte[] preamble = Encoding.UTF8.GetPreamble();
        int offset = data.AsSpan().StartsWith(preamble) ? preamble.Length : 0;
        return StrictUtf8.GetString(data, offset, data.Length - offset);
    }

    /// <summary>Validates a text file against strict UTF-8, non-empty, and Steam's byte limit; returns an error message or null.</summary>
    public static string? ValidateTextFile(string path, string field, int maxBytes)
    {
        if (!File.Exists(path))
        {
            return $"{field} {path} does not exist";
        }

        string text;
        try
        {
            text = ReadText(path);
        }
        catch (DecoderFallbackException)
        {
            return $"{field} {path} is not UTF-8 (save it as UTF-8)";
        }

        int bytes = Encoding.UTF8.GetByteCount(text);
        if (string.IsNullOrWhiteSpace(text))
        {
            return $"{field} {path} is empty";
        }

        if (bytes > maxBytes)
        {
            return $"{field} {path} is {bytes} bytes; Steam allows {maxBytes}";
        }

        return null;
    }

    private static void CheckText(string path, string field, int maxBytes, List<string> errors)
    {
        if (ValidateTextFile(path, field, maxBytes) is string error)
        {
            errors.Add(error);
        }
    }

    private static void CheckImage(string path, string field, List<string> errors)
    {
        if (!File.Exists(path))
        {
            errors.Add($"{field} {path} does not exist");
            return;
        }

        long size = new FileInfo(path).Length;
        if (size >= MaxImageBytes)
        {
            errors.Add($"{field} {path} is {size} bytes; Steam needs it under {MaxImageBytes}");
        }

        Span<byte> head = stackalloc byte[8];
        int read;
        using (FileStream stream = File.OpenRead(path))
        {
            read = stream.ReadAtLeast(head, head.Length, throwOnEndOfStream: false);
        }

        bool png = read == 8 && head.SequenceEqual(new byte[] { 0x89, 0x50, 0x4E, 0x47, 0x0D, 0x0A, 0x1A, 0x0A });
        bool jpg = read >= 3 && head[0] == 0xFF && head[1] == 0xD8 && head[2] == 0xFF;
        if (!png && !jpg)
        {
            errors.Add($"{field} {path} is not a PNG or JPEG");
        }
    }
}
