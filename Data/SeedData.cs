using BookShelf.Api.Models;
using Microsoft.AspNetCore.Identity;
using Microsoft.EntityFrameworkCore;

namespace BookShelf.Api.Data;

public static class SeedData
{
    private static readonly string[] Roles = ["Admin", "User"];

    // Run inside EF's migration lock, using the same scoped Identity stores.
    public static void Configure(DbContextOptionsBuilder options, IServiceProvider services,
        IConfiguration configuration) =>
        options.UseAsyncSeeding((_, _, _) => InitializeAsync(services, configuration));

    public static async Task InitializeAsync(IServiceProvider services, IConfiguration configuration)
    {
        var roles = services.GetRequiredService<RoleManager<IdentityRole>>();
        foreach (var role in Roles)
        {
            if (!await roles.RoleExistsAsync(role))
                Check(await roles.CreateAsync(new IdentityRole(role)), $"create role {role}");
        }

        var email = configuration["SeedAdmin:Email"];
        var password = configuration["SeedAdmin:Password"];
        if (string.IsNullOrWhiteSpace(email) && string.IsNullOrWhiteSpace(password))
            return;
        if (string.IsNullOrWhiteSpace(email) || string.IsNullOrWhiteSpace(password))
            throw new InvalidOperationException("Configure both SeedAdmin email and password or neither.");

        var users = services.GetRequiredService<UserManager<AppUser>>();
        var admin = await users.FindByEmailAsync(email);
        if (admin is null)
        {
            admin = new AppUser
            {
                UserName = email,
                Email = email,
                DisplayName = configuration["SeedAdmin:DisplayName"] ?? "Admin",
                EmailConfirmed = true
            };
            Check(await users.CreateAsync(admin, password), "create admin");
        }
        else if (!admin.EmailConfirmed)
        {
            throw new InvalidOperationException("Cannot grant admin access to an unconfirmed account.");
        }

        foreach (var role in Roles)
        {
            if (!await users.IsInRoleAsync(admin, role))
                Check(await users.AddToRoleAsync(admin, role), $"assign role {role}");
        }
    }

    private static void Check(IdentityResult result, string operation)
    {
        if (!result.Succeeded)
            throw new InvalidOperationException($"Failed to {operation}: {string.Join(", ", result.Errors.Select(e => e.Code))}");
    }
}
