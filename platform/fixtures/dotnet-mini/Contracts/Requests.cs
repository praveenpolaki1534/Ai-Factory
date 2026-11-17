using System.ComponentModel.DataAnnotations;

namespace DotnetMini.Contracts;

public record CreateProduct(
    [Required, MaxLength(100)] string Name,
    [Range(0, 100000)] decimal Price,
    [Range(0, int.MaxValue)] int Stock);

public class CreateOrder
{
    [Required]
    public int ProductId { get; set; }

    [Range(1, 100)]
    public int Quantity { get; set; }
}
