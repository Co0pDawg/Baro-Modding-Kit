using System.Text.Json;
using BaroWorkshopUpload.Core;

namespace BaroWorkshopUpload;

/// <summary>
/// BaroWorkshopUpload check [--item ID ...] [--timeout-minutes N]
/// BaroWorkshopUpload publish --job JOB.json [--timeout-minutes N]
/// BaroWorkshopUpload collection --id ID [--add ID ...] [--description-file PATH] [--timeout-minutes N]
/// BaroWorkshopUpload describe --id ID --description-file PATH [--timeout-minutes N]
/// Prints one JSON result line on stdout; everything for people goes to stderr.
/// Exit codes: 0 OK, 1 Steam or file failure, 2 usage or invalid job.
/// </summary>
internal static class Program
{
    public static int Main(string[] args) => CommandLine.Parse(args) switch
    {
        CheckCommand check => Check(check),
        PublishCommand publish => Publish(publish.JobPath, publish.Timeout),
        CollectionCommand collection => Collection(collection),
        DescribeCommand describe => Describe(describe),
        UsageErrorCommand error => Usage(error.Message),
        _ => Usage("unknown command"),
    };

    private static int Usage(string message)
    {
        Console.Error.WriteLine(message);
        Console.Out.WriteLine(ResultJson.Serialize(new ErrorOutcome(false, message)));
        return 2;
    }

    private static int Check(CheckCommand command)
    {
        try
        {
            CheckOutcome outcome = Checker.Run(command, () => SteamWorkshop.Start(command.Timeout), Console.Error);
            Console.Out.WriteLine(ResultJson.Serialize(outcome));
            return 0;
        }
        catch (Exception ex) when (IsExpected(ex))
        {
            Console.Error.WriteLine($"error: {ex.Message}");
            Console.Out.WriteLine(ResultJson.Serialize(new ErrorOutcome(false, ex.Message)));
            return 1;
        }
    }

    private static int Collection(CollectionCommand command)
    {
        try
        {
            CollectionOutcome outcome = CollectionUpdater.Run(command, () => SteamWorkshop.Start(command.Timeout), Console.Error);
            Console.Out.WriteLine(ResultJson.Serialize(outcome));
            return outcome.Ok ? 0 : 1;
        }
        catch (Exception ex) when (ex is DllNotFoundException or BadImageFormatException)
        {
            Console.Error.WriteLine($"error: {ex.Message}");
            Console.Out.WriteLine(ResultJson.Serialize(new ErrorOutcome(false, ex.Message)));
            return 1;
        }
    }

    private static int Describe(DescribeCommand command)
    {
        try
        {
            DescribeOutcome outcome = DescriptionUpdater.Run(command, () => SteamWorkshop.Start(command.Timeout), Console.Error);
            Console.Out.WriteLine(ResultJson.Serialize(outcome));
            return outcome.Ok ? 0 : 1;
        }
        catch (Exception ex) when (ex is DllNotFoundException or BadImageFormatException)
        {
            Console.Error.WriteLine($"error: {ex.Message}");
            Console.Out.WriteLine(ResultJson.Serialize(new ErrorOutcome(false, ex.Message)));
            return 1;
        }
    }

    private static int Publish(string jobPath, TimeSpan timeout)
    {
        PublishJob job;
        try
        {
            job = PublishJob.Parse(File.ReadAllText(jobPath));
        }
        catch (Exception ex) when (ex is JsonException or IOException or UnauthorizedAccessException)
        {
            return Usage($"cannot read the job {jobPath}: {ex.Message}");
        }

        IReadOnlyList<string> errors = job.Validate();
        if (errors.Count > 0)
        {
            return Usage("invalid job: " + string.Join("; ", errors));
        }

        try
        {
            PublishOutcome outcome = Publisher.Run(job, () => SteamWorkshop.Start(timeout), Path.GetTempPath(), Console.Error);
            Console.Out.WriteLine(ResultJson.Serialize(outcome));
            return outcome.Ok ? 0 : 1;
        }
        catch (Exception ex) when (ex is DllNotFoundException or BadImageFormatException)
        {
            Console.Error.WriteLine($"error: {ex.Message}");
            Console.Out.WriteLine(ResultJson.Serialize(new ErrorOutcome(false, ex.Message)));
            return 1;
        }
    }

    private static bool IsExpected(Exception ex)
        => ex is WorkshopException or TimeoutException or IOException or UnauthorizedAccessException
            or FormatException or DllNotFoundException or BadImageFormatException;
}
