using System.Text.Json;
using BaroWorkshopUpload.Core;

namespace BaroWorkshopUpload.Tests;

public class UploaderProtocolTests
{
    [Fact]
    public void Parse_CheckDefaults_UsesSixtyMinuteTimeout()
    {
        CliCommand command = CommandLine.Parse(["check"]);

        Assert.Equal(new CheckCommand(null, TimeSpan.FromMinutes(60)), command);
    }

    [Fact]
    public void Parse_CheckWithItemAndTimeout_ReadsValues()
    {
        CliCommand command = CommandLine.Parse(["check", "--item", "3855798324", "--timeout-minutes", "12.5"]);

        Assert.Equal(new CheckCommand(3855798324UL, TimeSpan.FromMinutes(12.5)), command);
    }

    [Fact]
    public void Parse_PublishWithDefaultAndCustomTimeout_ReadsValues()
    {
        CliCommand defaultCommand = CommandLine.Parse(["publish", "--job", "job.json"]);
        CliCommand customCommand = CommandLine.Parse(["publish", "--job", "job.json", "--timeout-minutes", "90"]);

        Assert.Equal(new PublishCommand("job.json", TimeSpan.FromMinutes(60)), defaultCommand);
        Assert.Equal(new PublishCommand("job.json", TimeSpan.FromMinutes(90)), customCommand);
    }

    public static TheoryData<string[], string> InvalidArgs() => new()
    {
        { [], "usage:" },
        { ["check", "--item"], "usage:" },
        { ["check", "--item", "0"], "is not a Workshop item id" },
        { ["check", "--item", "abc"], "is not a Workshop item id" },
        { ["check", "--timeout-minutes", "0"], "--timeout-minutes needs a positive number" },
        { ["check", "--timeout-minutes", "-5"], "--timeout-minutes needs a positive number" },
        { ["check", "--timeout-minutes", "NaN"], "--timeout-minutes needs a positive number" },
        { ["check", "--unknown", "1"], "usage:" },
        { ["publish"], "usage:" },
        { ["publish", "--job", "a.json", "--item", "5"], "usage:" },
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
        };

        string json = ResultJson.Serialize(new CheckOutcome(true, "76561198000000000", item));
        using JsonDocument doc = JsonDocument.Parse(json);
        JsonElement root = doc.RootElement;
        JsonElement itemEl = root.GetProperty("item");

        Assert.True(root.GetProperty("ok").GetBoolean());
        Assert.Equal("76561198000000000", root.GetProperty("steamId").GetString());
        Assert.Equal(99UL, itemEl.GetProperty("id").GetUInt64());
        Assert.Equal("My Mod", itemEl.GetProperty("title").GetString());
        Assert.Equal("qol", itemEl.GetProperty("tags")[0].GetString());
        Assert.Equal("public", itemEl.GetProperty("visibility").GetString());
        Assert.Equal(2U, itemEl.GetProperty("additionalPreviews").GetUInt32());
        Assert.Equal("gameversion=1.15.38.1;modversion=1.0.0", itemEl.GetProperty("metadata").GetString());
        Assert.False(itemEl.GetProperty("ownedByUser").GetBoolean());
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
