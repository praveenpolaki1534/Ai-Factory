using DotnetMini.Contracts;
using DotnetMini.Data;
using DotnetMini.Models;
using Microsoft.AspNetCore.Identity;
using Microsoft.EntityFrameworkCore;

var builder = WebApplication.CreateBuilder(args);

// SQLite in development, SQL Server elsewhere (the provider switch the fixture is named for).
var connection = builder.Configuration.GetConnectionString("Default") ?? "Data Source=mini.db";
builder.Services.AddDbContext<AppDbContext>(options =>
{
    if (builder.Configuration["Database:Provider"] == "SqlServer")
        options.UseSqlServer(connection);
    else
        options.UseSqlite(connection);
});

builder.Services.AddAuthorization(o => o.AddPolicy("admin", p => p.RequireRole("Admin")));
builder.Services.AddIdentityApiEndpoints<AppUser>()
    .AddRoles<Microsoft.AspNetCore.Identity.IdentityRole>()
    .AddEntityFrameworkStores<AppDbContext>();
builder.Services.AddControllers();

var app = builder.Build();

// `dotnet run -- --seed`: the data a fresh install starts with (an administrator and a product).
if (args.Contains("--seed"))
{
    using var scope = app.Services.CreateScope();
    var users = scope.ServiceProvider.GetRequiredService<UserManager<AppUser>>();
    var roles = scope.ServiceProvider.GetRequiredService<RoleManager<IdentityRole>>();
    var db = scope.ServiceProvider.GetRequiredService<AppDbContext>();
    await roles.CreateAsync(new IdentityRole("Admin"));
    var admin = new AppUser { UserName = "admin@example.test", Email = "admin@example.test" };
    await users.CreateAsync(admin, "Aifp_test_password1!");
    await users.AddToRoleAsync(admin, "Admin");
    db.Products.Add(new Product { Name = "Seeded kettle", Price = 24.50m, Stock = 3 });
    await db.SaveChangesAsync();
    return;
}

app.MapIdentityApi<AppUser>();
app.MapControllers();

app.MapGet("/health", () => Results.Ok(new { status = "ok" }));

var products = app.MapGroup("/api/products");

products.MapGet("/", async (AppDbContext db) =>
    await db.Products.OrderBy(p => p.Name).ToListAsync());

products.MapGet("/{id:int}", async (int id, AppDbContext db) =>
    await db.Products.FindAsync(id) is Product product ? Results.Ok(product) : Results.NotFound());

products.MapPost("/", async (CreateProduct body, AppDbContext db) =>
{
    var product = new Product { Name = body.Name, Price = body.Price, Stock = body.Stock };
    db.Products.Add(product);
    await db.SaveChangesAsync();
    return Results.Created($"/api/products/{product.Id}", product);
}).RequireAuthorization();

products.MapPut("/{id:int}", async (int id, CreateProduct body, AppDbContext db) =>
{
    var product = await db.Products.FindAsync(id);
    if (product is null) return Results.NotFound();
    product.Name = body.Name;
    product.Price = body.Price;
    product.Stock = body.Stock;
    await db.SaveChangesAsync();
    return Results.Ok(product);
}).RequireAuthorization();

products.MapDelete("/{id:int}", async (int id, AppDbContext db) =>
{
    var product = await db.Products.FindAsync(id);
    if (product is null) return Results.NotFound();
    db.Products.Remove(product);
    await db.SaveChangesAsync();
    return Results.NoContent();
}).RequireAuthorization("admin");

app.Run();

public partial class Program { }
