using BookShelf.Api.Data;
using BookShelf.Api.Models;
using Microsoft.AspNetCore.Identity;
using Microsoft.Data.Sqlite;
using Microsoft.Data.SqlClient;
using Microsoft.EntityFrameworkCore;
using Microsoft.Extensions.Configuration;
using Microsoft.Extensions.DependencyInjection;
using Testcontainers.MsSql;

namespace BookShelf.Api.IntegrationTests;

public class SeedDataIntegrationTests
{
    private static ServiceProvider BuildServices(Action<DbContextOptionsBuilder> configure,
        string? password = "Test-Only9!")
    {
        var config = new ConfigurationBuilder().AddInMemoryCollection(new Dictionary<string, string?>
        {
            ["SeedAdmin:Email"] = "admin@example.test",
            ["SeedAdmin:Password"] = password
        }).Build();
        var services = new ServiceCollection();
        services.AddLogging();
        services.AddDbContext<ApplicationDbContext>((provider, options) =>
        {
            configure(options);
            SeedData.Configure(options, provider, config);
        });
        services.AddIdentityCore<AppUser>().AddRoles<IdentityRole>()
            .AddEntityFrameworkStores<ApplicationDbContext>();
        return services.BuildServiceProvider(validateScopes: true);
    }

    private static async Task RunAsync(ServiceProvider services, bool migrate = false)
    {
        await using var scope = services.CreateAsyncScope();
        var db = scope.ServiceProvider.GetRequiredService<ApplicationDbContext>();
        if (migrate)
            await db.Database.MigrateAsync();
        else
            await db.Database.EnsureCreatedAsync();
    }

    private static async Task<string> VerifyAsync(ServiceProvider services)
    {
        await using var scope = services.CreateAsyncScope();
        var db = scope.ServiceProvider.GetRequiredService<ApplicationDbContext>();
        var admin = await db.Users.SingleAsync();
        Assert.Equal("admin@example.test", admin.Email);
        Assert.Equal(2, await db.Roles.CountAsync());
        Assert.Equal(2, await db.UserRoles.CountAsync());
        var users = scope.ServiceProvider.GetRequiredService<UserManager<AppUser>>();
        Assert.True(await users.IsInRoleAsync(admin, "Admin"));
        Assert.True(await users.IsInRoleAsync(admin, "User"));
        return admin.Id;
    }

    [Fact]
    public async Task RepeatedSeedKeepsSameAdminAndMemberships()
    {
        await using var connection = new SqliteConnection("Data Source=:memory:");
        await connection.OpenAsync();
        await using var services = BuildServices(o => o.UseSqlite(connection));
        await RunAsync(services);
        var id = await VerifyAsync(services);
        await RunAsync(services);
        Assert.Equal(id, await VerifyAsync(services));
    }

    [Theory]
    [InlineData(null, "Configure both")]
    [InlineData("weak", "Failed to create admin")]
    public async Task InvalidAdminConfigurationFailsTheJob(string? password, string expected)
    {
        await using var connection = new SqliteConnection("Data Source=:memory:");
        await connection.OpenAsync();
        await using var services = BuildServices(o => o.UseSqlite(connection), password);
        var error = await Assert.ThrowsAsync<InvalidOperationException>(() => RunAsync(services));
        Assert.Contains(expected, error.Message);
    }

    private sealed class SqlServerFactAttribute : FactAttribute
    {
        public SqlServerFactAttribute()
        {
            if (Environment.GetEnvironmentVariable("RUN_SQL_TESTS") != "1")
                Skip = "Set RUN_SQL_TESTS=1 with Docker running.";
        }
    }

    [Fact]
    public void SqlServerModelMatchesCheckedInMigrations()
    {
        using var services = BuildServices(o => o.UseSqlServer("Server=localhost;Database=ModelCheck"));
        using var scope = services.CreateScope();
        var db = scope.ServiceProvider.GetRequiredService<ApplicationDbContext>();
        Assert.NotEmpty(db.Database.GetMigrations());
        Assert.False(db.Database.HasPendingModelChanges());
    }

    [SqlServerFact]
    public async Task ConcurrentMigrationsAndRetryKeepOneAdmin()
    {
        await using var container = new MsSqlBuilder("mcr.microsoft.com/mssql/server:2022-latest").Build();
        await container.StartAsync();
        await using var connection = new SqlConnection(container.GetConnectionString());
        await connection.OpenAsync();
        await using var command = new SqlCommand("CREATE DATABASE BookshelfTest", connection);
        await command.ExecuteNonQueryAsync();
        var sql = new SqlConnectionStringBuilder(container.GetConnectionString()) { InitialCatalog = "BookshelfTest" };
        await using var services = BuildServices(o => o.UseSqlServer(sql.ConnectionString, s => s.EnableRetryOnFailure()));
        await Task.WhenAll(RunAsync(services, true), RunAsync(services, true));
        var id = await VerifyAsync(services);
        await RunAsync(services, true);
        Assert.Equal(id, await VerifyAsync(services));
    }
}
