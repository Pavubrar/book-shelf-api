using BookShelf.Api.Data;
using Microsoft.AspNetCore.Identity;
using Microsoft.Extensions.Configuration;
using Microsoft.Extensions.DependencyInjection;
using Moq;

namespace BookShelf.Api.UnitTests;

public class SeedDataTests
{
    private readonly Mock<RoleManager<IdentityRole>> roles = new(
        Mock.Of<IRoleStore<IdentityRole>>(), null!, null!, null!, null!);

    private async Task SeedAsync()
    {
        using var services = new ServiceCollection().AddSingleton(roles.Object).BuildServiceProvider();
        await SeedData.InitializeAsync(services, new ConfigurationBuilder().Build());
    }

    [Theory]
    [InlineData(true)]
    [InlineData(false)]
    public async Task CreatesOnlyMissingRoles(bool exists)
    {
        roles.Setup(r => r.RoleExistsAsync(It.IsAny<string>())).ReturnsAsync(exists);
        roles.Setup(r => r.CreateAsync(It.IsAny<IdentityRole>())).ReturnsAsync(IdentityResult.Success);
        await SeedAsync();
        foreach (var name in new[] { "Admin", "User" })
            roles.Verify(r => r.CreateAsync(It.Is<IdentityRole>(role => role.Name == name)),
                exists ? Times.Never() : Times.Once());
    }

    [Fact]
    public async Task FailedRoleCreationStopsSeeding()
    {
        roles.Setup(r => r.CreateAsync(It.IsAny<IdentityRole>()))
            .ReturnsAsync(IdentityResult.Failed(new IdentityError { Code = "RoleWriteFailed" }));
        var failure = await Assert.ThrowsAsync<InvalidOperationException>(SeedAsync);
        Assert.Contains("RoleWriteFailed", failure.Message);
    }
}
