using System.Globalization;
using System.Text.RegularExpressions;

namespace PhoneLink.Core;

/// <summary>Small rules for the phone's SMS chats (desktop/modules/messages.py has the same).</summary>
public static partial class Chats
{
    public static string When(DateTime then, DateTime now) => then.Date == now.Date ? then.ToString("HH:mm", CultureInfo.InvariantCulture) : then.Date == now.Date.AddDays(-1) ? "Yesterday" : then.ToString(then.Year == now.Year ? "dd MMM" : "dd MMM yyyy", CultureInfo.InvariantCulture);
    /// <summary>Banks and shops write from a name, like AD-HDFCBK: there is nobody to answer.</summary>
    public static bool CanAnswer(string address) => Number().IsMatch(address.Trim());
    [GeneratedRegex(@"^\+?[0-9 ()./-]{3,24}\z")] private static partial Regex Number();
}
