using Microsoft.AspNetCore.Identity;

namespace DotnetMini.Models;

/// <summary>An ASP.NET Identity user (passwords are v3 PBKDF2 hashes).</summary>
public class AppUser : IdentityUser
{
    public string? DisplayName { get; set; }
}
