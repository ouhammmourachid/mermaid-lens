import { Button } from "./ui/Button";
import { formatPrice } from "@/lib/format";

export function ProductCard({ product }: { product: { id: string; name: string; priceCents: number } }) {
  return (
    <article>
      <h2>{product.name}</h2>
      <p>{formatPrice(product.priceCents)}</p>
      <Button>Add to cart</Button>
    </article>
  );
}
