using System.Text.Json;
using BaroWorkshopUpload.Core;

namespace BaroWorkshopUpload.Tests;

public class UploaderProtocolTests
{
    [Fact]
    public void Parse_CheckDefaults_UsesSixtyMinuteTimeout()
    {
        CliCommand command = CommandLine.Parse(["check"]);

        CheckCommand check = Assert.IsType<CheckCommand>(command);
        Assert.Empty(check.ItemIds);
        Assert.Equal(TimeSpan.FromMinutes(60), check.Timeout);
    }

    [Fact]
    public void Parse_CheckWithItemAndTimeout_ReadsValues()
    {
        CliCommand command = CommandLine.Parse(["check", "--item", "3855798324", "--timeout-minutes", "12.5"]);

        CheckCommand check = Assert.IsType<CheckCommand>(command);
        Assert.Equal([3855798324UL], check.ItemIds);
        Assert.Equal(TimeSpan.FromMinutes(12.5), check.Timeout);
    }

    [Fact]
    public void Parse_CheckWithMultipleItems_DeduplicatesInOrder()
    {
        CliCommand command = CommandLine.Parse(["check", "--item", "10", "--item", "20", "30", "--item", "20"]);

        CheckCommand check = Assert.IsType<CheckCommand>(command);
        Assert.Equal([10UL, 20UL, 30UL], check.ItemIds);
    }

    [Fact]
    public void Parse_PublishWithDefaultAndCustomTimeout_ReadsValues()
    {
        CliCommand defaultCommand = CommandLine.Parse(["publish", "--job", "job.json"]);
        CliCommand customCommand = CommandLine.Parse(["publish", "--job", "job.json", "--timeout-minutes", "90"]);

        Assert.Equal(new PublishCommand("job.json", TimeSpan.FromMinutes(60)), defaultCommand);
        Assert.Equal(new PublishCommand("job.json", TimeSpan.FromMinutes(90)), customCommand);
    }

    [Fact]
    public void Parse_CollectionWithAddAndDescription_ReadsValues()
    {
        CliCommand command = CommandLine.Parse(
            ["collection", "--id", "3853003996", "--add", "11", "--add", "22", "11", "--description-file", "desc.txt", "--timeout-minutes", "15"]);

        CollectionCommand collection = Assert.IsType<CollectionCommand>(command);
        Assert.Equal(3853003996UL, collection.CollectionId);
        Assert.Equal([11UL, 22UL], collection.AddIds);
        Assert.Equal("desc.txt", collection.DescriptionFile);
        Assert.Equal(TimeSpan.FromMinutes(15), collection.Timeout);
    }

    [Fact]
    public void Parse_CollectionDescriptionOnly_HasEmptyAddIds()
    {
        CliCommand command = CommandLine.Parse(["collection", "--id", "3853003996", "--description-file", "desc.txt"]);

        CollectionCommand collection = Assert.IsType<CollectionCommand>(command);
        Assert.Equal(3853003996UL, collection.CollectionId);
        Assert.Empty(collection.AddIds);
        Assert.Equal("desc.txt", collection.DescriptionFile);
        Assert.Equal(TimeSpan.FromMinutes(60), collection.Timeout);
    }

    public static TheoryData<string[], string> InvalidArgs() => new()
    {
        { [], "usage:" },
        { ["check", "--item"], "usage:" },
        { ["check", "--item", "0"], "is not a Workshop item id" },
        { ["check", "--item", "abc"], "is not a Workshop item id" },
        { ["check", "--item", "0123"], "is not a Workshop item id" },
        { ["check", "--item", "18446744073709551616"], "is not a Workshop item id" },
        { ["collection", "--id", "03853003996", "--add", "11"], "--id 03853003996 is not a Workshop item id" },
        { ["collection", "--id", "3853003996", "--add", "011"], "--add 011 is not a Workshop item id" },
        { ["check", "--timeout-minutes", "0"], "--timeout-minutes needs a positive number" },
        { ["check", "--timeout-minutes", "-5"], "--timeout-minutes needs a positive number" },
        { ["check", "--timeout-minutes", "NaN"], "--timeout-minutes needs a positive number" },
        { ["check", "--unknown", "1"], "usage:" },
        { ["publish"], "usage:" },
        { ["publish", "--job", "a.json", "--item", "5"], "usage:" },
        { ["collection"], "usage:" },
        { ["describe"], "usage:" },
        { ["describe", "--id", "11"], "usage:" },
        { ["describe", "--description-file", "desc.txt"], "usage:" },
        { ["describe", "--id", "11", "--add", "22", "--description-file", "desc.txt"], "usage:" },
        { ["describe", "--id", "abc", "--description-file", "desc.txt"], "--id abc is not a Workshop item id" },
        { ["collection", "--id", "3853003996"], "usage:" },
        { ["collection", "--add", "11"], "usage:" },
        { ["collection", "--id", "0", "--add", "11"], "--id 0 is not a Workshop item id" },
        { ["collection", "--id", "abc", "--add", "11"], "--id abc is not a Workshop item id" },
        { ["collection", "--id", "3853003996", "--add"], "usage:" },
        { ["collection", "--id", "3853003996", "--add", "0"], "--add 0 is not a Workshop item id" },
        { ["collection", "--id", "3853003996", "--add", "bad"], "--add bad is not a Workshop item id" },
        { ["collection", "--id", "3853003996", "--description-file"], "usage:" },
        { ["collection", "--id", "3853003996", "--description-file", "   "], "usage:" },
        { ["collection", "--id", "3853003996", "--id", "1", "--add", "2"], "usage:" },
        { ["collection", "--id", "3853003996", "--add", "1", "--unknown", "2"], "usage:" },
        { ["other"], "usage:" },
    };

    [Theory]
    [MemberData(nameof(InvalidArgs))]
    public void Parse_InvalidArguments_ReturnsUsageError(string[] args, string expectedMessage)
    {
        CliCommand command = CommandLine.Parse(args);

        UsageErrorCommand error = Assert.IsType<UsageErrorCommand>(command);
        Assert.Contains(expectedMessage, error.Message, StringComparison.Ordinal);
    }

    [Fact]
    public void Serialize_PublishOutcome_UsesCamelCaseContract()
    {
        string json = ResultJson.Serialize(new PublishOutcome(true, "42", true, true, "k_EResultOK", null));
        using JsonDocument doc = JsonDocument.Parse(json);
        JsonElement root = doc.RootElement;

        Assert.True(root.GetProperty("ok").GetBoolean());
        Assert.Equal("42", root.GetProperty("workshopId").GetString());
        Assert.True(root.GetProperty("created").GetBoolean());
        Assert.True(root.GetProperty("needsLegalAgreement").GetBoolean());
        Assert.Equal("k_EResultOK", root.GetProperty("result").GetString());
        Assert.Equal(JsonValueKind.Null, root.GetProperty("error").ValueKind);
    }

    [Fact]
    public void Serialize_CheckOutcome_UsesCamelCaseContract()
    {
        ItemInfo item = new()
        {
            Id = 99,
            Title = "My Mod",
            Tags = ["qol"],
            Visibility = "public",
            TimeUpdated = DateTimeOffset.UnixEpoch,
            AdditionalPreviews = 2,
            Metadata = "gameversion=1.15.38.1;modversion=1.0.0",
            OwnedByUser = false,
            Description = "Collection description",
            Children = [101UL, 202UL],
            IsCollection = true,
        };

        string json = ResultJson.Serialize(new CheckOutcome(true, "76561198000000000", item));
        using JsonDocument doc = JsonDocument.Parse(json);
        JsonElement root = doc.RootElement;
        JsonElement itemEl = root.GetProperty("item");
        JsonElement itemsEl = root.GetProperty("items");

        Assert.True(root.GetProperty("ok").GetBoolean());
        Assert.Equal("76561198000000000", root.GetProperty("steamId").GetString());
        Assert.Equal(99UL, itemEl.GetProperty("id").GetUInt64());
        Assert.Equal("My Mod", itemEl.GetProperty("title").GetString());
        Assert.Equal("qol", itemEl.GetProperty("tags")[0].GetString());
        Assert.Equal("public", itemEl.GetProperty("visibility").GetString());
        Assert.Equal(2U, itemEl.GetProperty("additionalPreviews").GetUInt32());
        Assert.Equal("gameversion=1.15.38.1;modversion=1.0.0", itemEl.GetProperty("metadata").GetString());
        Assert.False(itemEl.GetProperty("ownedByUser").GetBoolean());
        Assert.Equal("Collection description", itemEl.GetProperty("description").GetString());
        Assert.Equal(101UL, itemEl.GetProperty("children")[0].GetUInt64());
        Assert.Equal(202UL, itemEl.GetProperty("children")[1].GetUInt64());
        Assert.True(itemEl.GetProperty("isCollection").GetBoolean());
        Assert.Equal(1, itemsEl.GetArrayLength());
        Assert.Equal(99UL, itemsEl[0].GetProperty("id").GetUInt64());
    }

    [Fact]
    public void Parse_Describe_ReadsValues()
    {
        CliCommand command = CommandLine.Parse(["describe", "--id", "11", "--description-file", "desc.txt", "--timeout-minutes", "5"]);

        Assert.Equal(new DescribeCommand(11UL, "desc.txt", TimeSpan.FromMinutes(5)), command);
    }

    [Fact]
    public void Serialize_DescribeOutcome_UsesCamelCaseContract()
        => Assert.Equal(
            """{"ok":true,"itemId":"11","descriptionUpdated":true,"needsLegalAgreement":false,"error":null}""",
            ResultJson.Serialize(new DescribeOutcome(true, "11", true, false, null)));

    [Fact]
    public void Serialize_CollectionOutcome_UsesCamelCaseContract()
    {
        string json = ResultJson.Serialize(new CollectionOutcome(true, ["11"], ["22"], true, null));
        using JsonDocument doc = JsonDocument.Parse(json);
        JsonElement root = doc.RootElement;

        Assert.True(root.GetProperty("ok").GetBoolean());
        Assert.Equal("11", root.GetProperty("added")[0].GetString());
        Assert.Equal("22", root.GetProperty("alreadyIn")[0].GetString());
        Assert.True(root.GetProperty("descriptionUpdated").GetBoolean());
        Assert.Equal(JsonValueKind.Null, root.GetProperty("error").ValueKind);
    }

    [Fact]
    public void Serialize_ErrorOutcome_UsesCamelCaseContract()
    {
        string json = ResultJson.Serialize(new ErrorOutcome(false, "bad job"));
        using JsonDocument doc = JsonDocument.Parse(json);
        JsonElement root = doc.RootElement;

        Assert.False(root.GetProperty("ok").GetBoolean());
        Assert.Equal("bad job", root.GetProperty("error").GetString());
    }
}
