using System.Text;
using System.Text.Json;
using ResearchHelper.Windows;

internal static class WindowsArtifactSaveCheck
{
    private static readonly TimeSpan Deadline = TimeSpan.FromSeconds(10);
    private static readonly List<string> Checks = [];

    private static void Check(bool result, string name)
    {
        if (!result) throw new InvalidOperationException(name);
        Checks.Add(name);
    }

    private static async Task Main(string[] args)
    {
        var folder = args[0];
        Directory.CreateDirectory(folder);
        var destination = Path.Combine(folder, "研究报告 标准.html");
        var blocked = Path.Combine(folder, "已有目录.html");
        Directory.CreateDirectory(blocked);
        var old = Encoding.UTF8.GetBytes("旧报告");
        var data = Encoding.UTF8.GetBytes("<html><body>标准报告</body></html>");
        File.WriteAllBytes(destination, old);

        using var entered = new ManualResetEventSlim();
        using var resume = new ManualResetEventSlim();
        var workerThread = 0;
        var save = new ArtifactSave((path, bytes) =>
        {
            workerThread = Environment.CurrentManagedThreadId;
            entered.Set();
            if (!resume.Wait(Deadline)) throw new TimeoutException("The probe did not release the writer");
            ArtifactSave.Write(path, bytes);
        });
        Check(!save.DeferClose(), "An unconfirmed export does not hold the window open");

        var callerThread = Environment.CurrentManagedThreadId;
        var first = save.WriteSelectedAsync(destination, data);
        try
        {
            Check(entered.Wait(Deadline) && workerThread != callerThread, "The confirmed export writes off the caller thread");
            Check(!first.IsCompleted && File.ReadAllBytes(destination).AsSpan().SequenceEqual(old),
                "The old file remains intact while the new write is pending");
            Check(save.DeferClose() && save.DeferClose(), "Repeated close requests wait for the same confirmed write");
        }
        finally { resume.Set(); }
        Check(await first.WaitAsync(Deadline), "A successful write releases the deferred close");
        Check(File.ReadAllBytes(destination).AsSpan().SequenceEqual(data), "The selected Unicode filename contains the exact new bytes");
        Check(!save.DeferClose(), "Completion clears the write and close states");

        entered.Reset();
        resume.Reset();
        var failure = save.WriteSelectedAsync(blocked, data);
        try
        {
            Check(entered.Wait(Deadline) && save.DeferClose(), "Close is deferred while a failing write is unresolved");
        }
        finally { resume.Set(); }
        try
        {
            await failure.WaitAsync(Deadline);
            throw new InvalidOperationException("Replacing an existing directory unexpectedly succeeded");
        }
        catch (Exception error) when (error is IOException or UnauthorizedAccessException)
        {
            Check(Directory.Exists(blocked) && !save.DeferClose(), "Failure preserves the destination and clears the deferred close");
        }
        Check(!Directory.EnumerateFiles(folder, ".rh-save-*.tmp").Any(), "A failed replacement removes its staged file");
        Check(!await save.WriteSelectedAsync(destination, old).WaitAsync(Deadline),
            "A later export does not inherit the cancelled close request");
        Check(File.ReadAllBytes(destination).AsSpan().SequenceEqual(old), "The later export completes with the expected content");
        Console.WriteLine(JsonSerializer.Serialize(Checks));
    }
}
