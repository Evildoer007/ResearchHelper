using System.Text;
using System.Text.Json;

namespace ResearchHelper.Windows;

internal sealed class ArtifactSave(Action<string, byte[]>? writer = null)
{
    private readonly Action<string, byte[]> write = writer ?? Write;
    private bool writing;
    private bool closeAfterWrite;

    internal bool DeferClose()
    {
        if (!writing) return false;
        closeAfterWrite = true;
        return true;
    }

    // The window owns admission and completion on its UI thread.
    internal async Task<bool> WriteSelectedAsync(string destination, byte[] data)
    {
        writing = true;
        try
        {
            await Task.Run(() => write(destination, data));
            return closeAfterWrite;
        }
        finally
        {
            writing = false;
            closeAfterWrite = false;
        }
    }

    private const int MaximumBytes = 20_000_000;
    private static readonly UTF8Encoding Utf8 = new(false, true);

    internal static string? ReadString(JsonElement message, string key) =>
        message.TryGetProperty(key, out var value) && value.ValueKind == JsonValueKind.String ? value.GetString() : null;

    internal static (string Name, byte[] Data)? ReadContent(JsonElement message, bool binary, bool original = false, bool backup = false)
    {
        var name = ReadString(message, "name");
        var payload = ReadString(message, binary ? "base64" : "text");
        if (string.IsNullOrEmpty(name) || name.Length > 255 || name.Any(char.IsControl)
            || name.IndexOfAny(Path.GetInvalidFileNameChars()) >= 0 || name != Path.GetFileName(name)
            || payload is null || (!original && payload.Length == 0)) return null;
        var extension = Path.GetExtension(name).ToLowerInvariant();
        try
        {
            if (Utf8.GetByteCount(name) > 255) return null;
            if (!binary)
            {
                if (extension is not (".html" or ".json") || Utf8.GetByteCount(payload) > MaximumBytes) return null;
                return (name, Utf8.GetBytes(payload));
            }
            if (backup)
            {
                const int packageLimit = 128 * 1024 * 1024;
                if (extension != ".zip" || payload.Length > (packageLimit + 2) / 3 * 4) return null;
                var package = Convert.FromBase64String(payload);
                return package.Length <= packageLimit && package.AsSpan().StartsWith("PK\u0003\u0004"u8) ? (name, package) : null;
            }
            if (original)
            {
                const int originalLimit = 25 * 1024 * 1024;
                if (extension is not (".pdf" or ".docx" or ".txt" or ".md" or ".html" or ".htm") || payload.Length > (originalLimit + 2) / 3 * 4)
                    return null;
                var originalBytes = Convert.FromBase64String(payload);
                return originalBytes.Length <= originalLimit ? (name, originalBytes) : null;
            }
            if (extension is not (".pdf" or ".docx" or ".xlsx" or ".csv" or ".png") || payload.Length > 28_000_000) return null;
            var data = Convert.FromBase64String(payload);
            if (data.Length == 0 || data.Length > MaximumBytes) return null;
            if (extension == ".pdf" && !data.AsSpan().StartsWith("%PDF-"u8)) return null;
            if ((extension is ".docx" or ".xlsx") && !data.AsSpan().StartsWith("PK"u8)) return null;
            if (extension == ".csv") Utf8.GetCharCount(data);
            if (extension == ".png" && !data.AsSpan().StartsWith(new byte[] { 137, 80, 78, 71, 13, 10, 26, 10 })) return null;
            return (name, data);
        }
        catch (Exception error) when (error is FormatException or EncoderFallbackException or DecoderFallbackException)
        {
            return null;
        }
    }

    internal static void Write(string destination, byte[] data)
    {
        var directory = Path.GetDirectoryName(destination) ?? throw new IOException("Missing destination directory");
        var temporary = Path.Combine(directory, ".rh-save-" + Guid.NewGuid().ToString("N") + ".tmp");
        var staged = false;
        try
        {
            using (var file = new FileStream(temporary, FileMode.CreateNew, FileAccess.Write, FileShare.None))
            {
                staged = true;
                file.Write(data);
                file.Flush(flushToDisk: true);
            }
            if (!File.ReadAllBytes(temporary).AsSpan().SequenceEqual(data))
                throw new IOException("Staged export failed verification");
            File.Move(temporary, destination, overwrite: true);
            staged = false;
        }
        finally
        {
            if (staged) File.Delete(temporary);
        }
    }
}
