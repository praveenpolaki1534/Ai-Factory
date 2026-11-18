using System.Net;
using System.Net.Http.Json;
using DotnetMini.Data;
using Microsoft.AspNetCore.Mvc.Testing;
using Microsoft.EntityFrameworkCore;
using Microsoft.Extensions.DependencyInjection;
using Xunit;

namespace DotnetMini.Tests;

public class ProductsTests : IClassFixture<WebApplicationFactory<Program>>
{
    private readonly HttpClient _client;

    public ProductsTests(WebApplicationFactory<Program> factory)
    {
        // The tests bring their database up to date themselves, whichever one is configured.
        using (var scope = factory.Services.CreateScope())
        {
            scope.ServiceProvider.GetRequiredService<AppDbContext>().Database.Migrate();
        }
        _client = factory.CreateClient();
    }

    [Fact]
    public async Task Health_answers_ok()
    {
        var response = await _client.GetAsync("/health");
        Assert.Equal(HttpStatusCode.OK, response.StatusCode);
    }

    [Fact]
    public async Task Products_are_listed()
    {
        var products = await _client.GetFromJsonAsync<object[]>("/api/products");
        Assert.NotNull(products);
    }

    [Fact]
    public async Task Creating_a_product_needs_a_signed_in_user()
    {
        var response = await _client.PostAsJsonAsync("/api/products", new { name = "Pen", price = 1.5m, stock = 3 });
        Assert.Equal(HttpStatusCode.Unauthorized, response.StatusCode);
    }

    [Fact]
    public async Task Orders_need_a_signed_in_user()
    {
        var response = await _client.GetAsync("/api/Orders");
        Assert.Equal(HttpStatusCode.Unauthorized, response.StatusCode);
    }
}
