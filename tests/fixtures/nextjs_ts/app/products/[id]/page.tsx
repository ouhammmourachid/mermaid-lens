import { getProduct } from "@/lib/products";
import { ProductCard } from "@/components/ProductCard";

export default async function ProductPage({ params }: { params: { id: string } }) {
  const product = await getProduct(params.id);
  return <ProductCard product={product} />;
}
