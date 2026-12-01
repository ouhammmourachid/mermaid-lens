import { ProductCard } from "@/components/ProductCard";
import { listProducts } from "@/lib/products";

export default async function HomePage() {
  const products = await listProducts();
  return (
    <main>
      {products.map((p) => (
        <ProductCard key={p.id} product={p} />
      ))}
    </main>
  );
}
