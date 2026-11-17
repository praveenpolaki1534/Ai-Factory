using System.Security.Claims;
using DotnetMini.Contracts;
using DotnetMini.Data;
using DotnetMini.Models;
using Microsoft.AspNetCore.Authorization;
using Microsoft.AspNetCore.Mvc;
using Microsoft.EntityFrameworkCore;

namespace DotnetMini.Controllers;

/// <summary>A signed-in user's orders.</summary>
[ApiController]
[Route("api/[controller]")]
[Authorize]
public class OrdersController : ControllerBase
{
    private readonly AppDbContext _db;

    public OrdersController(AppDbContext db) => _db = db;

    [HttpGet]
    public async Task<ActionResult<IEnumerable<Order>>> List()
    {
        var userId = User.FindFirstValue(ClaimTypes.NameIdentifier);
        return await _db.Orders.Where(o => o.UserId == userId).ToListAsync();
    }

    [HttpGet("{id}")]
    public async Task<ActionResult<Order>> Get(int id)
    {
        var order = await _db.Orders.FindAsync(id);
        return order is null ? NotFound() : order;
    }

    [HttpPost]
    public async Task<ActionResult<Order>> Create([FromBody] CreateOrder request)
    {
        var product = await _db.Products.FindAsync(request.ProductId);
        if (product is null || product.Stock < request.Quantity)
            return BadRequest("Not enough stock.");

        product.Stock -= request.Quantity;
        var order = new Order
        {
            ProductId = product.Id,
            Quantity = request.Quantity,
            UserId = User.FindFirstValue(ClaimTypes.NameIdentifier)!,
            PlacedAt = DateTime.UtcNow,
        };
        _db.Orders.Add(order);
        await _db.SaveChangesAsync();
        return CreatedAtAction(nameof(Get), new { id = order.Id }, order);
    }
}
